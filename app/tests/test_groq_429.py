"""Groq com limite de uso (429): espera curta e repete, espera longa passa para o próximo modelo; a visão para depois de 2
falhas SEGUIDAS no meio do lote.

Sem rede: requests.post, time.sleep e o assistente de visão são funções falsas.
Rodar na pasta do projeto:  python -m unittest discover -s app/tests -v
"""
import sys
import unittest
from pathlib import Path
from unittest import mock

RAIZ = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(RAIZ))
import gerar_cortes as g  # noqa: E402
import visao  # noqa: E402


class Resposta:
    def __init__(self, codigo, texto="ok", retry_after=None):
        self.status_code = codigo
        self.text = texto
        self.headers = {"retry-after": str(retry_after)} if retry_after is not None else {}

    def json(self):
        return {"choices": [{"message": {"content": self.text}}]}


class TestGroq429(unittest.TestCase):
    def chamar(self, respostas, modelos=("m1",)):
        fila = list(respostas)
        enviados, dormiu = [], []

        def post(url, json=None, headers=None, timeout=None):
            enviados.append(json["model"])
            return fila.pop(0)

        with mock.patch("requests.post", side_effect=post), mock.patch.object(g.time, "sleep", side_effect=dormiu.append):
            r = g.groq_chat_with_fallback([{"role": "user", "content": "oi"}], "chave", lambda k: list(modelos))
        return r, enviados, dormiu

    def test_429_com_espera_curta_espera_e_repete_no_mesmo_modelo(self):
        r, enviados, dormiu = self.chamar([Resposta(429, retry_after=3), Resposta(200, "feito")])
        self.assertEqual(r, "feito")
        self.assertEqual(enviados, ["m1", "m1"])
        self.assertEqual(dormiu, [3.0])

    def test_429_com_espera_longa_nao_espera_e_passa_para_o_proximo_modelo(self):
        r, enviados, dormiu = self.chamar([Resposta(429, retry_after=3000), Resposta(200, "do segundo")], modelos=("m1", "m2"))
        self.assertEqual(r, "do segundo")
        self.assertEqual(enviados, ["m1", "m2"])
        self.assertEqual(dormiu, [])                                       # não ficou esperando uma cota que só volta amanhã

    def test_espera_nunca_passa_do_maximo(self):
        r, _, dormiu = self.chamar([Resposta(429, retry_after=g.GROQ_ESPERA_MAX_S), Resposta(200, "ok")])
        self.assertEqual(dormiu, [float(g.GROQ_ESPERA_MAX_S)])

    def test_no_maximo_duas_tentativas_por_modelo(self):
        r, enviados, _ = self.chamar([Resposta(429, retry_after=1)] * 4, modelos=("m1", "m2"))
        self.assertIsNone(r)
        self.assertEqual(enviados, ["m1", "m1", "m2", "m2"])

    def test_erro_que_nao_e_de_limite_nao_repete(self):
        r, enviados, _ = self.chamar([Resposta(400, "pedido ruim"), Resposta(200, "do segundo")], modelos=("m1", "m2"))
        self.assertEqual((r, enviados), ("do segundo", ["m1", "m2"]))


class TestDisjuntorDaVisao(unittest.TestCase):
    def rodar(self, resultados):
        vistos = []

        def um(c):
            vistos.append(c["start"])
            return resultados.get(c["start"])
        cands = [{"start": i * 100.0, "score": 9.0 - i * 0.1} for i in range(len(resultados) + 2)]
        logs = []
        visao.revisar(cands, um, len(cands), log=logs.append)
        return vistos, logs

    def ok(self):
        return {"nota": 8, "o_que_se_ve": "x", "coerente": True, "descartar": False, "motivo": ""}

    def test_para_depois_de_2_falhas_seguidas_mesmo_depois_de_sucessos(self):
        vistos, logs = self.rodar({0: self.ok(), 100.0: self.ok(), 200.0: None, 300.0: None, 400.0: self.ok(), 500.0: self.ok()})
        self.assertEqual(vistos, [0.0, 100.0, 200.0, 300.0])                 # 400 e 500 nem foram tentados
        self.assertTrue(any("parou de assistir" in l for l in logs))

    def test_sucesso_zera_a_contagem(self):
        vistos, _ = self.rodar({0.0: None, 100.0: self.ok(), 200.0: None, 300.0: self.ok(), 400.0: None, 500.0: self.ok()})
        self.assertEqual(len(vistos), 8)                                     # falhas alternadas nunca chegam a 2 seguidas


if __name__ == "__main__":
    unittest.main()

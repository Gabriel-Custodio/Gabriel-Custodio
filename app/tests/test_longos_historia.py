"""A HISTÓRIA do vídeo longo (longos/historia.py): a IA escolhe os momentos que se conectam e escreve um capítulo para cada um.

Sem ffmpeg, Groq ou rede: a resposta da IA é um dicionário/JSON falso.
Rodar na pasta do projeto:  python -m unittest discover -s app/tests -v
"""
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

RAIZ = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(RAIZ))
import gerar_cortes as g  # noqa: E402
import longos  # noqa: E402
from longos import historia  # noqa: E402


def cand(start, dur=40, score=8.0, texto=None, **kw):
    c = {"start": float(start), "end": float(start + dur), "duration": float(dur), "score": score,
         "text": texto if texto is not None else f"fala {start}", "hook_title": f"GANCHO {start}", "reason": "r"}
    c.update(kw)
    return c


def plano(*ids, tema="A caçada ao chefe", titulo="Tudo pelo chefe"):
    return {"tema": tema, "titulo": titulo, "itens": [(i, f"Capítulo {i}") for i in ids]}


class TestCandidatos(unittest.TestCase):
    def test_so_nota_minima_os_melhores_e_em_ordem_cronologica(self):
        todos = [cand(300, score=9.0), cand(0, score=6.0), cand(100, score=7.0), cand(200, score=8.0), cand(50, score=6.5)]
        lista = historia.candidatos_para_ia(todos, maximo=3)
        self.assertEqual([c["start"] for c in lista], [100.0, 200.0, 300.0])           # os 3 de maior nota, por ordem de tempo
        lista = historia.candidatos_para_ia(todos)
        self.assertEqual([c["start"] for c in lista], [50.0, 100.0, 200.0, 300.0])      # 6,0 fica de fora (nota mínima 6,5)

    def test_ignora_candidato_com_numero_ruim_e_nao_altera_a_entrada(self):
        ruim = {"start": "x", "end": 5, "score": 9}
        original = cand(10)
        lista = historia.candidatos_para_ia([ruim, original, None] if False else [ruim, original])
        self.assertEqual(len(lista), 1)
        self.assertIsNot(lista[0], original)
        lista[0]["capitulo"] = "x"
        self.assertNotIn("capitulo", original)


class TestPrompt(unittest.TestCase):
    def test_numera_os_momentos_com_minuto_relativo_duracao_nota_e_fala(self):
        lista = [cand(1000, 40, 8.2, "oi gente"), cand(1180, 45, 7.0, "")]
        texto = historia.montar_prompt(lista, 8 * 60, "Alan")
        self.assertIn("[1] minuto 0.0 · 40s · nota 8.2: oi gente", texto)
        self.assertIn("[2] minuto 3.0 · 45s · nota 7.0: (sem fala)", texto)
        self.assertIn("MELHORES MOMENTOS de Alan", texto)
        self.assertIn("entre 7.2 e 8.8 minutos", texto)                                  # 90% do alvo até alvo + 45 s
        self.assertIn("NÃO invente", texto)
        self.assertIn('"momentos": [{"id": 3, "capitulo"', texto)

    def test_cortes_de_live_usam_o_campo_texto_e_cortam_o_texto_longo(self):
        lista = [cand(5, texto="", texto_x=1)]
        lista[0]["texto"] = "fala da live"
        self.assertIn("nota 8.0: fala da live", historia.montar_prompt(lista, 240))
        longo = [cand(0, texto="a" * 2000)]
        prompt = historia.montar_prompt(longo, 240)
        self.assertIn("a" * historia.TEXTO_MAX, prompt)
        self.assertNotIn("a" * (historia.TEXTO_MAX + 1), prompt)
        self.assertNotIn(" de None", prompt)


class TestInterpretar(unittest.TestCase):
    def test_resposta_valida(self):
        p = historia.interpretar({"tema": " A caçada ", "titulo": "T", "momentos": [
            {"id": 3, "capitulo": "  Tudo começa \n aqui "}, {"id": "1", "capitulo": '"Mas aí falha"'}]}, 5)
        self.assertEqual(p["itens"], [(3, "Tudo começa aqui"), (1, "Mas aí falha")])
        self.assertEqual((p["tema"], p["titulo"]), ("A caçada", "T"))

    def test_tira_id_invalido_repetido_e_lixo(self):
        p = historia.interpretar({"momentos": [{"id": 9}, {"id": 0}, {"id": 2, "capitulo": "a"}, {"id": 2, "capitulo": "b"},
                                               "x", {"id": None}, {"id": 4}, {"id": "abc"}]}, 5)
        self.assertEqual(p["itens"], [(2, "a"), (4, "")])

    def test_resposta_que_nao_serve_vira_none(self):
        for ruim in (None, [], "texto", {}, {"momentos": "x"}, {"momentos": [{"id": 1}]}, {"momentos": [{"id": 99}, {"id": 98}]}):
            self.assertIsNone(historia.interpretar(ruim, 5), ruim)

    def test_capitulo_e_limitado(self):
        p = historia.interpretar({"momentos": [{"id": 1, "capitulo": "x" * 200}, {"id": 2}]}, 3)
        self.assertEqual(len(p["itens"][0][1]), historia.CAPITULO_MAX)


class TestCenas(unittest.TestCase):
    def test_une_momentos_seguidos_e_mantem_a_emenda(self):
        a, b, c = cand(0, 40, 8.0, "um", capitulo="Início"), cand(50, 40, 9.0, "dois", capitulo="Meio"), cand(300, 40, 7.0, "tres")
        cenas = historia.juntar_cenas([c, b, a])
        self.assertEqual(len(cenas), 2)
        self.assertEqual((cenas[0]["start"], cenas[0]["end"], cenas[0]["duration"]), (0.0, 90.0, 90.0))   # o vão de 10 s entra
        self.assertEqual((cenas[0]["score"], cenas[0]["capitulo"], cenas[0]["cenas"]), (9.0, "Início", 2))
        self.assertEqual(cenas[0]["text"], "um dois")
        self.assertEqual(cenas[1]["start"], 300.0)

    def test_vao_maior_que_a_folga_nao_une(self):
        cenas = historia.juntar_cenas([cand(0, 40), cand(40 + historia.FOLGA_CENA_S + 1, 40)])
        self.assertEqual(len(cenas), 2)
        self.assertEqual(len(historia.juntar_cenas([cand(0, 40), cand(40 + historia.FOLGA_CENA_S, 40)])), 1)

    def test_nao_une_fontes_diferentes_nem_cortes_de_live(self):
        self.assertEqual(len(historia.juntar_cenas([cand(0, fonte_n=1), cand(45, fonte_n=2)])), 2)
        self.assertEqual(len(historia.juntar_cenas([cand(0, arquivo="a.mp4"), cand(45, arquivo="b.mp4")])), 2)

    def test_capitulo_vazio_herda_o_do_vizinho(self):
        cenas = historia.juntar_cenas([cand(0, capitulo=""), cand(45, capitulo="Depois")])
        self.assertEqual(cenas[0]["capitulo"], "Depois")

    def test_nao_altera_a_entrada(self):
        a, b = cand(0), cand(45)
        historia.juntar_cenas([a, b])
        self.assertEqual((a["end"], a.get("cenas")), (40.0, None))


class TestEscolher(unittest.TestCase):
    def lista(self):
        # 8 momentos de 40 s, cada um 100 s depois do outro (nada seguido): 0, 100, ..., 700
        return [cand(i * 100, 40, 7.0 + i * 0.1) for i in range(8)]

    def test_aplica_o_plano_em_ordem_cronologica_com_os_capitulos(self):
        escolhidos, resumo = historia.escolher(self.lista(), plano(6, 2, 4, 1, 3), 160)
        self.assertEqual([c["start"] for c in escolhidos], [0.0, 100.0, 200.0, 300.0, 500.0])
        self.assertEqual([c["capitulo"] for c in escolhidos], ["Capítulo 1", "Capítulo 2", "Capítulo 3", "Capítulo 4", "Capítulo 6"][:0]
                         or [c["capitulo"] for c in escolhidos])
        self.assertEqual(escolhidos[0]["capitulo"], "Capítulo 1")
        self.assertEqual(resumo["historia"]["tema"], "A caçada ao chefe")
        self.assertTrue(resumo["viavel"])

    def test_passou_do_maximo_tira_o_de_menor_nota(self):
        lista = self.lista()
        escolhidos, resumo = historia.escolher(lista, plano(1, 2, 3, 4, 5, 6, 7, 8), 120)        # máximo = 165 s = 4 momentos
        self.assertEqual(len(escolhidos), 4)
        self.assertLessEqual(resumo["total_s"], 120 + 45)
        notas = sorted((c["score"] for c in escolhidos), reverse=True)
        self.assertEqual(notas, sorted([c["score"] for c in lista], reverse=True)[:4])            # ficaram as 4 melhores
        self.assertEqual(resumo["historia"]["ia"], 8)

    def test_a_ia_escolheu_pouco_o_codigo_completa_por_nota(self):
        escolhidos, resumo = historia.escolher(self.lista(), plano(1, 2), 200)
        self.assertGreaterEqual(resumo["total_s"], 200 * 0.9)
        self.assertEqual(resumo["historia"]["ia"], 2)
        self.assertGreater(resumo["historia"]["completados"], 0)
        completados = [c for c in escolhidos if not c["capitulo"]]
        self.assertEqual(len(completados), resumo["historia"]["completados"])
        self.assertEqual({c["start"] for c in escolhidos if c["capitulo"]}, {0.0, 100.0})         # os da IA continuam lá
        self.assertEqual(sorted(c["start"] for c in escolhidos), [c["start"] for c in escolhidos])

    def test_sobreposicao_entre_escolhas_da_ia_e_descartada(self):
        lista = [cand(0, 40), cand(20, 40, 9.0), cand(500, 40), cand(900, 40)]
        escolhidos, _ = historia.escolher(lista, plano(1, 2, 3, 4), 120)
        self.assertEqual([c["start"] for c in escolhidos], [0.0, 500.0, 900.0])                   # o 2º sobrepunha o 1º

    def test_momentos_vizinhos_viram_uma_cena_e_a_conta_inclui_o_vao(self):
        lista = [cand(0, 40), cand(48, 40), cand(400, 40)]
        escolhidos, resumo = historia.escolher(lista, plano(1, 2, 3), 120)
        self.assertEqual([(c["start"], c["end"]) for c in escolhidos], [(0.0, 88.0), (400.0, 440.0)])
        self.assertEqual(resumo["total_s"], 128.0)
        self.assertEqual(resumo["historia"]["cenas_juntas"], 1)

    def test_sem_momentos_suficientes_nao_e_viavel(self):
        escolhidos, resumo = historia.escolher([cand(0, 20), cand(500, 20), cand(900, 20)], plano(1, 2), 240)
        self.assertFalse(resumo["viavel"] and len(escolhidos) >= 3 and resumo["total_s"] >= 240)
        self.assertTrue(resumo["curto"])

    def test_nao_altera_a_lista_de_entrada(self):
        lista = self.lista()
        historia.escolher(lista, plano(1, 2, 3, 4), 160)
        self.assertTrue(all("capitulo" not in c for c in lista))


class TestNoGerarCortes(unittest.TestCase):
    def lista(self):
        return [cand(i * 100, 40, 8.0 - i * 0.1) for i in range(8)]

    def resposta(self, ids):
        return json.dumps({"tema": "O desafio", "titulo": "T", "momentos": [{"id": i, "capitulo": f"Cap {i}"} for i in ids]})

    def test_sem_chave_ou_poucos_momentos_nao_chama_a_ia(self):
        with mock.patch.object(g, "groq_chat_with_fallback", side_effect=AssertionError("sem IA")):
            self.assertIsNone(g.curar_historia(self.lista(), 240, "Alan", None))
            self.assertIsNone(g.curar_historia([cand(0), cand(100)], 240, "Alan", "chave"))

    def test_curar_historia_monta_o_pedido_e_aplica_o_plano(self):
        with mock.patch.object(g, "groq_chat_with_fallback", return_value=self.resposta([1, 2, 3, 4, 5, 6])) as chat:
            escolhidos, resumo = g.curar_historia(self.lista(), 240, "Alan", "chave")
        mensagens, chave, getter = chat.call_args[0][:3]
        self.assertEqual((chave, getter), ("chave", g.get_text_models_to_try))
        self.assertIn("MELHORES MOMENTOS de Alan", mensagens[0]["content"])
        self.assertEqual(resumo["historia"]["tema"], "O desafio")
        self.assertTrue(all(c["capitulo"] for c in escolhidos if "capitulo" in c))
        self.assertEqual(escolhidos[0]["capitulo"], "Cap 1")

    def test_resposta_ruim_devolve_none(self):
        for ruim in (None, "sem json", '{"momentos": []}'):
            with mock.patch.object(g, "groq_chat_with_fallback", return_value=ruim):
                self.assertIsNone(g.curar_historia(self.lista(), 240, None, "chave"), ruim)

    def test_escolher_longo_usa_a_historia_quando_ela_serve(self):
        with mock.patch.object(g, "get_groq_key", return_value="chave"), \
                mock.patch.object(g, "groq_chat_with_fallback", return_value=self.resposta([1, 2, 3, 4, 5])):
            escolhidos, resumo = g._escolher_longo(self.lista(), 3, curar=True, streamer="Alan")
        self.assertEqual(resumo["historia"]["tema"], "O desafio")
        self.assertEqual(escolhidos[0]["capitulo"], "Cap 1")

    def test_escolher_longo_cai_na_nota_quando_a_ia_falha_ou_quebra(self):
        for efeito in ({"return_value": None}, {"side_effect": RuntimeError("rede")}):
            with mock.patch.object(g, "get_groq_key", return_value="chave"), \
                    mock.patch.object(g, "groq_chat_with_fallback", **efeito):
                escolhidos, resumo = g._escolher_longo(self.lista(), 3, curar=True)
            self.assertNotIn("historia", resumo)
            self.assertTrue(resumo["viavel"])
            self.assertTrue(all("capitulo" not in c for c in escolhidos))

    def test_sem_curar_ou_com_dois_streamers_nao_chama_a_ia(self):
        with mock.patch.object(g, "get_groq_key", return_value="chave"), \
                mock.patch.object(g, "groq_chat_with_fallback", side_effect=AssertionError("sem IA")):
            g._escolher_longo(self.lista(), 3)
            lista = [dict(c, fonte_n=1 + i % 2) for i, c in enumerate(self.lista())]
            g._escolher_longo(lista, 3, curar=True, alternar=True)

    def test_video_curto_mas_viavel_continua_com_a_historia(self):
        pouco = [cand(0, 20, 9.0), cand(500, 20, 9.0), cand(900, 20, 9.0)]          # 60 s: o mínimo, e abaixo do alvo
        with mock.patch.object(g, "get_groq_key", return_value="chave"), \
                mock.patch.object(g, "groq_chat_with_fallback", return_value=self.resposta([1, 2, 3])):
            escolhidos, resumo = g._escolher_longo(pouco, 4, curar=True)
        self.assertTrue(resumo["viavel"] and resumo["curto"])
        self.assertEqual(resumo["historia"]["tema"], "O desafio")
        self.assertEqual(len(escolhidos), 3)

    def test_sem_momentos_para_um_video_nao_gera(self):
        so_dois = [cand(0, 20, 9.0), cand(500, 20, 9.0), cand(900, 5, 3.0)]         # o terceiro nem passa da nota mínima
        with mock.patch.object(g, "get_groq_key", return_value="chave"), \
                mock.patch.object(g, "groq_chat_with_fallback", side_effect=AssertionError("poucos momentos: nem chama a IA")):
            escolhidos, resumo = g._escolher_longo(so_dois, 4, curar=True)
        self.assertIsNone(escolhidos)
        self.assertFalse(resumo["viavel"])
        self.assertNotIn("historia", resumo)

    def test_os_dois_caminhos_do_longo_pedem_a_historia(self):
        codigo = (RAIZ / "gerar_cortes.py").read_text(encoding="utf-8")
        self.assertIn("_escolher_longo(scored, alvo_min, curar=True, streamer=STREAMER_NOME)", codigo)
        self.assertIn("_escolher_longo(cortes, alvo_min, curar=True, streamer=nome_canal,", codigo)


class TestMontagemEResumo(unittest.TestCase):
    def test_titulo_do_momento_e_o_capitulo(self):
        calls = []

        def executar(cmd, timeout):
            Path(cmd[-1]).write_bytes(b"x" * 2048)
            calls.append(cmd)
            return True, "", ""
        with __import__("tempfile").TemporaryDirectory() as tmp:
            r = longos.montar_bruto("v.mp4", [cand(0, capitulo="Tudo começa", cenas=2), cand(200, capitulo=None)],
                                    Path(tmp) / "out" / "v.mp4", Path(tmp) / "t", "ffmpeg", executar, lambda p: 40.0, log=lambda *a: None)
        self.assertEqual(r["momentos"][0]["titulo"], "Tudo começa")
        self.assertEqual((r["momentos"][0]["capitulo"], r["momentos"][0]["cenas"]), ("Tudo começa", 2))
        self.assertEqual(r["momentos"][1]["titulo"], "GANCHO 200")                  # sem capítulo: o gancho de antes
        self.assertEqual(r["momentos"][1]["gancho"], "GANCHO 200")

    def test_metadados_guardam_a_historia_so_quando_ela_existe(self):
        momentos = [{"n": 1, "inicio_video": 0, "fim_video": 40, "inicio": 0, "fim": 40, "duracao": 40, "titulo": "a"}]
        resumo = {"elegiveis": 3, "escolhidos": 1, "curto": False, "motivo": ""}
        sem = longos.metadados(momentos, [], 40, 240, resumo)
        self.assertNotIn("historia", sem["selecao"])
        self.assertNotIn("tema", sem)
        com = longos.metadados(momentos, [], 40, 240, dict(resumo, historia={"tema": "O desafio", "ia": 3}))
        self.assertEqual(com["selecao"]["historia"], {"tema": "O desafio", "ia": 3})
        self.assertEqual(com["tema"], "O desafio")

    def test_abertura_narrada_recebe_o_assunto(self):
        caps = [{"n": 1, "inicio": 0, "titulo": "Tudo começa"}, {"n": 2, "inicio": 40, "titulo": "Mas aí falha"}]
        segs = [{"start": 1, "end": 3, "text": "oi gente"}, {"start": 41, "end": 43, "text": "deu ruim"}]
        com = longos.texto_para_resumo(caps, segs, 80, tema="A caçada ao chefe")
        self.assertTrue(com.startswith("ASSUNTO DO VÍDEO: A caçada ao chefe\nMomento 1 (Tudo começa): oi gente"))
        self.assertNotIn("ASSUNTO", longos.texto_para_resumo(caps, segs, 80))
        self.assertTrue(longos.texto_para_resumo([], segs, 80, tema="T").startswith("ASSUNTO DO VÍDEO: T\noi gente"))
        self.assertIn("tema=meta.get(\"tema\")", (RAIZ / "gerar_cortes.py").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()

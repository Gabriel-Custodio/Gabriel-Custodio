"""Testes da IA que ASSISTE o trecho (visao.py) e de onde ela entra: geração normal, vídeo longo e monitor de lives.

Sem ffmpeg, Groq ou rede: o ffmpeg falso cria quadros com o Pillow e o "chat" é uma função que devolve o JSON.
Rodar na pasta do projeto:  python -m unittest discover -s app/tests -v
"""
import base64
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

RAIZ = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(RAIZ))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import visao  # noqa: E402
import gerar_cortes as g  # noqa: E402
from test_monitor_corte import BaseCorte, momento  # noqa: E402

from PIL import Image  # noqa: E402

RESPOSTA_BOA = '<think>vendo</think>```json\n{"nota": 8, "o_que_se_ve": "O jogador vence o chefe", "coerente": true, ' \
               '"descartar": false, "motivo": "vitória"}\n```'
RESPOSTA_VETO = '{"nota": 1, "o_que_se_ve": "Tela de carregamento", "coerente": false, "descartar": true, "motivo": "menu parado"}'


def ffmpeg_falso(cmds=None):
    """executar(cmd) que cria o .jpg pedido (o último argumento) com o Pillow, como o ffmpeg faria."""
    def executar(cmd):
        if cmds is not None:
            cmds.append(cmd)
        Image.new("RGB", (512, 288), (40, 120, 200)).save(cmd[-1], "JPEG")
        return True
    return executar


class TestPecas(unittest.TestCase):
    def test_tempos_no_meio_de_cada_fatia(self):
        self.assertEqual(visao.tempos_dos_quadros(10, 70), [15.0, 25.0, 35.0, 45.0, 55.0, 65.0])
        self.assertEqual(visao.tempos_dos_quadros(0, 45, 3), [7.5, 22.5, 37.5])
        self.assertEqual(visao.tempos_dos_quadros(30, 30), [])
        self.assertEqual(visao.tempos_dos_quadros(0, 10, 0), [])

    def test_ligada_precisa_de_chave_e_respeita_o_env(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("CORTES_VISAO", None)
            self.assertFalse(visao.ligada(None, tmp))
            self.assertFalse(visao.ligada("", tmp))
            self.assertTrue(visao.ligada("chave", tmp))
            (Path(tmp) / ".env").write_text("GROQ_API_KEY=x\nCORTES_VISAO=0\n", encoding="utf-8")
            self.assertFalse(visao.ligada("chave", tmp))                  # o monitor lê do .env da pasta
            for valor, esperado in (("0", False), ("off", False), ("não", False), ("1", True), ("sim", True)):
                os.environ["CORTES_VISAO"] = valor                        # a variável de ambiente vence o .env
                self.assertEqual(visao.ligada("chave", tmp), esperado, valor)
            os.environ.pop("CORTES_VISAO", None)

    def test_nao_confunde_variavel_de_nome_parecido(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("CORTES_VISAO", None)
            (Path(tmp) / ".env").write_text("CORTES_VISAO_EXTRA=0\n", encoding="utf-8")
            self.assertTrue(visao.ligada("chave", tmp))

    def test_interpretar_resposta(self):
        v = visao.interpretar(RESPOSTA_BOA)
        self.assertEqual(v, {"nota": 8.0, "o_que_se_ve": "O jogador vence o chefe", "coerente": True, "descartar": False,
                             "motivo": "vitória"})
        v = visao.interpretar('{"nota": "15", "coerente": "não", "descartar": "sim", "o_que_se_ve": "x"}')
        self.assertEqual((v["nota"], v["coerente"], v["descartar"]), (10.0, False, True))
        v = visao.interpretar('{"nota": -3}')
        self.assertEqual((v["nota"], v["coerente"], v["descartar"]), (0.0, True, False))   # na dúvida: não descarta
        for ruim in (None, "", "sem json", '{"o_que_se_ve": "x"}', '{"nota": "abc"}', '{"nota": NaN}', "[1, 2]"):
            self.assertIsNone(visao.interpretar(ruim), ruim)

    def test_extrair_quadros_busca_rapida_e_tamanho(self):
        cmds = []
        with tempfile.TemporaryDirectory() as tmp:
            quadros = visao.extrair_quadros("ffmpeg", "video.mp4", 0, 60, tmp, ffmpeg_falso(cmds))
            self.assertEqual([t for t, _ in quadros], [5.0, 15.0, 25.0, 35.0, 45.0, 55.0])
            self.assertTrue(all(arq.is_file() for _, arq in quadros))
        cmd = cmds[0]
        self.assertLess(cmd.index("-ss"), cmd.index("-i"))                  # -ss antes do -i: busca rápida no vídeo longo
        self.assertEqual(cmd[cmd.index("-frames:v") + 1], "1")
        self.assertIn(f"scale={visao.QUADRO_LARGURA}:-2", cmd)

    def test_ffmpeg_que_falha_nao_devolve_quadro(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(visao.extrair_quadros("ffmpeg", "v.mp4", 0, 30, tmp, lambda cmd: False), [])

            def quebra(cmd):
                raise OSError("sem ffmpeg")
            self.assertEqual(visao.extrair_quadros("ffmpeg", "v.mp4", 0, 30, tmp, quebra), [])

    def test_mosaico_3_por_2(self):
        with tempfile.TemporaryDirectory() as tmp:
            quadros = visao.extrair_quadros("ffmpeg", "v.mp4", 100, 145, tmp, ffmpeg_falso())
            saida = visao.montar_mosaico(quadros, Path(tmp) / "m.jpg", inicio=100)
            with Image.open(saida) as img:
                self.assertEqual(img.size, (3 * visao.QUADRO_LARGURA, 2 * visao.QUADRO_ALTURA))
            self.assertIsNone(visao.montar_mosaico([], Path(tmp) / "n.jpg"))

    def test_rotulo_conta_a_partir_do_inicio_do_trecho(self):
        self.assertEqual(visao._rotulo(1, 3.75), "1  0:04")
        self.assertEqual(visao._rotulo(6, 75), "6  1:15")


class TestAssistir(unittest.TestCase):
    def test_manda_mosaico_e_fala_e_limpa_os_arquivos(self):
        pedidos = []

        def chat(mensagens):
            pedidos.append(mensagens)
            return RESPOSTA_BOA

        with tempfile.TemporaryDirectory() as tmp:
            v = visao.assistir("v.mp4", 30, 75, "olha isso gente", ffmpeg="ffmpeg", chat=chat, pasta=tmp,
                               executar=ffmpeg_falso(), contexto="pico de volume")
            self.assertEqual(list(Path(tmp).iterdir()), [])                 # quadros e mosaico apagados
        self.assertEqual(v["nota"], 8.0)
        self.assertEqual(len(pedidos), 1)                                     # UMA chamada por trecho
        conteudo = pedidos[0][0]["content"]
        self.assertEqual([c["type"] for c in conteudo], ["text", "image_url"])
        texto = conteudo[0]["text"]
        self.assertIn("olha isso gente", texto)
        self.assertIn("45 segundos", texto)
        self.assertIn("6 quadros", texto)
        self.assertIn("pico de volume", texto)
        url = conteudo[1]["image_url"]["url"]
        self.assertTrue(url.startswith("data:image/jpeg;base64,"))
        self.assertGreater(len(base64.b64decode(url.split(",", 1)[1])), 1000)

    def test_sem_fala_avisa_o_modelo(self):
        pedidos = []
        with tempfile.TemporaryDirectory() as tmp:
            visao.assistir("v.mp4", 0, 30, "", ffmpeg="f", chat=lambda m: pedidos.append(m) or RESPOSTA_BOA, pasta=tmp,
                           executar=ffmpeg_falso())
        self.assertIn("(sem fala no trecho)", pedidos[0][0]["content"][0]["text"])

    def test_falhas_devolvem_none(self):
        with tempfile.TemporaryDirectory() as tmp:
            sem_quadro = visao.assistir("v.mp4", 0, 30, "x", ffmpeg="f", chat=lambda m: RESPOSTA_BOA, pasta=tmp,
                                        executar=lambda cmd: False)
            self.assertIsNone(sem_quadro)

            def quebra(m):
                raise RuntimeError("rede")
            self.assertIsNone(visao.assistir("v.mp4", 0, 30, "x", ffmpeg="f", chat=quebra, pasta=tmp, executar=ffmpeg_falso()))
            self.assertIsNone(visao.assistir("v.mp4", 0, 30, "x", ffmpeg="f", chat=lambda m: None, pasta=tmp,
                                             executar=ffmpeg_falso()))
            self.assertEqual(list(Path(tmp).iterdir()), [])


def cand(start, score):
    return {"start": start, "end": start + 40, "duration": 40, "text": f"fala {start}", "score": score}


class TestRevisar(unittest.TestCase):
    def setUp(self):
        self.logs = []

    def revisar(self, candidatos, vereditos, limite=10, **kw):
        vistos = []

        def um(c):
            vistos.append(c["start"])
            return vereditos.get(c["start"])
        saida = visao.revisar(candidatos, um, limite, log=self.logs.append, **kw)
        return saida, vistos

    def v(self, nota, coerente=True, descartar=False):
        return {"nota": nota, "o_que_se_ve": "algo", "coerente": coerente, "descartar": descartar, "motivo": "m"}

    def test_mistura_as_notas_e_reordena(self):
        saida, _ = self.revisar([cand(0, 9.0), cand(100, 8.0)], {0: self.v(2), 100: self.v(10)})
        self.assertEqual([c["start"] for c in saida], [100, 0])               # a visão virou a ordem
        self.assertAlmostEqual(saida[0]["score"], 0.6 * 8 + 0.4 * 10)
        self.assertAlmostEqual(saida[1]["score"], 0.6 * 9 + 0.4 * 2)
        self.assertEqual((saida[0]["score_fala"], saida[0]["visao"]["nota"]), (8.0, 10))

    def test_incoerente_perde_um_ponto_e_vetado_sai(self):
        saida, _ = self.revisar([cand(0, 8.0), cand(100, 8.0), cand(200, 7.0)],
                                {0: self.v(8, coerente=False), 100: self.v(1, descartar=True), 200: self.v(9)})
        self.assertEqual([c["start"] for c in saida], [200, 0])
        self.assertAlmostEqual(saida[1]["score"], 0.6 * 8 + 0.4 * 8 - 1)
        self.assertTrue(any("descartado" in l for l in self.logs))

    def test_so_os_primeiros_ate_o_limite_e_quem_nao_foi_visto_fica_igual(self):
        cands = [cand(i * 100, 9.0 - i) for i in range(5)]
        saida, vistos = self.revisar(cands, {0: self.v(9), 100: self.v(9)}, limite=2)
        self.assertEqual(vistos, [0, 100])
        self.assertEqual(len(saida), 5)
        self.assertNotIn("visao", saida[2])
        self.assertEqual(saida[2]["score"], 7.0)

    def test_sem_combinar_so_veta_e_mantem_a_ordem(self):
        cands = [cand(0, 80), cand(100, 70), cand(200, 60)]
        saida, _ = self.revisar(cands, {0: self.v(1), 100: self.v(1, descartar=True), 200: self.v(10)}, combinar=False)
        self.assertEqual([(c["start"], c["score"]) for c in saida], [(0, 80), (200, 60)])
        self.assertNotIn("score_fala", saida[0])

    def test_desiste_quando_a_visao_nao_responde(self):
        cands = [cand(i * 100, 9.0) for i in range(6)]
        saida, vistos = self.revisar(cands, {}, limite=6)
        self.assertEqual(len(vistos), visao.FALHAS_PARA_DESISTIR)             # não gasta 6 chamadas num modelo fora do ar
        self.assertEqual(saida, cands)
        self.assertTrue(any("não conseguiu assistir" in l for l in self.logs))

    def test_uma_falha_no_meio_nao_para_o_resto(self):
        cands = [cand(i * 100, 9.0) for i in range(4)]
        _, vistos = self.revisar(cands, {0: self.v(8), 200: self.v(8), 300: self.v(8)}, limite=4)
        self.assertEqual(vistos, [0, 100, 200, 300])


class TestGeracao(unittest.TestCase):
    def setUp(self):
        self.env = mock.patch.dict(os.environ, {"CORTES_VISAO": "1"})
        self.env.start()
        self.addCleanup(self.env.stop)

    def test_sem_video_sem_chave_ou_desligado_nada_muda(self):
        cands = [cand(0, 8.0), cand(100, 9.0)]
        with mock.patch.object(visao, "assistir", side_effect=AssertionError("não devia assistir")):
            self.assertIs(g.assistir_candidatos(None, cands, "chave", 6), cands)
            self.assertIs(g.assistir_candidatos("v.mp4", cands, None, 6), cands)
            self.assertIs(g.assistir_candidatos("v.mp4", cands, "chave", 0), cands)
            with mock.patch.dict(os.environ, {"CORTES_VISAO": "0"}):
                self.assertIs(g.assistir_candidatos("v.mp4", cands, "chave", 6), cands)

    def test_vetou_todos_explica_e_diz_como_desligar(self):
        cands = [cand(0, 8.0), cand(100, 9.0)]
        veto = {"nota": 1, "o_que_se_ve": "menu", "coerente": False, "descartar": True, "motivo": "menu"}
        with mock.patch.object(visao, "assistir", return_value=veto), mock.patch("builtins.print") as imprimir:
            self.assertEqual(g.assistir_candidatos("v.mp4", cands, "chave", 6), [])
        texto = " ".join(str(c.args[0]) for c in imprimir.call_args_list if c.args)
        self.assertIn("descartou todos", texto)
        self.assertIn("CORTES_VISAO=0", texto)

    def test_vetou_so_alguns_nao_mostra_o_aviso(self):
        cands = [cand(0, 8.0), cand(100, 9.0)]
        veto = {"nota": 1, "o_que_se_ve": "menu", "coerente": False, "descartar": True, "motivo": "menu"}
        bom = {"nota": 8, "o_que_se_ve": "ação", "coerente": True, "descartar": False, "motivo": ""}
        with mock.patch.object(visao, "assistir", side_effect=[veto, bom]), mock.patch("builtins.print") as imprimir:
            self.assertEqual(len(g.assistir_candidatos("v.mp4", cands, "chave", 6)), 1)
        self.assertNotIn("descartou todos", " ".join(str(c.args[0]) for c in imprimir.call_args_list if c.args))

    def test_assiste_cada_candidato_no_trecho_certo(self):
        chamadas = []

        def falso(video, inicio, fim, texto, **kw):
            chamadas.append((video, inicio, fim, texto, kw["ffmpeg"]))
            return {"nota": 9, "o_que_se_ve": "x", "coerente": True, "descartar": inicio == 100, "motivo": "m"}

        with mock.patch.object(visao, "assistir", side_effect=falso):
            saida = g.assistir_candidatos("v.mp4", [cand(0, 8.0), cand(100, 9.0)], "chave", 6)
        self.assertEqual([c["start"] for c in saida], [0])
        self.assertEqual(sorted(c[:4] for c in chamadas), [("v.mp4", 0, 40, "fala 0"), ("v.mp4", 100, 140, "fala 100")])
        self.assertEqual(chamadas[0][4], g.FFMPEG)

    def test_limite_para_os_cortes(self):
        self.assertEqual(g.limite_visao_cortes(1), 6)
        self.assertEqual(g.limite_visao_cortes(4), 8)
        self.assertEqual(g.limite_visao_cortes(10), visao.MAX_CORTES)

    def test_modo_gameplay_assiste_depois_da_nota_da_fala(self):
        segs = [{"start": 0, "end": 5, "text": "oi"}]
        notas = [dict(cand(0, 8.0), band=1), dict(cand(400, 7.0), band=2)]
        with mock.patch.object(g, "build_gameplay_candidates", return_value=[cand(0, 1), cand(400, 1)]), \
                mock.patch.object(g, "filtrar_repetidos", side_effect=lambda c: (c, 0)), \
                mock.patch.object(g, "score_bands", return_value=notas), \
                mock.patch.object(g, "assistir_candidatos", side_effect=lambda v, c, k, lim, **kw: [c[1]]) as assistiu, \
                mock.patch.object(g, "select_spaced_clips", side_effect=lambda c, s, n: c) as escolheu:
            saida = g.find_best_clips_gameplay_ai(segs, 900, "chave", 2, video_path="v.mp4")
        self.assertEqual(assistiu.call_args[0][:2], ("v.mp4", notas))
        self.assertEqual(assistiu.call_args[0][3], 6)
        self.assertEqual(escolheu.call_args[0][0], [notas[1]])
        self.assertEqual(saida, [notas[1]])

    def test_tudo_vetado_nao_gera_corte(self):
        with mock.patch.object(g, "build_gameplay_candidates", return_value=[cand(0, 1)]), \
                mock.patch.object(g, "filtrar_repetidos", side_effect=lambda c: (c, 0)), \
                mock.patch.object(g, "score_bands", return_value=[cand(0, 8.0)]), \
                mock.patch.object(g, "assistir_candidatos", return_value=[]), \
                mock.patch.object(g, "find_best_clips", side_effect=AssertionError("não volta ao método antigo")):
            self.assertEqual(g.find_best_clips_gameplay_ai([{"start": 0, "end": 5, "text": "oi"}], 900, "chave", 2, "v.mp4"), [])

    def test_video_longo_assiste_uma_vez_para_os_dois(self):
        segs = [{"start": 0, "end": 5, "text": "oi"}]
        notas = [cand(0, 8.0), cand(400, 7.0)]
        with mock.patch.object(g, "build_gameplay_candidates", return_value=[cand(0, 1)]), \
                mock.patch.object(g, "score_bands", return_value=notas), \
                mock.patch.object(g, "filtrar_repetidos", side_effect=lambda c: (c, 0)), \
                mock.patch.object(g, "assistir_candidatos", side_effect=lambda v, c, k, lim, **kw: c[:1]) as assistiu, \
                mock.patch.object(g, "select_spaced_clips", side_effect=lambda c, s, n: c):
            clips, longo = g.analyze_gameplay_video(segs, 900, "chave", 2, True, video_path="v.mp4")
        self.assertEqual(assistiu.call_count, 1)
        self.assertEqual(assistiu.call_args[0][3], visao.MAX_LONGO)
        self.assertEqual(longo, notas[:1])
        self.assertEqual(clips, notas[:1])

    def test_metadados_levam_o_que_a_ia_viu(self):
        with tempfile.TemporaryDirectory() as tmp:
            saida = Path(tmp) / "corte.mp4"
            c = dict(cand(0, 7.4), score_fala=8.0, visao={"nota": 6, "o_que_se_ve": "x", "coerente": True,
                                                         "descartar": False, "motivo": "m"})
            g.save_clip_metadata(saida, c, {}, "original")
            meta = json.loads(saida.with_suffix(".json").read_text(encoding="utf-8"))
        self.assertEqual((meta["score_selecao"], meta["score_fala"], meta["visao"]["nota"]), (7.4, 8.0, 6))

    def test_os_dois_json_do_gameplay_guardam_a_visao(self):
        codigo = (RAIZ / "gerar_cortes.py").read_text(encoding="utf-8")
        self.assertEqual(codigo.count('"visao": clip.get(\'visao\'),'), 2)
        self.assertEqual(codigo.count('"visao": clip.get("visao"),'), 1)


class TestMonitor(BaseCorte):
    def setUp(self):
        super().setUp()
        self.env = mock.patch.dict(os.environ, {"CORTES_VISAO": "1"})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.assistidos = []

    def assistir(self, veredito):
        def falso(video, dur, texto, contexto):
            self.assistidos.append((Path(video).name, dur, texto, contexto))
            return veredito
        return falso

    def test_vetado_pela_visao_e_descartado_sem_arquivo_e_sem_titulo(self):
        veto = {"nota": 1, "o_que_se_ve": "Tela de carregamento", "coerente": False, "descartar": True, "motivo": "menu parado"}
        r = self.produtor(assistir=self.assistir(veto))(momento(8.0), self.candidato)
        self.assertEqual(r["resultado"], "descartado")
        self.assertEqual(r["motivo"], "a IA assistiu e descartou: menu parado")
        self.assertFalse(self.candidato.exists())
        self.assertFalse((self.raiz / "cortes_prontos").exists() and any((self.raiz / "cortes_prontos").glob("*.mp4")))
        self.assertEqual(self.julgamentos, [])                               # nem gasta a IA do título
        self.assertTrue(any("descartado pela IA" in m for _, m in self.logs))

    def test_assiste_o_corte_inteiro_com_a_fala_e_o_contexto(self):
        ok = {"nota": 8, "o_que_se_ve": "O streamer pula da cadeira", "coerente": True, "descartar": False, "motivo": "reação"}
        r = self.produtor(assistir=self.assistir(ok))(momento(8.0), self.candidato)
        self.assertEqual(r["resultado"], "enviado")
        nome, dur, texto, contexto = self.assistidos[0]
        self.assertEqual((nome, dur), ("momento.mp4", 44.5))
        self.assertIn("meu deus eu não acredito nisso", texto)
        self.assertIn("audio", contexto)
        self.assertEqual(self.meta(r["arquivo"])["visao"], ok)
        self.assertEqual(self.julgamentos[0][1]["o_que_se_ve"], "O streamer pula da cadeira")   # o título sabe o que se viu

    def test_o_titulo_cita_o_que_se_viu_no_pedido(self):
        prompt = __import__("monitor.corte", fromlist=["montar_prompt"]).montar_prompt(
            "fala", {"o_que_se_ve": "Explosão na tela", "sinais": {"audio": 1}}, 40, "Alan")
        self.assertIn("O QUE APARECE NA TELA (uma IA assistiu o trecho): Explosão na tela", prompt)
        self.assertIn("TRANSCRIÇÃO:\nfala", prompt)
        sem = __import__("monitor.corte", fromlist=["montar_prompt"]).montar_prompt("fala", {}, 40, "Alan")
        self.assertNotIn("APARECE NA TELA", sem)

    def test_visao_fora_do_ar_o_corte_entra_igual(self):
        r = self.produtor(assistir=self.assistir(None))(momento(8.0), self.candidato)
        self.assertEqual(r["resultado"], "enviado")
        self.assertIsNone(self.meta(r["arquivo"])["visao"])

    def test_visao_que_quebra_nao_derruba(self):
        def quebra(*a):
            raise RuntimeError("boom")
        r = self.produtor(assistir=quebra)(momento(8.0), self.candidato)
        self.assertEqual(r["resultado"], "enviado")
        self.assertTrue(any("não conseguiu assistir" in m for _, m in self.logs))

    def test_desligada_ou_sem_chave_nao_assiste(self):
        with mock.patch.dict(os.environ, {"CORTES_VISAO": "0"}):
            self.produtor(assistir=self.assistir(None))(momento(8.0), self.candidato)
        self.assertEqual(self.assistidos, [])
        outro = self.raiz / "m2.mp4"
        outro.write_bytes(b"x" * 100)
        self.produtor(chave="", assistir=self.assistir(None))(momento(8.0), outro)
        self.assertEqual(self.assistidos, [])

    def test_nota_baixa_nem_chega_a_ser_assistida(self):
        r = self.produtor(assistir=self.assistir(None))(momento(7.0), self.candidato)
        self.assertEqual(r["resultado"], "descartado")
        self.assertEqual(self.assistidos, [])

    def test_assistir_groq_usa_o_modelo_de_visao_do_projeto(self):
        from monitor import corte
        pedidos = []
        Image.new("RGB", (64, 36)).save(self.raiz / "base.jpg")

        def executar(cmd, timeout):
            Image.new("RGB", (512, 288), (9, 9, 9)).save(cmd[-1], "JPEG")
            return type("R", (), {"returncode": 0})()

        def chat(msgs, chave, getter, **kw):
            pedidos.append((chave, getter, kw))
            return RESPOSTA_BOA
        with mock.patch.object(g, "groq_chat_with_fallback", side_effect=chat):
            v = corte.assistir_groq(RAIZ, "chave-x", "ffmpeg", self.candidato, 44.5, "fala", self.raiz / "tmp", executar)
        self.assertEqual(v["nota"], 8.0)
        self.assertEqual((pedidos[0][0], pedidos[0][1]), ("chave-x", g.get_vision_models_to_try))


class TestTela(unittest.TestCase):
    def test_painel_explica_o_descarte(self):
        js = (RAIZ / "app" / "static" / "lives.js").read_text(encoding="utf-8")
        self.assertIn("nota baixa ou vetado pela IA que assistiu", js)


if __name__ == "__main__":
    unittest.main()

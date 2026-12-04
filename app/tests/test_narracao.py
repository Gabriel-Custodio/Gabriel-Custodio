"""Testes da narração do menu Editar (roteiro lido pela voz da IA) e da chamada final num ponto do vídeo.

Tudo com mocks: nenhum ffmpeg, edge-tts, Groq ou rede. Rodar na pasta do projeto:
    python -m unittest discover -s app/tests -v
"""
import contextlib
import io
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

APP = Path(__file__).resolve().parents[1]
RAIZ = APP.parent
sys.path.insert(0, str(RAIZ))
sys.path.insert(0, str(APP))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import gerar_cortes as g  # noqa: E402
import narracao as n  # noqa: E402
import servidor  # noqa: E402
import test_editor_layout as tel  # noqa: E402
import test_longos_edicao as tle  # noqa: E402


class TestOpcoes(unittest.TestCase):
    def test_sem_narracao_nao_acrescenta_nada(self):
        self.assertEqual(n.normalizar({}), {})
        self.assertEqual(n.normalizar({"narracoes": [], "audio_original": "substituir", "cta_modo": "fim"}), {})

    def test_blocos_limpos_e_em_ordem(self):
        r = n.normalizar({"narracoes": [{"texto": "  segundo\nbloco ", "inicio": 9.12345}, {"texto": "<b>primeiro</b>", "inicio": 1},
                                        {"texto": "   ", "inicio": 3}], "audio_original": "substituir"})
        self.assertEqual(r, {"narracoes": [{"texto": "bprimeiro/b", "inicio": 1.0}, {"texto": "segundo bloco", "inicio": 9.123}],
                             "audio_original": "substituir"})

    def test_padrao_abaixar(self):
        self.assertEqual(n.normalizar({"narracoes": [{"texto": "oi", "inicio": 0}]})["audio_original"], "abaixar")

    def test_texto_cortado_no_limite(self):
        r = n.normalizar({"narracoes": [{"texto": "a" * 2000, "inicio": 0}]})
        self.assertEqual(len(r["narracoes"][0]["texto"]), n.TEXTO_MAX)

    def test_chamada_no_ponto(self):
        self.assertEqual(n.normalizar({"cta_modo": "ponto", "cta_inicio": 12.5}), {"cta_modo": "ponto", "cta_inicio": 12.5})
        self.assertEqual(n.normalizar({"cta": False, "cta_modo": "ponto", "cta_inicio": 12.5}), {})    # chamada desligada
        self.assertEqual(n.normalizar({"cta_modo": "fim", "cta_inicio": 3}), {})

    def test_invalidas(self):
        for dados in ({"narracoes": "texto"}, {"narracoes": [{"texto": "a", "inicio": -1}]},
                      {"narracoes": [{"texto": "a", "inicio": True}]}, {"narracoes": [{"texto": 5, "inicio": 1}]},
                      {"narracoes": [{"texto": "a", "inicio": float("nan")}]}, {"narracoes": ["a"]},
                      {"narracoes": [{"texto": "a", "inicio": 1}] * (n.MAX_BLOCOS + 1)},
                      {"audio_original": "mudo"}, {"cta_modo": "meio"}, {"cta_modo": "ponto"},
                      {"cta_modo": "ponto", "cta_inicio": "10"}, "nada"):
            with self.subTest(dados=dados):
                self.assertIsNone(n.normalizar(dados))

    def test_o_gerar_cortes_e_o_servidor_aceitam_as_mesmas_opcoes(self):
        dados = {**tel.OPCOES_INTEIRO, "cta": True, "narracoes": [{"texto": "Olha isso", "inicio": 2}],
                 "audio_original": "substituir", "cta_modo": "ponto", "cta_inicio": 8}
        script = g.normalize_edit_options(dados)
        tela = servidor.Estado.validar_opcoes_edicao(dados)
        self.assertEqual(script, tela)
        self.assertEqual(script["narracoes"], [{"texto": "Olha isso", "inicio": 2.0}])
        self.assertIsNone(g.normalize_edit_options({**tel.OPCOES_INTEIRO, "audio_original": "x"}))
        with self.assertRaises(ValueError):
            servidor.Estado.validar_opcoes_edicao({**tel.OPCOES_INTEIRO, "narracoes": [{"texto": "a", "inicio": -3}]})
        longo = servidor.Estado.validar_opcoes_longo({"narracoes": [{"texto": "Momento um", "inicio": 40}]})
        self.assertEqual(longo["narracoes"], [{"texto": "Momento um", "inicio": 40.0}])


class TestTempo(unittest.TestCase):
    TRECHOS = [[2.0, 5.0], [8.0, 10.0]]

    def test_sem_trechos(self):
        self.assertEqual(n.tempo_editado(7.5, None), 7.5)

    def test_dentro_numa_parte_cortada_e_depois_do_fim(self):
        self.assertEqual(n.tempo_editado(3.0, self.TRECHOS), 1.0)
        self.assertEqual(n.tempo_editado(0.5, self.TRECHOS), 0.0)        # antes do 1º trecho: começa no começo
        self.assertEqual(n.tempo_editado(6.0, self.TRECHOS), 3.0)        # parte cortada: começo do próximo trecho
        self.assertEqual(n.tempo_editado(9.0, self.TRECHOS), 4.0)
        self.assertIsNone(n.tempo_editado(11.0, self.TRECHOS))

    def test_posicionar_empurra_corta_e_descarta(self):
        r = n.posicionar([{"id": "b", "inicio": 2.0, "dur": 3.0}, {"id": "a", "inicio": 0.0, "dur": 3.0},
                          {"id": "c", "inicio": 8.0, "dur": 5.0}, {"id": "d", "inicio": 9.8, "dur": 1.0}], 10.0)
        self.assertEqual([(b["id"], b["inicio"], b["fim"], b["empurrado"], b["cortado"]) for b in r],
                         [("a", 0.0, 3.0, False, False), ("b", 3.15, 6.15, True, False), ("c", 8.0, 10.0, False, True)])

    def test_duracao_estimada(self):
        self.assertEqual(n.duracao_estimada("um dois tres quatro cinco"), 2.0)


class TestMistura(unittest.TestCase):
    VOZES = [{"inicio": 1.0, "fim": 3.0}, {"inicio": 5.5, "fim": 7.25}]

    def test_abaixar(self):
        grafo = n.filtro_mistura(self.VOZES, "abaixar", 10.0, 48000, fade_s=1.5)
        self.assertIn("volume='0.2+0.80*min(clip(max((1.000-t)/0.3,(t-3.000)/0.3),0,1),clip(max((5.500-t)/0.3,(t-7.250)/0.3),0,1))'"
                      ":eval=frame", grafo)
        self.assertIn("[1:a]loudnorm=I=-16:TP=-1.5:LRA=11,aformat=sample_rates=48000:channel_layouts=stereo,atrim=0:2.000,adelay=1000|1000[n1]", grafo)
        self.assertIn("adelay=5500|5500[n2]", grafo)
        self.assertTrue(grafo.endswith("[orig][n1][n2]amix=inputs=3:duration=first:normalize=0,afade=t=out:st=8.50:d=1.5[a]"))

    def test_substituir_sem_fade(self):
        grafo = n.filtro_mistura(self.VOZES[:1], "substituir", 10.0)
        self.assertIn("volume=0,", grafo)
        self.assertNotIn("eval=frame", grafo)
        self.assertNotIn("afade", grafo)

    def test_sem_vozes_volume_cheio(self):
        self.assertEqual(n.expressao_volume([]), "1")

    def test_legendas(self):
        originais = [{"start": 0.0, "end": 4.0, "text": "a b c", "words": [
            {"word": "a", "start": 0.0, "end": 0.5}, {"word": "b", "start": 1.2, "end": 1.6}, {"word": "c", "start": 3.5, "end": 4.0}]},
            {"start": 2.0, "end": 2.5, "text": "sem palavras"}, {"start": 8.0, "end": 9.0, "text": "longe"}]
        narradas = [{"start": 1.0, "end": 2.0, "text": "voz", "words": [{"word": "voz", "start": 1.0, "end": 2.0}]}]
        r = n.mesclar_legendas(originais, narradas, [(1.0, 3.0)])
        self.assertEqual([s["text"] for s in r], ["a c", "voz", "longe"])
        self.assertEqual([s["text"] for s in n.mesclar_legendas(originais, narradas, [(1.0, 3.0)], substituir=True)], ["voz"])

    def test_legenda_da_voz_cortada_no_fim(self):
        segs = [{"start": 0, "end": 2, "text": "um dois", "words": [{"word": "um", "start": 0.0, "end": 1.0}, {"word": "dois", "start": 1.0, "end": 2.0}]}]
        self.assertEqual(n.legenda_da_voz(segs, 1.5)[0]["words"][-1], {"word": "dois", "start": 1.0, "end": 1.5})
        self.assertEqual(n.legenda_da_voz(segs, 0.9)[0]["text"], "um")


def eventos(texto, inicio=0.0):
    return [{"type": "WordBoundary", "text": p, "offset": inicio + i * 0.4, "duration": 0.35} for i, p in enumerate(texto.split())]


class FalaFalsa:
    """Substitui o edge-tts: cria o arquivo e devolve 0,4 s por palavra."""
    def __init__(self, falhar=()):
        self.textos, self.falhar = [], set(falhar)

    def __call__(self, texto, caminho, rate):
        self.textos.append(texto)
        if texto in self.falhar:
            return False, 0, []
        Path(caminho).write_bytes(b"VOZ")
        return True, 0.4 * len(texto.split()), eventos(texto)


class TestRenderCorte(tel.TestRenderizarEdicao):
    def renderizar(self, ffmpeg_ok=True, fala=None):
        self.fala = fala or FalaFalsa()
        info = {"fps": "30", "sample_rate": 48000, "channels": 2, "has_audio": True}
        with mock.patch.object(g, "_speak_summary", self.fala), mock.patch.object(g, "get_video_duration", lambda p: 10.0), \
                mock.patch.object(g, "probe_stream_info", lambda p: dict(info)):
            return super().renderizar(ffmpeg_ok)

    def mistura(self):
        cmds = [c for c in self.cmds if "-filter_complex" in c and "amix" in c[c.index("-filter_complex") + 1]]
        self.assertEqual(len(cmds), 1)
        return cmds[0]

    def test_narracao_abaixa_o_som_e_entra_na_legenda(self):
        self.montar({**tel.OPCOES_INTEIRO, "cta": True, "narracoes": [{"texto": "Olha o que vai acontecer agora", "inicio": 2.0}]})
        self.assertTrue(self.renderizar())
        cmd = self.mistura()
        grafo = cmd[cmd.index("-filter_complex") + 1]
        self.assertIn("eval=frame", grafo)                                  # abaixar (padrão)
        self.assertIn("adelay=2000|2000", grafo)
        self.assertIn("afade=t=out", grafo)                                 # o fade do fim vale também para a voz
        self.assertEqual(cmd[cmd.index("-c:v") + 1], "copy")                 # o vídeo não é recodificado de novo
        m = self.meta()
        self.assertEqual(m["narracao"]["audio_original"], "abaixar")
        self.assertEqual(m["narracao"]["blocos"][0]["inicio"], 2.0)
        self.assertEqual(self.extras["cta"], "1")                            # chamada no fim: como antes
        self.assertEqual(list(self.temp.glob("narracao_*")), [])             # as vozes temporárias foram apagadas

    def test_legenda_mistura_a_fala_original_e_a_voz(self):
        capturado = {}
        original = g.create_karaoke_ass_subtitle

        def espia(segs, *a, **k):
            capturado["segs"] = segs
            return original(segs, *a, **k)
        self.montar({**tel.OPCOES_INTEIRO, "narracoes": [{"texto": "Narrando aqui", "inicio": 1.0}]})
        with mock.patch.object(g, "create_karaoke_ass_subtitle", espia):
            self.assertTrue(self.renderizar())
        textos = [s["text"] for s in capturado["segs"]]
        self.assertIn("Narrando aqui", textos)
        palavras = [w["word"] for s in capturado["segs"] for w in s.get("words", [])]
        self.assertNotIn("olha", palavras)                                   # "olha" (1,0-1,5 s) cai em cima da voz
        self.assertIn("isso", palavras)                                      # "isso" (7,5 s) continua

    def test_substituir_tira_o_som_original_e_o_resumo_le_a_narracao(self):
        self.montar({**tel.OPCOES_INTEIRO, "narracoes": [{"texto": "Texto da narração", "inicio": 0}], "audio_original": "substituir"})
        self.assertTrue(self.renderizar())
        grafo = self.mistura()[self.mistura().index("-filter_complex") + 1]
        self.assertIn("volume=0,", grafo)
        self.assertEqual(self.extras["intro"][0], "Texto da narração")

    def test_fade_desligado_tambem_na_mistura(self):
        self.montar({**tel.OPCOES_INTEIRO, "fade": False, "narracoes": [{"texto": "oi gente", "inicio": 0}]})
        self.assertTrue(self.renderizar())
        cmd = self.mistura()
        self.assertNotIn("afade", cmd[cmd.index("-filter_complex") + 1])

    def test_chamada_no_ponto_fala_por_cima_e_nao_aumenta_o_video(self):
        self.montar({**tel.OPCOES_INTEIRO, "cta": True, "cta_modo": "ponto", "cta_inicio": 4.0})
        self.assertTrue(self.renderizar())
        self.assertNotIn("cta", self.extras)                                 # nada de final parado
        self.assertEqual(self.fala.textos, [g.cta_text()])
        cmd = self.mistura()
        self.assertIn("adelay=4000|4000", cmd[cmd.index("-filter_complex") + 1])
        m = self.meta()
        self.assertEqual((m["cta_final"]["juncao"], m["cta_final"]["no_ponto_s"], m["cta_final"]["duracao_s"]), ("por cima", 4.0, 0))
        self.assertEqual(m["duracao_final_s"], 17.0)                         # 10 + resumo 7, sem os 5 s do final parado

    def test_ponto_numa_parte_cortada_vai_para_o_proximo_trecho(self):
        self.montar({**tel.OPCOES_INTEIRO, "trechos": [[0.0, 3.0], [6.0, 10.0]],
                     "narracoes": [{"texto": "um dois", "inicio": 4.5}]})
        self.assertTrue(self.renderizar())
        self.assertEqual(self.meta()["narracao"]["blocos"][0]["inicio"], 3.0)

    def test_voz_que_falha_cancela_a_edicao(self):
        self.montar({**tel.OPCOES_INTEIRO, "narracoes": [{"texto": "vai falhar", "inicio": 0}]})
        self.assertFalse(self.renderizar(fala=FalaFalsa(falhar={"vai falhar"})))
        self.assertEqual((self.out / self.NOME).read_bytes(), b"BRUTO" * 100)    # o corte continua como estava
        self.assertFalse(any("amix" in " ".join(c) for c in self.cmds))

    def test_chamada_no_ponto_sem_voz_sai_sem_chamada(self):
        self.montar({**tel.OPCOES_INTEIRO, "cta": True, "cta_modo": "ponto", "cta_inicio": 4.0})
        self.assertTrue(self.renderizar(fala=FalaFalsa(falhar={g.cta_text()})))
        self.assertIsNone(self.meta()["cta_final"])

    def test_falha_na_mistura_deixa_o_corte_como_estava(self):
        self.montar({**tel.OPCOES_INTEIRO, "narracoes": [{"texto": "oi", "inicio": 0}]})

        def run(cmd, *a, **k):
            self.cmds.append(cmd)
            if "-filter_complex" in cmd and "amix" in cmd[cmd.index("-filter_complex") + 1]:
                return False, "", "erro simulado"
            Path(cmd[-1]).write_bytes(b"EDITADO" * 200)
            return True, "", ""
        self.cmds = []
        with mock.patch.object(g, "_speak_summary", FalaFalsa()), mock.patch.object(g, "get_video_duration", lambda p: 10.0), \
                mock.patch.object(g, "probe_stream_info", lambda p: {"fps": "30", "sample_rate": 48000, "channels": 2, "has_audio": True}), \
                mock.patch.object(g, "run_cmd", run), mock.patch.object(g, "get_video_dimensions", lambda *_: (1920, 1080)), \
                mock.patch.object(g, "load_env_file", lambda *a, **k: None), mock.patch.object(g, "get_groq_key", lambda: "chave"), \
                mock.patch.object(g, "add_summary_intro", lambda *a, **k: None), mock.patch.object(g, "add_cta_outro", lambda *a, **k: None), \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertFalse(g.render_edit(self.NOME))
        self.assertEqual((self.out / self.NOME).read_bytes(), b"BRUTO" * 100)


class TestRenderLongo(tle.TestRenderLongo):
    def setUp(self):
        super().setUp()
        self.fala = FalaFalsa()
        self.run_cmds = []

        def run(cmd, *a, **k):
            self.run_cmds.append(cmd)
            Path(cmd[-1]).write_bytes(b"NARRADO" * 400)
            return True, "", ""
        for p in (mock.patch.object(g, "_speak_summary", self.fala), mock.patch.object(g, "run_cmd", run),
                  mock.patch.object(g, "probe_stream_info", lambda p: {"fps": "30", "sample_rate": 48000, "channels": 2, "has_audio": True})):
            p.start()
            self.addCleanup(p.stop)

    def test_narracao_no_longo(self):
        self.escrever_opcoes({"narracoes": [{"texto": "Primeiro momento da live", "inicio": 50.0}], "audio_original": "abaixar"})
        self.assertTrue(self.rodar())
        self.assertEqual(len(self.run_cmds), 1)
        grafo = self.run_cmds[0][self.run_cmds[0].index("-filter_complex") + 1]
        self.assertIn("adelay=50000|50000", grafo)
        self.assertIn("afade=t=out", grafo)
        self.assertTrue(Path("videos_longos", self.NOME).read_bytes().startswith(b"NARRADO"))
        meta = self.meta_atual()
        self.assertEqual(meta["narracao"]["blocos"][0]["texto"], "Primeiro momento da live")
        self.assertEqual(meta["edicao"]["opcoes"]["narracoes"][0]["inicio"], 50.0)
        self.assertEqual(list(Path("temp").glob("*")), [])

    def test_chamada_no_ponto_no_longo(self):
        self.escrever_opcoes({"cta_modo": "ponto", "cta_inicio": 30.0})
        self.assertTrue(self.rodar())
        self.assertNotIn("cta", self.extras)
        meta = self.meta_atual()
        self.assertEqual(meta["cta_final"]["no_ponto_s"], 30.0)
        self.assertIsNone(meta["cta_motivo"])

    def test_sem_narracao_nada_muda(self):
        self.assertTrue(self.rodar())
        self.assertEqual(self.run_cmds, [])
        self.assertIsNone(self.meta_atual()["narracao"])

    def test_opcao_invalida_nao_renderiza(self):
        self.escrever_opcoes({"narracoes": [{"texto": "x", "inicio": -1}]})
        self.assertFalse(self.rodar())
        self.assertEqual(self.cmds, [])


class TestSugerirRoteiro(unittest.TestCase):
    def test_corte_um_bloco_no_tamanho_do_corte(self):
        resposta = json.dumps({"roteiro": "Olha só o que aconteceu nessa live. " * 30})
        with mock.patch.object(g, "groq_chat_with_fallback", return_value=resposta) as chat:
            texto = g.suggest_script("fala do corte", 10.0, "chave", "TÍTULO", "Alan")
        self.assertLessEqual(len(texto.split()), 20)
        self.assertIn("Alan", chat.call_args[0][0][0]["content"])
        self.assertIn("fala do corte", chat.call_args[0][0][0]["content"])

    def test_corte_sem_resposta(self):
        with mock.patch.object(g, "groq_chat_with_fallback", return_value=None):
            self.assertEqual(g.suggest_script("fala", 10, "chave"), "")
        self.assertEqual(g.suggest_script("", 10, "chave"), "")

    def test_longo_um_bloco_por_momento(self):
        momentos = [{"n": 1, "inicio": 10.0, "fim": 40.0, "titulo": "Susto no baú", "motivo": "grito"},
                    {"n": 2, "inicio": 60.0, "fim": 90.0, "titulo": "Risada"}, {"n": 3, "titulo": "sem tempo"}]
        resposta = json.dumps([{"n": 2, "texto": "Depois veio a risada geral"}, {"n": 1, "texto": "Tudo começa com um susto"},
                               {"n": 7, "texto": "inventado"}, {"n": 1, "texto": "repetido de novo aqui"}])
        with mock.patch.object(g, "groq_chat_with_fallback", return_value=resposta):
            blocos = g.suggest_long_script(momentos, "chave")
        self.assertEqual(blocos, [{"inicio": 10.0, "texto": "Tudo começa com um susto"}, {"inicio": 60.0, "texto": "Depois veio a risada geral"}])

    def test_linha_de_comando(self):
        self.assertIn("--sugerir-roteiro", (RAIZ / "gerar_cortes.py").read_text(encoding="utf-8"))


GERAR_ROTEIRO = r'''
import json, sys
print("ROTEIRO_JSON=" + json.dumps([{"inicio": 0, "texto": "Olha isso"}, {"inicio": -2, "texto": "ruim"}, {"inicio": 3, "texto": " "}, "lixo"]), flush=True)
'''


class TestRotas(tel.TestEdicaoNoServidor):
    def test_editar_com_narracao_grava_as_opcoes(self):
        self.criar_bruto()
        status, _ = self.editar({**tel.OPCOES_INTEIRO, "cta": True, "narracoes": [{"texto": "Oi", "inicio": 1}],
                                 "audio_original": "substituir", "cta_modo": "ponto", "cta_inicio": 5})
        self.assertEqual(status, 201)
        self.esperar_fim()
        salvo = json.loads((self.saida / "_edicoes" / "corte_gameplay_1_TESTE.json").read_text(encoding="utf-8"))
        self.assertEqual((salvo["narracoes"], salvo["audio_original"], salvo["cta_modo"], salvo["cta_inicio"]),
                         ([{"texto": "Oi", "inicio": 1.0}], "substituir", "ponto", 5.0))
        self.assertTrue(g.normalize_edit_options(salvo))

    def test_editar_com_narracao_invalida(self):
        self.criar_bruto()
        status, r = self.editar({**tel.OPCOES_INTEIRO, "cta": True, "cta_modo": "ponto"})
        self.assertEqual(status, 400)
        self.assertIn("chamada final", r["erro"])

    def test_rota_do_roteiro(self):
        (self.raiz / "gerar_cortes.py").write_text(GERAR_ROTEIRO, encoding="utf-8")
        (self.raiz / ".env").write_text("GROQ_API_KEY=gsk_teste\n", encoding="utf-8")
        self.criar_bruto(meta={"transcricao": "fala do corte"})
        status, d = self.json("POST", "/api/cortes/roteiro", {"nome": self.NOME})
        self.assertEqual((status, d), (200, {"roteiro": [{"inicio": 0.0, "texto": "Olha isso"}]}))
        self.criar_bruto("outro.mp4", meta={"transcricao": ""})
        self.assertEqual(self.json("POST", "/api/cortes/roteiro", {"nome": "outro.mp4"})[0], 400)
        self.assertEqual(self.json("POST", "/api/cortes/roteiro", {"nome": self.NOME}, csrf=False)[0], 403)

    def test_recurso_no_estado(self):
        self.assertIn("narracao", self.json("GET", "/api/estado")[1]["recursos"])


def _so_os_testes_daqui(*classes):
    """As classes acima herdam a montagem dos testes do editor e do vídeo longo, não os testes deles (que já rodam lá)."""
    for cls in classes:
        for nome in dir(cls):
            if nome.startswith("test_") and nome not in cls.__dict__:
                setattr(cls, nome, None)


_so_os_testes_daqui(TestRenderCorte, TestRenderLongo, TestRotas)


if __name__ == "__main__":
    unittest.main()

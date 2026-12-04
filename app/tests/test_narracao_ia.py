"""Testes do modo Narração por IA editável: vídeo no tempo real, voz por cima (substituir ou abaixar) e corte que abre no Editar.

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
import servidor  # noqa: E402
import test_editor_layout as tel  # noqa: E402
from test_narracao import FalaFalsa  # noqa: E402

CLIP = {"start": 100.0, "end": 110.0, "duration": 10.0, "text": "olha so isso aqui", "score": 9}
INFO = {"fps": "30", "sample_rate": 48000, "channels": 2, "has_audio": True}


class TestCorteIA(tel.BaseScript):
    def setUp(self):
        super().setUp()
        self.antigo = g.NARRACAO_AUDIO
        self.addCleanup(lambda: setattr(g, "NARRACAO_AUDIO", self.antigo))

    def gerar(self, roteiro="Olha so o que aconteceu nessa live agora", fala=None, falhar_mistura=False):
        self.fala = fala or FalaFalsa()
        self.cmds, self.layout = [], {}
        saida = self.out / "corte_1_ia_teste.mp4"

        def extrair(video, inicio, dur, destino):
            Path(destino).write_bytes(b"TRECHO" * 100)
            return True

        def layout(**k):
            self.layout = k
            Path(k["output_path"]).write_bytes(b"RENDER" * 300)
            return True

        def run(cmd, *a, **k):
            self.cmds.append(cmd)
            if falhar_mistura:
                return False, "", "erro simulado"
            Path(cmd[-1]).write_bytes(b"NARRADO" * 300)
            return True, "", ""
        with mock.patch.object(g, "extract_video_segment", extrair), mock.patch.object(g, "process_clipflow_layout", layout), \
                mock.patch.object(g, "run_cmd", run), mock.patch.object(g, "_speak_summary", self.fala), \
                mock.patch.object(g, "get_video_duration", lambda p: 10.0), mock.patch.object(g, "probe_stream_info", lambda p: dict(INFO)), \
                mock.patch.object(g, "roteiro_do_corte_ia", lambda clip: roteiro), \
                contextlib.redirect_stdout(io.StringIO()) as log:
            ok = g.cut_and_export_vertical("video.mp4", dict(CLIP), tel.SEGMENTOS, saida, 1, "ia")
        self.log = log.getvalue()
        return ok, saida

    def test_corte_ia_no_tempo_real_e_editavel(self):
        ok, saida = self.gerar()
        self.assertTrue(ok)
        self.assertEqual(self.layout["audio_mode"], "original")              # o vídeo não acelera nem desacelera
        self.assertIsNone(self.layout.get("tts_audio_path"))
        self.assertTrue(saida.read_bytes().startswith(b"NARRADO"))
        grafo = self.cmds[-1][self.cmds[-1].index("-filter_complex") + 1]
        self.assertIn("volume=0,", grafo)                                    # padrão: substituir
        self.assertTrue((self.out / "_brutos" / saida.name).is_file())       # o bruto foi guardado
        meta = json.loads(saida.with_suffix(".json").read_text(encoding="utf-8"))
        self.assertEqual(meta["modo"], "ia")
        self.assertEqual(meta["edicao"]["estado"], "renderizado")
        opcoes = meta["edicao"]["opcoes"]
        self.assertEqual(opcoes["narracoes"], [{"texto": "Olha so o que aconteceu nessa live agora", "inicio": 0.0}])
        self.assertEqual(opcoes["audio_original"], "substituir")
        self.assertEqual(g.normalize_edit_options(opcoes), opcoes)           # reabre no Editar como está
        self.assertIn("olha so isso aqui", [x["text"] for x in meta["legenda_segmentos"]])   # a fala original fica guardada para reeditar
        self.assertEqual(list(self.temp.glob("narracao_*")), [])

    def test_abaixar(self):
        g.NARRACAO_AUDIO = "abaixar"
        ok, saida = self.gerar()
        self.assertTrue(ok)
        self.assertIn("eval=frame", self.cmds[-1][self.cmds[-1].index("-filter_complex") + 1])
        meta = json.loads(saida.with_suffix(".json").read_text(encoding="utf-8"))
        self.assertEqual(meta["edicao"]["opcoes"]["audio_original"], "abaixar")

    def test_roteiro_longo_demais_e_encurtado_e_falado_de_novo(self):
        roteiro = "Primeira frase curta aqui. " + " ".join(["palavra"] * 40) + "."
        ok, saida = self.gerar(roteiro=roteiro)
        self.assertTrue(ok)
        self.assertEqual(len(self.fala.textos), 2)
        self.assertLess(len(self.fala.textos[1].split()), len(roteiro.split()))
        meta = json.loads(saida.with_suffix(".json").read_text(encoding="utf-8"))
        self.assertEqual(meta["edicao"]["opcoes"]["narracoes"][0]["texto"], self.fala.textos[1])

    def test_sem_voz_sai_com_o_audio_original(self):
        roteiro = "Olha so o que aconteceu nessa live agora"
        ok, saida = self.gerar(roteiro=roteiro, fala=FalaFalsa(falhar={roteiro}))
        self.assertTrue(ok)
        self.assertEqual(self.cmds, [])                                      # nada de mistura
        meta = json.loads(saida.with_suffix(".json").read_text(encoding="utf-8"))
        self.assertEqual((meta["modo"], meta["edicao"]), ("original", {"estado": "bruto"}))

    def test_roteiro_vazio_sai_com_o_audio_original(self):
        ok, saida = self.gerar(roteiro="")
        self.assertTrue(ok)
        self.assertEqual(json.loads(saida.with_suffix(".json").read_text(encoding="utf-8"))["modo"], "original")

    def test_falha_na_mistura_nao_deixa_corte_sem_voz(self):
        ok, saida = self.gerar(falhar_mistura=True)
        self.assertFalse(ok)
        self.assertFalse(saida.exists())

    def test_legenda_e_da_narracao(self):
        capturado = {}
        real = g.create_karaoke_ass_subtitle

        def espia(segs, *a, **k):
            capturado["segs"] = segs
            return real(segs, *a, **k)
        with mock.patch.object(g, "create_karaoke_ass_subtitle", espia):
            self.assertTrue(self.gerar()[0])
        self.assertEqual(" ".join(s["text"] for s in capturado["segs"]), "Olha so o que aconteceu nessa live agora")

    def test_roteiro_cabe_no_corte(self):
        with mock.patch.object(g, "get_groq_key", lambda: None):
            texto = g.roteiro_do_corte_ia({"text": "uma fala qualquer " * 50, "duration": 6.0})
        import recriar
        self.assertLessEqual(len(texto.split()), recriar.limite_palavras(6.0))


class TestGerarPelaTela(tel.BaseEditor):
    def test_modo_ia_manda_o_som_escolhido(self):
        for corpo, esperado in (({}, "--narracao-audio=substituir"), ({"narracao_audio": "abaixar"}, "--narracao-audio=abaixar")):
            with self.subTest(corpo=corpo):
                comando, params = self.srv.estado.montar_comando({"url": "https://youtu.be/x", "modo": "ia", **corpo})[:2]
                self.assertIn(esperado, comando)

    def test_som_invalido(self):
        with self.assertRaises(ValueError):
            self.srv.estado.montar_comando({"url": "https://youtu.be/x", "modo": "ia", "narracao_audio": "mudo"})

    def test_outros_modos_nao_recebem_a_opcao(self):
        comando = self.srv.estado.montar_comando({"url": "https://youtu.be/x", "modo": "original"})[0]
        self.assertFalse(any("narracao" in c for c in comando))

    def test_flag_no_gerar_cortes(self):
        texto = (RAIZ / "gerar_cortes.py").read_text(encoding="utf-8")
        self.assertIn('"--narracao-audio"', texto)


for _nome in dir(TestGerarPelaTela):            # herda a montagem do servidor, não os testes do editor
    if _nome.startswith("test_") and _nome not in TestGerarPelaTela.__dict__:
        setattr(TestGerarPelaTela, _nome, None)


if __name__ == "__main__":
    unittest.main()

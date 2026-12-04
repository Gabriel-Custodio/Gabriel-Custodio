"""Opção "Fade no fim" da edição (cortes e vídeos longos): ligada por padrão; desligada, o vídeo termina seco
(sem fade de vídeo nem de áudio, inclusive na chamada final).

Sem ffmpeg, edge-tts nem rede: tudo isso é função falsa. Os testes de renderização completos estão em
test_editor_layout.py (cortes) e test_longos_edicao.py (vídeos longos).
Rodar na pasta do projeto:  python -m unittest discover -s app/tests -v
"""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

RAIZ = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(RAIZ))
sys.path.insert(0, str(RAIZ / "app"))
import gerar_cortes as g  # noqa: E402
import longos  # noqa: E402
import servidor  # noqa: E402


class TestOpcao(unittest.TestCase):
    def test_cortes_padrao_ligado_e_aceita_desligar(self):
        self.assertIs(g.normalize_edit_options({"layout": "inteiro"})["fade"], True)
        self.assertIs(g.normalize_edit_options({"layout": "inteiro", "fade": False})["fade"], False)
        self.assertIsNone(g.normalize_edit_options({"layout": "inteiro", "fade": "não"}))

    def test_longos_padrao_ligado_e_aceita_desligar(self):
        self.assertIs(longos.normalizar_opcoes({}, g.normalize_trechos)["fade"], True)
        self.assertIs(longos.normalizar_opcoes({"fade": False}, g.normalize_trechos)["fade"], False)
        self.assertIsNone(longos.normalizar_opcoes({"fade": 0}, g.normalize_trechos))

    def test_servidor_valida_nos_dois(self):
        self.assertIs(servidor.Estado.validar_opcoes_edicao({"layout": "inteiro", "fade": False})["fade"], False)
        self.assertIs(servidor.Estado.validar_opcoes_longo({"fade": False})["fade"], False)
        for ruim in ("sim", None, 1):
            with self.assertRaises(ValueError):
                servidor.Estado.validar_opcoes_edicao({"layout": "inteiro", "fade": ruim})
            with self.assertRaises(ValueError):
                servidor.Estado.validar_opcoes_longo({"fade": ruim})

    def test_servidor_anuncia_o_recurso(self):
        self.assertIn("fade", servidor.RECURSOS)


class TestFiltros(unittest.TestCase):
    def test_ligado_e_desligado(self):
        with mock.patch.object(g, "FADE_FINAL", True):
            self.assertEqual(g.filtro_fade_video(8.5), "fade=t=out:st=8.50:d=1.5")
            self.assertEqual(g.filtro_fade_audio(8.5), ",afade=t=out:st=8.50:d=1.5")
        with mock.patch.object(g, "FADE_FINAL", False):
            self.assertEqual(g.filtro_fade_video(8.5), "null")                  # o grafo continua válido, só passa direto
            self.assertEqual(g.filtro_fade_audio(8.5), "")


class TestComandoFinalLongo(unittest.TestCase):
    def partes(self, **kw):
        cmd = longos.comando_final("ffmpeg", "bruto.mp4", None, 120.0, "saida.mp4", **kw)
        grafo = cmd[cmd.index("-filter_complex") + 1] if "-filter_complex" in cmd else cmd[cmd.index("-vf") + 1] if "-vf" in cmd else ""
        return grafo, cmd[cmd.index("-af") + 1] if "-af" in cmd else ""

    def test_sem_recorte(self):
        grafo, audio = self.partes()
        self.assertIn("fade=t=out", grafo)
        self.assertIn("afade=t=out", audio)
        grafo, audio = self.partes(fade=False)
        self.assertNotIn("fade=t=out", grafo)
        self.assertNotIn("afade", audio)
        self.assertIn("loudnorm", audio)

    def test_com_recorte_e_espelhar(self):
        caixa = {"x": 0.1, "y": 0.1, "w": 0.3, "h": 0.5}
        grafo, _ = self.partes(recorte=caixa, espelhar=True)
        self.assertIn("fade=t=out", grafo)
        grafo, audio = self.partes(recorte=caixa, espelhar=True, fade=False)
        self.assertNotIn("fade=t=out", grafo)
        self.assertIn("hflip", grafo)
        self.assertNotIn("afade", audio)


class TestChamadaFinal(unittest.TestCase):
    def pre_do_final(self, fade):
        filtros = []

        def intro_cmd(frame, tts, ass, saida, dur, info, pre=""):
            filtros.append(pre)
            return ["ffmpeg", "intro", str(saida)]

        def run(cmd, *a, **k):
            Path(cmd[-1]).write_bytes(b"x")
            return True, "", ""

        with tempfile.TemporaryDirectory() as pasta:
            corte = Path(pasta) / "corte.mp4"
            corte.write_bytes(b"corte")
            with mock.patch.object(g, "TEMP_DIR", Path(pasta)), \
                    mock.patch.object(g, "_speak_summary", return_value=(True, 3.0, [])), \
                    mock.patch.object(g, "get_video_duration", return_value=20.0), \
                    mock.patch.object(g, "probe_stream_info", return_value={"has_audio": True, "fps": "30", "sample_rate": 48000, "channels": 2}), \
                    mock.patch.object(g, "run_cmd", run), mock.patch.object(g, "create_intro_ass", return_value=True), \
                    mock.patch.object(g, "build_intro_cmd", intro_cmd), \
                    mock.patch.object(g, "_concat_with_fallback", side_effect=lambda a, b, junto, *r, **k: (Path(junto).write_bytes(b"j"), ("copia", ""))[1]), \
                    mock.patch("builtins.print"):
                info = g.add_cta_outro(corte, formato="longo", fade=fade)
        self.assertIsNotNone(info)
        return filtros[0]

    def test_com_fade_o_final_escurece_e_clareia(self):
        pre = self.pre_do_final(True)
        self.assertIn("fade=t=in", pre)
        self.assertIn("fade=t=out", pre)

    def test_sem_fade_o_final_so_fica_mais_escuro(self):
        self.assertEqual(self.pre_do_final(False), "eq=brightness=-0.12")


if __name__ == "__main__":
    unittest.main()

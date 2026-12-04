"""O modo "Áudio original" também gera cortes EDITÁVEIS (guarda o bruto em _brutos/ e a legenda no .json).

Antes só o modo Gameplay guardava o bruto, e o botão Editar dizia "Só os cortes do modo Gameplay / Streamer podem ser
editados". Sem ffmpeg, Groq nem rede: o corte e o layout são funções falsas.
Rodar na pasta do projeto:  python -m unittest discover -s app/tests -v
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

RAIZ = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(RAIZ))
import gerar_cortes as g  # noqa: E402

SEGMENTOS = [
    {"start": 100.0, "end": 104.0, "text": "meu deus eu não acredito nisso",
     "words": [{"word": "meu", "start": 100.0, "end": 100.4}, {"word": "deus", "start": 100.4, "end": 100.9}]},
    {"start": 110.0, "end": 115.0, "text": "olha o que acabou de acontecer aqui gente"},
    {"start": 500.0, "end": 505.0, "text": "isto fica fora do corte"},
]
CLIP = {"start": 98.0, "end": 128.0, "duration": 30.0, "text": "janela aproximada", "score": 70}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.saida = Path(self.tmp.name) / "cortes_prontos"
        self.temp = Path(self.tmp.name) / "temp"
        self.saida.mkdir()
        self.temp.mkdir()
        self.layout_ok = True
        self.fallback_ok = True
        for alvo, valor in (("OUTPUT_DIR", self.saida), ("TEMP_DIR", self.temp)):
            patcher = mock.patch.object(g, alvo, valor)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.seg_conteudo = b"pre-corte" * 200

        def extrair(video, inicio, duracao, destino):
            Path(destino).write_bytes(self.seg_conteudo)
            return True

        def layout(**kw):
            if not self.layout_ok:
                return False
            Path(kw["output_path"]).write_bytes(b"corte-final")
            return True

        def fallback(*a, **kw):
            if self.fallback_ok:
                Path(a[4]).write_bytes(b"corte-fallback")
            return self.fallback_ok

        for nome, falso in (("extract_video_segment", extrair), ("process_clipflow_layout", layout),
                            ("cut_simple_vertical", fallback),
                            ("create_karaoke_ass_subtitle", lambda *a, **k: False),
                            ("generate_hook_and_question",
                             lambda *a, **k: {"titulo_gancho": "NÃO ACREDITO", "pergunta_cta": "E VOCÊ?", "nota": 82})):
            patcher = mock.patch.object(g, nome, side_effect=falso)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = mock.patch.object(g, "STREAMER_NOME", "Alan")
        patcher.start()
        self.addCleanup(patcher.stop)

    def gerar(self, nome="corte_1.mp4", modo="original", chave="chave"):
        return g.cut_and_export_vertical(Path("fonte.mp4"), dict(CLIP), SEGMENTOS, self.saida / nome, 1, modo, None, chave)

    def meta(self, nome="corte_1.mp4"):
        return json.loads((self.saida / nome).with_suffix(".json").read_text(encoding="utf-8"))


class TestBrutoDoModoOriginal(Base):
    def test_guarda_o_bruto_e_o_corte_final_continua_igual(self):
        self.assertTrue(self.gerar())
        self.assertEqual((self.saida / "corte_1.mp4").read_bytes(), b"corte-final")            # o corte normal não muda
        self.assertEqual((self.saida / "_brutos" / "corte_1.mp4").read_bytes(), self.seg_conteudo)
        self.assertEqual(list((self.saida / "_brutos").glob("*.tmp")), [])
        self.assertEqual(list(self.temp.glob("segment_*")), [])                                 # o pré-corte temporário some

    def test_json_traz_o_que_o_menu_editar_precisa(self):
        self.gerar()
        m = self.meta()
        self.assertEqual(m["modo"], "original")
        self.assertEqual(m["edicao"], {"estado": "bruto"})
        self.assertNotIn("bruto", m)                      # não é um corte bruto: o resultado já tem layout e legenda
        self.assertEqual((m["clip_duration"], m["duracao_final_s"], m["streamer"]), (30.0, 30.0, "Alan"))
        self.assertEqual((m["titulo_gancho"], m["pergunta_cta"]), ("NÃO ACREDITO", "E VOCÊ?"))
        self.assertEqual(m["transcricao"], "meu deus eu não acredito nisso olha o que acabou de acontecer aqui gente")
        segs = m["legenda_segmentos"]
        self.assertEqual([(s["start"], s["end"]) for s in segs], [(2.0, 6.0), (12.0, 17.0)])    # relativos ao início do corte
        self.assertEqual(segs[0]["words"][0], {"word": "meu", "start": 2.0, "end": 2.4})

    def test_sem_transcricao_ainda_edita(self):
        self.assertTrue(g.cut_and_export_vertical(Path("f.mp4"), dict(CLIP), [], self.saida / "corte_1.mp4", 1, "original", None, None))
        self.assertTrue((self.saida / "_brutos" / "corte_1.mp4").is_file())
        m = self.meta()
        self.assertEqual(m["legenda_segmentos"], [])
        self.assertEqual(m["transcricao"], "janela aproximada")           # sem fala real, fica o texto da janela

    def test_layout_que_falha_mas_fallback_funciona_tambem_guarda_o_bruto(self):
        self.layout_ok = False
        self.assertTrue(self.gerar())
        self.assertEqual((self.saida / "corte_1.mp4").read_bytes(), b"corte-fallback")
        self.assertTrue((self.saida / "_brutos" / "corte_1.mp4").is_file())
        self.assertEqual(self.meta()["edicao"], {"estado": "bruto"})
        self.assertEqual(list(self.temp.glob("segment_*")), [])

    def test_se_tudo_falha_nao_sobra_bruto_nem_json(self):
        self.layout_ok = self.fallback_ok = False
        self.assertFalse(self.gerar())
        self.assertFalse((self.saida / "_brutos").exists())
        self.assertFalse((self.saida / "corte_1.json").exists())
        self.assertEqual(list(self.temp.glob("segment_*")), [])

    def test_pasta_de_brutos_que_nao_abre_nao_derruba_o_corte(self):
        with mock.patch.object(g.shutil, "copy2", side_effect=OSError("disco cheio")):
            self.assertTrue(self.gerar())
        self.assertEqual((self.saida / "corte_1.mp4").read_bytes(), b"corte-final")
        m = self.meta()
        self.assertNotIn("legenda_segmentos", m)
        self.assertNotIn("edicao", m)
        self.assertFalse((self.saida / "_brutos" / "corte_1.mp4").exists())


class TestNarracaoIA(Base):
    def test_modo_antigo_da_narracao_ia_nao_guarda_bruto(self):
        """NARRACAO_IA_EDITAVEL=False: o modo antigo (a voz acelera o vídeo) continua sem bruto. O modo novo, editável,
        está em test_narracao_ia.py."""
        async def tts(texto, caminho):
            Path(caminho).write_bytes(b"mp3")
            return True, 30.0, [{"word": "x"}]
        with mock.patch.object(g, "NARRACAO_IA_EDITAVEL", False), \
                mock.patch.object(g, "generate_viral_script", return_value="roteiro de teste"), \
                mock.patch.object(g, "get_groq_key", return_value=None), \
                mock.patch.object(g, "generate_tts_audio", side_effect=tts), \
                mock.patch.object(g, "create_ass_subtitle_from_tts_events", return_value=False):
            self.assertTrue(self.gerar(modo="ia"))
        self.assertFalse((self.saida / "_brutos").exists())               # a voz é outra: editar trocaria o áudio
        self.assertNotIn("edicao", self.meta())
        self.assertEqual(self.meta()["modo"], "ia")

    def test_narracao_que_falha_cai_no_audio_original_e_fica_editavel(self):
        async def tts(texto, caminho):
            return False, 0, []
        with mock.patch.object(g, "generate_viral_script", return_value="roteiro de teste"), \
                mock.patch.object(g, "get_groq_key", return_value=None), \
                mock.patch.object(g, "generate_tts_audio", side_effect=tts):
            self.assertTrue(self.gerar(modo="ia"))
        self.assertTrue((self.saida / "_brutos" / "corte_1.mp4").is_file())
        self.assertEqual(self.meta()["modo"], "original")


class TestRenderizarDeNovo(Base):
    def test_o_bruto_do_modo_original_renderiza_com_o_editor(self):
        self.gerar()
        opts = {"layout": "inteiro", "tarja": True, "legenda": True, "resumo": False, "cta": False}
        (self.saida / "_edicoes").mkdir()
        (self.saida / "_edicoes" / "corte_1.json").write_text(json.dumps(opts), encoding="utf-8")
        renders = []

        def layout(**kw):
            renders.append(kw)
            Path(kw["output_path"]).write_bytes(b"editado")
            return True
        with mock.patch.object(g, "process_clipflow_layout", side_effect=layout), \
                mock.patch.object(g, "create_karaoke_ass_subtitle", return_value=True), \
                mock.patch.object(g, "get_video_duration", return_value=30.0), \
                mock.patch.object(g, "get_groq_key", return_value=None), \
                mock.patch.object(g, "load_env_file"), mock.patch.object(g, "ensure_dirs"), \
                mock.patch.object(g, "add_summary_intro", return_value=None), mock.patch.object(g, "add_cta_outro", return_value=None):
            self.assertTrue(g.render_edit("corte_1.mp4"))
        self.assertEqual(renders[0]["input_path"], self.saida / "_brutos" / "corte_1.mp4")     # parte do bruto, não do final
        self.assertEqual(renders[0]["hook_data"]["titulo_gancho"], "NÃO ACREDITO")
        self.assertEqual((self.saida / "corte_1.mp4").read_bytes(), b"editado")
        self.assertEqual((self.saida / "_brutos" / "corte_1.mp4").read_bytes(), self.seg_conteudo)   # o bruto nunca é alterado
        m = self.meta()
        self.assertEqual(m["edicao"]["estado"], "renderizado")
        self.assertEqual(m["legenda_segmentos"][0]["start"], 2.0)


class TestTela(unittest.TestCase):
    def test_mensagens_do_botao_editar(self):
        js = (RAIZ / "app" / "static" / "app.js").read_text(encoding="utf-8")
        self.assertNotIn("Só os cortes do modo Gameplay / Streamer podem ser editados", js)
        self.assertIn("gerado antes da narração editável", js)
        self.assertIn('c.modo === "ia"', js)
        self.assertIn("modo Áudio original ou Gameplay / Streamer", js)


if __name__ == "__main__":
    unittest.main()

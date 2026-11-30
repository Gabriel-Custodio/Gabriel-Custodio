"""Testes da tarja animada (a arte "Play & Cena" em loop no lugar da faixa vermelha).

Tudo com mocks: nenhum ffmpeg é executado. Rodar na pasta do projeto:
    python -m unittest discover -s app/tests -v
"""
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

RAIZ = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(RAIZ))
import gerar_cortes as g  # noqa: E402

SALVO = {"nome": "t", "slug": "t", "cam": {"x": 0.1, "y": 0.1, "w": 0.3, "h": 0.3},
         "game": {"x": 0.0, "y": 0.0, "w": 1.0, "h": 1.0}, "cam_altura": 600, "ordem": "cam_primeiro", "tarja": True}


def grafo(cmd):
    return cmd[cmd.index("-filter_complex") + 1]


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.video = self.dir / "tarja_animada.mp4"
        self.video.write_bytes(b"mp4")
        p = mock.patch.object(g, "TARJA_VIDEO", self.video)
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(os.environ.pop, "CORTES_TARJA_ANIMADA", None)


class TestMedidas(unittest.TestCase):
    def test_altura_da_tarja_mantem_a_proporcao_da_arte(self):
        self.assertEqual(g.TARJA_ALTURA, 326)                                         # a arte tem 3,3:1 (1080 x 326)
        self.assertEqual(g.CAM_BAND_HEIGHT, g.TARJA_ALTURA)
        self.assertEqual(g.CAM_TOP_HEIGHT + g.CAM_BAND_HEIGHT + g.CAM_GAME_HEIGHT, 1920)
        self.assertEqual(g.CAM_GAME_HEIGHT, 994)
        self.assertLess(g.CAM_SUBTITLE_CENTER_Y + 60, g.CAM_BAND_CTA_Y)               # a legenda não bate no "inscreva-se"
        self.assertEqual(g.TARJA_VIDEO.parent.name, "assets")

    def test_todos_os_blocos_tem_altura_par(self):
        # yuv420p guarda a cor em blocos 2x2: bloco de altura ímpar faz o ffmpeg falhar antes do 1º quadro
        self.assertEqual(g.TARJA_ALTURA % 2, 0)
        self.assertEqual(g.CAM_GAME_HEIGHT % 2, 0)
        for ordem in ("cam_primeiro", "game_primeiro"):
            for tarja in (True, False):
                for altura in (300, 600, 601, 1093, 1100):          # 601/1093: layouts salvos com a tarja de 325
                    geo = g.custom_geometry(1920, 1080, {**SALVO, "cam_altura": altura, "ordem": ordem, "tarja": tarja})
                    for chave in ("cam_h", "band_h", "game_h", "y_cam", "y_band", "y_game"):
                        self.assertEqual(geo[chave] % 2, 0, (ordem, tarja, altura, chave, geo[chave]))
                    self.assertEqual(geo["cam_h"] + geo["band_h"] + geo["game_h"], 1920)

    def test_o_editor_usa_as_mesmas_medidas(self):
        js = (RAIZ / "app" / "static" / "editor.js").read_text(encoding="utf-8")
        self.assertIn(f"ED_FAIXA_ALTURA = {g.TARJA_ALTURA};", js)
        self.assertIn(f"ED_LEGENDA_Y = {g.CAM_SUBTITLE_CENTER_Y};", js)
        self.assertIn("/static/tarja_previa.jpg", js)
        self.assertTrue((RAIZ / "app" / "static" / "tarja_previa.jpg").is_file())

    def test_a_tarja_pronta_e_gerada_na_maquina_e_fica_fora_do_git(self):
        regras = (RAIZ / ".gitignore").read_text(encoding="utf-8").splitlines()
        self.assertIn("*.mp4", regras)
        self.assertNotIn("!assets/tarja_animada.mp4", regras)                             # gerada a partir do original


class TestQualTarja(Base):
    def test_com_o_arquivo_usa_a_animada(self):
        self.assertEqual(g.tarja_animada(), self.video)

    def test_sem_o_arquivo_volta_a_faixa_vermelha(self):
        self.video.unlink()
        self.assertIsNone(g.tarja_animada())

    def test_desligada_pelo_env(self):
        for valor in ("0", "nao", "off"):
            os.environ["CORTES_TARJA_ANIMADA"] = valor
            self.assertIsNone(g.tarja_animada(), valor)
        os.environ["CORTES_TARJA_ANIMADA"] = "1"
        self.assertEqual(g.tarja_animada(), self.video)


class TestLayoutCam(Base):
    def geo(self, **extra):
        return g.custom_geometry(1920, 1080, g.normalize_saved_layout({**SALVO, **extra}))

    def test_animada_toca_em_loop_e_vai_no_meio(self):
        cmd = g.build_cam_cmd(self.dir / "in.mp4", self.dir / "out.mp4", None, self.video, self.geo(), 42.5)
        i = cmd.index(str(self.video))
        self.assertEqual(cmd[i - 5:i], ["-stream_loop", "-1", "-t", "42.500", "-i"])   # loop pelo tempo do corte
        self.assertNotIn("-loop", cmd)                                                   # não é a imagem parada
        gr = grafo(cmd)
        self.assertIn("[1:v]scale=1080:326:flags=lanczos,setsar=1,fps=30,format=yuv420p[faixa]", gr)
        self.assertIn("[cam][faixa][game]vstack=inputs=3", gr)

    def test_game_primeiro(self):
        cmd = g.build_cam_cmd(self.dir / "in.mp4", self.dir / "out.mp4", None, self.video,
                              self.geo(ordem="game_primeiro"), 30.0)
        self.assertIn("[game][faixa][cam]vstack=inputs=3", grafo(cmd))

    def test_sem_tarja_nao_entra_o_video(self):
        cmd = g.build_cam_cmd(self.dir / "in.mp4", self.dir / "out.mp4", None, self.video, self.geo(tarja=False), 30.0)
        self.assertNotIn(str(self.video), cmd)
        self.assertNotIn("[faixa]", grafo(cmd))
        self.assertIn("[cam][game]vstack=inputs=2", grafo(cmd))

    def test_png_vermelha_continua_como_antes(self):
        cmd = g.build_cam_cmd(self.dir / "in.mp4", self.dir / "out.mp4", None, self.dir / "faixa.png", self.geo(), 30.0)
        self.assertIn("-loop", cmd)
        self.assertNotIn("-stream_loop", cmd)
        self.assertIn("[cam][1:v][game]vstack=inputs=3", grafo(cmd))

    def test_legenda_no_meio_da_arte(self):
        ass = self.dir / "s.ass"
        ass.write_text("Style: Default,Arial,62,&H00FFFFFF,&H0000FFFF,&H00000000,&H80000000,-1,0,0,0,100,100,0,0,1,4,2,2,40,40,320,1\n"
                       "Dialogue: 0,0:00:01.00,0:00:02.00,Karaoke,,0,0,0,karaoke,{\\pos(540,835)}OI\n", encoding="utf-8")
        geo = self.geo()
        with mock.patch.object(g, "TEMP_DIR", self.dir):
            g.build_cam_cmd(self.dir / "in.mp4", self.dir / "out.mp4", ass, self.video, geo, 30.0)
        texto = (self.dir / "s_cam.ass").read_text(encoding="utf-8")
        self.assertIn(f"\\pos(540,{geo['y_band'] + 150})", texto)

    def test_process_cam_layout_usa_a_animada_e_nao_desenha_a_vermelha(self):
        comandos = []
        with mock.patch.object(g, "CUSTOM_LAYOUT", g.normalize_saved_layout(SALVO)), \
                mock.patch.dict(os.environ, {"CORTES_LAYOUT": "custom"}), \
                mock.patch.object(g, "get_video_dimensions", return_value=(1920, 1080)), \
                mock.patch.object(g, "create_cam_band_image") as vermelha, \
                mock.patch.object(g, "run_cmd", side_effect=lambda cmd, timeout=None: comandos.append(cmd) or (True, "", "")):
            self.assertTrue(g.process_cam_layout(self.dir / "in.mp4", self.dir / "out.mp4", None, None, None, 30.0,
                                                 None, ""))
        vermelha.assert_not_called()
        self.assertIn(str(self.video), comandos[0])

    def test_process_cam_layout_sem_arquivo_usa_a_vermelha(self):
        self.video.unlink()
        comandos = []
        with mock.patch.object(g, "CUSTOM_LAYOUT", g.normalize_saved_layout(SALVO)), \
                mock.patch.dict(os.environ, {"CORTES_LAYOUT": "custom"}), \
                mock.patch.object(g, "TEMP_DIR", self.dir), \
                mock.patch.object(g, "get_video_dimensions", return_value=(1920, 1080)), \
                mock.patch.object(g, "run_cmd", side_effect=lambda cmd, timeout=None: comandos.append(cmd) or (True, "", "")):
            self.assertTrue(g.process_cam_layout(self.dir / "in.mp4", self.dir / "out.mp4", None, None, None, 30.0,
                                                 None, ""))
        self.assertIn(str(self.dir / "faixa_cam.png"), comandos[0])
        self.assertNotIn("-stream_loop", comandos[0])


class TestTelaInteira(Base):
    def exportar(self, hook, dims=(1920, 1080)):
        comandos = []
        with mock.patch.object(g, "TEMP_DIR", self.dir), \
                mock.patch.object(g, "get_video_dimensions", return_value=dims), \
                mock.patch.object(g, "run_cmd", side_effect=lambda cmd, timeout=None: comandos.append(cmd) or (True, "", "")):
            ok, _ = g.export_fit_layout(self.dir / "in.mp4", self.dir / "out.mp4", None, hook, 30.0)
        self.assertTrue(ok)
        return comandos[0]

    def test_arte_em_loop_com_o_titulo_por_cima(self):
        cmd = self.exportar({"titulo_gancho": "ELE NÃO ACREDITOU", "pergunta_cta": "?"})
        gr = grafo(cmd)
        _, fg_h = g.fit_geometry(1920, 1080)
        y = (1920 - fg_h) // 2 - g.TARJA_ALTURA - g.FIT_HOOK_GAP
        y -= y % 2
        self.assertIn("-stream_loop", cmd)
        self.assertIn(f"[1:v]scale=1080:326:flags=lanczos,setsar=1,fps=30,format=yuv420p[tarja]", gr)
        self.assertIn(f"[canvas][tarja]overlay=0:{y}[comtarja]", gr)
        self.assertIn(f"[comtarja][2:v]overlay=0:{y}[withhook]", gr)                   # o título (PNG) por cima da arte
        self.assertIn(str(self.dir / "tarja_titulo.png"), cmd)
        self.assertFalse((self.dir / "banner_gancho.png").exists())                      # a faixa vermelha não é desenhada

    def test_sem_titulo_fica_so_a_arte(self):
        cmd = self.exportar({"titulo_gancho": "", "pergunta_cta": ""})
        self.assertIn("[comtarja]", grafo(cmd))
        self.assertNotIn("[withhook]", grafo(cmd))

    def test_sem_espaco_nao_poe_tarja(self):
        cmd = self.exportar({"titulo_gancho": "OI"}, dims=(1080, 1700))                  # vídeo alto: não sobra espaço em cima
        self.assertNotIn("-stream_loop", cmd)
        self.assertNotIn("[comtarja]", grafo(cmd))

    def test_sem_o_arquivo_volta_o_banner_vermelho(self):
        self.video.unlink()
        cmd = self.exportar({"titulo_gancho": "OI", "pergunta_cta": "?"})
        self.assertNotIn("-stream_loop", cmd)
        self.assertIn(str(self.dir / "banner_gancho.png"), cmd)


class TestTituloDaTarja(unittest.TestCase):
    def setUp(self):
        try:
            from PIL import Image  # noqa: F401
        except ImportError:
            self.skipTest("Pillow não instalado")
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)

    def linhas_brancas(self, caminho):
        """Faixas de linhas (y) que têm pixel branco opaco: cada faixa é uma linha de texto."""
        from PIL import Image
        img = Image.open(caminho).convert("RGBA")
        ys = [y for y in range(img.height) if any(img.getpixel((x, y)) == (255, 255, 255, 255) for x in range(0, img.width, 3))]
        faixas = []
        for y in ys:
            if faixas and y - faixas[-1][1] <= 12:                    # acentos (Ã, Ú) contam na mesma linha
                faixas[-1][1] = y
            else:
                faixas.append([y, y])
        return img, faixas

    def test_titulo_branco_transparente_e_centralizado(self):
        destino = self.dir / "t.png"
        self.assertTrue(g.create_tarja_title_image("ELE NÃO ACREDITOU NISSO", destino))
        img, faixas = self.linhas_brancas(destino)
        self.assertEqual(img.size, (1080, 326))
        self.assertEqual(img.getpixel((5, 5))[3], 0)                                      # fora do texto: transparente
        self.assertEqual(len(faixas), 1)
        meio = (faixas[0][0] + faixas[0][1]) / 2
        self.assertLess(abs(meio - g.TARJA_TITULO_CENTRO_Y), 25)
        xs = [x for x in range(img.width) if img.getpixel((x, int(meio)))[3] > 0]
        self.assertLess(abs((xs[0] + xs[-1]) / 2 - 540), 30)                             # centralizado
        self.assertLessEqual(xs[-1] - xs[0], g.TARJA_TITULO_MAX_LARGURA + 10)

    def test_titulo_longo_quebra_em_duas_linhas_sem_sair_da_arte(self):
        destino = self.dir / "t.png"
        longo = "O STREAMER NÃO ACREDITOU NO QUE ACONTECEU NA ÚLTIMA PARTIDA DE HOJE"
        self.assertTrue(g.create_tarja_title_image(longo, destino))
        img, faixas = self.linhas_brancas(destino)
        self.assertEqual(len(faixas), 2)
        self.assertGreater(faixas[0][0], 40)                                               # não invade o "PLAY & CENA"
        self.assertLess(faixas[-1][1], 265)                                                # nem o "INSCREVA-SE"
        for y in range(img.height):
            linha = [x for x in range(img.width) if img.getpixel((x, y))[3] > 0]
            if linha:
                self.assertLessEqual(linha[-1] - linha[0], g.TARJA_TITULO_MAX_LARGURA + 10)

    def test_sem_titulo_nao_gera(self):
        self.assertFalse(g.create_tarja_title_image("  ", self.dir / "t.png"))
        self.assertFalse((self.dir / "t.png").exists())


class TestPrepararTarja(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.origem = self.dir / "arte.mp4"
        self.origem.write_bytes(b"arte")
        self.destino = self.dir / "assets" / "tarja_animada.mp4"
        self.comandos = []

    def ffmpeg(self, deteccao, falhar=False):
        def executar(cmd, timeout=None):
            self.comandos.append(cmd)
            if "cropdetect" in " ".join(cmd):
                return True, "", deteccao
            if falhar:
                return False, "", "boom"
            Path(cmd[-1]).write_bytes(b"pronto")
            return True, "", ""
        return executar

    def preparar(self, deteccao, dims=(1888, 1048), falhar=False):
        with mock.patch.object(g, "get_video_dimensions", return_value=dims):
            return g.preparar_tarja(self.origem, self.destino, executar=self.ffmpeg(deteccao, falhar))

    def test_recorta_a_arte_e_salva_1080x326_sem_som(self):
        log = "[Parsed_cropdetect_0] x1:0 crop=1880:560:4:240\n[Parsed_cropdetect_0] crop=1884:568:2:238\n"
        self.assertTrue(self.preparar(log))
        self.assertEqual(self.destino.read_bytes(), b"pronto")
        final = self.comandos[-1]
        vf = final[final.index("-vf") + 1]
        self.assertTrue(vf.startswith("crop=1884:568:2:238,"))                          # o último achado (reset=0)
        self.assertIn("scale=1080:326:force_original_aspect_ratio=increase", vf)          # preenche: não achata
        self.assertIn("crop=1080:326", vf)
        self.assertIn("-an", final)                                                       # sem som
        self.assertEqual(final[final.index("-crf") + 1], "16")
        self.assertFalse(list(self.destino.parent.glob("*_tmp*")))

    def test_sem_borda_usa_o_quadro_inteiro(self):
        self.assertTrue(self.preparar("nada detectado"))
        vf = self.comandos[-1][self.comandos[-1].index("-vf") + 1]
        self.assertTrue(vf.startswith("scale=1080:326"))

    def test_deteccao_absurda_e_ignorada(self):
        self.assertTrue(self.preparar("crop=200:30:10:10"))
        vf = self.comandos[-1][self.comandos[-1].index("-vf") + 1]
        self.assertTrue(vf.startswith("scale="))

    def test_falha_nao_troca_a_tarja_atual(self):
        self.destino.parent.mkdir()
        self.destino.write_bytes(b"antiga")
        self.assertFalse(self.preparar("", falhar=True))
        self.assertEqual(self.destino.read_bytes(), b"antiga")

    def test_arquivo_inexistente(self):
        self.origem.unlink()
        self.assertFalse(self.preparar(""))
        self.assertEqual(self.comandos, [])


class TestPreparoAoAbrirAInterface(unittest.TestCase):
    def setUp(self):
        sys.path.insert(0, str(RAIZ / "app"))
        import servidor
        self.servidor = servidor
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.raiz = Path(self.tmp.name)
        (self.raiz / "gerar_cortes.py").write_text("#", encoding="utf-8")
        (self.raiz / "assets").mkdir()
        self.original = self.raiz / "assets" / "tarja_original.mp4"
        self.original.write_bytes(b"arte")
        self.chamadas = []

    def executar(self, cmd, **kw):
        self.chamadas.append((cmd, kw))
        (self.raiz / "assets" / "tarja_animada.mp4").write_bytes(b"pronta")
        return mock.Mock(returncode=0)

    def test_prepara_uma_vez_em_segundo_plano(self):
        t = self.servidor.preparar_tarja_se_preciso(self.raiz, "py", executar=self.executar)
        t.join(5)
        cmd, kw = self.chamadas[0]
        self.assertEqual(cmd, ["py", str(self.raiz / "gerar_cortes.py"), "--preparar-tarja", str(self.original)])
        self.assertEqual(kw["cwd"], str(self.raiz))
        self.assertTrue(t.daemon)
        self.assertIsNone(self.servidor.preparar_tarja_se_preciso(self.raiz, "py", executar=self.executar))   # já pronta
        self.assertEqual(len(self.chamadas), 1)

    def test_sem_o_original_nao_faz_nada(self):
        self.original.unlink()
        self.assertIsNone(self.servidor.preparar_tarja_se_preciso(self.raiz, "py", executar=self.executar))
        self.assertEqual(self.chamadas, [])

    def test_erro_nao_derruba_a_interface(self):
        def quebra(cmd, **kw):
            raise OSError("sem python")
        t = self.servidor.preparar_tarja_se_preciso(self.raiz, "py", executar=quebra)
        t.join(5)
        self.assertFalse(t.is_alive())

    def test_o_projeto_traz_o_original_da_arte(self):
        self.assertTrue((RAIZ / "assets" / "tarja_original.mp4").is_file())
        regras = (RAIZ / ".gitignore").read_text(encoding="utf-8").splitlines()
        self.assertGreater(regras.index("!assets/tarja_original.mp4"), regras.index("*.mp4"))


if __name__ == "__main__":
    unittest.main()

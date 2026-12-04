"""Testes do layout de 1 a 4 caixas empilhadas (blocos.py, gerar_cortes.py e servidor).

Tudo com mocks: nenhum ffmpeg ou rede. Rodar na pasta do projeto:
    python -m unittest discover -s app/tests -v
"""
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
import blocos as b  # noqa: E402
import gerar_cortes as g  # noqa: E402
import servidor  # noqa: E402
import test_editor_layout as tel  # noqa: E402

CAM = {"x": 0.76, "y": 0.35, "w": 0.22, "h": 0.2}
GAME = {"x": 0.2, "y": 0.0, "w": 0.55, "h": 1.0}
CHAT = {"x": 0.0, "y": 0.5, "w": 0.2, "h": 0.5}
MAPA = {"x": 0.8, "y": 0.0, "w": 0.2, "h": 0.2}


def bloco(caixa, altura=None):
    return {**caixa, **({"altura": altura} if altura is not None else {})}


class TestValidacao(unittest.TestCase):
    def test_constantes_iguais_ao_gerar_cortes(self):
        self.assertEqual(b.FAIXA_ALTURA, g.TARJA_ALTURA)
        self.assertEqual(b.ALTURA, g.VERTICAL_HEIGHT)
        self.assertEqual(b.LARGURA, g.VERTICAL_WIDTH)
        self.assertEqual(g.CAM_SUBTITLE_CENTER_Y, 150)              # o centro da legenda que posicoes() usa

    def test_um_bloco_ocupa_o_espaco_todo(self):
        self.assertEqual(b.normalizar([bloco(GAME, 999)], tarja=True), [{**GAME, "altura": 1920 - 326}])
        self.assertEqual(b.normalizar([bloco(GAME)], tarja=False)[0]["altura"], 1920)

    def test_ultimo_bloco_fica_com_o_que_sobra_e_alturas_pares(self):
        r = b.normalizar([bloco(CAM, 401), bloco(CHAT, 300), bloco(GAME)], tarja=True)
        self.assertEqual([x["altura"] for x in r], [400, 300, 1920 - 326 - 700])

    def test_quatro_blocos(self):
        r = b.normalizar([bloco(CAM, 400), bloco(MAPA, 300), bloco(CHAT, 300), bloco(GAME)], tarja=False)
        self.assertEqual(sum(x["altura"] for x in r), 1920)

    def test_invalidos(self):
        for valor in ([], [bloco(CAM, 400)] * 5, "x", [bloco(CAM, 100), bloco(GAME)], [bloco(CAM, True), bloco(GAME)],
                      [bloco(CAM, 1500), bloco(GAME)], [bloco({"x": 0.9, "y": 0, "w": 0.5, "h": 0.5}, 400), bloco(GAME)],
                      [bloco(CAM, float("inf")), bloco(GAME)], [bloco(CAM, "400"), bloco(GAME)], [42]):
            with self.subTest(valor=valor):
                self.assertIsNone(b.normalizar(valor, tarja=True))

    def test_layout_antigo_vira_dois_blocos(self):
        self.assertEqual(b.do_layout_antigo(CAM, GAME, 641, "cam_primeiro", True),
                         [{**CAM, "altura": 640}, {**GAME, "altura": 1920 - 326 - 640}])
        self.assertEqual([x["altura"] for x in b.do_layout_antigo(CAM, GAME, 600, "game_primeiro", False)], [1320, 600])

    def test_posicoes_e_legenda(self):
        lista = b.normalizar([bloco(CAM, 400), bloco(GAME)], tarja=True)
        lugares, y_tarja, legenda = b.posicoes(lista, True)
        self.assertEqual((lugares, y_tarja, legenda), ([(0, 400), (726, 1194)], 400, 550))
        lista = b.normalizar([bloco(CAM, 400), bloco(GAME)], tarja=False)
        self.assertEqual(b.posicoes(lista, False)[2], 400)                    # sem tarja: na emenda
        self.assertEqual(b.posicoes(b.normalizar([bloco(GAME)], False), False)[2], int(1920 * 0.78))


class TestGeometriaEGrafo(tel.TestLayoutPersonalizadoNoGerarCortes):
    def cmd(self, lista, tarja=True, ass=False, faixa="faixa.png"):
        layout = g.normalize_saved_layout({"blocos": lista, "tarja": tarja})
        geo = g.custom_geometry(1920, 1080, layout)
        caminho = None
        if ass:
            caminho = self.dir / "s.ass"
            caminho.write_text("Dialogue: 0,0:00:01.00,0:00:02.00,Karaoke,,0,0,0,karaoke,{\\pos(540,835)}OI\n", encoding="utf-8")
        cmd = g.build_cam_cmd(self.dir / "in.mp4", self.dir / "out.mp4", caminho, self.dir / faixa, geo, 30.0)
        return cmd, cmd[cmd.index("-filter_complex") + 1], geo

    def test_dois_blocos_iguais_ao_layout_antigo(self):
        antigo = g.custom_geometry(1920, 1080, g.normalize_saved_layout(tel.SALVO))
        novo = g.custom_geometry(1920, 1080, g.normalize_saved_layout(
            {"blocos": b.do_layout_antigo(tel.SALVO["cam"], tel.SALVO["game"], 640), "tarja": True}))
        cam, game = novo["blocos"]
        self.assertEqual(cam["crop"], (antigo["crop_x"], antigo["crop_y"], antigo["crop_w"], antigo["crop_h"]))
        self.assertEqual(game["crop"], antigo["game_crop"])
        self.assertEqual((cam["h"], game["h"], cam["y"], game["y"]), (antigo["cam_h"], antigo["game_h"], antigo["y_cam"], antigo["y_game"]))
        self.assertEqual((cam["encaixe"], game["encaixe"]), (antigo["cam_encaixe"], antigo["game_encaixe"]))
        self.assertEqual(novo["y_band"], antigo["y_band"])

    def test_quatro_blocos_com_tarja_depois_do_primeiro(self):
        cmd, grafo, geo = self.cmd([bloco(CAM, 400), bloco(MAPA, 300), bloco(CHAT, 300), bloco(GAME)], ass=True)
        self.assertIn("[0:v]setpts=PTS-STARTPTS,split=4[s0][s1][s2][s3]", grafo)
        self.assertIn("[b0][1:v][b1][b2][b3]vstack=inputs=5[canvas]", grafo)
        self.assertEqual([x["h"] for x in geo["blocos"]], [400, 300, 300, 1920 - 326 - 1000])
        texto = (self.dir / "s_cam.ass").read_text(encoding="utf-8")
        self.assertIn("\\pos(540,550)", texto)                                # no meio da tarja (400 + 150)
        self.assertIn("-loop", cmd)                                           # faixa vermelha (PNG) como 2ª entrada

    def test_tarja_animada_entra_como_faixa(self):
        _, grafo, _ = self.cmd([bloco(CAM, 400), bloco(GAME)], faixa="tarja.mp4")
        self.assertIn("[b0][faixa][b1]vstack=inputs=3[canvas]", grafo)

    def test_um_bloco_sem_tarja(self):
        cmd, grafo, geo = self.cmd([bloco(GAME)], tarja=False, ass=True)
        self.assertIn("[0:v]setpts=PTS-STARTPTS[s0]", grafo)
        self.assertIn("[b0]null[canvas]", grafo)
        self.assertNotIn("-loop", cmd)                                        # sem tarja: só o vídeo de entrada
        self.assertIn(f"\\pos(540,{int(1920 * 0.78)})", (self.dir / "s_cam.ass").read_text(encoding="utf-8"))

    def test_um_bloco_com_tarja_embaixo(self):
        _, grafo, geo = self.cmd([bloco(GAME)], tarja=True)
        self.assertIn("[b0][1:v]vstack=inputs=2[canvas]", grafo)
        self.assertEqual(geo["y_band"], 1920 - 326)

    def test_nitidez_por_bloco(self):
        pequeno = {"x": 0.0, "y": 0.0, "w": 0.1, "h": 0.1}                    # 192 px de largura: muito ampliado
        _, grafo, geo = self.cmd([bloco(pequeno, 400), bloco({"x": 0, "y": 0, "w": 1, "h": 1})])
        self.assertGreater(geo["blocos"][0]["ampliacao"], g.CAM_SHARPEN_ABOVE)
        self.assertLessEqual(geo["blocos"][1]["ampliacao"], g.CAM_SHARPEN_ABOVE)
        self.assertEqual(grafo.count("unsharp"), 1)
        self.assertEqual(geo["ampliacao"], geo["blocos"][0]["ampliacao"])     # o .json anota a pior

    def test_layout_salvo_com_blocos_no_fluxo_completo(self):
        self.salvar({"nome": "Três caixas", "tarja": True, "blocos": [bloco(CAM, 400), bloco(CHAT, 300), bloco(GAME)]}, "tres")
        self.assertTrue(g.activate_saved_layout("tres"))
        chamadas = []
        with mock.patch.object(g, "run_cmd", lambda cmd, *a, **k: (chamadas.append(cmd) or (True, "", ""))), \
                mock.patch.object(g, "get_video_dimensions", lambda *_: (1920, 1080)):
            ok = g.process_clipflow_layout(self.dir / "in.mp4", self.dir / "out.mp4", None, None, {"titulo_gancho": "X"},
                                           30.0, None, "texto", audio_mode="original")
        self.assertTrue(ok)
        self.assertEqual(g.LAYOUT_APLICADO, "custom")
        self.assertIn("vstack=inputs=4", chamadas[0][chamadas[0].index("-filter_complex") + 1])

    def test_layout_salvo_invalido(self):
        self.assertIsNone(g.normalize_saved_layout({"blocos": [bloco(CAM, 50), bloco(GAME)]}))
        self.assertIsNone(g.normalize_saved_layout({"blocos": [bloco(GAME)], "tarja": "sim"}))


class TestOpcoesDeEdicao(unittest.TestCase):
    def test_gerar_cortes_e_servidor_concordam(self):
        dados = {**tel.OPCOES_INTEIRO, "layout": "empilhado", "tarja": True,
                 "blocos": [bloco(CAM, 401), bloco(CHAT, 300), bloco(GAME)]}
        script, tela = g.normalize_edit_options(dados), servidor.Estado.validar_opcoes_edicao(dados)
        self.assertEqual(script, tela)
        self.assertEqual([x["altura"] for x in script["blocos"]], [400, 300, 894])
        self.assertNotIn("cam", script)

    def test_formato_antigo_continua_valendo(self):
        self.assertEqual(g.normalize_edit_options(tel.OPCOES_EMPILHADO)["cam_altura"], 640)

    def test_blocos_invalidos(self):
        dados = {**tel.OPCOES_INTEIRO, "layout": "empilhado", "blocos": [bloco(CAM, 400)] * 5}
        self.assertIsNone(g.normalize_edit_options(dados))
        with self.assertRaises(ValueError) as erro:
            servidor.Estado.validar_opcoes_edicao(dados)
        self.assertIn("de 1 a 4 caixas", str(erro.exception))


class TestRender(tel.TestRenderizarEdicao):
    def test_render_com_tres_blocos(self):
        self.montar({**tel.OPCOES_INTEIRO, "layout": "empilhado", "tarja": True,
                     "blocos": [bloco(CAM, 400), bloco(CHAT, 300), bloco(GAME)]})
        self.assertTrue(self.renderizar())
        cmd = [c for c in self.cmds if "-filter_complex" in c][0]
        self.assertIn("[b0][1:v][b1][b2]vstack=inputs=4[canvas]", cmd[cmd.index("-filter_complex") + 1])
        m = self.meta()
        self.assertEqual(m["layout"], "custom")
        self.assertEqual(len(m["edicao"]["opcoes"]["blocos"]), 3)


class TestRotas(tel.TestEdicaoNoServidor):
    def test_salvar_layout_com_blocos(self):
        status, r = self.json("POST", "/api/layouts", {"nome": "Quatro", "tarja": False,
                                                       "blocos": [bloco(CAM, 400), bloco(MAPA, 300), bloco(CHAT, 300), bloco(GAME)]})
        self.assertEqual(status, 201)
        self.assertEqual(len(r["layout"]["blocos"]), 4)
        salvo = json.loads((self.raiz / "layouts_salvos" / "quatro.json").read_text(encoding="utf-8"))
        self.assertEqual(g.normalize_saved_layout(salvo)["blocos"], salvo["blocos"])      # o script lê o que o servidor gravou
        lista = self.json("GET", "/api/layouts")[1]["layouts"]
        self.assertEqual(lista[0]["slug"], "quatro")
        self.assertEqual(self.json("POST", "/api/layouts", {"nome": "Ruim", "blocos": [bloco(CAM, 10), bloco(GAME)]})[0], 400)

    def test_editar_com_blocos(self):
        self.criar_bruto()
        status, _ = self.editar({**tel.OPCOES_INTEIRO, "layout": "empilhado", "blocos": [bloco(GAME)]})
        self.assertEqual(status, 201)
        self.esperar_fim()
        salvo = json.loads((self.saida / "_edicoes" / "corte_gameplay_1_TESTE.json").read_text(encoding="utf-8"))
        self.assertEqual(salvo["blocos"], [{**GAME, "altura": 1920}])             # OPCOES_INTEIRO não tem tarja

    def test_recurso_no_estado(self):
        self.assertIn("blocos", self.json("GET", "/api/estado")[1]["recursos"])


for _classe in (TestGeometriaEGrafo, TestRender, TestRotas):          # herdam a montagem, não os testes de lá
    for _nome in dir(_classe):
        if _nome.startswith("test_") and _nome not in _classe.__dict__:
            setattr(_classe, _nome, None)


if __name__ == "__main__":
    unittest.main()

"""Testes do editor de layout: layouts salvos, quadros (imagem do vídeo) e o layout personalizado do gerar_cortes.

Tudo com mocks: nenhum ffmpeg, yt-dlp ou rede. Rodar na pasta do projeto:
    python -m unittest discover -s app/tests -v
"""
import json
import shutil
import os
import sys
import tempfile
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
from test_servidor import Base, URL_OK  # noqa: E402

LAYOUT = {"nome": "Alan Zoka", "cam": {"x": 0.76, "y": 0.35, "w": 0.22, "h": 0.2},
          "game": {"x": 0.2, "y": 0.0, "w": 0.55, "h": 1.0}, "cam_altura": 640, "ordem": "cam_primeiro"}


SALVO = {"nome": "Alan Zoka", "cam": {"x": 0.76, "y": 0.35, "w": 0.22, "h": 0.2},
         "game": {"x": 0.2, "y": 0.0, "w": 0.55, "h": 1.0}, "cam_altura": 640, "ordem": "cam_primeiro"}


class BaseEditor(Base):
    pass


class TestLayoutsSalvos(BaseEditor):
    def test_lista_vazia(self):
        self.assertEqual(self.json("GET", "/api/layouts"), (200, {"layouts": []}))

    def test_salvar_listar_e_apagar(self):
        status, dados = self.json("POST", "/api/layouts", LAYOUT)
        self.assertEqual(status, 201)
        self.assertEqual(dados["layout"]["slug"], "alan-zoka")
        arquivo = self.raiz / "layouts_salvos" / "alan-zoka.json"
        self.assertTrue(arquivo.is_file())
        _, lista = self.json("GET", "/api/layouts")
        self.assertEqual([l["slug"] for l in lista["layouts"]], ["alan-zoka"])
        self.assertEqual(lista["layouts"][0]["cam_altura"], 640)
        self.assertEqual(self.json("POST", "/api/layouts/apagar", {"slug": "alan-zoka"})[0], 200)
        self.assertFalse(arquivo.exists())
        self.assertEqual(self.json("POST", "/api/layouts/apagar", {"slug": "alan-zoka"})[0], 404)

    def test_nome_com_acento_e_simbolos_vira_slug_seguro(self):
        _, dados = self.json("POST", "/api/layouts", {**LAYOUT, "nome": "  Gabriel Çustódio!! #1  "})
        self.assertEqual(dados["layout"]["slug"], "gabriel-custodio-1")

    def test_salvar_com_o_mesmo_nome_substitui(self):
        self.json("POST", "/api/layouts", LAYOUT)
        self.json("POST", "/api/layouts", {**LAYOUT, "cam_altura": 500})
        _, lista = self.json("GET", "/api/layouts")
        self.assertEqual(len(lista["layouts"]), 1)
        self.assertEqual(lista["layouts"][0]["cam_altura"], 500)

    def test_invalidos_dao_400(self):
        ruins = [
            {**LAYOUT, "nome": ""}, {**LAYOUT, "nome": "!!!"}, {**LAYOUT, "nome": "a" * 61}, {**LAYOUT, "nome": "ab\x00c"},
            {**LAYOUT, "cam_altura": 100}, {**LAYOUT, "cam_altura": 5000}, {**LAYOUT, "cam_altura": "x"},
            {**LAYOUT, "ordem": "meio"},
            {**LAYOUT, "cam": {"x": 0.9, "y": 0, "w": 0.3, "h": 0.2}},          # sai do quadro
            {**LAYOUT, "cam": {"x": 0, "y": 0, "w": 0, "h": 0.2}},
            {**LAYOUT, "game": {"x": -0.1, "y": 0, "w": 0.5, "h": 0.5}},
            {**LAYOUT, "game": {"x": 0, "y": 0, "w": float("nan"), "h": 0.5}},
            {**LAYOUT, "cam": "texto"}, {**LAYOUT, "game": None},
            {k: v for k, v in LAYOUT.items() if k != "cam"},
        ]
        for ruim in ruins:
            self.assertEqual(self.json("POST", "/api/layouts", ruim)[0], 400, repr(ruim)[:90])
        self.assertEqual(self.json("GET", "/api/layouts")[1]["layouts"], [])

    def test_o_arquivo_salvo_serve_para_o_gerar_cortes(self):
        self.json("POST", "/api/layouts", LAYOUT)
        dados = json.loads((self.raiz / "layouts_salvos" / "alan-zoka.json").read_text(encoding="utf-8"))
        limpo = g.normalize_saved_layout(dados)
        self.assertIsNotNone(limpo)
        self.assertEqual((limpo["cam_altura"], limpo["ordem"]), (640, "cam_primeiro"))

    def test_slug_igual_nos_dois_lados(self):
        for nome in ("Alan Zoka", "Gabriel Çustódio!! #1", "  a  b  ", "ÁÉÍ óú", "x" * 80):
            self.assertEqual(servidor.slug_do_nome(nome), g.layout_slug(nome), nome)

    def test_apagar_com_slug_perigoso(self):
        for ruim in ("../x", "a/b", "", None, 5, "A" * 3):
            self.assertEqual(self.json("POST", "/api/layouts/apagar", {"slug": ruim})[0], 404, repr(ruim))

    def test_seguranca_das_rotas(self):
        self.assertEqual(self.json("GET", "/api/layouts", cookie=False)[0], 403)
        self.assertEqual(self.json("POST", "/api/layouts", LAYOUT, csrf=False)[0], 403)
        self.assertEqual(self.json("POST", "/api/layouts", LAYOUT, cookie=False)[0], 403)

class TestLayoutPersonalizadoNoGerarCortes(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        (self.dir / "layouts").mkdir()
        for alvo, valor in (("LAYOUTS_DIR", self.dir / "layouts"), ("TEMP_DIR", self.dir),
                            ("GAMEPLAY_WATERMARK_PATH", str(self.dir / "nao_existe.png"))):
            p = mock.patch.object(g, alvo, valor)
            p.start()
            self.addCleanup(p.stop)
        self.antigo = os.environ.pop("CORTES_LAYOUT", None)
        self.addCleanup(self._restaurar)
        g.CUSTOM_LAYOUT = None

    def _restaurar(self):
        g.CUSTOM_LAYOUT = None
        os.environ.pop("CORTES_LAYOUT", None)
        if self.antigo is not None:
            os.environ["CORTES_LAYOUT"] = self.antigo

    def salvar(self, dados=SALVO, slug="alan-zoka"):
        (self.dir / "layouts" / f"{slug}.json").write_text(json.dumps(dados), encoding="utf-8")

    def test_validacao(self):
        self.assertIsNotNone(g.normalize_saved_layout(SALVO))
        for ruim in (None, [], {}, {**SALVO, "cam_altura": 10}, {**SALVO, "ordem": "x"}, {**SALVO, "cam": {"x": 2}},
                     {**SALVO, "game": {"x": 0.5, "y": 0.5, "w": 0.9, "h": 0.9}}, {**SALVO, "cam_altura": "a"}):
            self.assertIsNone(g.normalize_saved_layout(ruim), repr(ruim)[:80])

    def test_carregar_e_ativar(self):
        self.assertFalse(g.activate_saved_layout("nao-existe"))
        self.assertIsNone(g.CUSTOM_LAYOUT)
        self.salvar()
        self.assertFalse(g.activate_saved_layout("../alan-zoka-x"))
        self.assertTrue(g.activate_saved_layout("Alan Zoka"))                 # aceita o nome, vira o slug
        self.assertEqual(g.get_layout(), "custom")
        self.assertTrue(g.uses_fit_family())

    def test_arquivo_estragado_nao_ativa(self):
        (self.dir / "layouts" / "ruim.json").write_text("{nao e json", encoding="utf-8")
        self.assertFalse(g.activate_saved_layout("ruim"))
        self.salvar({**SALVO, "cam_altura": 5}, "ruim2")
        self.assertFalse(g.activate_saved_layout("ruim2"))

    def test_custom_sem_layout_carregado_volta_ao_padrao(self):
        os.environ["CORTES_LAYOUT"] = "custom"
        self.assertEqual(g.get_layout(), g.DEFAULT_LAYOUT)

    def test_geometria_cam_em_cima(self):
        geo = g.custom_geometry(1920, 1080, g.normalize_saved_layout(SALVO))
        self.assertEqual((geo["cam_h"], geo["game_h"]), (640, 1920 - 640 - g.CAM_BAND_HEIGHT))
        self.assertEqual((geo["y_cam"], geo["y_band"], geo["y_game"]), (0, 640, 640 + g.CAM_BAND_HEIGHT))
        self.assertEqual(geo["crop_x"], 1459 // 2 * 2)
        gx, gy, gw, gh = geo["game_crop"]
        self.assertEqual((gx, gy, gw, gh), (384, 0, 1056, 1080))
        for v in (geo["crop_x"], geo["crop_y"], geo["crop_w"], geo["crop_h"], gx, gy, gw, gh):
            self.assertEqual(v % 2, 0)

    def test_geometria_gameplay_em_cima(self):
        geo = g.custom_geometry(1920, 1080, g.normalize_saved_layout({**SALVO, "ordem": "game_primeiro"}))
        game_h = 1920 - 640 - g.CAM_BAND_HEIGHT
        self.assertEqual((geo["y_game"], geo["y_band"], geo["y_cam"]), (0, game_h, game_h + g.CAM_BAND_HEIGHT))

    def test_geometria_invalida(self):
        self.assertIsNone(g.custom_geometry(0, 0, g.normalize_saved_layout(SALVO)))
        self.assertIsNone(g.custom_geometry(1920, 1080, None))
        minusculo = {**SALVO, "cam": {"x": 0.1, "y": 0.1, "w": 0.001, "h": 0.001}}
        self.assertIsNone(g.custom_geometry(1920, 1080, g.normalize_saved_layout(minusculo)))

    def grafo(self, ordem):
        layout = g.normalize_saved_layout({**SALVO, "ordem": ordem})
        geo = g.custom_geometry(1920, 1080, layout)
        ass = self.dir / "s.ass"
        ass.write_text("Style: Default,Arial,62,&H00FFFFFF,&H0000FFFF,&H00000000,&H80000000,-1,0,0,0,100,100,0,0,1,4,2,2,40,40,320,1\n"
                       "Dialogue: 0,0:00:01.00,0:00:02.00,Karaoke,,0,0,0,karaoke,{\\pos(540,835)}OI\n", encoding="utf-8")
        cmd = g.build_cam_cmd(self.dir / "in.mp4", self.dir / "out.mp4", ass, self.dir / "faixa.png", geo, 30.0)
        return cmd[cmd.index("-filter_complex") + 1], geo

    def test_grafo_usa_a_caixa_do_gameplay_escolhida(self):
        grafo, geo = self.grafo("cam_primeiro")
        self.assertIn("[b]crop=1056:1080:384:0,", grafo)
        self.assertIn(f"[a]crop={geo['crop_w']}:{geo['crop_h']}:{geo['crop_x']}:{geo['crop_y']},", grafo)
        self.assertIn("[cam][1:v][game]vstack=inputs=3", grafo)

    def test_caixa_de_qualquer_formato_aparece_inteira_sobre_fundo_desfocado(self):
        grafo, geo = self.grafo("cam_primeiro")                        # as caixas do SALVO não têm a proporção do bloco
        self.assertTrue(geo["cam_encaixe"] and geo["game_encaixe"])
        self.assertIn("scale=1080:640:force_original_aspect_ratio=decrease", grafo)           # frente: o recorte inteiro
        self.assertIn("scale=1080:640:force_original_aspect_ratio=increase,crop=1080:640,gblur=sigma=30[cam_fundo]", grafo)
        self.assertIn("[cam_fundo][cam_frente]overlay=(W-w)/2:(H-h)/2,setsar=1[cam]", grafo)
        self.assertIn("[game_fundo][game_frente]overlay=(W-w)/2:(H-h)/2,setsar=1[game]", grafo)
        self.assertNotIn("hflip", grafo)

    def test_caixa_com_a_proporcao_do_bloco_so_preenche_como_antes(self):
        # 960x569 na origem de 1920x1080 tem a proporção de 1080x640 (diferença menor que a tolerância)
        exato = {**SALVO, "cam": {"x": 0.1, "y": 0.1, "w": 0.5, "h": 569 / 1080},
                 "game": {"x": 0.0, "y": 0.0, "w": 1056 / 1920, "h": 1056 * (1920 - 640 - g.CAM_BAND_HEIGHT) / 1080 / 1080}}
        geo = g.custom_geometry(1920, 1080, g.normalize_saved_layout(exato))
        self.assertFalse(geo["cam_encaixe"] or geo["game_encaixe"])
        cmd = g.build_cam_cmd(self.dir / "in.mp4", self.dir / "out.mp4", None, self.dir / "faixa.png", geo, 30.0)
        grafo = cmd[cmd.index("-filter_complex") + 1]
        self.assertIn(f"[a]crop={geo['crop_w']}:{geo['crop_h']}:{geo['crop_x']}:{geo['crop_y']},scale=1080:640:force_original_aspect_ratio=increase", grafo)
        self.assertNotIn("gblur", grafo)

    def test_precisa_encaixe(self):
        self.assertFalse(g.precisa_encaixe(1080, 640, 1080, 640))
        self.assertFalse(g.precisa_encaixe(1080, 650, 1080, 640))              # 1,5% de diferença: dentro da tolerância
        self.assertTrue(g.precisa_encaixe(960, 540, 1080, 640))                # 16:9 num bloco mais largo
        self.assertTrue(g.precisa_encaixe(400, 600, 1080, 640))                # retrato num bloco horizontal
        self.assertFalse(g.precisa_encaixe(0, 10, 1080, 640))

    def test_espelhar_inverte_so_o_conteudo_dos_blocos(self):
        antigo = g.ESPELHAR
        self.addCleanup(setattr, g, "ESPELHAR", antigo)
        g.ESPELHAR = True
        grafo, geo = self.grafo("cam_primeiro")
        self.assertEqual(grafo.count("hflip"), 2)                              # câmera e gameplay, uma vez cada
        self.assertIn(f"[a]crop={geo['crop_w']}:{geo['crop_h']}:{geo['crop_x']}:{geo['crop_y']},hflip,split=2", grafo)
        self.assertLess(grafo.index("hflip"), grafo.index("subtitles="))       # a legenda é desenhada depois: não fica ao contrário
        self.assertLess(grafo.index("hflip"), grafo.index("vstack"))

    def test_espelhar_na_tela_inteira(self):
        antigo = g.ESPELHAR
        self.addCleanup(setattr, g, "ESPELHAR", antigo)
        saidas = []
        for valor in (False, True):
            g.ESPELHAR = valor
            with mock.patch.object(g, "get_video_dimensions", return_value=(1920, 1080)), \
                 mock.patch.object(g, "run_cmd", side_effect=lambda cmd, **kw: saidas.append(cmd) or (True, "", "")):
                g.export_fit_layout(self.dir / "in.mp4", self.dir / "out.mp4", None, None, 10.0)
        graficos = [c[c.index("-filter_complex") + 1] for c in saidas if "-filter_complex" in c]
        self.assertEqual(len(graficos), 2)
        self.assertNotIn("hflip", graficos[0])
        self.assertIn("setpts=PTS-STARTPTS,hflip", graficos[1])

    def test_grafo_ordem_invertida_e_legenda_na_faixa(self):
        grafo, geo = self.grafo("game_primeiro")
        self.assertIn("[game][1:v][cam]vstack=inputs=3", grafo)
        texto = (self.dir / "s_cam.ass").read_text(encoding="utf-8")
        self.assertIn(f"\\pos(540,{geo['y_band'] + g.CAM_SUBTITLE_CENTER_Y})", texto)

    def test_fluxo_completo_com_layout_salvo(self):
        self.salvar()
        self.assertTrue(g.activate_saved_layout("alan-zoka"))
        chamadas = []
        with mock.patch.object(g, "run_cmd", lambda cmd, *a, **k: (chamadas.append(cmd) or (True, "", ""))), \
                mock.patch.object(g, "get_video_dimensions", lambda *_: (1920, 1080)):
            ok = g.process_clipflow_layout(self.dir / "in.mp4", self.dir / "out.mp4", None, None, {"titulo_gancho": "X"},
                                           30.0, None, "texto", audio_mode="original")
        self.assertTrue(ok)
        self.assertEqual(g.LAYOUT_APLICADO, "custom")                     # sem webcam_pos: o layout salvo basta
        self.assertEqual(len(chamadas), 1)
        self.assertTrue((self.dir / "faixa_cam.png").exists())

    def test_modo_ia_com_layout_salvo_cai_no_fit(self):
        self.salvar()
        g.activate_saved_layout("alan-zoka")
        with mock.patch.object(g, "run_cmd", lambda *a, **k: (True, "", "")), \
                mock.patch.object(g, "get_video_dimensions", lambda *_: (1920, 1080)):
            self.assertTrue(g.process_clipflow_layout(self.dir / "in.mp4", self.dir / "out.mp4", None, None, {}, 30.0,
                                                      None, "t", audio_mode="ia"))
        self.assertEqual(g.LAYOUT_APLICADO, "fit")

    def test_json_e_cli_conhecem_o_layout_salvo(self):
        fonte = (RAIZ / "gerar_cortes.py").read_text(encoding="utf-8")
        self.assertIn('"--layout-salvo"', fonte)
        self.assertIn('"layout_salvo":', fonte)



class TestUrlDuplicada(BaseEditor):
    def test_executar_aceita_esquema_duplicado(self):
        self.json("POST", "/api/executar", {"url": "https://https://twitch.tv/videos/123", "modo": "ia"})
        texto = "\n".join(self.esperar_fim()["linhas"])
        self.assertIn("'https://twitch.tv/videos/123'", texto)
        self.assertNotIn("https://https://", texto)




# ------------------------------------------------------------------ servidor: menu Editar dos cortes
OPCOES_EMPILHADO = {"layout": "empilhado", "tarja": True, "legenda": True, "resumo": False, "cta": True,
                    "cam": {"x": 0.76, "y": 0.35, "w": 0.22, "h": 0.2}, "game": {"x": 0.2, "y": 0.0, "w": 0.55, "h": 1.0},
                    "cam_altura": 640, "ordem": "cam_primeiro"}
OPCOES_INTEIRO = {"layout": "inteiro", "tarja": False, "legenda": True, "resumo": True, "cta": False}


class TestEdicaoNoServidor(BaseEditor):
    NOME = "corte_gameplay_1_TESTE.mp4"

    def criar_bruto(self, nome=None, com_bruto=True, meta=None):
        nome = nome or self.NOME
        self.criar_corte(nome, 600, meta={"titulo_gancho": "T", "bruto": True, "edicao": {"estado": "bruto"}, **(meta or {})})
        if com_bruto:
            (self.saida / "_brutos").mkdir(exist_ok=True)
            (self.saida / "_brutos" / nome).write_bytes(b"BRUTO" * 300)
        return nome

    def editar(self, opcoes, nome=None):
        return self.json("POST", "/api/cortes/editar", {"nome": nome or self.NOME, "opcoes": opcoes})

    def test_listagem_mostra_se_e_editavel_e_bruto(self):
        self.criar_bruto()
        self.criar_bruto("corte_gameplay_2_SEM.mp4", com_bruto=False)
        _, dados = self.json("GET", "/api/cortes")
        por_nome = {c["nome"]: c for c in dados["cortes"]}
        c = por_nome[self.NOME]
        self.assertEqual((c["editavel"], c["bruto"], c["edicao"]), (True, True, {"estado": "bruto"}))
        self.assertFalse(por_nome["corte_gameplay_2_SEM.mp4"]["editavel"])

    def test_estado_informa_os_recursos_do_servidor(self):
        _, estado = self.json("GET", "/api/estado")
        self.assertIn("edicao", estado["recursos"])                       # a página usa isto para avisar de servidor antigo
        self.assertIn("linha_do_tempo", estado["recursos"])

    def test_video_bruto_e_video_atual_sao_arquivos_diferentes(self):
        self.criar_bruto()
        atual = self.req("GET", f"/video?nome={self.NOME}")
        bruto = self.req("GET", f"/video?nome={self.NOME}&bruto=1")
        self.assertEqual(bruto.status, 200)
        self.assertEqual(bruto.dados, b"BRUTO" * 300)
        self.assertNotEqual(atual.dados, bruto.dados)
        self.assertEqual(self.req("GET", "/video?nome=nao_existe.mp4&bruto=1").status, 404)
        for ruim in ("../x.mp4", "_x.mp4", "a/b.mp4", ".mp4"):
            self.assertEqual(self.req("GET", f"/video?nome={ruim}&bruto=1").status, 404, ruim)
        self.assertEqual(self.req("GET", f"/video?nome={self.NOME}&bruto=1", cookie=False).status, 403)

    def test_editar_grava_opcoes_e_inicia_o_processo(self):
        self.criar_bruto()
        status, r = self.editar(OPCOES_EMPILHADO)
        self.assertEqual(status, 201)
        self.assertEqual(r["job"]["parametros"]["modo"], "edicao")
        texto = "\n".join(self.esperar_fim()["linhas"])
        self.assertIn(f"'--renderizar', '{self.NOME}'", texto)
        salvo = json.loads((self.saida / "_edicoes" / "corte_gameplay_1_TESTE.json").read_text(encoding="utf-8"))
        self.assertEqual((salvo["layout"], salvo["cam_altura"], salvo["resumo"]), ("empilhado", 640, False))
        self.assertTrue(g.normalize_edit_options(salvo))              # o script aceita o que o servidor gravou

    def test_editar_tela_inteira(self):
        self.criar_bruto()
        self.assertEqual(self.editar(OPCOES_INTEIRO)[0], 201)
        self.esperar_fim()
        salvo = json.loads((self.saida / "_edicoes" / "corte_gameplay_1_TESTE.json").read_text(encoding="utf-8"))
        self.assertEqual(salvo, {"layout": "inteiro", "tarja": False, "legenda": True, "resumo": True, "cta": False,
                                 "fade": True, "espelhar": False})
        self.assertTrue(g.normalize_edit_options(salvo))

    def test_editar_pedidos_invalidos(self):
        self.criar_bruto()
        self.criar_bruto("corte_gameplay_2_SEM.mp4", com_bruto=False)
        casos = [
            ({"nome": "nao_existe.mp4", "opcoes": OPCOES_INTEIRO}, "corte inexistente"),
            ({"nome": "corte_gameplay_2_SEM.mp4", "opcoes": OPCOES_INTEIRO}, "sem bruto"),
            ({"nome": "../x.mp4", "opcoes": OPCOES_INTEIRO}, "caminho"),
            ({"nome": self.NOME}, "sem opcoes"),
            ({"nome": self.NOME, "opcoes": "texto"}, "opcoes texto"),
            ({"nome": self.NOME, "opcoes": {**OPCOES_INTEIRO, "layout": "outro"}}, "layout invalido"),
            ({"nome": self.NOME, "opcoes": {**OPCOES_INTEIRO, "tarja": 1}}, "bool"),
            ({"nome": self.NOME, "opcoes": {**OPCOES_INTEIRO, "legenda": "sim"}}, "bool 2"),
            ({"nome": self.NOME, "opcoes": {**OPCOES_EMPILHADO, "cam_altura": 50}}, "altura"),
            ({"nome": self.NOME, "opcoes": {**OPCOES_EMPILHADO, "cam": {"x": 0.9, "y": 0, "w": 0.3, "h": 0.2}}}, "caixa fora"),
            ({"nome": self.NOME, "opcoes": {k: v for k, v in OPCOES_EMPILHADO.items() if k != "game"}}, "sem game"),
            ({"nome": self.NOME, "opcoes": {**OPCOES_EMPILHADO, "ordem": "x"}}, "ordem"),
        ]
        for corpo, rotulo in casos:
            self.assertEqual(self.json("POST", "/api/cortes/editar", corpo)[0], 400, rotulo)
        self.assertFalse((self.saida / "_edicoes").exists())            # nada foi gravado nem executado

    def test_editar_com_trechos_da_linha_do_tempo(self):
        self.criar_bruto()
        trechos = [[0, 4.5], [7, 10.25]]
        self.assertEqual(self.editar({**OPCOES_INTEIRO, "trechos": trechos})[0], 201)
        self.esperar_fim()
        salvo = json.loads((self.saida / "_edicoes" / "corte_gameplay_1_TESTE.json").read_text(encoding="utf-8"))
        self.assertEqual(salvo["trechos"], trechos)
        self.assertEqual(g.normalize_edit_options(salvo)["trechos"], trechos)      # o script aceita o que o servidor gravou

    def test_editar_sem_trechos_nao_grava_a_chave(self):
        self.criar_bruto()
        self.assertEqual(self.editar({**OPCOES_INTEIRO, "trechos": None})[0], 201)
        self.esperar_fim()
        salvo = json.loads((self.saida / "_edicoes" / "corte_gameplay_1_TESTE.json").read_text(encoding="utf-8"))
        self.assertNotIn("trechos", salvo)

    def test_editar_trechos_invalidos(self):
        self.criar_bruto()
        ruins = [[], "texto", [[0, 5], [4, 9]], [[5, 4]], [[-1, 5]], [[0, 0.1]], [[0, 0.4]], [["a", 5]], [[True, 5]],
                 [[0, 5, 6]], [[0, float("inf")]], [[i, i + 0.5] for i in range(0, 61)], [[0, 0.5], [1, 1.4]], 7]
        for ruim in ruins:
            status, _ = self.editar({**OPCOES_INTEIRO, "trechos": ruim})
            self.assertEqual(status, 400, repr(ruim)[:60])
        self.assertFalse((self.saida / "_edicoes").exists())

    def test_nao_edita_com_outra_execucao_rodando(self):
        self.criar_bruto()
        self.assertEqual(self.json("POST", "/api/executar", {"url": "https://x.com/lento", "modo": "ia"})[0], 201)
        status, _ = self.editar(OPCOES_INTEIRO)
        self.assertEqual(status, 409)
        self.srv.estado.parar()

    def test_seguranca(self):
        self.criar_bruto()
        corpo = {"nome": self.NOME, "opcoes": OPCOES_INTEIRO}
        self.assertEqual(self.json("POST", "/api/cortes/editar", corpo, cookie=False)[0], 403)
        self.assertEqual(self.json("POST", "/api/cortes/editar", corpo, csrf=False)[0], 403)

    def test_descartar_leva_o_bruto_junto(self):
        self.criar_bruto()
        self.assertEqual(self.json("POST", "/api/cortes/acao", {"nome": self.NOME, "acao": "descartar"})[0], 200)
        self.assertFalse((self.saida / "_brutos" / self.NOME).exists())
        self.assertTrue((self.saida / "_descartados" / "_brutos" / self.NOME).is_file())
        self.assertTrue((self.saida / "_descartados" / self.NOME).is_file())

    def test_o_gerar_cortes_falso_nao_recebe_opcoes_de_geracao_antigas(self):
        self.json("POST", "/api/executar", {"url": URL_OK, "modo": "gameplay", "cortes": 1})
        texto = "\n".join(self.esperar_fim()["linhas"]).split("ARGS:")[-1].split("\n")[0]
        self.assertNotIn("--layout-salvo", texto)
        self.assertNotIn("--esperar-layout", texto)


# ------------------------------------------------------------------ gerar_cortes: corte bruto e --renderizar
class BaseScript(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.out = self.dir / "cortes_prontos"
        self.temp = self.dir / "temp"
        self.out.mkdir()
        self.temp.mkdir()
        for alvo, valor in (("OUTPUT_DIR", self.out), ("TEMP_DIR", self.temp), ("HISTORICO", None),
                            ("GAMEPLAY_WATERMARK_PATH", str(self.dir / "nao_existe.png"))):
            p = mock.patch.object(g, alvo, valor)
            p.start()
            self.addCleanup(p.stop)
        self.env_antigo = {k: os.environ.get(k) for k in ("CORTES_GAMEPLAY_BRUTO", "CORTES_LAYOUT", "CORTES_RESUMO", "CORTES_CTA")}
        for k in self.env_antigo:
            os.environ.pop(k, None)
        self.addCleanup(self._restaurar)
        g.CUSTOM_LAYOUT = None
        g.STREAMER_NOME = None

    def _restaurar(self):
        g.CUSTOM_LAYOUT = None
        g.STREAMER_NOME = None
        g.FIT_SUBTITLE_BELOW_VIDEO = False
        for k, v in self.env_antigo.items():
            os.environ.pop(k, None)
            if v is not None:
                os.environ[k] = v


SEGMENTOS = [
    {"start": 95.0, "end": 103.0, "text": "antes do corte", "words": [{"word": "antes", "start": 95.0, "end": 96.0}]},
    {"start": 100.0, "end": 108.0, "text": "olha so isso aqui", "words": [
        {"word": "olha", "start": 101.0, "end": 101.5}, {"word": "so", "start": 101.5, "end": 102.0},
        {"word": "isso", "start": 107.5, "end": 109.0}]},
    {"start": 120.0, "end": 125.0, "text": "depois do fim", "words": []},
    {"start": 200.0, "end": 210.0, "text": "bem depois"},
]


class TestCorteBruto(BaseScript):
    def test_padrao_ligado_e_desliga_com_env(self):
        self.assertTrue(g.gameplay_bruto_enabled())
        for v in ("0", "false", "off", "não"):
            os.environ["CORTES_GAMEPLAY_BRUTO"] = v
            self.assertFalse(g.gameplay_bruto_enabled(), v)
        os.environ["CORTES_GAMEPLAY_BRUTO"] = "1"
        self.assertTrue(g.gameplay_bruto_enabled())

    def test_segmentos_relativos(self):
        rel = g.relative_segments(SEGMENTOS, 100.0, 110.0)
        self.assertEqual([r["text"] for r in rel], ["antes do corte", "olha so isso aqui"])    # só os que tocam o trecho
        self.assertEqual((rel[0]["start"], rel[0]["end"]), (-5.0, 3.0))
        self.assertNotIn("words", rel[0])                                    # a palavra de antes do corte não entra
        palavras = rel[1]["words"]
        self.assertEqual([(w["word"], w["start"], w["end"]) for w in palavras],
                         [("olha", 1.0, 1.5), ("so", 1.5, 2.0), ("isso", 7.5, 9.0)])
        longa = [{"start": 100.0, "end": 120.0, "text": "x", "words": [{"word": "x", "start": 108.0, "end": 115.0}]}]
        self.assertEqual(g.relative_segments(longa, 100.0, 110.0)[0]["words"], [{"word": "x", "start": 8.0, "end": 10.0}])
        self.assertEqual(g.relative_segments(None, 0, 10), [])

    def test_export_raw_gameplay(self):
        seg = self.temp / "segmento.mp4"
        seg.write_bytes(b"VIDEO-BRUTO" * 100)
        saida = self.out / "corte_gameplay_1_X.mp4"
        clip = {"start": 100.0, "end": 110.0, "duration": 10.0, "score": 8.0, "reason": "r", "fonte": "f", "band": 2}
        g.STREAMER_NOME = "Alan"
        ok = g.export_raw_gameplay(clip, SEGMENTOS, saida, seg, {"titulo_gancho": "TÍTULO", "pergunta_cta": "E AÍ?", "nota": 88},
                                   "ia_trecho_real", "olha so isso aqui", 4, 0.4)
        self.assertTrue(ok)
        bruto = self.out / "_brutos" / saida.name
        self.assertEqual(bruto.read_bytes(), b"VIDEO-BRUTO" * 100)
        self.assertEqual(saida.read_bytes(), bruto.read_bytes())
        self.assertFalse(seg.exists())                                       # o pré-corte foi movido, não duplicado
        self.assertNotEqual(os.stat(saida).st_ino, os.stat(bruto).st_ino)      # cópias independentes (não links)
        meta = json.loads(saida.with_suffix(".json").read_text(encoding="utf-8"))
        self.assertEqual((meta["bruto"], meta["edicao"], meta["streamer"], meta["duracao_final_s"]),
                         (True, {"estado": "bruto"}, "Alan", 10.0))
        self.assertEqual((meta["titulo_gancho"], meta["clip_start"], meta["transcricao"]), ("TÍTULO", 100.0, "olha so isso aqui"))
        self.assertEqual(len(meta["legenda_segmentos"]), 2)
        self.assertNotIn("layout", meta)                                     # nenhum layout aplicado ainda

    def test_export_raw_sem_segmento_falha_sem_criar_nada(self):
        saida = self.out / "x.mp4"
        self.assertFalse(g.export_raw_gameplay({"start": 0, "end": 5, "duration": 5}, [], saida, None, {}, "p", "t", 1, 0.1))
        self.assertFalse(g.export_raw_gameplay({"start": 0, "end": 5, "duration": 5}, [], saida, self.temp / "nao.mp4", {}, "p", "t", 1, 0.1))
        self.assertEqual(list(self.out.iterdir()), [])

    def test_cut_and_export_gameplay_no_modo_bruto_nao_aplica_efeito_nenhum(self):
        def pre_corte(video, start, dur, saida):
            Path(saida).write_bytes(b"PRECORTE" * 50)
            return True

        def nao_pode(*a, **k):
            raise AssertionError("não deve renderizar layout/legenda/resumo/chamada no modo bruto")
        clip = {"start": 100.0, "end": 110.0, "duration": 10.0, "sem_checagem_fala": True,
                "hook_data": {"titulo_gancho": "T", "pergunta_cta": "P", "nota": 90}}
        saida = self.out / "corte_gameplay_1_Y.mp4"
        with mock.patch.object(g, "extract_video_segment", pre_corte), \
                mock.patch.object(g, "process_clipflow_layout", nao_pode), \
                mock.patch.object(g, "create_karaoke_ass_subtitle", nao_pode), \
                mock.patch.object(g, "add_summary_intro", nao_pode), mock.patch.object(g, "add_cta_outro", nao_pode):
            ok = g.cut_and_export_gameplay(self.dir / "video.mp4", clip, SEGMENTOS, saida, 1, None, None)
        self.assertTrue(ok)
        self.assertEqual((self.out / "_brutos" / saida.name).read_bytes(), b"PRECORTE" * 50)
        self.assertEqual(saida.read_bytes(), b"PRECORTE" * 50)

    def test_modo_antigo_continua_disponivel(self):
        os.environ["CORTES_GAMEPLAY_BRUTO"] = "0"
        chamadas = []

        def pre_corte(video, start, dur, saida):
            Path(saida).write_bytes(b"x" * 2000)
            return True

        def layout(**k):
            chamadas.append(k)
            Path(k["output_path"]).write_bytes(b"final")
            return True
        clip = {"start": 100.0, "end": 110.0, "duration": 10.0, "sem_checagem_fala": True,
                "hook_data": {"titulo_gancho": "T", "pergunta_cta": "P", "nota": 90}}
        saida = self.out / "corte_gameplay_1_Z.mp4"
        with mock.patch.object(g, "extract_video_segment", pre_corte), mock.patch.object(g, "process_clipflow_layout", layout), \
                mock.patch.object(g, "add_summary_intro", lambda *a, **k: None), mock.patch.object(g, "add_cta_outro", lambda *a, **k: None):
            self.assertTrue(g.cut_and_export_gameplay(self.dir / "video.mp4", clip, SEGMENTOS, saida, 1, None, None))
        self.assertEqual(len(chamadas), 1)
        self.assertFalse((self.out / "_brutos").exists())

    def test_main_pula_a_pergunta_da_webcam_no_modo_bruto(self):
        fonte = (RAIZ / "gerar_cortes.py").read_text(encoding="utf-8")
        self.assertIn("if gameplay_bruto_enabled():", fonte)
        self.assertIn("Modo bruto: o corte sai com a tela completa", fonte)
        self.assertEqual(g.DEFAULT_LAYOUT, "fit")


class TestOpcoesDeEdicao(unittest.TestCase):
    def test_validas(self):
        o = g.normalize_edit_options(OPCOES_EMPILHADO)
        self.assertEqual((o["layout"], o["cam_altura"], o["tarja"], o["resumo"]), ("empilhado", 640, True, False))
        self.assertEqual(g.normalize_edit_options(OPCOES_INTEIRO),
                         {"layout": "inteiro", "tarja": False, "legenda": True, "resumo": True, "cta": False, "fade": True,
                          "espelhar": False})
        self.assertEqual(g.normalize_edit_options({"layout": "inteiro"})["tarja"], True)       # padrão: tudo ligado
        self.assertIs(g.normalize_edit_options({"layout": "inteiro"})["espelhar"], False)      # espelhar: desligado por padrão
        self.assertIs(g.normalize_edit_options({"layout": "inteiro", "espelhar": True})["espelhar"], True)
        self.assertIsNone(g.normalize_edit_options({"layout": "inteiro", "espelhar": "sim"}))

    def test_invalidas(self):
        for ruim in (None, [], {}, {"layout": "x"}, {**OPCOES_INTEIRO, "tarja": "sim"}, {**OPCOES_INTEIRO, "cta": None},
                     {**OPCOES_EMPILHADO, "cam_altura": 5}, {**OPCOES_EMPILHADO, "ordem": "z"},
                     {k: v for k, v in OPCOES_EMPILHADO.items() if k != "cam"},
                     {**OPCOES_EMPILHADO, "game": {"x": 2, "y": 0, "w": 0.5, "h": 0.5}}):
            self.assertIsNone(g.normalize_edit_options(ruim), repr(ruim)[:80])


class TestRenderizarEdicao(BaseScript):
    NOME = "corte_gameplay_1_X.mp4"

    def montar(self, opcoes, meta_extra=None, com_bruto=True):
        (self.out / "_brutos").mkdir()
        (self.out / "_edicoes").mkdir()
        if com_bruto:
            (self.out / "_brutos" / self.NOME).write_bytes(b"BRUTO" * 100)
        (self.out / self.NOME).write_bytes(b"BRUTO" * 100)
        meta = {"titulo_gancho": "TÍTULO", "pergunta_cta": "E AÍ?", "nota": 90, "transcricao": "olha so isso aqui",
                "clip_duration": 10.0, "streamer": "Alan", "bruto": True, "edicao": {"estado": "bruto"},
                "legenda_segmentos": g.relative_segments(SEGMENTOS, 100.0, 110.0), **(meta_extra or {})}
        (self.out / self.NOME).with_suffix(".json").write_text(json.dumps(meta), encoding="utf-8")
        (self.out / "_edicoes" / "corte_gameplay_1_X.json").write_text(json.dumps(opcoes), encoding="utf-8")

    def renderizar(self, ffmpeg_ok=True):
        self.cmds = []
        self.extras = {}

        def run(cmd, *a, **k):
            self.cmds.append(cmd)
            if ffmpeg_ok and "-filter_complex" in cmd:
                Path(cmd[-1]).write_bytes(b"EDITADO" * 200)
            return ffmpeg_ok, "", ""

        def intro(path, texto, chave, streamer=None):
            self.extras["intro"] = (texto, streamer, os.environ.get("CORTES_RESUMO"))
            return {"duracao_s": 7.0, "texto": "resumo"} if os.environ.get("CORTES_RESUMO") == "1" else None

        def cta(path, fade=True):
            self.extras["cta"] = os.environ.get("CORTES_CTA")
            self.extras["cta_fade"] = fade
            return {"duracao_s": 5.0} if os.environ.get("CORTES_CTA") == "1" else None
        with mock.patch.object(g, "run_cmd", run), mock.patch.object(g, "get_video_dimensions", lambda *_: (1920, 1080)), \
                mock.patch.object(g, "load_env_file", lambda *a, **k: None), mock.patch.object(g, "get_groq_key", lambda: "chave"), \
                mock.patch.object(g, "add_summary_intro", intro), mock.patch.object(g, "add_cta_outro", cta):
            import contextlib
            import io
            with contextlib.redirect_stdout(io.StringIO()):
                return g.render_edit(self.NOME)

    def meta(self):
        return json.loads((self.out / self.NOME).with_suffix(".json").read_text(encoding="utf-8"))

    def test_empilhado_com_tudo(self):
        self.montar({**OPCOES_EMPILHADO, "resumo": True, "cta": True})
        self.assertTrue(self.renderizar())
        self.assertEqual((self.out / self.NOME).read_bytes(), b"EDITADO" * 200)             # o visível foi trocado
        self.assertEqual((self.out / "_brutos" / self.NOME).read_bytes(), b"BRUTO" * 100)    # o bruto não foi tocado
        m = self.meta()
        self.assertEqual((m["bruto"], m["layout"], m["edicao"]["estado"]), (False, "custom", "renderizado"))
        self.assertEqual(m["edicao"]["opcoes"]["layout"], "empilhado")
        self.assertEqual(m["duracao_final_s"], 22.0)                                    # 10 + resumo 7 + chamada 5
        self.assertEqual(self.extras["intro"][:2], ("olha so isso aqui", "Alan"))
        grafo = [c for c in self.cmds if "-filter_complex" in c][0]
        grafo = grafo[grafo.index("-filter_complex") + 1]
        self.assertIn("vstack=inputs=3", grafo)
        self.assertIn("subtitles=", grafo)
        self.assertEqual(str(self.out / "_brutos" / self.NOME), [c for c in self.cmds if "-filter_complex" in c][0][self.cmds[0].index("-i") + 1])

    def _grafo_e_audio(self):
        cmd = [c for c in self.cmds if "-filter_complex" in c][0]
        return cmd[cmd.index("-filter_complex") + 1], cmd[cmd.index("-af") + 1]

    def test_fade_ligado_por_padrao(self):
        for opcoes in (OPCOES_EMPILHADO, OPCOES_INTEIRO):
            with self.subTest(layout=opcoes["layout"]):
                for pasta in ("_brutos", "_edicoes"):
                    shutil.rmtree(self.out / pasta, ignore_errors=True)
                self.montar({**opcoes, "cta": True})
                self.assertTrue(self.renderizar())
                grafo, audio = self._grafo_e_audio()
                self.assertIn("fade=t=out", grafo)
                self.assertIn("afade=t=out", audio)
                self.assertIs(self.extras["cta_fade"], True)
                self.assertIs(self.meta()["edicao"]["opcoes"]["fade"], True)

    def test_fade_desligado_termina_seco_nos_dois_layouts(self):
        for opcoes in (OPCOES_EMPILHADO, OPCOES_INTEIRO):
            with self.subTest(layout=opcoes["layout"]):
                for pasta in ("_brutos", "_edicoes"):
                    shutil.rmtree(self.out / pasta, ignore_errors=True)
                self.montar({**opcoes, "cta": True, "fade": False})
                self.assertTrue(self.renderizar())
                grafo, audio = self._grafo_e_audio()
                self.assertNotIn("fade=t=out", grafo)
                self.assertNotIn("afade", audio)
                self.assertIn("loudnorm", audio)                           # o resto do áudio continua igual
                self.assertIs(self.extras["cta_fade"], False)              # a chamada final também sai sem fade
                self.assertIs(self.meta()["edicao"]["opcoes"]["fade"], False)
                self.assertIs(g.FADE_FINAL, True)                          # volta ao padrão depois da edição

    def test_opcoes_desligadas_nao_chamam_resumo_nem_chamada(self):
        self.montar({**OPCOES_EMPILHADO, "tarja": False, "legenda": False, "resumo": False, "cta": False})
        self.assertTrue(self.renderizar())
        self.assertEqual((self.extras["intro"][2], self.extras["cta"]), ("0", "0"))
        grafo = self.cmds[0][self.cmds[0].index("-filter_complex") + 1]
        self.assertIn("vstack=inputs=2", grafo)                       # sem tarja: só os dois blocos
        self.assertNotIn("subtitles=", grafo)                         # sem legenda
        self.assertNotIn("-loop", self.cmds[0])                       # e sem imagem da faixa
        m = self.meta()
        self.assertEqual((m["resumo_intro"], m["cta_final"], m["duracao_final_s"]), (None, None, 10.0))

    def test_tela_inteira_usa_o_fit_com_legenda_embaixo(self):
        self.montar({**OPCOES_INTEIRO, "tarja": True})
        self.assertTrue(self.renderizar())
        self.assertEqual(self.meta()["layout"], "fit")
        self.assertEqual(os.environ.get("CORTES_LAYOUT"), "fit")
        gerados = list(self.temp.glob("*_fit.ass"))
        self.assertTrue(gerados)
        texto = gerados[0].read_text(encoding="utf-8")
        import re
        y = int(re.search(r"\\pos\(540,(\d+)\)", texto).group(1))
        self.assertGreater(y, (1920 + 608) // 2)                       # abaixo da borda de baixo do vídeo, não por cima dele

    def test_tela_inteira_sem_tarja_nao_desenha_o_titulo(self):
        self.montar({**OPCOES_INTEIRO, "tarja": False})
        with mock.patch.object(g, "create_hook_banner_image", side_effect=AssertionError("sem tarja não há banner")):
            self.assertTrue(self.renderizar())

    def test_falha_do_ffmpeg_deixa_o_corte_como_estava(self):
        self.montar(OPCOES_EMPILHADO)
        self.assertFalse(self.renderizar(ffmpeg_ok=False))
        self.assertEqual((self.out / self.NOME).read_bytes(), b"BRUTO" * 100)
        self.assertTrue(self.meta()["bruto"])

    def test_sem_bruto_ou_opcoes_invalidas_ou_nome_ruim(self):
        self.montar(OPCOES_EMPILHADO, com_bruto=False)
        self.assertFalse(self.renderizar())
        self.montar_invalida = (self.out / "_edicoes" / "corte_gameplay_1_X.json")
        (self.out / "_brutos" / self.NOME).write_bytes(b"BRUTO")
        self.montar_invalida.write_text(json.dumps({"layout": "x"}), encoding="utf-8")
        self.assertFalse(self.renderizar())
        for ruim in ("../x.mp4", "_x.mp4", "x.txt", ".mp4"):
            self.assertFalse(g.render_edit(ruim), ruim)

    def test_sem_legenda_guardada_renderiza_sem_ela(self):
        self.montar(OPCOES_EMPILHADO, meta_extra={"legenda_segmentos": []})
        self.assertTrue(self.renderizar())
        grafo = self.cmds[0][self.cmds[0].index("-filter_complex") + 1]
        self.assertNotIn("subtitles=", grafo)

    def test_editar_de_novo_parte_sempre_do_bruto(self):
        self.montar(OPCOES_EMPILHADO)
        self.assertTrue(self.renderizar())
        (self.out / "_edicoes" / "corte_gameplay_1_X.json").write_text(json.dumps(OPCOES_INTEIRO), encoding="utf-8")
        self.assertTrue(self.renderizar())
        entrada = self.cmds[0][self.cmds[0].index("-i") + 1]
        self.assertEqual(entrada, str(self.out / "_brutos" / self.NOME))
        self.assertEqual(self.meta()["edicao"]["opcoes"]["layout"], "inteiro")

    def test_flag_renderizar_existe(self):
        fonte = (RAIZ / "gerar_cortes.py").read_text(encoding="utf-8")
        self.assertIn('"--renderizar"', fonte)
        self.assertIn("render_edit(args.renderizar)", fonte)


class TestLinhaDoTempo(TestRenderizarEdicao):
    """Trechos mantidos na linha do tempo: o bruto é aparado antes do layout; legenda e texto acompanham."""
    TRECHOS = [[0, 4], [7, 10]]
    BASE = {**OPCOES_EMPILHADO, "resumo": False, "cta": False}

    def filtros(self):
        """Os comandos do ffmpeg com filtro (sem as consultas de duração): [aparar, layout] ou só [layout]."""
        return [c for c in self.cmds if "-filter_complex" in c]

    def test_normalize_trechos(self):
        self.assertEqual(g.normalize_trechos(None), (None, True))
        self.assertEqual(g.normalize_trechos([[0, 4], [7, 10.1234]]), ([[0.0, 4.0], [7.0, 10.123]], True))
        for ruim in ([], "x", [[0]], [[0, 5], [4, 9]], [[5, 4]], [[-1, 5]], [[0, 0.1]], [["a", 5]], [[True, 5]],
                     [[0, 0.5], [1, 1.4]], [[0, float("nan")]], [[i, i + 0.5] for i in range(0, 61)]):
            self.assertEqual(g.normalize_trechos(ruim)[1], False, repr(ruim)[:50])

    def test_normalize_edit_options_guarda_ou_ignora_os_trechos(self):
        self.assertEqual(g.normalize_edit_options({**OPCOES_INTEIRO, "trechos": self.TRECHOS})["trechos"], [[0.0, 4.0], [7.0, 10.0]])
        self.assertNotIn("trechos", g.normalize_edit_options(OPCOES_INTEIRO))
        self.assertIsNone(g.normalize_edit_options({**OPCOES_INTEIRO, "trechos": [[3, 1]]}))

    def test_clamp_trechos(self):
        self.assertIsNone(g.clamp_trechos(None, 10))
        self.assertIsNone(g.clamp_trechos([[0, 10]], 10))                       # o vídeo inteiro não precisa de corte
        self.assertIsNone(g.clamp_trechos([[0, 99]], 10))
        self.assertEqual(g.clamp_trechos([[1, 99]], 10), [[1, 10]])
        self.assertEqual(g.clamp_trechos([[0, 4], [20, 30]], 10), [[0, 4]])     # o que cai depois do fim some

    def test_remap_segments(self):
        segs = g.relative_segments(SEGMENTOS, 100.0, 110.0)
        novo = g.remap_segments(segs, [[0, 4], [7, 10]])
        self.assertEqual(len(novo), 1)
        self.assertEqual(novo[0]["text"], "olha so isso")
        self.assertEqual([(w["word"], w["start"], w["end"]) for w in novo[0]["words"]],
                         [("olha", 1.0, 1.5), ("so", 1.5, 2.0), ("isso", 4.5, 6.0)])   # "isso" andou 3s para a esquerda
        self.assertEqual((novo[0]["start"], novo[0]["end"]), (1.0, 6.0))
        # palavras só no trecho excluído somem junto com a frase
        self.assertEqual(g.remap_segments(segs, [[4, 6]]), [])
        # frase sem palavras marcadas acompanha o meio dela
        solta = [{"start": 5.0, "end": 8.0, "text": "sem palavras"}]
        self.assertEqual(g.remap_segments(solta, [[4, 10]])[0]["start"], 1.0)
        self.assertEqual(g.remap_segments(None, [[0, 5]]), [])

    def test_trim_raw_video_monta_o_grafo(self):
        self.cmds = []
        def run(cmd, *a, **k):
            self.cmds.append(cmd)
            Path(cmd[-1]).write_bytes(b"X" * 2048)
            return True, "", ""
        with mock.patch.object(g, "run_cmd", run):
            self.assertTrue(g.trim_raw_video(self.dir / "r.mp4", [[0, 4], [7.5, 10]], self.temp / "o.mp4"))
        grafo = self.cmds[0][self.cmds[0].index("-filter_complex") + 1]
        self.assertIn("[0:v]trim=start=7.500:end=10.000,setpts=PTS-STARTPTS[v1]", grafo)
        self.assertIn("[0:a]atrim=start=0.000:end=4.000,asetpts=PTS-STARTPTS[a0]", grafo)
        self.assertIn("[v0][a0][v1][a1]concat=n=2:v=1:a=1[v][a]", grafo)
        with mock.patch.object(g, "run_cmd", lambda *a, **k: (False, "", "erro")):
            self.assertFalse(g.trim_raw_video(self.dir / "r.mp4", [[0, 4]], self.temp / "o2.mp4"))

    def test_renderiza_so_os_trechos_mantidos(self):
        self.montar({**self.BASE, "trechos": self.TRECHOS})
        self.assertTrue(self.renderizar())
        trim, layout = self.filtros()
        self.assertIn("concat=n=2", trim[trim.index("-filter_complex") + 1])
        self.assertEqual(trim[trim.index("-i") + 1], str(self.out / "_brutos" / self.NOME))    # sempre aparado a partir do bruto
        entrada = layout[layout.index("-i") + 1]
        self.assertTrue(entrada.endswith("_aparado.mp4"), entrada)                              # o layout usa o aparado
        m = self.meta()
        self.assertEqual(m["trechos_mantidos"], [[0.0, 4.0], [7.0, 10.0]])
        self.assertEqual(m["duracao_final_s"], 7.0)
        self.assertEqual(m["edicao"]["opcoes"]["trechos"], [[0.0, 4.0], [7.0, 10.0]])           # o editor reabre com os mesmos cortes
        self.assertEqual((self.out / "_brutos" / self.NOME).read_bytes(), b"BRUTO" * 100)       # bruto intacto
        self.assertFalse(list(self.temp.glob("*_aparado.mp4")))                                 # sem lixo temporário
        self.assertEqual((self.out / self.NOME).read_bytes(), b"EDITADO" * 200)

    def test_texto_do_resumo_acompanha_o_que_sobrou(self):
        self.montar({**self.BASE, "resumo": True, "trechos": self.TRECHOS})
        self.assertTrue(self.renderizar())
        self.assertEqual(self.extras["intro"][0], "olha so isso")

    def test_legenda_usa_os_tempos_novos(self):
        self.montar({**self.BASE, "trechos": self.TRECHOS})
        self.assertTrue(self.renderizar())
        grafo = self.filtros()[1][self.filtros()[1].index("-filter_complex") + 1]
        self.assertIn("subtitles=", grafo)

    def test_trechos_que_cobrem_tudo_nao_apara(self):
        self.montar({**self.BASE, "trechos": [[0, 10]]})
        self.assertTrue(self.renderizar())
        self.assertEqual(len(self.filtros()), 1)                                # só o layout, sem aparar
        self.assertIsNone(self.meta()["trechos_mantidos"])

    def test_falha_ao_aparar_deixa_o_corte_como_estava(self):
        self.montar({**self.BASE, "trechos": self.TRECHOS})
        self.assertFalse(self.renderizar(ffmpeg_ok=False))
        self.assertEqual((self.out / self.NOME).read_bytes(), b"BRUTO" * 100)
        self.assertTrue(self.meta()["bruto"])


class TestLinhaDoTempoNoNavegador(unittest.TestCase):
    """A matemática da linha do tempo (timeline-logica.js) roda no gjs, que não precisa de navegador."""

    def test_logica_da_linha_do_tempo(self):
        import shutil
        import subprocess
        gjs = shutil.which("gjs")
        if gjs is None:
            self.skipTest("gjs não está instalado")
        raiz = Path(__file__).resolve().parent
        r = subprocess.run([gjs, str(raiz / "timeline_logica_teste.js"), str(raiz.parent / "static" / "timeline-logica.js")],
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(r.stdout.strip(), "OK", r.stdout + r.stderr)


class TestLayoutSemTarja(BaseScript):
    def test_geometria_sem_faixa(self):
        lay = g.normalize_saved_layout({**SALVO, "tarja": False})
        geo = g.custom_geometry(1920, 1080, lay)
        self.assertEqual((geo["band_h"], geo["cam_h"], geo["game_h"]), (0, 640, 1920 - 640))
        self.assertEqual((geo["y_cam"], geo["y_band"], geo["y_game"]), (0, 640, 640))
        lay = g.normalize_saved_layout({**SALVO, "tarja": False, "ordem": "game_primeiro"})
        geo = g.custom_geometry(1920, 1080, lay)
        self.assertEqual((geo["y_game"], geo["y_band"], geo["y_cam"]), (0, 1280, 1280))

    def test_tarja_precisa_ser_bool(self):
        self.assertIsNone(g.normalize_saved_layout({**SALVO, "tarja": "sim"}))
        self.assertTrue(g.normalize_saved_layout(SALVO)["tarja"])                     # padrão: com tarja

    def test_comando_sem_faixa(self):
        geo = g.custom_geometry(1920, 1080, g.normalize_saved_layout({**SALVO, "tarja": False}))
        ass = self.temp / "s.ass"
        ass.write_text("Style: Default,Arial,62,&H00FFFFFF,&H0000FFFF,&H00000000,&H80000000,-1,0,0,0,100,100,0,0,1,4,2,2,40,40,320,1\n"
                       "Dialogue: 0,0:00:01.00,0:00:02.00,Karaoke,,0,0,0,karaoke,{\\pos(540,835)}OI\n", encoding="utf-8")
        cmd = g.build_cam_cmd(self.dir / "in.mp4", self.dir / "out.mp4", ass, self.dir / "faixa.png", geo, 30.0)
        grafo = cmd[cmd.index("-filter_complex") + 1]
        self.assertIn("[cam][game]vstack=inputs=2", grafo)
        self.assertNotIn("[1:v]", grafo)
        self.assertNotIn("-loop", cmd)
        self.assertIn("\\pos(540,640)", (self.temp / "s_cam.ass").read_text(encoding="utf-8"))    # legenda na junção dos blocos

    def test_com_faixa_continua_igual(self):
        geo = g.custom_geometry(1920, 1080, g.normalize_saved_layout(SALVO))
        cmd = g.build_cam_cmd(self.dir / "in.mp4", self.dir / "out.mp4", None, self.dir / "faixa.png", geo, 30.0)
        self.assertIn("[cam][1:v][game]vstack=inputs=3", cmd[cmd.index("-filter_complex") + 1])
        self.assertIn("-loop", cmd)


# ------------------------------------------------------------------ qualidade do vídeo de origem e nitidez da câmera
class TestQualidadeDoDownload(BaseScript):
    def setUp(self):
        super().setUp()
        g.FONTE_RESOLUCAO = None
        self.addCleanup(setattr, g, "FONTE_RESOLUCAO", None)
        self.video = self.temp / "abc_video.mp4"
        self.video.write_bytes(b"ORIGINAL")

    def rodar(self, dims, yt=True, runtime=None):
        import contextlib
        import io
        saida = io.StringIO()
        with mock.patch.object(g, "get_video_dimensions", lambda p: dims), mock.patch.object(g, "find_js_runtime", lambda: runtime), \
                contextlib.redirect_stdout(saida):
            g.ensure_download_quality(self.video, "https://www.youtube.com/watch?v=abc", yt)
        return saida.getvalue()

    def test_1080p_nao_avisa(self):
        texto = self.rodar((1920, 1080), runtime="node")
        self.assertEqual(g.FONTE_RESOLUCAO, "1920x1080")
        self.assertNotIn("⚠️", texto)

    def test_baixa_resolucao_sem_node_orienta_a_instalar(self):
        texto = self.rodar((640, 360), runtime=None)
        self.assertEqual(g.FONTE_RESOLUCAO, "640x360")
        self.assertIn("Node.js", texto)
        self.assertIn("só 640x360", texto)

    def test_baixa_resolucao_com_node_orienta_a_conferir_o_yt_dlp(self):
        texto = self.rodar((640, 360), runtime="node")
        self.assertIn("yt_dlp -F", texto)
        self.assertIn("pip install -U", texto)
        self.assertNotIn("instale o Node.js", texto)
        self.assertEqual(self.video.read_bytes(), b"ORIGINAL")           # nunca mexe no vídeo baixado

    def test_outra_plataforma_so_avisa_da_resolucao(self):
        texto = self.rodar((640, 360), yt=False, runtime="node")
        self.assertIn("só 640x360", texto)
        self.assertNotIn("yt_dlp -F", texto)

    def test_sem_dimensoes_nao_faz_nada(self):
        self.rodar((0, 0), runtime="node")
        self.assertIsNone(g.FONTE_RESOLUCAO)

    def test_resolucao_vai_para_o_json_do_corte(self):
        g.FONTE_RESOLUCAO = "1280x720"
        seg = self.temp / "seg.mp4"
        seg.write_bytes(b"x" * 100)
        saida = self.out / "corte_gameplay_1_R.mp4"
        g.export_raw_gameplay({"start": 0.0, "end": 5.0, "duration": 5.0}, [], saida, seg, {"titulo_gancho": "T"}, "p", "t", 1, 0.2)
        self.assertEqual(json.loads(saida.with_suffix(".json").read_text(encoding="utf-8"))["fonte_resolucao"], "1280x720")


def formatos(*alturas, audio=False):
    lista = [{"vcodec": "avc1", "height": h, "format_id": str(h)} for h in alturas]
    if audio:
        lista.append({"vcodec": "none", "height": None, "acodec": "mp4a"})
    return json.dumps({"formats": lista})


class TestEscolhaDoClienteDoYoutube(BaseScript):
    URL = "https://www.youtube.com/watch?v=abc"

    def test_padrao_nao_forca_o_android(self):
        self.assertIsNone(g.YT_CLIENT_LADDER[0])                          # primeiro tenta o padrão do yt-dlp
        self.assertEqual(g.yt_client_args(None), [])
        self.assertEqual(g.yt_client_args("tv,web_safari"), ["--extractor-args", "youtube:player_client=tv,web_safari"])

    def test_probe_pega_a_maior_altura_ate_1080(self):
        chamadas = []

        def run(cmd, *a, **k):
            chamadas.append(cmd)
            return True, "aviso qualquer\n" + formatos(144, 360, 720, 1080, 1440, 2160, audio=True), ""
        with mock.patch.object(g, "run_cmd", run), mock.patch.object(g, "ytdlp_js_args", lambda: ["--js-runtimes", "node"]):
            self.assertEqual(g.probe_youtube_height(self.URL, "tv"), 1080)           # ignora 1440/2160 e o áudio
        cmd = chamadas[0]
        self.assertIn("--skip-download", cmd)
        self.assertIn("youtube:player_client=tv", cmd)
        self.assertIn("node", cmd)
        self.assertEqual(cmd[-1], self.URL)

    def test_probe_falha_devolve_zero(self):
        for retorno in ((False, "", "erro"), (True, "isto nao e json", ""), (True, "{}", ""), (True, "[1,2]", ""),
                        (True, json.dumps({"formats": [{"vcodec": "none", "height": 720}, {"vcodec": "avc1"}]}), "")):
            with mock.patch.object(g, "run_cmd", lambda *a, **k: retorno):
                self.assertEqual(g.probe_youtube_height(self.URL, None), 0, retorno)

        def explode(*a, **k):
            raise RuntimeError("x")
        with mock.patch.object(g, "run_cmd", explode):
            self.assertEqual(g.probe_youtube_height(self.URL, None), 0)

    def escolher(self, por_cliente):
        testados = []

        def probe(url, cliente):
            testados.append(cliente)
            return por_cliente.get(cliente, 0)
        import contextlib
        import io
        with mock.patch.object(g, "probe_youtube_height", probe), contextlib.redirect_stdout(io.StringIO()) as saida:
            resultado = g.choose_youtube_client(self.URL)
        return resultado, testados, saida.getvalue()

    def test_para_no_primeiro_que_chega_a_1080(self):
        (cliente, altura), testados, texto = self.escolher({None: 1080})
        self.assertEqual((cliente, altura, testados), (None, 1080, [None]))
        self.assertIn("até 1080p", texto)

    def test_o_padrao_vem_em_360_e_outro_cliente_vence(self):
        (cliente, altura), testados, texto = self.escolher({None: 360, "tv,web_safari": 1080, "web": 720})
        self.assertEqual((cliente, altura), ("tv,web_safari", 1080))
        self.assertEqual(testados, [None, "tv,web_safari"])               # parou ao achar 1080p
        self.assertIn("cliente padrão do yt-dlp: até 360p", texto)

    def test_nenhum_chega_a_1080_fica_com_o_melhor(self):
        (cliente, altura), testados, _ = self.escolher({None: 360, "mweb": 720, "web": 480})
        self.assertEqual((cliente, altura), ("mweb", 720))
        self.assertEqual(testados, g.YT_CLIENT_LADDER)                    # testou todos

    def test_nenhum_responde_cai_no_padrao(self):
        (cliente, altura), _, texto = self.escolher({})
        self.assertEqual((cliente, altura), (None, 0))
        self.assertIn("do jeito padrão", texto)

    def run_download(self, cliente_escolhido, falhas=0):
        cmds = []

        def run(cmd, *a, **k):
            cmds.append(cmd)
            if "-o" in cmd and str(cmd[cmd.index("-o") + 1]).endswith("_video.mp4") and len([c for c in cmds if "-f" in c and "bv*" in " ".join(map(str, c))]) > falhas:
                Path(cmd[cmd.index("-o") + 1]).write_bytes(b"V")
            return True, "", ""
        import contextlib
        import io
        with mock.patch.object(g, "run_cmd", run), mock.patch.object(g, "choose_youtube_client", lambda url: (cliente_escolhido, 1080)), \
                mock.patch.object(g, "get_video_dimensions", lambda p: (1920, 1080)), mock.patch.object(g, "pick_subtitle_file", lambda *a, **k: None), \
                mock.patch.object(g, "ytdlp_js_args", lambda: []), contextlib.redirect_stdout(io.StringIO()):
            resultado = g.download_video("https://www.youtube.com/watch?v=abcdefghijk", "abc")
        return resultado, [c for c in cmds if "bv*[height<=1080]+ba/b[height<=1080]" in c]

    def test_download_usa_o_cliente_escolhido(self):
        (video, _), tentativas = self.run_download("tv,web_safari")
        self.assertIsNotNone(video)
        self.assertIn("youtube:player_client=tv,web_safari", tentativas[0])

    def test_download_com_o_padrao_nao_passa_extractor_args(self):
        _, tentativas = self.run_download(None)
        self.assertNotIn("--extractor-args", tentativas[0])               # nada de android,web forçado

    def test_falhas_caem_para_web_e_depois_para_o_modo_antigo(self):
        _, tentativas = self.run_download(None, falhas=2)
        clientes = [t[t.index("--extractor-args") + 1] if "--extractor-args" in t else None for t in tentativas]
        self.assertEqual(clientes, [None, "youtube:player_client=web", "youtube:player_client=android,web"])


class TestRealceDaCamera(BaseScript):
    def comando(self, ampliacao):
        geo = g.custom_geometry(1920, 1080, g.normalize_saved_layout(SALVO))
        geo["ampliacao"] = ampliacao
        cmd = g.build_cam_cmd(self.dir / "in.mp4", self.dir / "out.mp4", None, self.dir / "faixa.png", geo, 30.0)
        return cmd[cmd.index("-filter_complex") + 1]

    def test_camera_muito_ampliada_leva_realce(self):
        grafo = self.comando(2.0)
        self.assertIn(g.CAM_SHARPEN, grafo)
        cam = grafo.split(";[a]")[1].split("[cam]")[0]
        self.assertIn(g.CAM_SHARPEN, cam)                                  # só na câmera
        game = grafo.split(";[b]")[1].split("[game]")[0]
        self.assertNotIn(g.CAM_SHARPEN, game)

    def test_pouca_ampliacao_nao_leva(self):
        self.assertNotIn(g.CAM_SHARPEN, self.comando(1.0))
        self.assertNotIn(g.CAM_SHARPEN, self.comando(g.CAM_SHARPEN_ABOVE))

    def test_saida_continua_em_1080x1920(self):
        grafo = self.comando(2.0)
        self.assertIn("crop=1080:640", grafo)                              # bloco da câmera: 1080 de largura
        geo = g.custom_geometry(1920, 1080, g.normalize_saved_layout(SALVO))
        self.assertEqual(geo["cam_h"] + geo["band_h"] + geo["game_h"], 1920)

if __name__ == "__main__":
    unittest.main()

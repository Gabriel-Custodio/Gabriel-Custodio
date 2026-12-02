"""Recriar vídeo (só de canais AUTORIZADOS): partes puras (recriar.py), a conferência da lista, o motor do gerar_cortes.py,
o comando de montagem com a voz e as rotas do servidor.

Sem ffmpeg, Groq, edge-tts nem rede: tudo isso é função falsa.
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
sys.path.insert(0, str(RAIZ / "app"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import canais  # noqa: E402
import gerar_cortes as g  # noqa: E402
import longos  # noqa: E402
import recriar  # noqa: E402
from test_servidor import Base, URL_OK  # noqa: E402


class TestTextoDaNarracao(unittest.TestCase):
    def test_limite_de_palavras_segue_a_duracao(self):
        self.assertEqual(recriar.limite_palavras(40), int((40 - 0.6) * recriar.PALAVRAS_POR_SEGUNDO))
        self.assertEqual(recriar.limite_palavras(1), recriar.PALAVRAS_MIN)

    def test_cortar_texto_termina_em_frase_inteira(self):
        texto = "Primeira frase curta. Segunda frase um pouco maior aqui. Terceira frase que sobra"
        self.assertEqual(recriar.cortar_texto(texto, 100), texto)
        self.assertEqual(recriar.cortar_texto(texto, 9), "Primeira frase curta. Segunda frase um pouco maior aqui.")   # cabe até o ponto
        self.assertEqual(recriar.cortar_texto(texto, 7), "Primeira frase curta. Segunda frase um pouco.")       # corta e fecha com ponto
        self.assertEqual(recriar.cortar_texto(texto, 3), "Primeira frase curta.")
        self.assertEqual(recriar.cortar_texto("uma frase sem ponto nenhum que continua e continua", 4), "uma frase sem ponto.")

    def test_prompt_traz_cenas_limites_e_regras(self):
        cenas = [{"n": 1, "duracao": 40, "capitulo": "Tudo começa", "descricao": "O jogador entra na caverna", "fala": "oi gente"},
                 {"n": 2, "duracao": 20, "capitulo": None, "descricao": "", "fala": ""}]
        p = recriar.montar_prompt(cenas, "A caçada", "Alan", "Título X")
        self.assertIn("[CENA 1] 40s · no máximo 90 palavras · capítulo: Tudo começa", p)
        self.assertIn("O QUE SE VÊ: O jogador entra na caverna", p)
        self.assertIn("FALA ORIGINAL: oi gente", p)
        self.assertIn("[CENA 2] 20s", p)
        self.assertIn("(não foi possível descrever as imagens)", p)
        self.assertIn("(sem fala)", p)
        self.assertIn("vídeo de Alan", p)
        self.assertIn("ASSUNTO DA HISTÓRIA: A caçada", p)
        self.assertIn("O áudio original será REMOVIDO", p)
        self.assertIn("NÃO invente nada", p)
        self.assertIn("não copie frases inteiras", p.lower())
        self.assertNotIn("None", p)

    def test_interpretar_limpa_e_limita(self):
        cenas = [{"n": 1, "duracao": 10, "capitulo": "Cap"}, {"n": 2, "duracao": 10, "capitulo": "Capítulo dois"},
                 {"n": 3, "duracao": 10, "capitulo": ""}]
        longo = " ".join(["palavra"] * 60)
        r = recriar.interpretar({"cenas": [{"n": 1, "texto": '**"Ele   entra** na caverna."'}, {"n": "3", "texto": longo},
                                           {"n": 9, "texto": "fora"}, "x"]}, cenas)
        self.assertEqual(r[1], "Ele entra na caverna.")
        self.assertLessEqual(len(r[3].split()), recriar.limite_palavras(10))
        self.assertEqual(r[2], "Capítulo dois")                       # a IA não escreveu: usa o capítulo
        self.assertEqual(len(r), 3)

    def test_interpretar_resposta_ruim(self):
        cenas = [{"n": 1, "duracao": 10, "capitulo": "Capítulo um"}]
        for ruim in (None, [], "x", {}, {"cenas": "x"}, {"cenas": []}, {"cenas": [{"n": 7, "texto": "outra cena"}]}):
            self.assertIsNone(recriar.interpretar(ruim, cenas), ruim)


class TestEncaixeNoTempo(unittest.TestCase):
    def test_cabe_nada_muda(self):
        self.assertEqual(recriar.ajustar(10, 5), {"estica": 1.0, "tempo_audio": 1.0, "cortar": False})
        self.assertEqual(recriar.ajustar(10, 9.4)["estica"], 1.0)

    def test_um_pouco_maior_estica_a_cena(self):
        r = recriar.ajustar(10, 11)
        self.assertEqual((r["tempo_audio"], r["cortar"]), (1.0, False))
        self.assertAlmostEqual(r["estica"], 1.16, places=2)

    def test_muito_maior_estica_no_maximo_e_acelera_a_voz(self):
        r = recriar.ajustar(10, 14)
        self.assertEqual((r["estica"], r["cortar"]), (recriar.ESTICA_MAX, False))
        self.assertGreater(r["tempo_audio"], 1.0)
        self.assertLessEqual(r["tempo_audio"], recriar.TEMPO_AUDIO_MAX)

    def test_impossivel_pede_para_encurtar(self):
        r = recriar.ajustar(10, 20)
        self.assertTrue(r["cortar"])
        self.assertEqual((r["estica"], r["tempo_audio"]), (recriar.ESTICA_MAX, recriar.TEMPO_AUDIO_MAX))
        fracao = recriar.fracao_que_cabe(10, 20)
        self.assertLess(fracao, 0.7)
        # depois de encurtar para essa fração, o ajuste não pede mais para cortar
        self.assertFalse(recriar.ajustar(10, 20 * fracao)["cortar"])

    def test_encurtar_mantem_o_minimo_de_palavras(self):
        texto = " ".join(f"p{i}" for i in range(40)) + "."
        curto = recriar.encurtar(texto, 0.5)
        self.assertLessEqual(len(curto.split()), 20)
        self.assertGreaterEqual(len(recriar.encurtar("a b c d e f g h", 0.01).split()), 1)


class TestLegendaDaNarracao(unittest.TestCase):
    def test_palavras_dos_eventos_do_edge_tts(self):
        eventos = [{"type": "WordBoundary", "text": t, "offset": i * 0.4, "duration": 0.3} for i, t in enumerate(["Ele", "entra", "agora."])]
        eventos.append({"type": "SentenceBoundary", "text": "Ele entra agora.", "offset": 0, "duration": 1.2})
        palavras = recriar.palavras_com_tempo("Ele entra agora.", eventos, 1.2)
        self.assertEqual([w["word"] for w in palavras], ["Ele", "entra", "agora."])
        self.assertEqual((palavras[1]["start"], palavras[1]["end"]), (0.4, 0.7))

    def test_sem_eventos_distribui_pelo_tamanho_das_palavras(self):
        palavras = recriar.palavras_com_tempo("um dois tres", [], 3.0)
        self.assertEqual(len(palavras), 3)
        self.assertEqual(palavras[0]["start"], 0.0)
        self.assertAlmostEqual(palavras[-1]["end"], 3.0, places=2)
        self.assertEqual(recriar.palavras_com_tempo("", [], 3.0), [])

    def test_segmentos_na_linha_do_tempo_com_atraso_e_velocidade(self):
        palavras = [{"word": "a", "start": 0.0, "end": 0.5}, {"word": "b.", "start": 0.5, "end": 1.0},
                    {"word": "c", "start": 1.0, "end": 2.0}]
        segs = recriar.segmentos_da_narracao(palavras, 100.0, 1.0)
        self.assertEqual([s["text"] for s in segs], ["a b.", "c"])             # quebra no fim de frase
        self.assertEqual((segs[0]["start"], segs[0]["end"]), (100.25, 101.25))
        self.assertEqual(segs[1]["words"][0], {"word": "c", "start": 101.25, "end": 102.25})
        rapido = recriar.segmentos_da_narracao(palavras, 100.0, 2.0)
        self.assertEqual(rapido[1]["end"], 101.25)                              # voz 2x mais rápida: termina na metade

    def test_linha_de_legenda_tem_no_maximo_dez_palavras(self):
        palavras = [{"word": f"w{i}", "start": i * 0.3, "end": i * 0.3 + 0.2} for i in range(25)]
        segs = recriar.segmentos_da_narracao(palavras, 0)
        self.assertEqual([len(s["text"].split()) for s in segs], [10, 10, 5])


class TestComandoNarrado(unittest.TestCase):
    def test_troca_o_audio_pela_voz_com_atraso_e_aceleracao(self):
        cmd = longos.montagem.comando_momento_narrado("ffmpeg", "v.mp4", 100, 40, "voz.mp3", "o.mp4", estica=1.3, tempo_audio=1.129)
        texto = " ".join(cmd)
        self.assertIn("-i v.mp4 -i voz.mp3", texto)
        self.assertLess(cmd.index("-ss"), cmd.index("-i"))
        self.assertIn("setpts=1.3000*PTS", texto)
        self.assertIn("atempo=1.1290", texto)
        self.assertIn("adelay=250|250", texto)
        self.assertIn("-map [v] -map [a]", texto)
        self.assertEqual(cmd[cmd.index("-t", cmd.index("-map")) + 1], "52.000")      # a cena dura 40 x 1,3
        self.assertNotIn("-af", cmd)
        self.assertNotIn("0:a", texto)                                               # o som original não entra

    def test_sem_ajuste_nao_mexe_na_imagem_nem_na_voz(self):
        texto = " ".join(longos.montagem.comando_momento_narrado("ffmpeg", "v.mp4", 0, 30, "voz.mp3", "o.mp4"))
        self.assertNotIn("setpts", texto)
        self.assertNotIn("atempo", texto)

    def test_montar_bruto_usa_o_comando_narrado_so_nas_cenas_com_voz(self):
        comandos = []

        def executar(cmd, timeout):
            comandos.append(cmd)
            Path(cmd[-1]).write_bytes(b"x" * 2048)
            return True, "", ""
        escolhidos = [{"start": 10.0, "end": 50.0, "score": 8, "capitulo": "Um",
                       "narracao": {"arquivo": "voz1.mp3", "texto": "Texto um.", "estica": 1.2, "tempo_audio": 1.0}},
                      {"start": 200.0, "end": 240.0, "score": 8}]
        with tempfile.TemporaryDirectory() as tmp:
            r = longos.montar_bruto("v.mp4", escolhidos, Path(tmp) / "o" / "v.mp4", Path(tmp) / "t", "ffmpeg", executar,
                                    lambda p: 48.0, log=lambda *a: None)
        self.assertIn("voz1.mp3", comandos[0])
        self.assertNotIn("-filter_complex", comandos[1])                             # sem narração: o comando de sempre
        self.assertEqual(r["momentos"][0]["narracao"], "Texto um.")
        self.assertTrue(r["momentos"][0]["narrado"])
        self.assertNotIn("narrado", r["momentos"][1])


def info_youtube(handle="@alan", canal="Alan", cid="UC" + "a" * 22):
    return {"extractor_key": "Youtube", "uploader_id": handle, "channel_id": cid, "channel": canal, "title": "Vídeo X", "duration": 1800,
            "uploader_url": f"https://www.youtube.com/{handle}", "webpage_url": "https://www.youtube.com/watch?v=abc"}


class TestAutorizacaoDoVideo(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.reg = canais.RegistroCanais(Path(self.tmp.name) / "c.json")

    def test_canal_da_lista_e_permitido_pelo_handle_ou_pelo_id(self):
        self.reg.salvar({"canal": "https://www.youtube.com/@alan", "nome": "Alan"})
        r = self.reg.verificar_video(info_youtube())
        self.assertTrue(r["permitido"])
        self.assertEqual((r["canal_info"]["id"], r["canal_info"]["situacao"]), ("youtube:@alan", "ativo"))
        reg2 = canais.RegistroCanais(Path(self.tmp.name) / "c2.json")
        reg2.salvar({"canal": "https://www.youtube.com/channel/UC" + "a" * 22})
        self.assertTrue(reg2.verificar_video(info_youtube(handle="@nome_novo"))["permitido"])         # só o ID casa

    def test_twitch_vod(self):
        self.reg.salvar({"canal": "https://www.twitch.tv/alanzoka"})
        info = {"extractor_key": "TwitchVod", "uploader_id": "alanzoka", "uploader": "Alanzoka"}
        self.assertTrue(self.reg.verificar_video(info)["permitido"])

    def test_canal_fora_da_lista_e_bloqueado_e_sugerido(self):
        self.reg.salvar({"canal": "https://www.youtube.com/@alan"})
        r = self.reg.verificar_video(info_youtube(handle="@outro", canal="Outro", cid="UC" + "b" * 22))
        self.assertFalse(r["permitido"])
        self.assertEqual(r["sugerido"], {"plataforma": "youtube", "canal": "@outro", "nome": "Outro", "url": "https://www.youtube.com/@outro"})
        self.assertIn("não está na lista de canais autorizados", r["motivo"])

    def test_nome_de_exibicao_nao_vale_no_youtube(self):
        self.reg.salvar({"canal": "https://www.youtube.com/@alan"})
        falso = info_youtube(handle="@golpista", canal="alan", cid="UC" + "c" * 22)            # o nome é copiado, o canal não
        self.assertFalse(self.reg.verificar_video(falso)["permitido"])

    def test_suspenso_e_bloqueado(self):
        self.reg.salvar({"canal": "https://www.youtube.com/@alan"})
        self.reg.definir_ativo("youtube:@alan", False)
        r = self.reg.verificar_video(info_youtube())
        self.assertFalse(r["permitido"])
        self.assertIn("suspenso", r["motivo"])

    def test_sem_dados_ou_lista_ilegivel_e_bloqueado(self):
        for info in (None, {}, {"extractor_key": "Vimeo", "uploader_id": "x"}, {"extractor_key": "Youtube"}):
            self.assertFalse(self.reg.verificar_video(info)["permitido"], info)
        (Path(self.tmp.name) / "c.json").write_text("{ não é json", encoding="utf-8")
        self.assertFalse(self.reg.verificar_video(info_youtube())["permitido"])

    def test_a_lista_do_monitor_e_a_mesma(self):
        self.reg.salvar({"canal": "https://www.twitch.tv/alanzoka"})
        self.assertTrue(self.reg.verificar("https://www.twitch.tv/alanzoka")["permitido"])


class TestMotor(unittest.TestCase):
    """recriar_video com tudo falso: confere a ORDEM (autorização antes de baixar), a narração e a renderização final."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.longos_dir, self.temp = base / "videos_longos", base / "temp"
        self.temp.mkdir()
        self.reg = canais.RegistroCanais(base / "canais.json")
        self.reg.salvar({"canal": "https://www.youtube.com/@alan", "nome": "Alan"})
        self.chamadas = []
        self.gravado = {}
        for alvo, valor in (("TEMP_DIR", self.temp),):
            patcher = mock.patch.object(g, alvo, valor)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = mock.patch.object(longos, "PASTA", str(self.longos_dir))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.cenas = [{"start": 100.0, "end": 140.0, "duration": 40.0, "score": 8.0, "capitulo": "Tudo começa"},
                      {"start": 400.0, "end": 440.0, "duration": 40.0, "score": 7.5, "capitulo": "Mas aí falha"}]
        self.resumo = {"viavel": True, "historia": {"tema": "A caçada", "titulo": "A caçada ao chefe", "ia": 2, "completados": 0, "cenas_juntas": 0}}

    def patches(self, info=None, **sobrescritas):
        info = info if info is not None else info_youtube()

        def baixar(url, prefixo):
            self.chamadas.append("baixar")
            return Path(self.temp / "v.mp4"), None

        def gravar(video, escolhidos, resumo, segs, alvo, **kw):
            self.chamadas.append("gravar")
            montado = {"momentos": [{"inicio_video": c["start"], "fim_video": c["end"], "inicio": i * 42.0, "fim": i * 42.0 + 42.0,
                                     "duracao": 42.0} for i, c in enumerate(escolhidos)], "duracao_s": 42.0 * len(escolhidos)}
            self.gravado = {"escolhidos": escolhidos, "extra": kw["extra_fn"](montado), "titulo": kw.get("streamer")}
            (self.longos_dir).mkdir(exist_ok=True)
            return self.longos_dir / "VideoLongo_X.json"

        def falar(texto, destino):
            Path(destino).write_bytes(b"mp3")
            palavras = texto.split()
            return True, 5.0, [{"type": "WordBoundary", "text": w, "offset": i * 0.3, "duration": 0.25} for i, w in enumerate(palavras)]

        def renderizar(nome):
            self.chamadas.append(("renderizar", nome))
            return True

        def descrever(video, cenas, chave):
            for c in cenas:
                c["descricao"] = "O jogador luta"
        resposta = json.dumps({"cenas": [{"n": 1, "texto": "Ele entra na caverna escura."}, {"n": 2, "texto": "Mas tudo dá errado."}]})
        base = {
            "fetch_video_info": lambda url: info, "registro_de_canais": lambda: self.reg, "get_groq_key": lambda: "chave",
            "load_env_file": lambda *a, **k: None, "ensure_dirs": lambda: None, "download_video": baixar,
            "get_video_duration": lambda p: 1800.0, "load_subtitles_with_fallback": lambda *a, **k: ([{"start": 100, "end": 140, "text": "fala"}], "x", {}),
            "build_gameplay_candidates": lambda *a, **k: [object()], "score_bands": lambda *a, **k: [dict(c) for c in self.cenas],
            "assistir_candidatos": lambda v, c, k, lim, **kw: c,
            "_escolher_longo": lambda cands, minutos, **kw: ([dict(c) for c in self.cenas], self.resumo),
            "descrever_cenas": descrever, "falar_cena": falar,
            "groq_chat_with_fallback": lambda *a, **k: resposta, "_gravar_longo": gravar, "render_edit_longo": renderizar,
        }
        base.update(sobrescritas)
        for nome, falso in base.items():
            patcher = mock.patch.object(g, nome, side_effect=falso if callable(falso) else None, return_value=None if callable(falso) else falso)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_canal_fora_da_lista_e_bloqueado_antes_de_baixar_qualquer_coisa(self):
        self.patches(info=info_youtube(handle="@outro", canal="Outro", cid="UC" + "b" * 22))
        self.assertFalse(g.recriar_video("https://www.youtube.com/watch?v=x", 8))
        self.assertEqual(self.chamadas, [])                                   # nem baixou, nem gravou
        self.assertFalse((self.temp / "v.mp4").exists())

    def test_sem_dados_do_video_e_bloqueado(self):
        self.patches(info={})
        with mock.patch.object(g, "fetch_video_info", return_value={}):
            self.assertFalse(g.recriar_video("https://www.youtube.com/watch?v=x", 8))
        self.assertEqual(self.chamadas, [])

    def test_canal_suspenso_e_bloqueado(self):
        self.reg.definir_ativo("youtube:@alan", False)
        self.patches()
        self.assertFalse(g.recriar_video("https://www.youtube.com/watch?v=x", 8))
        self.assertEqual(self.chamadas, [])

    def test_sem_chave_do_groq_nao_baixa(self):
        self.patches(get_groq_key=None)
        with mock.patch.object(g, "get_groq_key", return_value=None):
            self.assertFalse(g.recriar_video("https://www.youtube.com/watch?v=x", 8))
        self.assertEqual(self.chamadas, [])

    def test_caminho_feliz_autoriza_baixa_narra_grava_e_renderiza(self):
        self.patches()
        self.assertTrue(g.recriar_video("https://www.youtube.com/watch?v=x&t=5", 8))
        self.assertEqual(self.chamadas[0], "baixar")                          # a conferência já passou
        self.assertEqual(self.chamadas[1:], ["gravar", ("renderizar", "VideoLongo_X.mp4")])
        cenas = self.gravado["escolhidos"]
        self.assertEqual([c["narracao"]["texto"] for c in cenas], ["Ele entra na caverna escura.", "Mas tudo dá errado."])
        self.assertTrue(all(c["narracao"]["estica"] == 1.0 for c in cenas))   # 5 s de voz cabem em 40 s
        self.assertEqual(cenas[0]["descricao"], "O jogador luta")
        extra = self.gravado["extra"]
        self.assertEqual(extra["titulo"], "A caçada ao chefe")
        self.assertEqual(extra["transcricao"], "Ele entra na caverna escura. Mas tudo dá errado.")
        self.assertEqual(extra["recriado"]["canal"], "youtube:@alan")
        self.assertTrue(extra["recriado"]["espelhado"])
        self.assertIn("autorizado", extra["recriado"]["autorizacao"])
        legenda = extra["legenda_segmentos"]
        self.assertEqual(legenda[0]["start"], 0.25)                           # a voz entra 0,25 s depois do começo da cena
        self.assertEqual(legenda[1]["start"], 42.25)                          # e a segunda cena começa onde a primeira termina
        self.assertEqual(legenda[0]["text"], "Ele entra na caverna escura.")
        opcoes = json.loads((self.longos_dir / g.EDICOES_DIR_NAME / "VideoLongo_X.json").read_text(encoding="utf-8"))
        self.assertEqual(opcoes, g.RECRIAR_OPCOES_FINAIS)
        self.assertTrue(opcoes["espelhar"] and opcoes["legenda"] and not opcoes["resumo"])

    def test_falha_na_renderizacao_final_mantem_o_bruto(self):
        self.patches(render_edit_longo=lambda nome: False)
        self.assertTrue(g.recriar_video("https://www.youtube.com/watch?v=x", 8))

    def test_ia_sem_narracao_nao_gera(self):
        self.patches(groq_chat_with_fallback=lambda *a, **k: "sem json")
        self.assertFalse(g.recriar_video("https://www.youtube.com/watch?v=x", 8))
        self.assertNotIn("gravar", self.chamadas)

    def test_video_curto_demais_nao_gera(self):
        self.patches(get_video_duration=lambda p: 60.0)
        self.assertFalse(g.recriar_video("https://www.youtube.com/watch?v=x", 8))

    def test_o_motor_confere_a_lista_antes_de_qualquer_download(self):
        codigo = (RAIZ / "gerar_cortes.py").read_text(encoding="utf-8")
        corpo = codigo[codigo.index("def recriar_video"):codigo.index("def clip_file_title")]
        self.assertLess(corpo.index("verificar_video_autorizado(url)"), corpo.index("download_video("))
        self.assertIn("BLOQUEADO", corpo)


class TestNarrarCenas(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        patcher = mock.patch.object(g, "TEMP_DIR", Path(self.tmp.name))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.falas = []

    def falar(self, duracoes):
        def f(texto, destino):
            self.falas.append(texto)
            Path(destino).write_bytes(b"mp3")
            return duracoes[min(len(self.falas) - 1, len(duracoes) - 1)] is not None, duracoes[min(len(self.falas) - 1, len(duracoes) - 1)] or 0, []
        return f

    def cena(self, n, dur=10.0):
        return {"n": n, "duration": dur, "start": n * 100.0, "end": n * 100.0 + dur}

    def test_voz_que_cabe_nao_mexe_na_cena(self):
        with mock.patch.object(g, "falar_cena", self.falar([5.0])):
            r = g.narrar_cenas([self.cena(1)], {1: "Texto curto da cena."})
        self.assertEqual((r[0]["narracao"]["estica"], r[0]["narracao"]["tempo_audio"]), (1.0, 1.0))
        self.assertTrue(r[0]["_palavras"])

    def test_voz_um_pouco_maior_estica_a_cena(self):
        with mock.patch.object(g, "falar_cena", self.falar([11.0])):
            r = g.narrar_cenas([self.cena(1)], {1: "Texto da cena."})
        self.assertGreater(r[0]["narracao"]["estica"], 1.0)
        self.assertEqual(len(self.falas), 1)

    def test_voz_impossivel_encurta_o_texto_e_fala_de_novo(self):
        texto = " ".join(f"palavra{i}" for i in range(60)) + "."
        with mock.patch.object(g, "falar_cena", self.falar([20.0, 9.0])):
            r = g.narrar_cenas([self.cena(1)], {1: texto})
        self.assertEqual(len(self.falas), 2)
        self.assertLess(len(self.falas[1].split()), len(texto.split()))
        self.assertEqual(r[0]["narracao"]["texto"], self.falas[1])            # vale o texto curto, que coube
        self.assertEqual(r[0]["narracao"]["estica"], 1.0)

    def test_cena_sem_texto_ou_sem_voz_fica_de_fora(self):
        with mock.patch.object(g, "falar_cena", self.falar([5.0, None, 5.0])):
            r = g.narrar_cenas([self.cena(1), self.cena(2), self.cena(3)], {1: "Um texto.", 2: "Outro texto.", 4: "x"})
        self.assertEqual([c["n"] for c in r], [1])                            # 2 sem voz; 3 sem texto


class TestVerificarCLI(unittest.TestCase):
    def test_verificar_video_autorizado_devolve_o_resultado_e_os_dados(self):
        with tempfile.TemporaryDirectory() as tmp:
            reg = canais.RegistroCanais(Path(tmp) / "c.json")
            reg.salvar({"canal": "https://www.youtube.com/@alan"})
            with mock.patch.object(g, "fetch_video_info", return_value=info_youtube()), mock.patch.object(g, "registro_de_canais", return_value=reg):
                r, info = g.verificar_video_autorizado("https://www.youtube.com/watch?v=abc")
        self.assertTrue(r["permitido"])
        self.assertEqual((r["titulo"], r["duracao_s"]), ("Vídeo X", 1800.0))
        self.assertEqual(info["title"], "Vídeo X")

    def test_sem_dados_do_video(self):
        with mock.patch.object(g, "fetch_video_info", return_value={}):
            r, info = g.verificar_video_autorizado("https://www.youtube.com/watch?v=abc")
        self.assertFalse(r["permitido"])
        self.assertIn("restrição de idade", r["motivo"])

    def test_as_flags_existem_e_a_marca_bate_com_a_do_servidor(self):
        codigo = (RAIZ / "gerar_cortes.py").read_text(encoding="utf-8")
        self.assertIn('"--recriar"', codigo)
        self.assertIn('"--verificar-video"', codigo)
        self.assertEqual(g.MARCA_VERIFICACAO, "FC_VERIFICACAO=")
        self.assertIn("FC_VERIFICACAO=", (RAIZ / "app" / "servidor.py").read_text(encoding="utf-8"))


GERAR_VERIFICA = r'''
import json, sys
print("ARGS:", sys.argv[1:], flush=True)
if "--verificar-video" in sys.argv:
    print("ruído antes", flush=True)
    print("FC_VERIFICACAO=" + json.dumps({"permitido": False, "motivo": "teste", "sugerido": {"plataforma": "youtube", "canal": "@x", "nome": "X", "url": "https://www.youtube.com/@x"}}), flush=True)
'''


class TestRotas(Base):
    def setUp(self):
        super().setUp()
        (self.raiz / "gerar_cortes.py").write_text(GERAR_VERIFICA, encoding="utf-8")

    def test_estado_informa_o_recurso(self):
        self.assertIn("recriar", self.json("GET", "/api/estado")[1]["recursos"])

    def test_verificar_devolve_o_que_o_motor_diz(self):
        status, r = self.json("POST", "/api/recriar/verificar", {"url": URL_OK})
        self.assertEqual(status, 200)
        self.assertFalse(r["permitido"])
        self.assertEqual(r["sugerido"]["canal"], "@x")

    def test_verificar_recusa_link_ruim(self):
        for url in ("", "ftp://x", "-x", None, "javascript:alert(1)"):
            status, r = self.json("POST", "/api/recriar/verificar", {"url": url})
            self.assertEqual(status, 400, url)

    def test_verificar_sem_marca_na_saida_da_erro(self):
        (self.raiz / "gerar_cortes.py").write_text("print('nada')", encoding="utf-8")
        status, r = self.json("POST", "/api/recriar/verificar", {"url": URL_OK})
        self.assertEqual(status, 400)
        self.assertIn("Não consegui conferir", r["erro"])

    def test_recriar_monta_o_comando_e_roda_o_motor(self):
        status, r = self.json("POST", "/api/recriar", {"url": URL_OK, "minutos": 6})
        self.assertEqual(status, 201)
        self.assertEqual(r["job"]["parametros"], {"modo": "recriar", "url": URL_OK, "video_longo": 6})
        fim = self.esperar_fim()
        texto = "\n".join(fim["linhas"]) if isinstance(fim.get("linhas"), list) else str(fim)
        self.assertIn(f"ARGS: ['{URL_OK}', '--recriar', '--video-longo', '6']", texto)

    def test_recriar_valida_os_dados(self):
        for corpo in ({"url": URL_OK}, {"url": URL_OK, "minutos": 3}, {"url": URL_OK, "minutos": 13}, {"url": URL_OK, "minutos": "8"},
                      {"url": URL_OK, "minutos": True}, {"url": "x", "minutos": 8}, {"url": "-rf http://x", "minutos": 8}):
            self.assertEqual(self.json("POST", "/api/recriar", corpo)[0], 400, corpo)

    def test_rotas_exigem_o_cookie_e_o_cabecalho(self):
        for caminho in ("/api/recriar", "/api/recriar/verificar"):
            self.assertEqual(self.req("POST", caminho, {"url": URL_OK, "minutos": 8}, cookie=False).status, 403)
            self.assertEqual(self.req("POST", caminho, {"url": URL_OK, "minutos": 8}, csrf=False).status, 403)

    def test_o_popup_usa_as_mesmas_rotas_da_lista_do_monitor(self):
        status, r = self.json("POST", "/api/canais", {"canal": "https://www.youtube.com/@alan", "nome": "Alan"})
        self.assertEqual(status, 201)
        self.assertEqual([c["id"] for c in self.json("GET", "/api/canais")[1]["canais"]], ["youtube:@alan"])
        self.assertEqual(self.json("POST", "/api/canais/apagar", {"id": "youtube:@alan"})[0], 200)
        self.assertEqual(self.json("GET", "/api/canais")[1]["canais"], [])


class TestTela(unittest.TestCase):
    def setUp(self):
        self.html = (RAIZ / "app" / "static" / "index.html").read_text(encoding="utf-8")
        self.js = (RAIZ / "app" / "static" / "recriar.js").read_text(encoding="utf-8")

    def test_aba_painel_e_popup_existem(self):
        for trecho in ('id="aba-recriar"', 'aria-controls="painel-recriar"', 'id="painel-recriar"', 'id="dlg-canais"',
                       'id="rc-canais-abrir"', 'id="dc-form"', 'id="dc-lista"', 'id="rc-verificar"', 'id="rc-iniciar" disabled'):
            self.assertIn(trecho, self.html)
        self.assertIn('<script src="/static/recriar.js"></script>', self.html)

    def test_a_caixa_abre_o_popup_e_o_popup_adiciona_e_remove(self):
        self.assertIn('$("rc-canais-abrir").addEventListener("click", () => rcAbrirPopup(null))', self.js)
        self.assertIn("showModal()", self.js)
        self.assertIn('post("/api/canais/apagar"', self.js)
        self.assertIn('post("/api/canais", corpo)', self.js)
        self.assertIn("confirm(", self.js)                                    # remover pede confirmação

    def test_so_inicia_com_canal_autorizado_e_texto_entra_como_texto(self):
        self.assertIn("!RC.verificado.permitido", self.js)
        self.assertIn("RC.urlVerificada !== url", self.js)
        self.assertNotIn("innerHTML", self.js)

    def test_o_servidor_antigo_e_avisado(self):
        app = (RAIZ / "app" / "static" / "app.js").read_text(encoding="utf-8")
        self.assertIn('estado.recursos.includes("recriar")', app)
        self.assertIn('typeof carregarRecriar === "function"', app)

    def test_limite_de_20_nos_textos_da_tela_do_monitor(self):
        self.assertIn("no máximo <strong>20</strong>", self.html)
        self.assertIn("2 lives ao mesmo tempo", self.html)
        self.assertIn("maximo: 20", (RAIZ / "app" / "static" / "lives.js").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()

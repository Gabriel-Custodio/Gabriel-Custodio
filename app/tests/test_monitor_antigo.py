"""O monitor de lives ANTIGO (monitor_lives.py, opção 5 do iniciar.bat) também só assiste a canal AUTORIZADO.

Sem ffmpeg, yt-dlp, Groq nem rede: a conferência e o resto são funções falsas.
Rodar na pasta do projeto:  python -m unittest discover -s app/tests -v
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

RAIZ = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(RAIZ))
sys.path.insert(0, str(RAIZ / "app"))
import canais  # noqa: E402
import monitor_lives as ml  # noqa: E402


def info_twitch(login):
    return {"extractor_key": "Twitch", "webpage_url": f"https://www.twitch.tv/{login}", "uploader_id": login, "uploader": login}


class TestLiveAutorizada(unittest.TestCase):
    def test_permitida(self):
        ok, motivo = ml.live_autorizada("https://www.twitch.tv/gaules", verificar=lambda u: ({"permitido": True, "motivo": "Canal autorizado."}, {}))
        self.assertTrue(ok)
        self.assertEqual(motivo, "Canal autorizado.")

    def test_fora_da_lista_bloqueia_com_motivo(self):
        ok, motivo = ml.live_autorizada("u", verificar=lambda u: ({"permitido": False, "motivo": "não está na lista"}, {}))
        self.assertFalse(ok)
        self.assertIn("não está na lista", motivo)

    def test_erro_na_conferencia_conta_como_nao(self):
        def quebra(url):
            raise RuntimeError("yt-dlp caiu")
        ok, motivo = ml.live_autorizada("u", verificar=quebra)
        self.assertFalse(ok)
        self.assertIn("yt-dlp caiu", motivo)

    def test_resultado_sem_permitido_e_sem_motivo_bloqueia(self):
        ok, motivo = ml.live_autorizada("u", verificar=lambda u: ({}, {}))
        self.assertFalse(ok)
        self.assertTrue(motivo)

    def test_com_a_lista_de_verdade(self):
        with tempfile.TemporaryDirectory() as pasta:
            registro = canais.RegistroCanais(Path(pasta) / "canais_permitidos.json")
            registro.salvar({"canal": "gaules", "plataforma": "twitch"})

            def verificar(url):
                login = url.rstrip("/").rsplit("/", 1)[1]
                info = info_twitch(login) if "twitch" in url else {"extractor_key": "Kick", "uploader_id": login}
                return registro.verificar_video(info), info

            self.assertTrue(ml.live_autorizada("https://www.twitch.tv/gaules", verificar=verificar)[0])
            self.assertFalse(ml.live_autorizada("https://www.twitch.tv/outro", verificar=verificar)[0])
            self.assertFalse(ml.live_autorizada("https://kick.com/gaules", verificar=verificar)[0])      # Kick não é aceita
            registro.definir_ativo("twitch:gaules", False)
            self.assertFalse(ml.live_autorizada("https://www.twitch.tv/gaules", verificar=verificar)[0])  # suspenso


class ParouAqui(Exception):
    pass


class TestMainBloqueia(unittest.TestCase):
    @staticmethod
    def resolver(chamadas):
        def resolve(url):
            chamadas.append(url)
            raise ParouAqui()
        return resolve

    def rodar(self, autorizada):
        chamadas = []
        with mock.patch.dict(os.environ, {"GROQ_API_KEY": "chave-de-teste"}), \
                mock.patch.object(ml, "load_env_file"), \
                mock.patch.object(ml, "fetch_active_groq_models", return_value=[]), \
                mock.patch.object(sys, "argv", ["monitor_lives.py", "https://www.twitch.tv/alguem", "--webcam", "7"]), \
                mock.patch.object(ml, "live_autorizada", return_value=autorizada), \
                mock.patch.object(ml, "resolve_live_url", side_effect=self.resolver(chamadas)), \
                mock.patch.object(ml, "ensure_dirs", side_effect=lambda: chamadas.append("dirs")), \
                mock.patch.object(ml, "log"):
            try:
                codigo = ml.main()
            except ParouAqui:                               # o portão passou e o teste corta o resto (não grava live nenhuma)
                codigo = "seguiu"
        return codigo, chamadas

    def test_canal_fora_da_lista_sai_com_3_antes_de_qualquer_coisa(self):
        codigo, chamadas = self.rodar((False, "não está na lista"))
        self.assertEqual(codigo, 3)
        self.assertEqual(chamadas, [])                      # nem resolveu a live nem criou pastas

    def test_canal_autorizado_segue(self):
        codigo, chamadas = self.rodar((True, "Canal autorizado."))
        self.assertIn("https://www.twitch.tv/alguem", chamadas)   # passou do portão e foi resolver a live


if __name__ == "__main__":
    unittest.main()

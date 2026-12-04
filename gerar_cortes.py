#!/usr/bin/env python3
"""
Gerador de cortes virais para TikTok/YouTube Shorts.
Baixa vídeo, extrai áudio, transcreve com legendas do YouTube,
identifica melhores trechos (30-55s) e exporta formato vertical 9:16 com legendas.

Modos de áudio:
  --audio original  : Mantém áudio original do vídeo (padrão)
  --audio ia        : Gera narração com IA (edge-tts, voz pt-BR-AntonioNeural),
                      cria roteiro viral resumido com gancho forte, remove áudio
                      original (-an), ajusta duração do vídeo ao MP3 gerado e
                      sincroniza legendas .ass com a narração.

Sistema de Fallback de Legendas (3 passos):
  Passo A: Legendas automáticas do YouTube (.vtt/.json3)
  Passo B: Transcrição de áudio via Groq Whisper API (whisper-large-v3-turbo)
  Passo C: Modo Visual Gameplay - análise de frames + narração IA
"""
import subprocess
import json
import sys
import os
import re
import math
import shutil
import time
import asyncio
import argparse
import base64
import hashlib
from pathlib import Path
from datetime import datetime


# ========== CONFIGURAÇÕES ==========
OUTPUT_DIR = Path("cortes_prontos")
TEMP_DIR = Path("temp_downloads")
BIN_DIR = Path(__file__).parent / "bin"
FFMPEG = BIN_DIR / "ffmpeg.exe"
MODEL_SIZE = "small"  # não usado com yt-dlp, mas mantido para compatibilidade
LANGUAGE = "pt"
TARGET_DURATION_MIN = 30
TARGET_DURATION_MAX = 55
NUM_CLIPS = 3
VERTICAL_WIDTH = 1080
VERTICAL_HEIGHT = 1920
FONT_SIZE = 70
# Configurações de narração IA
TTS_VOICE = "pt-BR-AntonioNeural"
TTS_RATE = "+0%"
TTS_VOLUME = "+0%"

# Configurações de Fallback de Legendas
GROQ_API_URL = "https://api.groq.com/openai/v1/audio/transcriptions"
GROQ_MODEL = "whisper-large-v3-turbo"
AUDIO_CHUNK_DURATION = 15 * 60  # 15 minutos em segundos
MAX_VIDEO_DURATION_FOR_SINGLE_CHUNK = 20 * 60  # 20 minutos
MIN_WORDS_FOR_AUDIO_TRANSCRIPTION = 30
VISUAL_FRAME_INTERVAL = 30  # Extrair frame a cada 30 segundos
MAX_VISUAL_FRAMES = 20

# Configurações do Modo Edição Completa por Visão IA (constantes do Gabriel; o modo ainda não
# foi implementado, nenhuma função usa estes valores por enquanto)
VISION_EDIT_FRAME_INTERVAL = 4  # 1 frame a cada 4 segundos
VISION_EDIT_FRAME_WIDTH = 480   # Largura dos frames para análise
VISION_EDIT_MAX_FRAMES = 180    # Máximo de frames (para vídeos longos)
VISION_EDIT_VIDEOS_MIN = 1      # Mínimo de vídeos curtos a gerar
VISION_EDIT_VIDEOS_MAX = 3      # Máximo de vídeos curtos a gerar
VISION_EDIT_SCENES_MIN = 5      # Mínimo de cenas por vídeo
VISION_EDIT_SCENES_MAX = 8      # Máximo de cenas por vídeo
VISION_EDIT_TARGET_DURATION_MIN = 30  # Duração mínima por vídeo (segundos)
VISION_EDIT_TARGET_DURATION_MAX = 45  # Duração máxima por vídeo (segundos)

# Groq: chat (visão e roteiros). Os nomes dos modelos mudam a cada poucos meses; troque no
# .env (GROQ_VISION_MODEL / GROQ_TEXT_MODEL) sem mexer no código. Veja .env.example.
GROQ_CHAT_URL = "https://api.groq.com/openai/v1/chat/completions"
GROQ_MODELS_URL = "https://api.groq.com/openai/v1/models"
DEFAULT_GROQ_VISION_MODEL = "qwen/qwen3.8-27b"
DEFAULT_GROQ_TEXT_MODEL = "openai/gpt-oss-120b"

# Modelos descontinuados/que retornam 404 (removidos da lista de fallback)
DEPRECATED_GROQ_MODELS = {
    "llama-3.1-8b-instant",
    "llama-4-scout-17b-16e-instruct",
    "meta-llama/llama-4-scout-17b-16e-instruct",
    "qwen/qwen3-32b",
}

# Fallbacks estáticos ordenados por preferência (apenas modelos conhecidos como estáveis)
STATIC_TEXT_MODEL_FALLBACKS = [
    "openai/gpt-oss-120b",
    "llama-3.3-70b-versatile",
    "gemma2-9b-it",
]
STATIC_VISION_MODEL_FALLBACKS = [
    "qwen/qwen3.8-27b",
    "llama-3.2-90b-vision-preview",
    "llama-3.2-11b-vision-preview",
]

MAX_IMAGES_PER_REQUEST = 3  # limite de imagens por chamada do modelo de visão
MIN_CLIMAX_SCORE = 5  # nota mínima (0-10) para um frame virar corte
SCRIPT_WORDS_PER_SECOND = 2.5  # ~150 palavras por minuto em português
# Narração curta demais vira corte de poucos segundos (o vídeo é esticado/acelerado para durar
# o mesmo que o áudio). Abaixo disso o corte é recusado.
MIN_NARRATION_SECONDS = 15
MAX_VIDEO_SPEEDUP = 2.0  # o trecho original nunca é acelerado mais que isso para caber na narração
MIN_SCRIPT_FILL = 0.6  # a IA deve escrever pelo menos 60% do máximo de palavras do trecho
FADE_OUT_SECONDS = 0.5  # fade de áudio e vídeo no final, para o corte não terminar seco
ENV_PATH = Path(__file__).parent / ".env"

# ========== CONFIGURAÇÕES GAMEPLAY ==========
GAMEPLAY_TIME_BANDS = 6  # Dividir vídeo em 6 faixas temporais
GAMEPLAY_CLIPS_PER_BAND = 2  # Clipes máximos por faixa
GAMEPLAY_MIN_GAP_SECONDS = 300  # 5 minutos mínimo entre cortes
GAMEPLAY_DEFAULT_CLIPS = 5  # Padrão de cortes a gerar
GAMEPLAY_MIN_CLIPS = 1
GAMEPLAY_MAX_CLIPS = 10

# Otimizações de retenção/gancho (NOVO 2025)
GAMEPLAY_CLIP_DURATION_MIN = 32  # Duração ideal mínima (era 30)
GAMEPLAY_CLIP_DURATION_MAX = 45  # Duração ideal máxima (era 55)
GAMEPLAY_FADE_OUT_SECONDS = 0.2  # Fade rápido apenas áudio (era 1.5s vídeo+áudio)
GAMEPLAY_HOOK_BANNER_Y = 140  # Posição Y da faixa superior (terço superior)
GAMEPLAY_HOOK_BANNER_HEIGHT = 120  # Altura da faixa
GAMEPLAY_HOOK_BANNER_DURATION = 4  # Duração da faixa em segundos
GAMEPLAY_SUBTITLE_WORDS_PER_CHUNK = 3  # Palavras por bloco de legenda (era 4)
GAMEPLAY_WATERMARK_PATH = "assets/logo.png"  # Logo/watermark opcional

# Seleção de momentos do modo gameplay: o CÓDIGO monta os candidatos a partir da transcrição real
# (início, fim e texto saem dela); a IA só escolhe entre candidatos numerados. Nunca calcula
# tempo nem escreve o texto do corte.
GAMEPLAY_CANDIDATES_PER_BAND = 8    # candidatos reais que a IA recebe por faixa
GAMEPLAY_CANDIDATE_STEP = 8         # segundos mínimos entre inícios de candidatos
GAMEPLAY_CANDIDATE_TEXT_CHARS = 600 # texto de cada candidato enviado à IA
GAMEPLAY_MIN_CLIP_WORDS = 30        # menos palavras que isso = trecho sem fala suficiente
GAMEPLAY_MIN_WORDS_PER_SECOND = 0.8 # densidade mínima de fala no trecho (palavras por segundo)
GAMEPLAY_PAD_BEFORE = 0.3           # folga antes da primeira fala (s)
GAMEPLAY_PAD_AFTER = 0.5            # folga depois da última fala (s)

# Vídeo longo (v4.0, pacote longos/): os melhores momentos do MESMO vídeo, juntos num bruto horizontal 1920x1080.
# A análise é uma só (a mesma dos cortes); o vídeo longo precisa de mais notas, então a IA vê mais candidatos por faixa.
LONGO_CANDIDATOS_POR_FAIXA = 12

# ========== CONFIGURAÇÕES CLIPFLOW 3 CAMADAS (NOVO 2025 - igual monitor_lives.py) ==========
CLIPFLOW_WEBAM_HEIGHT = 730                    # Altura do bloco webcam (topo)
CLIPFLOW_HOOK_BAR_HEIGHT = 180                 # Altura da faixa divisória de gancho (meio)
CLIPFLOW_GAMEPLAY_HEIGHT = 1010                # Altura do bloco gameplay (base)
CLIPFLOW_TOTAL_HEIGHT = CLIPFLOW_WEBAM_HEIGHT + CLIPFLOW_HOOK_BAR_HEIGHT + CLIPFLOW_GAMEPLAY_HEIGHT  # 1920
CLIPFLOW_HOOK_MODEL = DEFAULT_GROQ_TEXT_MODEL  # Modelo para gerar gancho/pergunta
CLIPFLOW_HOOK_MIN_SCORE = 65                   # Nota mínima para aceitar o gancho
CLIPFLOW_KARAOKE_WORDS_PER_CHUNK = 5           # Palavras por bloco karaokê (3-5)
CLIPFLOW_KARAOKE_FONT_SIZE = 68                # Tamanho da fonte karaokê
CLIPFLOW_KARAOKE_MARGIN_V = 220                # MarginV para área do gameplay (base)

# Layout "fit" (PADRÃO): o vídeo original inteiro, em escala 1:1, dentro da tela 9:16 (1080x1920).
# Nada é recortado nem ampliado além do necessário para caber na largura; o espaço que sobra em
# cima e embaixo recebe um fundo (cópia desfocada do próprio vídeo, ou preto). O layout antigo
# de 3 camadas (webcam recortada + gameplay com zoom) fica disponível com CORTES_LAYOUT=clipflow.
DEFAULT_LAYOUT = "fit"          # "fit", "cam" ou "clipflow"; troque no .env com CORTES_LAYOUT
# Layout "cam" (PADRÃO no modo gameplay): de cima para baixo, a CÂMERA do streamer (largura toda), uma faixa
# vermelha com a legenda e a linha fixa "curta, comente e compartilhe" e o GAMEPLAY preenchendo o resto
# (recorte central, sem barras). A câmera é recortada na proporção do bloco, com uma folga em volta da caixa
# indicada (IA, --webcam ou --camera). Sem câmera encontrada (ou nos modos IA/áudio original), sai no layout fit.
# Tarja animada (30/11): a arte "Play & Cena" (vídeo curto, sem som, já em 1080x326) toca em LOOP no lugar da faixa
# vermelha, no layout câmera + gameplay (cam/personalizado, com a legenda por cima) e no tela inteira (fit, com o título
# em branco por cima). A arte já traz "INSCREVA-SE - CURTA - COMENTE", então a nossa linha fixa não é desenhada sobre ela.
# Sem o arquivo (ou com CORTES_TARJA_ANIMADA=0) volta a faixa vermelha de antes, na mesma altura.
TARJA_ALTURA = 326              # 1080 x 326 = a proporção da arte (3,3:1), não achata. PAR: o yuv420p exige altura par (325 quebrava o ffmpeg)
TARJA_VIDEO = Path(__file__).parent / "assets" / "tarja_animada.mp4"
TARJA_TITULO_CENTRO_Y = 150     # centro do título (px, dentro da tarja): o meio da área escura da arte
TARJA_TITULO_MAX_LARGURA = 860  # px; dentro das bordas brilhantes da arte
TARJA_TITULO_TAMANHO = 64       # fonte inicial do título (encolhe até caber; se não couber, quebra em 2 linhas)
CAM_TOP_HEIGHT = 600            # altura do bloco da câmera
CAM_BAND_HEIGHT = TARJA_ALTURA  # altura da tarja (legenda no meio; na faixa vermelha de reserva, linha fixa embaixo)
CAM_GAME_HEIGHT = VERTICAL_HEIGHT - CAM_TOP_HEIGHT - CAM_BAND_HEIGHT   # 994
CAM_CROP_MARGIN = 0.06          # folga em volta da caixa da câmera (fração do tamanho)
CAM_MIN_CROP_FRAC = 0.18        # o recorte nunca é menor que isso da largura do vídeo (caixa só do rosto => amplia demais)
CAM_WARN_UPSCALE = 2.2          # acima disso a câmera pode ficar borrada: avisa e anota no .json
CAM_SHARPEN_ABOVE = 1.3         # ampliando mais que isso, a câmera leva um realce leve de nitidez (unsharp)
CAM_SHARPEN = "unsharp=5:5:0.8:5:5:0.0"
# Layout PERSONALIZADO ("custom"): o usuário escolhe, no editor da interface, a caixa da câmera, a caixa do
# gameplay e a altura do bloco da câmera; vira um arquivo em layouts_salvos/ e é usado com --layout-salvo NOME.
LAYOUTS_DIR = Path("layouts_salvos")
ENCAIXE_TOLERANCIA = 0.03       # caixa com proporção até 3% diferente do espaço: preenche o bloco (sem sobras visíveis)
ESPELHAR = False                # espelha o vídeo na horizontal (edição); vem da opção "espelhar" do corte
FADE_FINAL = True               # fade de vídeo e de áudio no fim do corte (edição); vem da opção "fade" do corte


def filtro_fade_video(inicio, duracao=1.5):
    """Fade de vídeo no fim, ou "null" (passa direto) com a opção "fade" desligada na edição."""
    return f"fade=t=out:st={inicio:.2f}:d={duracao}" if FADE_FINAL else "null"


def filtro_fade_audio(inicio, duracao=1.5):
    """",afade=..." para o fim da cadeia de áudio, ou "" com a opção "fade" desligada na edição."""
    return f",afade=t=out:st={inicio:.2f}:d={duracao}" if FADE_FINAL else ""
CUSTOM_CAM_MIN_HEIGHT = 300
CUSTOM_CAM_MAX_HEIGHT = 1100
CUSTOM_ORDERS = ("cam_primeiro", "game_primeiro")
CAM_SUBTITLE_CENTER_Y = TARJA_TITULO_CENTRO_Y   # centro da legenda (px, dentro da tarja)
CAM_BAND_CTA_SIZE = 34          # fonte da linha fixa dentro da faixa vermelha de reserva
CAM_BAND_CTA_Y = 270            # posição vertical (px dentro da faixa) da linha fixa (a da arte fica na mesma altura)
FIT_BACKGROUND = "blur"         # "blur" (fundo desfocado) ou "black" (preto); .env: CORTES_FUNDO
FIT_SHOW_HOOK = True            # faixa do gancho acima do vídeo, se sobrar espaço
FIT_SUBTITLE_BELOW_VIDEO = False  # True (só na edição do corte): a legenda karaokê vai para baixo do vídeo, não por cima
FIT_SUBTITLE_BELOW_GAP = 130    # distância (px) do centro da legenda até a borda de baixo do vídeo
FIT_HOOK_GAP = 24               # distância (px) entre a faixa do gancho e o vídeo
FIT_SUBTITLE_MARGIN_V = 420     # altura da legenda (px a partir da base), na área abaixo do vídeo
QUALITY_CRF = 17                # qualidade da saída (menor = melhor; 17 é quase sem perdas visíveis)
QUALITY_PRESET = "medium"
INTERMEDIATE_CRF = 12           # pré-corte (arquivo temporário): quase sem perdas para não somar perda

# Resumo narrado no início (modo gameplay): o vídeo "para" no primeiro quadro, uma voz resume o
# assunto do trecho (só com o que foi dito nele) e então o corte começa. LIGADO por padrão;
# desligue com --sem-resumo, com CORTES_RESUMO=0 no .env ou pela caixa na interface.
SUMMARY_INTRO_DEFAULT = True
SUMMARY_MIN_WORDS = 6           # resumo mais curto que isso não ajuda ninguém
SUMMARY_MAX_WORDS = 20          # 1 a 2 frases (~5 a 8 s de fala)
SUMMARY_MAX_SPOKEN_SECONDS = 9.0  # fala mais longa que isso: tenta de novo mais rápida, senão desiste
SUMMARY_FAST_RATE = "+15%"
SUMMARY_PAUSE_AFTER = 0.35      # respiro (s) entre o fim da fala e o início do corte
SUMMARY_MAX_TOTAL_SECONDS = 60  # intro + corte nunca passam disso
SUMMARY_MIN_GROUNDING = 0.3     # fração mínima das palavras "de conteúdo" do resumo que existe na fala real
SUMMARY_SUBTITLE_FONT_SIZE = 64
# Tarja vermelha do layout fit: título do gancho em cima + uma linha FIXA pedindo curtir/comentar/compartilhar.
# Troque o texto com CORTES_BANNER_CTA no .env; CORTES_BANNER_CTA=0 tira a linha.
FIT_BANNER_CTA_TEXT = "CURTA · COMENTE · COMPARTILHE"
FIT_BANNER_TITLE_SIZE = 50      # tamanho do título quando a linha fixa está ligada (o layout antigo usa 28)
FIT_BANNER_CTA_SIZE = 34
FIT_BANNER_MAX_TEXT_WIDTH = 1000  # px; o texto encolhe até caber

# Chamada final (CTA): depois do corte, o último quadro fica parado e a voz pede like, compartilhamento
# e inscrição (com a mesma frase na legenda). LIGADA por padrão; desligue com --sem-cta, CORTES_CTA=0
# ou pela caixa da interface. A frase pode ser trocada no .env (CORTES_CTA_TEXT).
CTA_DEFAULT = True
CTA_TEXT = "Gostou? Deixe o like, comente, compartilhe com um amigo e se inscreva no canal para ver mais cortes!"
CTA_MAX_WORDS = 25
CTA_MAX_SPOKEN_SECONDS = 8.0
CTA_PAUSE_AFTER = 0.6
CTA_FRAME_BEFORE_END = 1.6      # o corte termina com fade para preto; o quadro parado vem de antes do fade
CTA_FADE_SECONDS = 0.4
# Canais que são de CORTES/compilações: o nome do canal não é o do streamer, então não é usado sozinho
# (o resumo diz "o streamer"; informe o nome com --streamer ou na interface).
SUMMARY_CUT_CHANNEL_HINTS = ("corte", "cortes", "clip", "clips", "highlight", "highlights", "melhores momentos",
                             "compila", "best of", "momentos", "shorts", "viral")
# ====================================


def clean_youtube_url(url):
    """
    Limpa a URL do YouTube mantendo apenas o ID principal do vídeo.
    Remove parâmetros de tracking, playlist, timestamp, etc.
    Para URLs não-YouTube (Twitch, Kick, etc.), retorna a URL original inalterada.
    """
    youtube_patterns = [
        r'(?:youtube\.com/watch\?v=|youtu\.be/|youtube\.com/embed/|youtube\.com/v/)([a-zA-Z0-9_-]{11})',
        r'youtube\.com/shorts/([a-zA-Z0-9_-]{11})',
    ]

    for pattern in youtube_patterns:
        match = re.search(pattern, url)
        if match:
            video_id = match.group(1)
            return f"https://www.youtube.com/watch?v={video_id}"

    if re.match(r'https://www\.youtube\.com/watch\?v=[a-zA-Z0-9_-]{11}$', url):
        return url

    return url


def is_youtube_url(url):
    """Verifica se a URL é do YouTube (inclui youtu.be, shorts, etc.)."""
    youtube_domains = ['youtube.com', 'youtu.be']
    return any(domain in url.lower() for domain in youtube_domains)


def extract_audio_for_transcription(video_path, output_dir, chunk_duration=AUDIO_CHUNK_DURATION):
    """
    Extrai áudio do vídeo em MP3 mono 64kbps.
    Se vídeo > 20 min, divide em chunks de 15 min.
    Retorna lista de tuplas (caminho_do_audio, deslocamento_em_segundos).
    """
    print(f"🎵 Extraindo áudio para transcrição...")

    video_duration = get_video_duration(video_path)
    print(f"   Duração do vídeo: {video_duration/60:.1f} min")

    audio_files = []

    if video_duration <= MAX_VIDEO_DURATION_FOR_SINGLE_CHUNK:
        audio_path = output_dir / "audio_full.mp3"
        cmd = [
            FFMPEG.as_posix(), "-y",
            "-i", str(video_path),
            "-vn",
            "-ac", "1",
            "-ar", "16000",
            "-b:a", "64k",
            "-f", "mp3",
            str(audio_path)
        ]
        ok, _, err = run_cmd(cmd)
        if ok and audio_path.exists():
            audio_files.append((audio_path, 0.0))
            print(f"   ✅ Áudio extraído: {audio_path}")
        else:
            print(f"   ❌ Falha ao extrair áudio: {err[:200]}")
    else:
        num_chunks = math.ceil(video_duration / chunk_duration)
        print(f"   Vídeo longo detectado. Dividindo em {num_chunks} chunks de {chunk_duration/60:.0f} min...")

        for i in range(num_chunks):
            start_time = i * chunk_duration
            chunk_duration_actual = min(chunk_duration, video_duration - start_time)

            audio_path = output_dir / f"audio_chunk_{i:03d}.mp3"
            cmd = [
                FFMPEG.as_posix(), "-y",
                "-ss", str(start_time),
                "-t", str(chunk_duration_actual),
                "-i", str(video_path),
                "-vn",
                "-ac", "1",
                "-ar", "16000",
                "-b:a", "64k",
                "-f", "mp3",
                str(audio_path)
            ]
            ok, _, err = run_cmd(cmd)
            if ok and audio_path.exists():
                audio_files.append((audio_path, float(start_time)))
                print(f"   ✅ Chunk {i+1}/{num_chunks}: {audio_path} ({chunk_duration_actual/60:.1f} min)")
            else:
                print(f"   ❌ Falha no chunk {i+1}: {err[:200]}")

    return audio_files


def transcribe_audio_groq(audio_path, api_key):
    """
    Transcreve áudio usando Groq API (whisper-large-v3-turbo).
    Retorna lista de segmentos com timestamps no formato padrão do projeto.
    """
    try:
        import requests
    except ImportError:
        print("❌ requests não instalado. Rode: pip install requests")
        return []

    print(f"🔄 Transcrevendo via Groq Whisper API: {audio_path.name}")

    try:
        with open(audio_path, 'rb') as f:
            files = {'file': (audio_path.name, f, 'audio/mpeg')}
            data = {
                'model': GROQ_MODEL,
                'response_format': 'verbose_json',
                'timestamp_granularities[]': 'word',
                'timestamp_granularities[]': 'segment',
                'language': 'pt',
                'prompt': 'Transcrição apenas da fala em português do streamer brasileiro. Ignore falas do jogo em inglês e efeitos sonoros.'
            }
            headers = {'Authorization': f'Bearer {api_key}'}

            response = requests.post(GROQ_API_URL, files=files, data=data, headers=headers, timeout=120)

        if response.status_code != 200:
            print(f"   ❌ Erro na API Groq: {response.status_code} - {response.text[:200]}")
            return []

        result = response.json()
        segments = []

        for seg in result.get('segments', []):
            text = seg.get('text', '').strip()
            if not text:
                continue

            words = text.split()
            if len(words) <= 2:
                english_like = sum(1 for w in words if len(w) > 2 and w[0].isupper() and w.isalpha())
                if english_like >= len(words) * 0.5:
                    continue

            segment_data = {
                'start': seg.get('start', 0),
                'end': seg.get('end', 0),
                'text': text
            }

            if 'words' in seg and seg['words']:
                segment_data['words'] = seg['words']

            segments.append(segment_data)

        filtered_segments = []
        for seg in segments:
            text = seg['text'].strip()
            words = text.split()
            english_words = sum(1 for w in words if w and w[0].isupper() and w.isalpha() and len(w) > 2)
            if words and english_words / len(words) > 0.8:
                if seg['end'] - seg['start'] > 3:
                    continue
            filtered_segments.append(seg)

        print(f"   ✅ Transcrição concluída: {len(filtered_segments)} segmentos (filtrados {len(segments) - len(filtered_segments)} ruído/inglês)")
        return filtered_segments

    except Exception as e:
        print(f"   ❌ Erro na transcrição: {e}")
        return []


def extract_key_frames(video_path, output_dir, interval=VISUAL_FRAME_INTERVAL, max_frames=MAX_VISUAL_FRAMES):
    """
    Extrai frames-chave do vídeo para análise visual (modo gameplay).
    Retorna lista de caminhos dos frames extraídos.
    """
    print(f"🖼️  Extraindo frames-chave para análise visual...")

    video_duration = get_video_duration(video_path)
    frame_paths = []

    actual_interval = max(interval, video_duration / max_frames)
    num_frames = min(max_frames, int(video_duration / actual_interval) + 1)

    for i in range(num_frames):
        timestamp = i * actual_interval
        if timestamp >= video_duration:
            break

        frame_path = output_dir / f"frame_{i:03d}_{timestamp:.0f}s.jpg"
        cmd = [
            FFMPEG.as_posix(), "-y",
            "-ss", str(timestamp),
            "-i", str(video_path),
            "-vframes", "1",
            "-q:v", "2",
            "-vf", "scale=1280:720",
            str(frame_path)
        ]
        ok, _, _ = run_cmd(cmd)
        if ok and frame_path.exists():
            frame_paths.append({
                'path': frame_path,
                'timestamp': timestamp
            })
        else:
            print(f"   ⚠️  Falha ao extrair frame em {timestamp:.0f}s")

    print(f"   ✅ {len(frame_paths)} frames extraídos")
    return frame_paths


def load_env_file(env_path=ENV_PATH):
    """Lê o .env (linhas CHAVE=valor) para os.environ, sem sobrescrever o que já existe."""
    env_path = Path(env_path)
    if not env_path.exists():
        return
    try:
        with open(env_path, 'r', encoding='utf-8-sig') as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith('#') or '=' not in line:
                    continue
                key, value = line.split('=', 1)
                key = key.strip()
                if key.startswith('export '):
                    key = key[len('export '):].strip()
                value = value.strip().strip('"\'')
                if key and value:
                    os.environ.setdefault(key, value)
    except Exception as e:
        print(f"⚠️  Não foi possível ler o .env: {e}")


def get_groq_key():
    """Chave da API do Groq (vem do .env ou do ambiente) ou None."""
    return os.environ.get("GROQ_API_KEY") or None


def get_vision_model():
    """Modelo do Groq para analisar imagens (troque no .env: GROQ_VISION_MODEL)."""
    return os.environ.get("GROQ_VISION_MODEL") or DEFAULT_GROQ_VISION_MODEL


def get_text_model():
    """Modelo do Groq para escrever roteiros (troque no .env: GROQ_TEXT_MODEL)."""
    return os.environ.get("GROQ_TEXT_MODEL") or DEFAULT_GROQ_TEXT_MODEL


_ACTIVE_GROQ_TEXT_MODELS: list[str] = []
_ACTIVE_GROQ_VISION_MODELS: list[str] = []
_MODELS_FETCHED = False


def fetch_active_groq_models(api_key: str) -> tuple[list[str], list[str]]:
    """
    Consulta a API da Groq para listar modelos realmente ativos na conta.
    """
    global _ACTIVE_GROQ_TEXT_MODELS, _ACTIVE_GROQ_VISION_MODELS, _MODELS_FETCHED

    if _MODELS_FETCHED:
        return _ACTIVE_GROQ_TEXT_MODELS, _ACTIVE_GROQ_VISION_MODELS

    try:
        import requests
        headers = {'Authorization': f'Bearer {api_key}'}
        response = requests.get(GROQ_MODELS_URL, headers=headers, timeout=15)

        if response.status_code != 200:
            print(f"   ⚠️  Groq models API retornou {response.status_code}: {response.text[:200]}")
            _MODELS_FETCHED = True
            return [], []

        data = response.json()
        models = data.get('data', [])
        exclude_keywords = ['whisper', 'guard', 'tts', 'orpheus', 'audio', 'speech', 'translation']

        text_models = []
        vision_models = []

        for model in models:
            model_id = model.get('id', '').lower()
            if any(kw in model_id for kw in exclude_keywords):
                continue
            if model.get('id') in DEPRECATED_GROQ_MODELS:
                continue

            is_vision = 'vision' in model_id or 'qwen' in model_id
            if is_vision:
                vision_models.append(model.get('id'))
            else:
                text_models.append(model.get('id'))

        _ACTIVE_GROQ_TEXT_MODELS = text_models
        _ACTIVE_GROQ_VISION_MODELS = vision_models
        _MODELS_FETCHED = True

        if text_models or vision_models:
            print(f"   ✅ Modelos Groq ativos: {len(text_models)} texto, {len(vision_models)} visão")

        return text_models, vision_models

    except Exception as e:
        print(f"   ⚠️  Falha ao buscar modelos Groq (usando fallbacks estáticos): {e}")
        _MODELS_FETCHED = True
        return [], []


def get_text_models_to_try(api_key: str | None = None) -> list[str]:
    """Retorna lista de modelos de texto para tentar."""
    models = []

    env_model = os.environ.get("GROQ_TEXT_MODEL")
    if env_model and env_model not in DEPRECATED_GROQ_MODELS:
        models.append(env_model)

    preferred = "qwen/qwen3.8-27b"
    if preferred not in models and preferred not in DEPRECATED_GROQ_MODELS:
        models.append(preferred)

    if api_key:
        text_models, _ = fetch_active_groq_models(api_key)
        for m in text_models:
            if m not in models and m not in DEPRECATED_GROQ_MODELS:
                models.append(m)

    for fb in STATIC_TEXT_MODEL_FALLBACKS:
        if fb not in models and fb not in DEPRECATED_GROQ_MODELS:
            models.append(fb)

    return models


def get_vision_models_to_try(api_key: str | None = None) -> list[str]:
    """Retorna lista de modelos de visão para tentar."""
    models = []

    env_model = os.environ.get("GROQ_VISION_MODEL")
    if env_model and env_model not in DEPRECATED_GROQ_MODELS:
        models.append(env_model)

    preferred = "qwen/qwen3.8-27b"
    if preferred not in models and preferred not in DEPRECATED_GROQ_MODELS:
        models.append(preferred)

    if api_key:
        _, vision_models = fetch_active_groq_models(api_key)
        for m in vision_models:
            if m not in models and m not in DEPRECATED_GROQ_MODELS:
                models.append(m)

    for fb in STATIC_VISION_MODEL_FALLBACKS:
        if fb not in models and fb not in DEPRECATED_GROQ_MODELS:
            models.append(fb)

    return models


GROQ_ESPERA_MAX_S = 20      # no 429, espera até isto (retry-after); pedindo mais que isso, passa para o próximo modelo


def groq_chat_with_fallback(messages, api_key, model_getter, max_tokens=4000, temperature=0.7, timeout=120, retries=3):
    """Chama o chat/completions do Groq com fallback automático entre modelos (até 2 tentativas por modelo: no 429 espera o
    retry-after, se for curto, antes de repetir)."""
    models_to_try = model_getter(api_key) if callable(model_getter) else model_getter(api_key)

    for model in models_to_try:
        result = groq_chat(messages, api_key, model, max_tokens, temperature, timeout, retries=max(1, min(int(retries), 2)))
        if result is not None:
            if model != models_to_try[0]:
                print(f"   ✅ Fallback funcionou com modelo: {model}")
            return result
        print(f"   ⚠️  Modelo {model} indisponível, tentando próximo...")

    print(f"   ❌ Todos os modelos falharam")
    return None


def groq_chat(messages, api_key, model, max_tokens=4000, temperature=0.7, timeout=120, retries=3):
    """Chama o chat/completions do Groq e devolve o texto da resposta (ou None se falhar)."""
    try:
        import requests
    except ImportError:
        print("   ❌ requests não instalado. Rode: pip install -r requirements.txt")
        return None

    payload = {
        "model": model,
        "messages": messages,
        "temperature": temperature,
        "max_completion_tokens": max_tokens,
    }
    headers = {'Authorization': f'Bearer {api_key}', 'Content-Type': 'application/json'}

    for attempt in range(1, retries + 1):
        wait = min(2 ** attempt * 2, 30)
        try:
            response = requests.post(GROQ_CHAT_URL, json=payload, headers=headers, timeout=timeout)
        except requests.RequestException as e:
            print(f"   ⚠️  Falha de rede ao chamar o Groq ({model}): {e}")
            response = None

        if response is not None:
            if response.status_code == 200:
                try:
                    content = response.json()['choices'][0]['message']['content']
                except (KeyError, IndexError, ValueError):
                    print(f"   ❌ Resposta inesperada do Groq ({model})")
                    return None
                return re.sub(r'<think>.*?</think>', '', content or '', flags=re.DOTALL).strip()
            if response.status_code not in (429, 500, 502, 503, 504):
                print(f"   ❌ Groq {response.status_code} ({model}): {response.text[:300]}")
                return None
            try:
                espera = float(response.headers.get('retry-after', wait))
            except ValueError:
                espera = wait
            if response.status_code == 429 and espera > GROQ_ESPERA_MAX_S:
                # limite longo (ex.: cota do dia): esperar não adianta, deixa o próximo modelo tentar
                print(f"   ⚠️  Groq 429 ({model}): limite de uso, pede {espera:.0f}s de espera; tentando outro modelo...")
                return None
            wait = min(espera, GROQ_ESPERA_MAX_S if response.status_code == 429 else 30)
            print(f"   ⚠️  Groq {response.status_code}, tentativa {attempt}/{retries}...")

        if attempt < retries:
            time.sleep(wait)
    return None


def extract_json(text):
    """Extrai o primeiro JSON (lista ou objeto) de uma resposta."""
    if not text:
        return None
    cleaned = re.sub(r'^```(?:json)?\s*|\s*```$', '', text.strip())
    try:
        return json.loads(cleaned)
    except ValueError:
        pass
    for opener, closer in (('[', ']'), ('{', '}')):
        start, end = cleaned.find(opener), cleaned.rfind(closer)
        if start != -1 and end > start:
            try:
                return json.loads(cleaned[start:end + 1])
            except ValueError:
                continue
    return None


def narration_too_short(tts_duration, clip_duration):
    """True se a narração é curta demais para o trecho."""
    if not tts_duration or tts_duration <= 0:
        return False
    minimum = max(MIN_NARRATION_SECONDS, clip_duration / MAX_VIDEO_SPEEDUP)
    return tts_duration < minimum


def fade_out_filters(total_duration):
    """Devolve (filtro_de_video, filtro_de_audio) de fade-out nos últimos FADE_OUT_SECONDS."""
    if not total_duration or total_duration < 2 * FADE_OUT_SECONDS + 1:
        return "", ""
    start = total_duration - FADE_OUT_SECONDS
    return (f"fade=t=out:st={start:.2f}:d={FADE_OUT_SECONDS}",
            f"afade=t=out:st={start:.2f}:d={FADE_OUT_SECONDS}")


def fade_out_filters_gameplay(total_duration):
    """Devolve (filtro_de_video, filtro_de_audio) para modo gameplay."""
    if not total_duration or total_duration < GAMEPLAY_FADE_OUT_SECONDS + 0.5:
        return "", ""
    start = total_duration - GAMEPLAY_FADE_OUT_SECONDS
    return ("", f"afade=t=out:st={start:.2f}:d={GAMEPLAY_FADE_OUT_SECONDS}")


def clean_script(text, max_words, min_words=15):
    """Limpa o roteiro devolvido pela IA e garante tamanho e pontuação final."""
    if not text:
        return None
    text = re.sub(r'[*_#`>]+', '', text)
    text = re.sub(r'\s+', ' ', text).strip().strip('"“”\'')
    words = text.split()
    if len(words) < min_words:
        return None
    if len(words) > max_words:
        truncated = ' '.join(words[:max_words])
        last_punct = max(truncated.rfind(p) for p in '.!?…')
        text = truncated[:last_punct + 1] if last_punct > len(truncated) * 0.5 else truncated.rstrip(',;:') + '.'
    if not re.search(r'[.!?…]$', text):
        text += '.'
    return text


def generate_viral_script_ai(original_text, target_duration, api_key):
    """Reescreve o trecho do vídeo como narração viral usando um modelo de texto do Groq."""
    max_words = int(target_duration * SCRIPT_WORDS_PER_SECOND)
    min_words = max(15, int(max_words * MIN_SCRIPT_FILL))
    prompt = (
        f"O texto abaixo é a transcrição automática (sem pontuação, pode ter erros de reconhecimento) "
        f"de um trecho de cerca de {target_duration:.0f} segundos de um vídeo.\n\n"
        f"TRANSCRIÇÃO:\n{original_text[:6000]}\n\n"
        f"Escreva a narração de um corte vertical (TikTok/Shorts) a partir dela, em português do Brasil "
        f"(traduza se a transcrição estiver em outro idioma).\n"
        f"Regras:\n"
        f"1. Seja fiel ao conteúdo: não invente fatos, nomes, números ou resultados que não estejam no texto.\n"
        f"2. Estrutura: gancho forte na primeira frase, desenvolvimento curto e fechamento com uma chamada para ação breve.\n"
        f"3. Frases curtas, com pontuação (vírgulas, pontos, exclamações) para a voz respirar.\n"
        f"4. Entre {min_words} e {max_words} palavras (a narração precisa durar quase o trecho todo).\n"
        f"5. Sem emojis, markdown, aspas ou títulos.\n"
        f"Responda APENAS com o texto da narração."
    )
    for _ in range(2):
        answer = groq_chat_with_fallback(
            [{"role": "user", "content": prompt}],
            api_key,
            get_text_models_to_try,
            max_tokens=4000,
            temperature=0.7
        )
        script = clean_script(answer, max_words, min_words=min_words)
        if script:
            return script
        print(f"   ⚠️  Roteiro da IA curto demais (mínimo {min_words} palavras); tentando de novo...")
    return None


def _describe_frame_batch(batch, api_key, model):
    """Pede ao modelo de visão a descrição e a nota de cada frame de um lote."""
    content = [{
        "type": "text",
        "text": (
            "Você analisa frames de um vídeo (provavelmente gameplay) para achar momentos bons para cortes virais. "
            f"Vou enviar {len(batch)} imagem(ns), cada uma precedida pela sua numeração.\n"
            "Para CADA imagem responda:\n"
            "- frame: o número da imagem\n"
            "- description: o que está acontecendo, em 1 frase, descrevendo SÓ o que dá para ver\n"
            "- score: de 0 a 10, o potencial de corte viral (vitória, descoberta, reação forte, fim de desafio, "
            "momento engraçado ou surpreendente; menu, tela de carregamento ou cena parada = 0 a 2)\n"
            "- reason: por que essa nota, em poucas palavras\n"
            "Responda APENAS com uma lista JSON válida, por exemplo: "
            '[{"frame": 1, "description": "O jogador derrota o chefe final", "score": 9, "reason": "vitória épica"}]'
        )
    }]
    for i, frame in enumerate(batch, 1):
        try:
            with open(frame['path'], 'rb') as f:
                b64 = base64.b64encode(f.read()).decode('utf-8')
        except OSError as e:
            print(f"   ⚠️  Erro ao ler frame: {e}")
            return []
        content.append({"type": "text", "text": f"Imagem {i}:"})
        content.append({"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}})

    answer = groq_chat([{"role": "user", "content": content}], api_key, model, temperature=0.3)
    data = extract_json(answer)
    if not isinstance(data, list):
        print("   ⚠️  Resposta de visão sem JSON válido neste lote")
        return []

    described = []
    for item in data:
        if not isinstance(item, dict):
            continue
        try:
            idx = int(item.get('frame')) - 1
            score = max(0.0, min(10.0, float(item.get('score', 0))))
        except (TypeError, ValueError):
            continue
        if 0 <= idx < len(batch):
            described.append({
                'timestamp': batch[idx]['timestamp'],
                'description': str(item.get('description', '')).strip(),
                'score': score,
                'reason': str(item.get('reason', '')).strip() or 'clímax visual',
            })
    return described


def _pick_climax_frames(described, num_clips=3, min_gap=TARGET_DURATION_MAX, min_score=MIN_CLIMAX_SCORE):
    """Escolhe os frames de maior nota, afastados entre si."""
    chosen = []
    for frame in sorted(described, key=lambda f: f['score'], reverse=True):
        if frame['score'] < min_score:
            break
        if HISTORICO is not None and HISTORICO.repetido(frame['timestamp'] - 20, frame['timestamp'] + 20):
            continue                      # esse momento já virou corte antes
        if all(abs(frame['timestamp'] - c['timestamp']) >= min_gap for c in chosen):
            chosen.append(frame)
            if len(chosen) >= num_clips:
                break
    return sorted(chosen, key=lambda f: f['timestamp'])


def _write_script_for_moment(moment, described, api_key):
    """Escreve a narração de um clímax usando SÓ as descrições reais dos frames do vídeo."""
    timeline = "\n".join(
        f"[{int(f['timestamp'] // 60):02d}:{int(f['timestamp'] % 60):02d}] {f['description']}"
        for f in sorted(described, key=lambda f: f['timestamp']) if f['description']
    )
    ts = moment['timestamp']
    max_words = int(TARGET_DURATION_MAX * SCRIPT_WORDS_PER_SECOND * 0.85)
    prompt = (
        f"Abaixo está a linha do tempo de um vídeo, descrita frame a frame:\n{timeline}\n\n"
        f"Escreva a narração de um corte vertical (TikTok/Shorts) de cerca de 40 segundos centrado em "
        f"[{int(ts // 60):02d}:{int(ts % 60):02d}] ({moment['reason']}), em português do Brasil.\n"
        f"Regras:\n"
        f"1. Baseie-se SÓ no que a linha do tempo mostra: não invente fatos, nomes, números ou resultados.\n"
        f"2. Estrutura: gancho forte na primeira frase, desenvolvimento e fechamento com uma chamada para ação breve.\n"
        f"3. Frases curtas, com pontuação (vírgulas, pontos, exclamações) para a voz respirar.\n"
        f"4. Entre 80 e {max_words} palavras.\n"
        f"5. Sem emojis, markdown, aspas ou títulos.\n"
        f"Responda APENAS com o texto da narração."
    )
    answer = groq_chat_with_fallback(
        [{"role": "user", "content": prompt}],
        api_key,
        get_text_models_to_try,
        max_tokens=4000,
        temperature=0.7
    )
    return clean_script(answer, max_words, min_words=int(TARGET_DURATION_MIN * SCRIPT_WORDS_PER_SECOND * 0.6))


def analyze_frames_with_ai(frame_paths, api_key):
    """Passo C: analisa os frames com IA e escolhe os clímax do vídeo."""
    if not api_key:
        print("   ❌ Passo C precisa da GROQ_API_KEY (configure no .env).")
        return []
    if not frame_paths:
        return []

    vision_models = get_vision_models_to_try(api_key)
    print(f"🤖 Analisando {len(frame_paths)} frames (modelos: {', '.join(vision_models[:3])}{'...' if len(vision_models) > 3 else ''})...")

    batches = [frame_paths[i:i + MAX_IMAGES_PER_REQUEST]
               for i in range(0, len(frame_paths), MAX_IMAGES_PER_REQUEST)]

    described = []
    for n, batch in enumerate(batches, 1):
        print(f"   Lote {n}/{len(batches)}...")
        batch_described = []
        for model in vision_models:
            batch_described = _describe_frame_batch(batch, api_key, model)
            if batch_described:
                if model != vision_models[0]:
                    print(f"      ✅ Fallback visão funcionou com: {model}")
                break
            print(f"      ⚠️  Modelo {model} falhou, tentando próximo...")
        described.extend(batch_described)

    if not described:
        print("   ❌ A IA não devolveu nenhuma descrição de frame.")
        return []

    chosen = _pick_climax_frames(described)
    if not chosen:
        best = max(f['score'] for f in described)
        print(f"   ⚠️  Nenhum frame passou da nota mínima ({MIN_CLIMAX_SCORE}); a melhor foi {best:.0f}.")
        return []

    climax_moments = []
    for moment in chosen:
        script = _write_script_for_moment(moment, described, api_key)
        if script:
            climax_moments.append({
                'timestamp': moment['timestamp'],
                'reason': moment['reason'],
                'script': script,
            })
        else:
            print(f"   ⚠️  Sem roteiro para o clímax em {moment['timestamp']:.0f}s; pulando.")
    return climax_moments


def generate_climax_clips_from_visual(video_path, _frame_paths, climax_moments, output_dir, clip_num_start=1):
    """Para cada momento de clímax identificado, gera o corte completo."""
    if not climax_moments:
        print("   ⚠️  Nenhum clímax identificado para gerar cortes")
        return []

    video_duration = get_video_duration(video_path)
    generated_clips = []

    for i, climax in enumerate(climax_moments):
        clip_idx = clip_num_start + i
        timestamp = climax['timestamp']
        reason = climax['reason']
        script = climax['script']

        print(f"\n🎬 Gerando corte visual {clip_idx}: clímax em {timestamp:.1f}s ({reason})")
        print(f"   Roteiro ({len(script.split())} palavras): {script[:120]}...")

        window_half = 20
        clip_start = max(0, timestamp - window_half)
        clip_end = min(video_duration, timestamp + window_half)

        target_duration = clip_end - clip_start
        if target_duration < TARGET_DURATION_MIN:
            needed = TARGET_DURATION_MIN - target_duration
            clip_start = max(0, clip_start - needed / 2)
            clip_end = min(video_duration, clip_end + needed / 2)
            target_duration = clip_end - clip_start
        elif target_duration > TARGET_DURATION_MAX:
            excess = target_duration - TARGET_DURATION_MAX
            clip_start += excess / 2
            clip_end -= excess / 2
            target_duration = clip_end - clip_start

        temp_segment_path = TEMP_DIR / f"segment_visual_{clip_idx}_{int(clip_start)}s_{int(target_duration)}s.mp4"

        if not extract_video_segment(video_path, clip_start, target_duration, temp_segment_path):
            print(f"   ⚠️  Falha no pré-corte, tentando usar vídeo original (pode causar timeout)...")
            input_video_path = video_path
            use_temp_segment = False
        else:
            input_video_path = temp_segment_path
            use_temp_segment = True

        tts_audio_path = TEMP_DIR / f"visual_clip_{clip_idx}_tts.mp3"
        success, tts_duration, word_events = asyncio.run(
            generate_tts_audio(script, tts_audio_path)
        )

        if not success or not tts_audio_path.exists():
            print(f"   ❌ Falha no TTS para corte {clip_idx}")
            if use_temp_segment and temp_segment_path.exists():
                try:
                    temp_segment_path.unlink()
                except:
                    pass
            continue

        print(f"   🔊 Áudio TTS: {tts_duration:.1f}s ({len(word_events)} eventos WordBoundary)")

        if narration_too_short(tts_duration, target_duration):
            print(f"   ❌ Narração curta demais ({tts_duration:.1f}s para um trecho de {target_duration:.0f}s); "
                  f"corte {clip_idx} descartado em vez de gerar um vídeo de poucos segundos.")
            if use_temp_segment and temp_segment_path.exists():
                try:
                    temp_segment_path.unlink()
                except:
                    pass
            continue

        ass_path = TEMP_DIR / f"visual_clip_{clip_idx}_subs.ass"
        if not create_karaoke_ass_subtitle_from_tts(word_events, ass_path, target_duration):
            print(f"   ⚠️  Falha ao criar legendas karaokê, continuando sem...")
            ass_path = None

        safe_reason = clean_filename(reason[:40])
        output_name = f"corte_visual_{clip_idx}_{safe_reason}.mp4"
        output_path = output_dir / output_name

        clip_obj = {
            'start': clip_start,
            'end': clip_end,
            'duration': clip_end - clip_start,
            'text': script,
            'score': 100
        }

        final_duration = tts_duration
        speed_ratio = clip_obj['duration'] / final_duration if final_duration > 0 else 1.0

        api_key = get_groq_key()
        if api_key:
            print("   🤖 Gerando gancho viral e CTA com IA...")
            hook_data = generate_hook_and_question(script, clip_obj['duration'], api_key)
        else:
            hook_data = {
                "titulo_gancho": "MOMENTO INCRÍVEL",
                "pergunta_cta": "O QUE ACHOU?",
                "nota": 75
            }

        success = process_clipflow_layout(
            input_path=input_video_path,
            output_path=output_path,
            webcam_pos=None,
            ass_path=ass_path,
            hook_data=hook_data,
            clip_duration=target_duration,
            groq_api_key=api_key,
            clip_text=script,
            audio_mode="ia",
            tts_audio_path=tts_audio_path,
            final_duration=final_duration,
            speed_ratio=speed_ratio
        )

        if use_temp_segment and temp_segment_path.exists():
            try:
                temp_segment_path.unlink()
            except:
                pass

        if not success:
            print(f"   ❌ Erro no FFmpeg layout ClipFlow")
            success = _try_simple_cut_clipflow(video_path if uses_fit_family() else (input_video_path if use_temp_segment else video_path), clip_obj, ass_path, output_path, speed_ratio, final_duration, hook_data, api_key, tts_audio_path)
            if not success:
                continue

        print(f"   ✅ Corte visual salvo: {output_path}")
        generated_clips.append(str(output_path))
        registrar_corte_no_historico(clip_obj['start'], clip_obj['end'], "visual", output_path, hook_data.get("titulo_gancho", ""))

    return generated_clips


def _try_simple_cut_clipflow(video_path, clip, ass_path, output_path, speed_ratio, final_duration, hook_data, api_key, tts_audio_path=None):
    """Tenta corte simplificado usando layout ClipFlow 3 camadas (1080x1920)."""
    if uses_fit_family():
        # video_path precisa ser o vídeo COMPLETO: o trecho é cortado aqui com -ss/-t
        return fit_fallback(video_path, clip['start'], clip['duration'], output_path, ass_path,
                            audio_mode="ia", tts_audio_path=tts_audio_path, tts_duration=final_duration)
    print(f"   🔄 Tentando versão simplificada (ClipFlow 3 camadas)...")

    ffmpeg_cmd = FFMPEG.as_posix()
    watermark_path = Path(GAMEPLAY_WATERMARK_PATH)
    has_watermark = watermark_path.exists()

    effective_duration = final_duration if final_duration else clip['duration']

    filter_complex = (
        f"[0:v]setpts=PTS-STARTPTS,crop=ih*9/16:ih:(iw-ih*9/16)/2:0,"
        f"scale={VERTICAL_WIDTH}:{CLIPFLOW_WEBAM_HEIGHT}:force_original_aspect_ratio=increase,"
        f"crop={VERTICAL_WIDTH}:{CLIPFLOW_WEBAM_HEIGHT}[top];"
        f"[0:v]setpts=PTS-STARTPTS,crop=ih*9/16:ih:(iw-ih*9/16)/2:0,"
        f"scale={VERTICAL_WIDTH}:{CLIPFLOW_GAMEPLAY_HEIGHT}:force_original_aspect_ratio=increase,"
        f"crop={VERTICAL_WIDTH}:{CLIPFLOW_GAMEPLAY_HEIGHT}[base]"
    )

    if ass_path and ass_path.exists():
        ass_path_escaped = ass_path.as_posix().replace(":", "\\:")
        filter_complex += f";[base]subtitles='{ass_path_escaped}'[base_sub]"
        base_label = "[base_sub]"
    else:
        base_label = "[base]"

    filter_complex += f";color=c=#D91E18:s={VERTICAL_WIDTH}x{CLIPFLOW_HOOK_BAR_HEIGHT}[hook_bar]"
    filter_complex += f";[top][hook_bar]{base_label}vstack=inputs=3[vout]"

    if has_watermark:
        wm_path_escaped = watermark_path.as_posix().replace(":", "\\:")
        filter_complex += f";movie='{wm_path_escaped}'[wm];[vout][wm]overlay=20:20[wmarked]"
        map_v = "[wmarked]"
    else:
        map_v = "[vout]"

    fade_start = max(0, effective_duration - 1.5)
    filter_complex += f";{map_v}fade=t=out:st={fade_start:.2f}:d=1.5[vout_fade]"
    map_v = "[vout_fade]"

    if speed_ratio > 0:
        filter_complex = filter_complex.replace(
            "[0:v]setpts=PTS-STARTPTS,crop=",
            f"[0:v]setpts=PTS-STARTPTS,setpts={1/speed_ratio:.6f}*PTS,crop="
        )

    af = f"asetpts=PTS-STARTPTS,loudnorm=I=-16:TP=-1.5:LRA=11:print_format=summary,afade=t=out:st={fade_start:.2f}:d=1.5"

    cmd = [
        ffmpeg_cmd, "-y",
        "-hide_banner", "-loglevel", "error",
        "-fflags", "+genpts",
        "-i", str(video_path),
    ]

    if tts_audio_path and tts_audio_path.exists():
        cmd.extend(["-i", str(tts_audio_path)])

    cmd.extend([
        "-filter_complex", filter_complex,
        "-map", map_v,
        "-map", "1:a" if tts_audio_path and tts_audio_path.exists() else "0:a?",
        "-af", af,
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "22",
        "-c:a", "aac", "-b:a", "128k",
        "-fps_mode", "cfr",
        "-movflags", "+faststart",
        str(output_path)
    ])

    ok, _, err = run_cmd(cmd, timeout=600)
    if ok:
        print(f"   ✅ Corte salvo (fallback ClipFlow 3 camadas): {output_path}")
        return True
    else:
        print(f"   ❌ Falha no fallback ClipFlow: {err[:500]}")
        return False


def load_subtitles_with_fallback(subtitle_path, video_path, temp_dir, api_key=None):
    """Carrega legendas com cascata de fallback em 3 passos."""
    print("\n📝 Carregando legendas (sistema de fallback em 3 passos)...")

    print("   Passo A: Tentando legendas automáticas do YouTube...")
    segments = load_subtitles(subtitle_path) if subtitle_path else []

    if segments:
        total_words = sum(len(s['text'].split()) for s in segments)
        print(f"   ✅ Passo A OK: {len(segments)} segmentos, {total_words} palavras")
        return segments, "youtube", None

    for ext in ['.vtt', '.srt', '.json3']:
        sub_files = sorted(temp_dir.glob(f"*subs*{ext}"), key=_subtitle_lang_rank)
        if sub_files:
            segments = load_subtitles(sub_files[0])
            if segments:
                total_words = sum(len(s['text'].split()) for s in segments)
                print(f"   ✅ Passo A OK (fallback local): {len(segments)} segmentos, {total_words} palavras")
                return segments, "youtube", None

    print("   ⚠️  Passo A falhou: Nenhuma legenda do YouTube encontrada")

    if not api_key:
        print("   ❌ Sem legendas do YouTube e sem GROQ_API_KEY: não dá para transcrever o áudio (Passo B)")
        print("      nem analisar os frames (Passo C). Configure a chave no .env (veja .env.example)")
        print("      ou use um vídeo com legendas automáticas.")
        return [], "failed", None

    if api_key:
        print("   Passo B: Tentando transcrição de áudio via Groq Whisper API...")
        audio_files = extract_audio_for_transcription(video_path, temp_dir)

        all_segments = []
        for audio_file, offset in audio_files:
            segments = transcribe_audio_groq(audio_file, api_key)
            for seg in segments:
                seg['start'] += offset
                seg['end'] += offset
            all_segments.extend(segments)
        all_segments.sort(key=lambda s: s['start'])

        if all_segments:
            total_words = sum(len(s['text'].split()) for s in all_segments)
            print(f"   ✅ Passo B OK: {len(all_segments)} segmentos, {total_words} palavras")

            if total_words < MIN_WORDS_FOR_AUDIO_TRANSCRIPTION:
                print(f"   ⚠️  Poucas palavras ({total_words} < {MIN_WORDS_FOR_AUDIO_TRANSCRIPTION}). Possível gameplay sem narração.")
            else:
                return all_segments, "groq_audio", None
        else:
            print("   ⚠️  Passo B falhou: Transcrição não retornou segmentos")

    print("   Passo C: Modo Visual Gameplay - extraindo frames para análise...")
    frame_paths = extract_key_frames(video_path, temp_dir)
    if not frame_paths:
        print("   ❌ Falha ao extrair frames")
        return [], "failed", None

    climax_moments = analyze_frames_with_ai(frame_paths, api_key)
    if not climax_moments:
        print("   ❌ Passo C não encontrou clímax confiáveis. Nenhum corte será gerado.")
        return [], "failed", None

    print(f"   ✅ Passo C OK: {len(climax_moments)} clímax identificados")
    for cm in climax_moments:
        mins = int(cm['timestamp'] // 60)
        secs = int(cm['timestamp'] % 60)
        print(f"      - {mins:02d}:{secs:02d} ({cm['reason']})")
    print(f"      Modo: Visual Gameplay (fluxo dedicado: IA → TTS → FFmpeg)")

    extra_data = {
        'frame_paths': frame_paths,
        'climax_moments': climax_moments
    }
    return [], "visual_gameplay", extra_data


def run_cmd(cmd, cwd=None, timeout: int | None = None):
    """Executa comando (lista de argumentos, sem shell) e retorna (sucesso, stdout, stderr)."""
    try:
        result = subprocess.run(cmd, capture_output=True, text=True,
                                cwd=cwd, encoding='utf-8', errors='replace', timeout=timeout)
        return result.returncode == 0, result.stdout.strip(), result.stderr.strip()
    except subprocess.TimeoutExpired as e:
        stdout = e.stdout.decode('utf-8', errors='replace') if e.stdout else ""
        stderr = e.stderr.decode('utf-8', errors='replace') if e.stderr else str(e)
        return False, stdout.strip(), stderr.strip()
    except Exception as e:
        return False, "", str(e)


def resolve_ffmpeg():
    """Define qual ffmpeg usar: bin/ffmpeg.exe se existir, senão o do PATH."""
    global FFMPEG
    if FFMPEG.exists():
        return True
    found = shutil.which("ffmpeg")
    if found:
        FFMPEG = Path(found)
        return True
    return False


def find_js_runtime():
    """Procura um runtime JavaScript que o yt-dlp usa para resolver os desafios do YouTube."""
    for name in ("deno", "node", "bun"):
        if shutil.which(name):
            return name
    return None


def ytdlp_js_args():
    """Argumentos de runtime JavaScript para o yt-dlp."""
    for name in ("deno", "node", "bun"):
        if shutil.which(name):
            return [] if name == "deno" else ["--js-runtimes", name]
    return []


def ensure_dirs():
    """Cria diretórios necessários."""
    OUTPUT_DIR.mkdir(exist_ok=True)
    TEMP_DIR.mkdir(exist_ok=True)


SUB_LANG_PRIORITY = ["pt-BR", "pt", "pt-PT", "en"]


def _subtitle_lang_rank(path):
    """Prioridade do idioma pelo nome do arquivo."""
    lang = Path(path.stem).suffix.lstrip('.')
    if lang in SUB_LANG_PRIORITY:
        return SUB_LANG_PRIORITY.index(lang)
    return len(SUB_LANG_PRIORITY)


def pick_subtitle_file(directory, name_glob):
    """Escolhe o arquivo de legenda."""
    for ext in (".json3", ".vtt", ".srt"):
        files = sorted(directory.glob(f"{name_glob}{ext}"), key=_subtitle_lang_rank)
        if files:
            return files[0]
    return None


# ========== HISTÓRICO DE CORTES (não repetir trechos entre execuções) ==========
HISTORICO_NOME = "_historico_cortes.json"   # fica em cortes_prontos/ (a interface ignora arquivos com "_")
HISTORICO_MARGEM_S = 15                     # folga (s) em volta de cada corte já feito
HISTORICO_MAX_SOBREPOSICAO = 0.2            # candidato com mais que isso do tamanho sobreposto = repetido
HISTORICO = None                            # preenchido no main()


def video_key_from_url(url):
    """Identificador estável do vídeo: o mesmo para links com &t=..., &pp=..., youtu.be e shorts."""
    url = (url or "").strip()
    match = re.search(r'(?:[?&]v=|youtu\.be/|/shorts/|/live/|/embed/)([A-Za-z0-9_-]{11})', url)
    if match:
        return "yt_" + match.group(1)
    return "url_" + hashlib.md5(url.lower().encode("utf-8")).hexdigest()[:12]


class HistoricoCortes:
    """Lembra quais trechos de cada vídeo já viraram corte, para as próximas execuções pularem.

    Cortes descartados na interface também contam como usados: foram vistos e recusados.
    Com ativo=False (--repetir) nada é filtrado, mas os novos cortes continuam sendo registrados.
    """

    def __init__(self, caminho, video_key, video_url="", ativo=True):
        self.caminho = Path(caminho)
        self.video_key = video_key
        self.video_url = video_url
        self.ativo = ativo
        self.dados = self._ler()

    def _ler(self):
        try:
            dados = json.loads(self.caminho.read_text(encoding="utf-8"))
            if isinstance(dados, dict) and isinstance(dados.get("videos"), dict):
                return dados
        except (OSError, ValueError):
            pass
        return {"versao": 1, "videos": {}}

    def _gravar(self):
        self.caminho.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.caminho.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.dados, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.caminho)

    def _cortes(self):
        video = self.dados["videos"].get(self.video_key) or {}
        return [c for c in video.get("cortes", []) if isinstance(c, dict)]

    def usados(self):
        """Intervalos (início, fim) em segundos já cortados deste vídeo."""
        faixas = []
        for c in self._cortes():
            try:
                faixas.append((float(c["inicio"]), float(c["fim"])))
            except (KeyError, TypeError, ValueError):
                continue
        return faixas

    def repetido(self, inicio, fim):
        """True se o intervalo cobre (quase) o mesmo trecho de um corte já feito."""
        if not self.ativo:
            return False
        duracao = max(fim - inicio, 0.001)
        for usado_ini, usado_fim in self.usados():
            sobreposto = min(fim, usado_fim + HISTORICO_MARGEM_S) - max(inicio, usado_ini - HISTORICO_MARGEM_S)
            if sobreposto > 0 and sobreposto / duracao > HISTORICO_MAX_SOBREPOSICAO:
                return True
        return False

    def filtrar(self, candidatos, chave_inicio="start", chave_fim="end"):
        """Devolve (candidatos_novos, quantos_foram_ignorados)."""
        if not self.ativo:
            return list(candidatos), 0
        novos = [c for c in candidatos if not self.repetido(c[chave_inicio], c[chave_fim])]
        return novos, len(candidatos) - len(novos)

    def registrar(self, inicio, fim, modo, arquivo="", titulo=""):
        video = self.dados["videos"].setdefault(self.video_key, {"url": self.video_url, "cortes": []})
        if self.video_url:
            video["url"] = self.video_url
        video.setdefault("cortes", []).append({
            "inicio": round(float(inicio), 2), "fim": round(float(fim), 2), "modo": modo,
            "arquivo": arquivo, "titulo": titulo, "quando": datetime.now().isoformat(timespec="seconds"),
        })
        self._gravar()

    def esquecer_video(self):
        self.dados["videos"].pop(self.video_key, None)
        self._gravar()

    def importar_existentes(self, pastas):
        """Marca como usados os cortes que já estão nas pastas (lê o .json ao lado de cada .mp4).

        Só use quando TODOS vieram deste vídeo: os cortes feitos antes do histórico existir não
        guardam de qual vídeo saíram. Retorna quantos foram marcados.
        """
        ja = {(round(a, 2), round(b, 2)) for a, b in self.usados()}
        novos = 0
        for pasta in pastas:
            pasta = Path(pasta)
            if not pasta.is_dir():
                continue
            for arq in sorted(pasta.glob("*.json")):
                if arq.name.startswith("_"):
                    continue
                try:
                    meta = json.loads(arq.read_text(encoding="utf-8"))
                    ini, fim = float(meta["clip_start"]), float(meta["clip_end"])
                except (OSError, ValueError, KeyError, TypeError):
                    continue
                if meta.get("video_id") not in (None, self.video_key) or (round(ini, 2), round(fim, 2)) in ja:
                    continue
                self.registrar(ini, fim, str(meta.get("modo") or "importado"), arq.with_suffix(".mp4").name,
                               str(meta.get("titulo_gancho") or ""))
                ja.add((round(ini, 2), round(fim, 2)))
                novos += 1
        return novos


def filtrar_repetidos(candidatos, chave_inicio="start", chave_fim="end"):
    """Tira dos candidatos os trechos já cortados antes (sem histórico ativo, não tira nada)."""
    if HISTORICO is None:
        return list(candidatos), 0
    return HISTORICO.filtrar(candidatos, chave_inicio, chave_fim)


def registrar_corte_no_historico(inicio, fim, modo, arquivo, titulo=""):
    """Anota um corte gerado com sucesso. Nunca derruba a geração."""
    if HISTORICO is None:
        return
    try:
        HISTORICO.registrar(inicio, fim, modo, Path(arquivo).name, titulo)
    except Exception as e:
        print(f"   ⚠️  Não foi possível atualizar o histórico de cortes: {e}")


def dica_historico_esgotado():
    """Mensagem para quando o histórico deixou poucos ou nenhum trecho novo."""
    if HISTORICO is not None and HISTORICO.ativo and HISTORICO.usados():
        print(f"   📚 Este vídeo já tem {len(HISTORICO.usados())} trecho(s) cortado(s) antes, ignorados nesta execução.")
        print("      Para permitir repetir trechos, use --repetir (na interface: \"Permitir repetir trechos\").")


def clean_filename(name):
    """Limpa nome de arquivo para uso no sistema."""
    return re.sub(r'[\\/*?:"<>|]', "_", name)[:100]


# Clientes do YouTube que o yt-dlp pode usar, do melhor palpite ao pior. None = o padrão do próprio yt-dlp (que
# escolhe os clientes certos para a versão instalada). Forçar "android,web" fazia o vídeo vir em 360p: o cliente
# android sem token só entrega o formato 360p. Por isso cada cliente é TESTADO (sem baixar nada) e vence o que oferece mais.
YT_CLIENT_LADDER = [None, "tv,web_safari", "web_safari", "mweb", "web", "android,web"]
YT_TARGET_HEIGHT = 1080
YT_PROBE_TIMEOUT = 150


def yt_client_args(client):
    """Argumentos do yt-dlp para um cliente da lista (None = nenhum, deixa o padrão)."""
    return ["--extractor-args", f"youtube:player_client={client}"] if client else []


def probe_youtube_height(url, client):
    """Maior altura (até YT_TARGET_HEIGHT) que o YouTube oferece para esse cliente, sem baixar. 0 se falhar."""
    cmd = [sys.executable, "-m", "yt_dlp", "--no-playlist", "--skip-download", "--no-warnings", "-J",
           *ytdlp_js_args(), *yt_client_args(client), url]
    try:
        ok, out, _ = run_cmd(cmd, timeout=YT_PROBE_TIMEOUT)
        start = out.find("{") if out else -1
        info = json.loads(out[start:]) if ok and start >= 0 else {}
    except Exception:
        return 0
    best = 0
    for f in (info.get("formats") or []) if isinstance(info, dict) else []:
        if not isinstance(f, dict) or f.get("vcodec") in (None, "none"):
            continue
        height = f.get("height")
        if isinstance(height, (int, float)) and best < height <= YT_TARGET_HEIGHT:
            best = int(height)
    return best


def choose_youtube_client(url, ladder=None, target=None):
    """Testa os clientes em ordem e devolve (cliente, altura). Para no primeiro que chega à altura desejada;
    senão, fica com o que ofereceu mais. Se nenhum responder, devolve o padrão (None, 0)."""
    ladder = YT_CLIENT_LADDER if ladder is None else ladder
    target = YT_TARGET_HEIGHT if target is None else target
    best_client, best_height = None, 0
    print("🔎 Procurando a melhor qualidade que o YouTube oferece para este vídeo...")
    for client in ladder:
        label = client or "padrão do yt-dlp"
        height = probe_youtube_height(url, client)
        print(f"   · cliente {label}: {'até ' + str(height) + 'p' if height else 'sem formatos de vídeo'}")
        if height > best_height:
            best_client, best_height = client, height
        if height >= target:
            break
    if best_height:
        print(f"✅ Vai baixar com o cliente {best_client or 'padrão do yt-dlp'} (até {best_height}p).")
    else:
        print("⚠️  Não consegui listar os formatos do vídeo; vou baixar do jeito padrão.")
    return best_client, best_height


FONTE_RESOLUCAO = None        # "LARGURAxALTURA" do vídeo baixado (vai para o .json do corte)
LOW_RES_HEIGHT = 1000         # abaixo disso (e com menos de 1800 px de largura) o vídeo de origem é considerado baixo


def ensure_download_quality(video_path, url, is_yt, ffmpeg_loc=None):
    """Confere a resolução do vídeo baixado e avisa se for baixa (câmera e gameplay perdem nitidez).

    A escolha do melhor cliente do YouTube acontece ANTES do download (choose_youtube_client); aqui só se registra
    o resultado (FONTE_RESOLUCAO, que vai para o .json) e se orienta quem ficou com vídeo pequeno.
    """
    global FONTE_RESOLUCAO
    try:
        w, h = get_video_dimensions(video_path)
    except Exception:
        return
    if not h:
        return
    FONTE_RESOLUCAO = f"{w}x{h}"
    print(f"📐 Resolução do vídeo baixado: {w}x{h}")
    if h >= LOW_RES_HEIGHT or w >= 1800:
        return
    if is_yt and not find_js_runtime():
        print("⚠️  O vídeo veio em baixa resolução. Sem Node.js/Deno o YouTube só entrega 360p/720p: instale o Node.js "
              "(https://nodejs.org), feche e abra o interface.bat de novo e gere os cortes outra vez.")
    elif is_yt:
        print("⚠️  O vídeo veio em baixa resolução mesmo testando os clientes do YouTube (veja as linhas \"cliente ...\" acima). "
              "Atualize o yt-dlp (pip install -U \"yt-dlp[default]\") e confira com: python -m yt_dlp -F LINK_DO_VIDEO. "
              "Se o -F também só lista até 360p, o vídeo original no YouTube é pequeno.")
    print(f"⚠️  O vídeo de origem tem só {w}x{h}: a câmera, que ocupa uma área pequena dele, vai ficar menos nítida quando ampliada.")


def download_video(url, output_prefix):
    """Baixa vídeo e áudio usando yt-dlp."""
    clean_url = clean_youtube_url(url)
    if clean_url != url:
        print(f"\n🔗 URL original: {url}")
        print(f"🔗 URL limpa: {clean_url}")
    url = clean_url

    is_yt = is_youtube_url(url)
    print(f"\n📥 Baixando vídeo: {url} {'(YouTube)' if is_yt else '(outra plataforma)'}")

    ffmpeg_loc = ["--ffmpeg-location", str(FFMPEG.parent)]
    video_path = TEMP_DIR / f"{output_prefix}_video.mp4"

    if is_yt:
        video_format = "bv*[height<=1080]+ba/b[height<=1080]"
        chosen_client, _ = choose_youtube_client(url)
        extractor_args = yt_client_args(chosen_client)
        js_args = ytdlp_js_args()
    else:
        video_format = "bestvideo[ext=mp4]+bestaudio[ext=m4a]/best[ext=mp4]/best"
        extractor_args = []
        js_args = []

    cmd = [
        sys.executable, "-m", "yt_dlp",
        *ffmpeg_loc,
        "--no-playlist",
        "--merge-output-format", "mp4",
        "-f", video_format,
        *js_args,
        "--rm-cache-dir",
        *extractor_args,
        "-o", str(video_path),
        url
    ]
    ok, _, err = run_cmd(cmd)
    if not ok or not video_path.exists():
        if is_yt:
            print(f"⚠️  Falha no download principal, tentando fallback com player_client=web...")
            cmd_fallback = [
                sys.executable, "-m", "yt_dlp",
                *ffmpeg_loc,
                "--no-playlist",
                "--merge-output-format", "mp4",
                "-f", video_format,
                *js_args,
                "--rm-cache-dir",
                "--extractor-args", "youtube:player_client=web",
                "-o", str(video_path),
                url
            ]
            ok, _, err = run_cmd(cmd_fallback)
            if not ok or not video_path.exists():
                print("⚠️  Tentando o modo antigo (player_client=android,web)...")
                ok, _, err = run_cmd([
                    sys.executable, "-m", "yt_dlp", *ffmpeg_loc, "--no-playlist", "--merge-output-format", "mp4",
                    "-f", video_format, *js_args, "--rm-cache-dir",
                    *yt_client_args("android,web"), "-o", str(video_path), url])
        if not ok or not video_path.exists():
            print(f"❌ Falha ao baixar vídeo: {err}")
            return None, None
    ensure_download_quality(video_path, url, is_yt, ffmpeg_loc)

    audio_path = TEMP_DIR / f"{output_prefix}_audio.m4a"
    audio_format = "bestaudio[ext=m4a]/bestaudio"
    if is_yt:
        audio_extractor_args = ["--extractor-args", "youtube:player_client=android,web"]
        audio_js_args = ytdlp_js_args()
    else:
        audio_extractor_args = []
        audio_js_args = []

    cmd = [
        sys.executable, "-m", "yt_dlp",
        *ffmpeg_loc,
        "--no-playlist",
        "-f", audio_format,
        *audio_js_args,
        "--rm-cache-dir",
        *audio_extractor_args,
        "-o", str(audio_path),
        url
    ]
    ok, _, err = run_cmd(cmd)
    if not ok:
        print(f"⚠️  Falha ao baixar áudio separado: {err}")

    sub_langs = "pt,pt-BR,pt-PT,en"
    if is_yt:
        sub_extractor_args = ["--extractor-args", "youtube:player_client=android,web"]
        sub_js_args = ytdlp_js_args()
    else:
        sub_extractor_args = []
        sub_js_args = []

    cmd = [
        sys.executable, "-m", "yt_dlp",
        *ffmpeg_loc,
        "--no-playlist",
        "--write-auto-sub",
        "--sub-lang", sub_langs,
        "--sub-format", "json3",
        "--skip-download",
        *sub_js_args,
        "--rm-cache-dir",
        *sub_extractor_args,
        "-o", str(TEMP_DIR / f"{output_prefix}_subs.%(ext)s"),
        url
    ]
    ok, _, err = run_cmd(cmd)

    subtitle_path = pick_subtitle_file(TEMP_DIR, f"{output_prefix}_subs*")

    print(f"✅ Vídeo: {video_path}")
    print(f"✅ Legendas: {subtitle_path if subtitle_path else 'NÃO ENCONTRADAS (fallback será tentado)'}")

    return video_path, subtitle_path


def parse_json3_subtitle(sub_path):
    """Parseia arquivo JSON3 do yt-dlp para lista de segmentos com timestamps."""
    try:
        with open(sub_path, 'r', encoding='utf-8') as f:
            data = json.load(f)

        segments = []
        for event in data.get('events', []):
            if 'segs' in event:
                start_ms = event.get('tStartMs', 0)
                dur_ms = event.get('dDurationMs', 0)
                text = ''.join(seg.get('utf8', '') for seg in event['segs'])
                text = text.replace('\n', ' ').strip()
                if text:
                    segments.append({
                        'start': start_ms / 1000.0,
                        'end': (start_ms + dur_ms) / 1000.0,
                        'text': text
                    })
        return segments
    except Exception as e:
        print(f"❌ Erro ao parsear JSON3: {e}")
        return []


def parse_vtt_subtitle(sub_path):
    """Parseia arquivo VTT para lista de segmentos."""
    segments = []
    try:
        with open(sub_path, 'r', encoding='utf-8') as f:
            content = f.read()

        blocks = re.split(r'\n\s*\n', content)
        for block in blocks:
            lines = block.strip().split('\n')
            idx = next((i for i, ln in enumerate(lines) if '-->' in ln), None)
            if idx is not None:
                time_line = lines[idx]
                text = re.sub(r'<[^>]+>', '', ' '.join(lines[idx + 1:])).strip()
                times = re.findall(r'(\d+):(\d+):(\d+[\.,]\d+)', time_line)
                if len(times) == 2:
                    start = float(times[0][0]) * 3600 + float(times[0][1]) * 60 + float(times[0][2].replace(',', '.'))
                    end = float(times[1][0]) * 3600 + float(times[1][1]) * 60 + float(times[1][2].replace(',', '.'))
                    if text:
                        segments.append({'start': start, 'end': end, 'text': text})
    except Exception as e:
        print(f"❌ Erro ao parsear VTT: {e}")
    return segments


def parse_srt_subtitle(sub_path):
    """Parseia arquivo SRT para lista de segmentos."""
    segments = []
    try:
        with open(sub_path, 'r', encoding='utf-8') as f:
            content = f.read()

        blocks = re.split(r'\n\s*\n', content.strip())
        for block in blocks:
            lines = block.strip().split('\n')
            if len(lines) >= 3 and '-->' in lines[1]:
                time_line = lines[1]
                text = ' '.join(lines[2:]).strip()
                times = re.findall(r'(\d+):(\d+):(\d+[\.,]\d+)', time_line)
                if len(times) == 2:
                    start = float(times[0][0]) * 3600 + float(times[0][1]) * 60 + float(times[0][2].replace(',', '.'))
                    end = float(times[1][0]) * 3600 + float(times[1][1]) * 60 + float(times[1][2].replace(',', '.'))
                    if text:
                        segments.append({'start': start, 'end': end, 'text': text})
    except Exception as e:
        print(f"❌ Erro ao parsear SRT: {e}")
    return segments


def dedupe_segments(segments):
    """Remove repetições das legendas automáticas do YouTube."""
    result = []
    prev_raw = []
    for seg in sorted(segments, key=lambda s: (s['start'], s['end'])):
        words = seg['text'].split()
        if not words:
            continue
        raw = list(words)
        if result:
            prev = result[-1]
            prev_words = prev_raw
            for k in range(min(len(prev_words), len(words)), 0, -1):
                if prev_words[-k:] == words[:k] and (k >= 2 or k == len(words)):
                    words = words[k:]
                    break
            if not words:
                prev['end'] = max(prev['end'], seg['end'])
                prev_raw = raw
                continue
            if prev['start'] < seg['start'] < prev['end']:
                prev['end'] = seg['start']
        prev_raw = raw
        result.append({'start': seg['start'], 'end': seg['end'], 'text': ' '.join(words)})
    return result


def load_subtitles(sub_path):
    """Carrega legendas baseado na extensão e remove repetições."""
    if not sub_path or not sub_path.exists():
        return []

    ext = sub_path.suffix.lower()
    if ext == '.json3':
        segments = parse_json3_subtitle(sub_path)
    elif ext == '.vtt':
        segments = parse_vtt_subtitle(sub_path)
    elif ext == '.srt':
        segments = parse_srt_subtitle(sub_path)
    else:
        return []
    return dedupe_segments(segments)


def merge_subtitle_segments(segments, max_chars=500):
    """Agrupa segmentos de legenda em blocos maiores para análise."""
    if not segments:
        return []

    merged = []
    current_text = ""
    current_start = None

    for seg in segments:
        if current_start is None:
            current_start = seg['start']
        current_text += " " + seg['text']
        current_end = seg['end']

        if len(current_text) >= max_chars:
            merged.append({
                'start': current_start,
                'end': current_end,
                'text': current_text.strip()
            })
            current_text = ""
            current_start = None

    if current_text:
        merged.append({
            'start': current_start,
            'end': segments[-1]['end'],
            'text': current_text.strip()
        })

    return merged


def score_segment(text, start, _end, duration, total_duration):
    """Pontua um segmento para potencial viral."""
    score = 0
    text_lower = text.lower()

    if TARGET_DURATION_MIN <= duration <= TARGET_DURATION_MAX:
        score += 30
    elif 25 <= duration <= 60:
        score += 20
    elif 20 <= duration <= 65:
        score += 10

    hook_words = text_lower.split()[:5]
    hook_text = ' '.join(hook_words)

    hook_patterns = [
        r'\b(nunca|jamais|impossível|incrível|surpreendente|chocante|segredo|truque|dica|como)\b',
        r'\b(você\s+(não\s+)?precisa|você\s+(não\s+)?deve|pare\s+de|comece\s+a)\b',
        r'\b(o\s+maior|a\s+maior|top\s+\d+|melhor|pior|errado|certo)\b',
        r'\b(grátis|gratuito|dinheiro|rico|milionário|sucesso|falha|erro)\b',
        r'[?!]{1,3}$',
        r'\b(olha\s+só|veja\s+só|preste\s+atenção|atenção)\b',
    ]
    for pattern in hook_patterns:
        if re.search(pattern, hook_text):
            score += 15
            break

    end_words = text_lower.split()[-8:]
    end_text = ' '.join(end_words)
    conclusion_patterns = [
        r'\b(por\s+isso|então|logo|conclusão|resumo|resumindo|finalment)\b',
        r'\b(agora\s+você\s+sabe|fica\s+a\s+dica|anote\s+aí|compartilhe)\b',
        r'\b(inscreva|like|comente|siga|baixe|link\s+na\s+bio)\b',
        r'[.]{3}$',
        r'(?!.*\b(mas|porém|entretanto)\b).*[.!?]$',
    ]
    for pattern in conclusion_patterns:
        if re.search(pattern, end_text):
            score += 15
            break

    value_keywords = ['passo', 'passos', 'etapa', 'etapas', 'como', 'porque', 'porquê',
                      'resultado', 'resultados', 'antes', 'depois', 'transformou',
                      'mudei', 'aprendi', 'descobri', 'testei', 'funciona', 'prova',
                      'provas', 'números', 'dados', 'estudo', 'pesquisa', 'ciência',
                      'técnica', 'método', 'estratégia', 'segredo', 'truque']
    value_count = sum(1 for kw in value_keywords if kw in text_lower)
    score += min(value_count * 3, 20)

    position_ratio = start / total_duration if total_duration > 0 else 0
    if position_ratio < 0.15:
        score += 10
    elif 0.15 <= position_ratio < 0.4:
        score += 5
    elif position_ratio >= 0.8:
        score += 10

    visual_keywords = ['olha', 'veja', 'mostro', 'mostra', 'aqui', 'tela', 'gráfico',
                       'imagem', 'foto', 'vídeo', 'demo', 'demonstração']
    visual_count = sum(1 for kw in visual_keywords if kw in text_lower)
    score += min(visual_count * 2, 10)

    direct_patterns = [r'\bvocê\b', r'\bseu\b', r'\bsua\b', r'\bte\b', r'\btu\b']
    direct_count = sum(1 for p in direct_patterns if re.search(p, text_lower))
    score += min(direct_count * 2, 10)

    return score


def find_best_clips(segments, video_duration, num_clips=NUM_CLIPS):
    """Identifica os melhores trechos para cortes virais."""
    if not segments:
        return []

    merged = merge_subtitle_segments(segments)
    total_duration = video_duration

    candidates = []
    window_sizes = list(range(TARGET_DURATION_MIN, TARGET_DURATION_MAX + 1, 5))

    for window in window_sizes:
        step = window // 3
        start = 0
        while start + window <= total_duration:
            end = start + window
            window_text = ""
            for seg in merged:
                if seg['end'] <= start:
                    continue
                if seg['start'] >= end:
                    break
                overlap_start = max(seg['start'], start)
                overlap_end = min(seg['end'], end)
                if overlap_end > overlap_start:
                    prop = (overlap_end - overlap_start) / (seg['end'] - seg['start'])
                    words = seg['text'].split()
                    n_words = max(1, int(len(words) * prop))
                    window_text += " " + ' '.join(words[:n_words])

            if len(window_text.strip()) > 100:
                score = score_segment(window_text.strip(), start, end, window, total_duration)
                candidates.append({
                    'start': start,
                    'end': end,
                    'duration': window,
                    'text': window_text.strip(),
                    'score': score
                })
            start += step

    candidates.sort(key=lambda x: x['score'], reverse=True)

    candidates, ignorados = filtrar_repetidos(candidates)
    if ignorados:
        print(f"   🚫 {ignorados} janela(s) ignorada(s) por repetirem cortes já feitos deste vídeo")

    selected = []
    for c in candidates:
        overlap = False
        for s in selected:
            if not (c['end'] <= s['start'] or c['start'] >= s['end']):
                overlap = True
                break
        if not overlap:
            selected.append(c)
            if len(selected) >= num_clips:
                break

    if len(selected) < num_clips:
        for c in candidates:
            if c not in selected:
                selected.append(c)
                if len(selected) >= num_clips:
                    break

    return selected[:num_clips]


def segments_in_range(segments, start, end):
    """Segmentos da transcrição que pertencem ao intervalo (pelo menos 50% dentro dele)."""
    found = []
    for seg in segments:
        seg_start, seg_end = seg['start'], seg['end']
        duration = seg_end - seg_start
        if duration <= 0 or seg_end <= start or seg_start >= end:
            continue
        overlap = min(seg_end, end) - max(seg_start, start)
        if overlap / duration >= 0.5:
            found.append(seg)
    return found


def real_text_for_range(segments, start, end):
    """Texto REAL (da transcrição) de um intervalo: retorna (texto, palavras, palavras_por_segundo)."""
    text = ' '.join(seg['text'].strip() for seg in segments_in_range(segments, start, end)).strip()
    words = len(text.split())
    return text, words, words / max(end - start, 0.001)


def has_enough_speech(words, words_per_second):
    """True se o trecho tem fala suficiente para legenda, título e texto fazerem sentido."""
    return words >= GAMEPLAY_MIN_CLIP_WORDS and words_per_second >= GAMEPLAY_MIN_WORDS_PER_SECOND


_GREETING_RE = re.compile(
    r"^\s*(salve|e a[ií],? galera|fala,? (galera|rapaziada|pessoal)|vamos l[aá]|ent[aã]o,? pessoal|boa (noite|tarde|dia)|bem[- ]vindos?)",
    re.I)
_LAUGH_RE = re.compile(r"\[(risos?|risadas?|gargalhadas?)\]|\b(k{3,}|(ha){2,}|(rs){2,})\b", re.I)
_INTENSE_WORDS = ("meu deus", "não acredito", "nao acredito", "caramba", "socorro", "que isso", "loucura",
                  "impossível", "impossivel", "mentira", "inacreditável", "inacreditavel", "olha isso", "nossa")


def local_moment_score(text, words_per_second):
    """Nota local (0 a ~9) de um trecho real: fala, risadas, exclamações, palavras de reação.

    Serve para escolher QUAIS candidatos a IA vai ver. Não tem pretensão de ser o julgamento final.
    """
    score = min(words_per_second, 2.5) / 2.5 * 3.0
    score += min(len(_LAUGH_RE.findall(text)), 3) * 0.8
    score += min(text.count('!'), 4) * 0.4
    score += min(text.count('?'), 3) * 0.2
    lower = text.lower()
    score += min(sum(1 for w in _INTENSE_WORDS if w in lower), 3) * 0.6
    if _GREETING_RE.search(text):
        score -= 2.0
    return round(max(score, 0.0), 2)


def build_gameplay_candidates(segments, video_duration):
    """Monta candidatos a corte a partir da transcrição REAL, em todo o vídeo.

    Início e fim ficam em limites de fala (segmentos); o texto é o que foi realmente dito no
    intervalo. Trechos sem fala suficiente não viram candidatos.
    """
    segs = sorted((s for s in segments if s.get('text', '').strip() and s['end'] > s['start']),
                  key=lambda s: s['start'])
    if not segs:
        return []
    target = (GAMEPLAY_CLIP_DURATION_MIN + GAMEPLAY_CLIP_DURATION_MAX) / 2
    candidates = []
    last_start = -1e9
    for i, first in enumerate(segs):
        if first['start'] - last_start < GAMEPLAY_CANDIDATE_STEP:
            continue
        start = max(0.0, first['start'] - GAMEPLAY_PAD_BEFORE)
        if start + GAMEPLAY_CLIP_DURATION_MIN > video_duration:
            break
        best_end, best_gap = None, None
        k = i
        while k < len(segs) and segs[k]['end'] - start <= GAMEPLAY_CLIP_DURATION_MAX:
            duration = segs[k]['end'] - start
            if duration >= GAMEPLAY_CLIP_DURATION_MIN:
                ends_sentence = bool(re.search(r'[.!?…]["”\']?$', segs[k]['text'].strip()))
                gap = abs(duration - target) - (3 if ends_sentence else 0)
                if best_gap is None or gap < best_gap:
                    best_gap, best_end = gap, segs[k]['end']
            k += 1
        if best_end is None:
            end = min(start + target, video_duration)
        else:
            end = min(best_end + GAMEPLAY_PAD_AFTER, start + GAMEPLAY_CLIP_DURATION_MAX, video_duration)
        if end - start < GAMEPLAY_CLIP_DURATION_MIN:
            continue
        text, words, wps = real_text_for_range(segs[i:k + 1], start, end)
        if not has_enough_speech(words, wps):
            continue
        candidates.append({
            'start': start, 'end': end, 'duration': end - start,
            'text': text, 'words': words, 'wps': round(wps, 2),
            'local_score': local_moment_score(text, wps),
        })
        last_start = first['start']
    return candidates


def select_band_candidates(candidates, band_start, band_end, limit):
    """Os melhores candidatos (nota local) de uma faixa, sem sobreposição entre si."""
    pool = sorted((c for c in candidates if band_start <= c['start'] < band_end),
                  key=lambda c: c['local_score'], reverse=True)
    chosen = []
    for cand in pool:
        if all(abs(cand['start'] - other['start']) >= GAMEPLAY_CLIP_DURATION_MAX for other in chosen):
            chosen.append(cand)
        if len(chosen) >= limit:
            break
    return sorted(chosen, key=lambda c: c['start'])


def _clean_hook_title(value):
    value = re.sub(r'["“”\'*#]+', '', str(value or '')).strip()
    value = re.sub(r'[.!?…,;:]+$', '', value)
    return ' '.join(value.split()[:5]).upper()


def _clean_hook_question(value):
    value = re.sub(r'["“”\'*#]+', '', str(value or '')).strip()
    words = value.split()[:4]
    return (' '.join(words).rstrip('?!.… ') + '?') if words else ''


def analyze_band_with_ai(candidates, api_key, limit=None):
    """A IA ESCOLHE entre candidatos reais numerados; não calcula tempo nem escreve o texto.

    Retorna a lista dos candidatos escolhidos (com score, motivo e, se houver, o gancho), uma lista
    vazia se a IA não achou nada bom, ou None se a chamada falhou (quem chama usa a nota local).
    `limit`: quantos a IA pode devolver (padrão GAMEPLAY_CLIPS_PER_BAND; o vídeo longo pede mais).
    """
    if not candidates:
        return []
    limit = limit or GAMEPLAY_CLIPS_PER_BAND
    listing = "\n".join(
        f"[{n}] {c['text'][:GAMEPLAY_CANDIDATE_TEXT_CHARS]}" for n, c in enumerate(candidates, 1))
    prompt = (
        "Você é um editor especialista em Shorts/TikTok/Reels de games. Abaixo estão TRECHOS REAIS de uma "
        "live, já recortados e numerados. O texto de cada trecho é a transcrição EXATA do que o streamer "
        f"disse nele. Escolha os {limit} melhores para cortes virais.\n\n"
        "ACEITE: reação explosiva, pergunta intrigante, história engraçada ou chocante, clutch/vitória, "
        "fail épico, descoberta, frase de impacto, risada.\n"
        "REJEITE: saudações, enrolação, explicação de contexto, trechos sem graça e textos sem sentido "
        "(transcrição ruim).\n\n"
        f"TRECHOS:\n{listing}\n\n"
        "Responda APENAS com JSON válido, uma lista de até "
        f"{limit} objetos:\n"
        '[{"id": 3, "score": 8.5, "reason": "motivo curto (máx 50 caracteres)", '
        '"hook_title": "TÍTULO EM CAIXA ALTA, MÁX 5 PALAVRAS", "pergunta_cta": "PERGUNTA CURTA?"}]\n\n'
        "Regras:\n"
        "- id: o número do trecho; use SÓ números da lista.\n"
        "- score: de 0 a 10.\n"
        "- hook_title e pergunta_cta: baseados SOMENTE no texto do trecho escolhido. NÃO invente fatos, "
        "nomes nem acontecimentos. Se o texto não fizer sentido, use \"\" nos dois.\n"
        "- Se nenhum trecho for bom, responda []."
    )
    answer = groq_chat_with_fallback([{"role": "user", "content": prompt}], api_key,
                                     get_text_models_to_try, max_tokens=1500, temperature=0.3)
    if not answer:
        return None
    data = extract_json(answer)
    if not isinstance(data, list):
        return None

    picked, used = [], set()
    for item in data:
        if not isinstance(item, dict):
            continue
        try:
            idx = int(item.get('id'))
            score = float(item.get('score', 0))
        except (TypeError, ValueError):
            continue
        if not (1 <= idx <= len(candidates)) or idx in used or score < 3.0:
            continue
        used.add(idx)
        cand = dict(candidates[idx - 1])
        title = _clean_hook_title(item.get('hook_title'))
        question = _clean_hook_question(item.get('pergunta_cta'))
        cand.update({
            'score': min(score, 10.0),
            'reason': str(item.get('reason', '')).strip()[:50],
            'fonte': 'ia',
        })
        if title and question:
            cand['hook_title'] = title
            cand['hook_data'] = {'titulo_gancho': title, 'pergunta_cta': question,
                                 'nota': int(min(score, 10.0) * 10)}
        picked.append(cand)
        if len(picked) >= limit:
            break
    return picked


def score_bands(all_pool, video_duration, api_key, per_band=GAMEPLAY_CANDIDATES_PER_BAND, limit=None):
    """Dá nota aos candidatos faixa a faixa (IA; se a IA falhar numa faixa, usa a nota local).

    Devolve todos os candidatos que receberam nota (cada um com score, reason, fonte e, às vezes, hook_data).
    `per_band`: quantos candidatos reais a IA vê por faixa; `limit`: quantos ela pode devolver por faixa.
    """
    limit = limit or GAMEPLAY_CLIPS_PER_BAND
    band_duration = video_duration / GAMEPLAY_TIME_BANDS
    all_candidates = []

    for band_idx in range(GAMEPLAY_TIME_BANDS):
        band_start = band_idx * band_duration
        band_end = min((band_idx + 1) * band_duration, video_duration)
        print(f"   📍 Faixa {band_idx + 1}/{GAMEPLAY_TIME_BANDS}: {band_start/60:.1f}min - {band_end/60:.1f}min")

        pool = select_band_candidates(all_pool, band_start, band_end, per_band)
        if not pool:
            print("      ⚠️  Sem trechos com fala suficiente nesta faixa")
            continue

        picks = analyze_band_with_ai(pool, api_key, limit=limit)
        if picks is None:
            print("      ⚠️  IA indisponível nesta faixa: usando a nota local (fala, risadas, exclamações)")
            picks = []
            for cand in sorted(pool, key=lambda c: c['local_score'], reverse=True)[:limit]:
                cand = dict(cand)
                cand.update({'score': min(cand['local_score'], 10.0), 'fonte': 'local',
                             'reason': 'trecho com mais fala e reação (sem IA)'})
                picks.append(cand)
        for cand in picks:
            cand['band'] = band_idx + 1
        all_candidates.extend(picks)
    return all_candidates


def select_spaced_clips(all_candidates, segments, num_clips):
    """Dos candidatos com nota, escolhe os N melhores com espaço entre si (anti-repetição) e confere a fala real."""
    all_candidates = sorted(all_candidates, key=lambda x: x['score'], reverse=True)

    print(f"\n🔍 Aplicando filtro anti-repetição (mínimo {GAMEPLAY_MIN_GAP_SECONDS}s entre cortes)...")
    selected = []
    for c in all_candidates:
        too_close = False
        for s in selected:
            if abs(c['start'] - s['start']) < GAMEPLAY_MIN_GAP_SECONDS:
                too_close = True
                print(f"      ⏭️  Descartado: {c['start']/60:.1f}min (próximo de {s['start']/60:.1f}min)")
                break
        if not too_close:
            selected.append(c)
            print(f"      ✅ Selecionado: {c['start']/60:.1f}min - Score: {c['score']:.1f} - {c.get('reason', '')}")
            if len(selected) >= num_clips:
                break

    if len(selected) < num_clips:
        print(f"   ⚠️  Apenas {len(selected)} cortes com espaçamento de 5min. Relaxando filtro...")
        for gap in [180, 120, 60, 0]:
            selected = []
            for c in all_candidates:
                too_close = False
                for s in selected:
                    if abs(c['start'] - s['start']) < gap:
                        too_close = True
                        break
                if not too_close:
                    selected.append(c)
                    if len(selected) >= num_clips:
                        break
            if len(selected) >= num_clips:
                print(f"   ✅ Conseguiu {len(selected)} cortes com espaçamento de {gap}s")
                break

    for c in selected:
        if c['duration'] < GAMEPLAY_CLIP_DURATION_MIN:
            c['end'] = c['start'] + GAMEPLAY_CLIP_DURATION_MIN
            c['duration'] = GAMEPLAY_CLIP_DURATION_MIN
        elif c['duration'] > GAMEPLAY_CLIP_DURATION_MAX:
            c['end'] = c['start'] + GAMEPLAY_CLIP_DURATION_MAX
            c['duration'] = GAMEPLAY_CLIP_DURATION_MAX
        # o texto SEMPRE vem da transcrição do intervalo final (nunca do que a IA escreveu)
        c['text'], c['words'], c['wps'] = real_text_for_range(segments, c['start'], c['end'])
        c['wps'] = round(c['wps'], 2)

    selected = [c for c in selected if has_enough_speech(c['words'], c['wps'])]

    print(f"\n🎯 {len(selected)} cortes finais selecionados:")
    for i, c in enumerate(selected, 1):
        print(f"  {i}. {c['start']:.1f}s - {c['end']:.1f}s ({c['duration']:.1f}s) | Score: {c['score']:.1f}")
        print(f"     Motivo: {c.get('reason', 'N/A')}")
        print(f"     Gancho: {c.get('hook_title', 'N/A')}")
        print(f"     Fala real ({c['words']} palavras, {c['wps']}/s): {c['text'][:120]}...")

    return selected[:num_clips]


def assistir_candidatos(video_path, candidatos, api_key, limite, combinar=True):
    """A IA ASSISTE os melhores candidatos (quadros + fala, modelo de visão do Groq) antes de virarem corte. Ver visao.py.

    Vetado sai da lista; com `combinar` a nota mistura fala e visão. Sem vídeo, sem chave ou com CORTES_VISAO=0: nada muda.
    """
    import visao
    if not video_path or not candidatos or not limite or not visao.ligada(api_key):
        return candidatos
    ordenados = sorted(candidatos, key=lambda c: float(c.get('score') or 0), reverse=True)
    print(f"\n👁️  A IA vai ASSISTIR os {min(limite, len(ordenados))} melhor(es) trecho(s) (imagem + fala) antes de escolher...")

    def chat(mensagens):
        return groq_chat_with_fallback(mensagens, api_key, get_vision_models_to_try, max_tokens=1500, temperature=0.2,
                                       timeout=90)

    def um(c):
        return visao.assistir(video_path, c['start'], c['end'], c.get('text', ''), ffmpeg=FFMPEG, chat=chat,
                              pasta=TEMP_DIR / "visao", executar=lambda cmd: run_cmd(cmd, timeout=60)[0])

    restantes = visao.revisar(ordenados, um, limite, combinar=combinar)
    if not restantes:
        print(f"   ⚠️  A IA assistiu {min(limite, len(ordenados))} trecho(s) e descartou todos (menu, tela parada, carregamento...). "
              "Se o vídeo tem pouca imagem ou baixa qualidade e você quer cortes mesmo assim, coloque CORTES_VISAO=0 no .env "
              "e gere de novo.")
    return restantes


def limite_visao_cortes(num_clips):
    """Quantos candidatos a IA assiste para N cortes: o dobro (mínimo 6), até visao.MAX_CORTES."""
    import visao
    return min(visao.MAX_CORTES, max(int(num_clips or 0) * 2, 6))


def find_best_clips_gameplay_ai(segments, video_duration, api_key, num_clips=GAMEPLAY_DEFAULT_CLIPS, video_path=None):
    """Seleciona os melhores trechos do modo Gameplay: candidatos reais + escolha da IA (+ a IA assistindo, com o vídeo)."""
    if not segments or not api_key:
        print("   ⚠️  Sem segmentos ou API key, usando método tradicional...")
        return find_best_clips(segments, video_duration, num_clips)

    print(f"\n🤖 Modo Gameplay IA: montando candidatos a partir da transcrição real...")
    all_pool = build_gameplay_candidates(segments, video_duration)
    print(f"   🧩 {len(all_pool)} trechos candidatos com fala suficiente em todo o vídeo")
    all_pool, ignorados = filtrar_repetidos(all_pool)
    if ignorados:
        print(f"   🚫 {ignorados} candidato(s) ignorado(s) por repetirem cortes já feitos deste vídeo; restam {len(all_pool)}")
    if not all_pool:
        if ignorados:
            print("   ⚠️  Todos os trechos com fala deste vídeo já foram cortados antes.")
            dica_historico_esgotado()
            return []
        print("   ⚠️  Nenhum trecho com fala suficiente, usando método tradicional...")
        return find_best_clips(segments, video_duration, num_clips)

    all_candidates = score_bands(all_pool, video_duration, api_key)
    if not all_candidates:
        print("   ⚠️  IA não retornou candidatos, usando método tradicional...")
        return find_best_clips(segments, video_duration, num_clips)
    all_candidates = assistir_candidatos(video_path, all_candidates, api_key, limite_visao_cortes(num_clips))
    if not all_candidates:
        print("   ⚠️  A IA assistiu e descartou todos os trechos: nenhum corte novo.")
        return []

    return select_spaced_clips(all_candidates, segments, num_clips)


def analyze_gameplay_video(segments, video_duration, api_key, num_clips, want_long, video_path=None):
    """Devolve (cortes curtos, momentos com nota para o vídeo longo ou None).

    Sem vídeo longo é o caminho de sempre. Com ele, UMA análise (a mesma transcrição e as mesmas notas da IA)
    alimenta os dois: os cortes curtos saem do topo e o vídeo longo usa os momentos com nota alta.
    """
    if not want_long:
        return find_best_clips_gameplay_ai(segments, video_duration, api_key, num_clips, video_path), None
    if not segments or not api_key:
        print("   ⚠️  O vídeo longo precisa da transcrição e da GROQ_API_KEY (as notas vêm da IA): ele não será gerado.")
        clips = find_best_clips_gameplay_ai(segments, video_duration, api_key, num_clips, video_path) if num_clips > 0 else []
        return clips, None

    print("\n🤖 Modo Gameplay IA (cortes + vídeo longo): montando candidatos a partir da transcrição real...")
    pool = build_gameplay_candidates(segments, video_duration)
    print(f"   🧩 {len(pool)} trechos candidatos com fala suficiente em todo o vídeo")
    scored = score_bands(pool, video_duration, api_key, per_band=LONGO_CANDIDATOS_POR_FAIXA,
                         limit=LONGO_CANDIDATOS_POR_FAIXA)
    if scored:                                              # UMA vez assistido serve aos cortes e ao vídeo longo
        import visao
        scored = assistir_candidatos(video_path, scored, api_key, visao.MAX_LONGO)
    clips = []
    if num_clips > 0:
        if not scored:
            print("   ⚠️  IA não retornou candidatos, usando método tradicional para os cortes...")
            clips = find_best_clips(segments, video_duration, num_clips)
        else:
            novos, ignorados = filtrar_repetidos(scored)         # só os cortes respeitam o histórico; o vídeo longo não
            if ignorados:
                print(f"   🚫 {ignorados} candidato(s) ignorado(s) nos cortes curtos por repetirem cortes já feitos deste vídeo")
            if novos:
                clips = select_spaced_clips([dict(c) for c in novos], segments, num_clips)
            elif ignorados:
                print("   ⚠️  Todos os trechos com nota deste vídeo já viraram cortes antes.")
                dica_historico_esgotado()
    return clips, scored


def _gravar_longo(video_path, escolhidos, resumo, segments, alvo_s, url=None, video_id=None, streamer=None, extra=None, extra_fn=None):
    """Monta o bruto do vídeo longo com os `escolhidos` e grava o .json ao lado. Devolve o caminho do .json ou None.

    `extra_fn(montado)` -> campos a mais do .json que dependem do vídeo já montado (o vídeo recriado calcula a legenda da
    narração com os tempos reais de cada cena)."""
    import longos
    nome = longos.nome_do_video()
    pasta = Path(longos.PASTA)
    bruto = pasta / longos.PASTA_BRUTOS / nome
    montado = longos.montar_bruto(video_path, escolhidos, bruto, TEMP_DIR, FFMPEG.as_posix(), run_cmd,
                                  get_video_duration, log=print)
    if not montado:
        return None
    if extra_fn:
        extra = {**(extra or {}), **extra_fn(montado)}
    meta = longos.metadados(montado["momentos"], segments, montado["duracao_s"], alvo_s, resumo, url=url,
                            video_id=video_id, streamer=streamer, fonte_resolucao=FONTE_RESOLUCAO, extra=extra)
    json_path = pasta / (Path(nome).stem + ".json")
    try:
        tmp = json_path.with_name(json_path.name + ".tmp")
        tmp.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(str(tmp), str(json_path))
    except OSError as erro:
        print(f"   ❌ Não foi possível salvar os dados do vídeo longo: {erro}")
        try:
            bruto.unlink()
        except OSError:
            pass
        return None
    print(f"✅ Vídeo longo bruto salvo: {bruto} ({montado['duracao_s'] / 60:.1f} min, {len(montado['momentos'])} momentos)")
    return json_path


def curar_historia(candidatos, alvo_s, streamer, api_key):
    """A IA monta a HISTÓRIA do vídeo longo: escolhe os momentos que se conectam e escreve um capítulo para cada um.

    Devolve (escolhidos, resumo) como `longos.selecionar`, ou None se não deu (sem chave, poucos momentos, IA fora do ar ou
    resposta ruim): quem chama volta à escolha só por nota. Ver longos/historia.py.
    """
    import longos
    historia = longos.historia
    if not api_key:
        return None
    lista = historia.candidatos_para_ia(candidatos)
    if len(lista) < historia.MIN_CANDIDATOS:
        return None
    print(f"   📖 A IA vai montar a história com {len(lista)} momento(s) (os que se conectam; os soltos ficam de fora)...")
    resposta = groq_chat_with_fallback([{"role": "user", "content": historia.montar_prompt(lista, alvo_s, streamer)}],
                                       api_key, get_text_models_to_try, max_tokens=3000, temperature=0.3)
    plano = historia.interpretar(extract_json(resposta), len(lista))
    if not plano:
        print("   ⚠️  A IA não montou a história (sem resposta útil): o vídeo longo usa só a nota dos momentos.")
        return None
    return historia.escolher(lista, plano, alvo_s)


def _escolher_longo(candidatos, alvo_min, curar=False, streamer=None, **opcoes):
    """Escolhe os momentos e conta o que aconteceu (mesmo texto para o vídeo e para a live). (escolhidos, resumo) ou (None, resumo).

    `curar=True`: a IA tenta montar a história (momentos que se conectam + capítulos); se não der, vale a escolha só por nota.
    """
    import longos
    escolhidos, resumo = None, None
    if curar and not opcoes.get("alternar"):
        try:
            curado = curar_historia(candidatos, alvo_min * 60, streamer, get_groq_key())
        except Exception as erro:                                       # noqa: BLE001 - a história nunca derruba o vídeo longo
            print(f"   ⚠️  Erro ao montar a história ({erro}): o vídeo longo usa só a nota dos momentos.")
            curado = None
        if curado and curado[1]["viavel"]:
            escolhidos, resumo = curado
            h = resumo["historia"]
            print(f"   📖 História: {h['tema'] or '(sem tema)'}")
            print(f"      {h['ia']} momento(s) escolhido(s) pela IA"
                  + (f", {h['completados']} completado(s) por nota" if h["completados"] else "")
                  + (f", {h['cenas_juntas']} união(ões) de momentos vizinhos em uma cena" if h["cenas_juntas"] else ""))
        elif curado:
            print(f"   ⚠️  A história da IA não deu um vídeo longo ({curado[1]['motivo']}): usando só a nota dos momentos.")
    if escolhidos is None:
        escolhidos, resumo = longos.selecionar(candidatos, alvo_min * 60, **opcoes)
    print(f"   🧮 {resumo['elegiveis']} momento(s) com nota {longos.NOTA_MINIMA:g} ou mais; "
          f"{resumo['escolhidos']} escolhido(s), {resumo['total_s'] / 60:.1f} min")
    if resumo["motivo"]:
        print(f"   ⚠️  {resumo['motivo']}")
    if not resumo["viavel"]:
        return None, resumo
    for i, c in enumerate(escolhidos, 1):
        print(f"  {i}. {c['start']:.1f}s - {c['end']:.1f}s ({c['duration']:.1f}s) | Nota: {float(c['score']):.1f} | "
              f"{c.get('capitulo') or c.get('reason', '')}")
    return escolhidos, resumo


def analyze_second_source(url, api_key, streamer=None):
    """Segundo vídeo do vídeo longo (outro streamer): baixa, transcreve e dá nota aos momentos, como no primeiro.

    Devolve {video, url, streamer, segmentos, scored, duracao} ou None (com o motivo no log). NUNCA levanta erro: o vídeo
    longo cai de volta para a primeira fonte e os cortes já feitos não se perdem.
    """
    global FONTE_RESOLUCAO
    try:
        url_limpa = clean_youtube_url(url)
        print("\n" + "=" * 60)
        print("🎞️  SEGUNDO VÍDEO do vídeo longo (outro streamer)")
        print("=" * 60)
        resolucao = FONTE_RESOLUCAO                      # o .json guarda a resolução do PRIMEIRO vídeo
        video, legenda = download_video(url, "f2_" + hashlib.md5(url.encode()).hexdigest()[:10])
        FONTE_RESOLUCAO = resolucao
        if not video:
            print("   ⚠️  Não consegui baixar o segundo vídeo: o vídeo longo usa só o primeiro.")
            return None
        duracao = get_video_duration(video)
        if duracao <= 90:
            print(f"   ⚠️  O segundo vídeo tem só {duracao:.0f}s (precisa de mais de 90s): o vídeo longo usa só o primeiro.")
            return None
        pasta = TEMP_DIR / "segunda_fonte"               # a busca de legendas/áudio dele não se mistura com a do primeiro
        pasta.mkdir(parents=True, exist_ok=True)
        segmentos, _, _ = load_subtitles_with_fallback(legenda, video, pasta, api_key)
        if not segmentos:
            print("   ⚠️  Sem transcrição do segundo vídeo: o vídeo longo usa só o primeiro.")
            return None
        pool = build_gameplay_candidates(segmentos, duracao)
        print(f"   🧩 {len(pool)} trechos candidatos com fala suficiente no segundo vídeo")
        scored = score_bands(pool, duracao, api_key, per_band=LONGO_CANDIDATOS_POR_FAIXA, limit=LONGO_CANDIDATOS_POR_FAIXA)
        if scored:
            import visao
            scored = assistir_candidatos(video, scored, api_key, visao.MAX_LONGO)
        if not scored:
            print("   ⚠️  A IA não deu nota aos momentos do segundo vídeo: o vídeo longo usa só o primeiro.")
            return None
        nome = resolve_streamer_name(fetch_video_info(url_limpa), streamer)
        print(f"   🎙️  Segundo streamer: {nome or 'não identificado (informe o nome no campo da interface)'}")
        return {"video": video, "url": url_limpa, "streamer": nome, "segmentos": segmentos, "scored": scored, "duracao": duracao}
    except Exception as erro:                            # noqa: BLE001 - o segundo vídeo nunca derruba o resto
        print(f"   ⚠️  Erro no segundo vídeo ({erro}): o vídeo longo usa só o primeiro.")
        return None


def build_long_video(video_path, scored, segments, alvo_min, url=None, segunda=None):
    """Escolhe os momentos, monta o bruto horizontal e grava o .json em videos_longos/. Devolve o .json ou None.

    `segunda` (de analyze_second_source): os momentos dos DOIS vídeos se alternam (um de cada streamer por vez, cada um
    com o melhor que ainda sobra dele), a legenda de cada momento vem da transcrição do vídeo dele.
    NUNCA levanta erro: os cortes curtos já foram salvos e não podem se perder por causa disto.
    """
    try:
        import longos
        print("\n" + "=" * 60)
        print(f"🎞️  VÍDEO LONGO (horizontal 1920x1080, alvo {alvo_min} min, nota mínima {longos.NOTA_MINIMA:g}"
              + (", dois streamers" if segunda else "") + ")")
        print("=" * 60)
        streamer, extra = STREAMER_NOME, None
        if segunda:
            candidatos = ([dict(c, fonte_n=1, video=video_path, segmentos=segments, streamer=STREAMER_NOME, url=url) for c in scored or []]
                          + [dict(c, fonte_n=2, video=segunda["video"], segmentos=segunda["segmentos"],
                                  streamer=segunda["streamer"], url=segunda["url"]) for c in segunda["scored"]])
            escolhidos, resumo = _escolher_longo(candidatos, alvo_min, alternar=True)
            if escolhidos is None:
                return None
            por_fonte = [sum(1 for c in escolhidos if c.get("fonte_n") == n) for n in (1, 2)]
            print(f"   🔀 {por_fonte[0]} momento(s) do primeiro vídeo e {por_fonte[1]} do segundo, intercalados")
            nomes = list(dict.fromkeys(n for n in (STREAMER_NOME, segunda["streamer"]) if n))
            streamer = " e ".join(nomes) or None
            extra = {"fontes": [{"n": 1, "url": url, "streamer": STREAMER_NOME, "momentos": por_fonte[0]},
                                {"n": 2, "url": segunda["url"], "streamer": segunda["streamer"], "momentos": por_fonte[1]}]}
        else:
            escolhidos, resumo = _escolher_longo(scored, alvo_min, curar=True, streamer=STREAMER_NOME)
            if escolhidos is None:
                return None
        return _gravar_longo(video_path, escolhidos, resumo, segments, alvo_min * 60, url=url,
                             video_id=HISTORICO.video_key if HISTORICO else None, streamer=streamer, extra=extra)
    except Exception as erro:                                       # noqa: BLE001 - não pode derrubar os cortes já feitos
        print(f"❌ Vídeo longo: erro inesperado: {erro}")
        return None


def build_long_from_live(canal_ref, alvo_min, horas=None):
    """--longo-da-live PLATAFORMA:CANAL: junta os melhores cortes que o monitor já fez desse canal (últimas `horas`, ou todos).

    Devolve o .json do vídeo longo ou None. Os cortes dos monitor continuam onde estavam (só são lidos).
    """
    try:
        import longos
        plataforma, _, canal = str(canal_ref).partition(":")
        if not plataforma or not canal:
            print("❌ Use --longo-da-live PLATAFORMA:CANAL (ex.: twitch:nome_do_canal).")
            return None
        print("=" * 60)
        print(f"🎞️  VÍDEO LONGO DA LIVE ({plataforma}:{canal}, alvo {alvo_min} min, nota mínima {longos.NOTA_MINIMA:g})")
        print("=" * 60)
        cortes = longos.listar_cortes_da_live(OUTPUT_DIR, plataforma, canal, horas)
        periodo = f"nas últimas {horas} h" if horas else "no total"
        print(f"   📚 {len(cortes)} corte(s) deste canal em Cortes prontos {periodo}")
        if not cortes:
            print("❌ Não há cortes deste canal para juntar: deixe o monitor assistir à live e gerar cortes antes.")
            return None
        nome_canal = next((c["streamer"] for c in cortes if c.get("streamer")), None)
        load_env_file()                                             # a chave do Groq (a IA monta a história)
        escolhidos, resumo = _escolher_longo(cortes, alvo_min, curar=True, streamer=nome_canal,
                                             distancia_min_s=0)     # a sobreposição já é barrada pelo selecionar
        if escolhidos is None:
            return None
        nome = next((c["streamer"] for c in escolhidos if c.get("streamer")), None)
        extra = {"fonte": {"tipo": "live", "plataforma": plataforma, "canal": canal, "horas": horas,
                           "cortes": [c["nome"] for c in escolhidos]}}
        load_env_file()
        return _gravar_longo(None, escolhidos, resumo, [], alvo_min * 60, url=next((c["url"] for c in escolhidos if c.get("url")), None),
                             streamer=nome, extra=extra)
    except Exception as erro:                                       # noqa: BLE001
        print(f"❌ Vídeo longo da live: erro inesperado: {erro}")
        return None


# ---------------------------------------------------------------- recriar vídeo (só canais AUTORIZADOS)
RECRIAR_OPCOES_FINAIS = {"legenda": True, "resumo": False, "cta": True, "capitulos": True, "espelhar": True}   # a renderização automática
MARCA_VERIFICACAO = "FC_VERIFICACAO="        # linha que o servidor lê na saída de --verificar-video


def registro_de_canais():
    """A lista de canais autorizados (canais_permitidos.json na pasta do projeto)."""
    pasta_app = Path(__file__).resolve().parent / "app"
    if str(pasta_app) not in sys.path:
        sys.path.insert(0, str(pasta_app))
    from canais import RegistroCanais
    return RegistroCanais(Path(__file__).resolve().parent / "canais_permitidos.json")


def verificar_video_autorizado(url):
    """(resultado, info): o vídeo é de um canal ATIVO na lista de autorizados? `resultado` traz permitido, motivo e, se não
    estiver na lista, `sugerido` (o canal para adicionar). Qualquer dúvida (sem dados do vídeo) = NÃO permitido."""
    info = fetch_video_info(clean_youtube_url(url))
    if not info:
        return ({"permitido": False, "motivo": "Não consegui ler os dados do vídeo (link inválido, vídeo privado, apagado ou com "
                 "restrição de idade), então não dá para conferir o canal."}, {})
    resultado = registro_de_canais().verificar_video(info)
    resultado["titulo"] = str(info.get("title") or "")[:150]
    try:
        resultado["duracao_s"] = float(info.get("duration")) if info.get("duration") else None
    except (TypeError, ValueError):
        resultado["duracao_s"] = None
    return resultado, info


def _chat_visao(api_key):
    def chat(mensagens):
        return groq_chat_with_fallback(mensagens, api_key, get_vision_models_to_try, max_tokens=1500, temperature=0.2, timeout=90)
    return chat


def descrever_cenas(video_path, cenas, api_key):
    """A IA assiste cada cena e diz o que acontece (`descricao`). Cena que não deu para assistir fica sem descrição."""
    import visao
    chat = _chat_visao(api_key)
    for i, cena in enumerate(cenas, 1):
        print(f"   👁️  Assistindo a cena {i}/{len(cenas)} ({cena['start'] / 60:.1f}min, {cena['duration']:.0f}s)...")
        resultado = visao.descrever(video_path, cena['start'], cena['end'], cena.get('fala', ''), ffmpeg=FFMPEG, chat=chat,
                                    pasta=TEMP_DIR / "recriar_visao", executar=lambda cmd: run_cmd(cmd, timeout=60)[0],
                                    contexto=cena.get('capitulo') or "")
        cena['descricao'] = (resultado or {}).get('descricao', '')
        if not cena['descricao']:
            print("      ⚠️  Não consegui descrever as imagens desta cena: a narração usa só a fala dela.")


def falar_cena(texto, destino):
    """edge-tts: (ok, duração, eventos)."""
    return asyncio.run(generate_tts_audio(censor_profanity(texto), destino))


def narrar_cenas(cenas, textos):
    """Fala o texto de cada cena e encaixa a voz no tempo dela (ver recriar.ajustar). Devolve as cenas que ganharam voz.

    Cada cena recebe `narracao` {arquivo, texto, estica, tempo_audio} e `_palavras` (a voz palavra por palavra). Cena sem
    texto ou sem voz fica de fora (o vídeo recriado nunca mistura cena com o som original e cena narrada).
    """
    import recriar
    narradas = []
    for cena in cenas:
        texto = textos.get(cena['n'])
        if not texto:
            print(f"   ⚠️  Cena {cena['n']} sem narração: fora do vídeo recriado.")
            continue
        destino = TEMP_DIR / f"recriar_voz_{cena['n']:03d}.mp3"
        ok, voz, eventos = falar_cena(texto, destino)
        if not ok or not voz:
            print(f"   ⚠️  Não consegui gerar a voz da cena {cena['n']}: fora do vídeo recriado.")
            continue
        ajuste = recriar.ajustar(cena['duration'], voz)
        if ajuste['cortar']:                                    # nem esticando a cena e acelerando a voz cabe: encurta o texto
            curto = recriar.encurtar(texto, recriar.fracao_que_cabe(cena['duration'], voz))
            ok2, voz2, eventos2 = falar_cena(curto, destino)
            if ok2 and voz2:
                texto, voz, eventos = curto, voz2, eventos2
                ajuste = recriar.ajustar(cena['duration'], voz)
                print(f"   ✂️  Cena {cena['n']}: texto encurtado para caber no tempo ({voz:.1f}s de voz em {cena['duration']:.0f}s).")
        cena['narracao'] = {"arquivo": destino, "texto": texto, "estica": ajuste['estica'], "tempo_audio": ajuste['tempo_audio']}
        cena['_palavras'] = recriar.palavras_com_tempo(texto, eventos, voz)
        narradas.append(cena)
    return narradas


def recriar_video(url, minutos):
    """--recriar LINK --video-longo MIN: recria o vídeo de um canal AUTORIZADO com a narração da IA (sai em videos_longos/).

    Devolve True se o vídeo foi gerado. Nunca mistura conteúdo sem autorização: confere a lista ANTES de baixar qualquer coisa.
    """
    try:
        import longos
        import recriar
        import visao
        print("=" * 60)
        print(f"🎬 RECRIAR VÍDEO (narração da IA, horizontal 1920x1080, alvo {minutos} min)")
        print("=" * 60)
        print("🔐 Conferindo se o canal deste vídeo está na lista de canais autorizados...")
        verificacao, info = verificar_video_autorizado(url)
        if not verificacao.get("permitido"):
            print(f"⛔ BLOQUEADO: {verificacao.get('motivo')}")
            print("   Adicione o canal à lista (aba Recriar vídeo > Canais autorizados) só se quem é dono do canal permite cortar "
                  "e postar o conteúdo em outra plataforma.")
            return False
        canal_info = verificacao.get("canal_info") or {}
        print(f"   ✅ {verificacao.get('motivo')} ({canal_info.get('id')})")
        load_env_file()
        groq_api_key = get_groq_key()
        if not groq_api_key:
            print("❌ Recriar o vídeo precisa da GROQ_API_KEY no .env (a IA assiste e escreve a narração).")
            return False
        ensure_dirs()
        url_limpa = clean_youtube_url(url)
        global STREAMER_NOME
        STREAMER_NOME = resolve_streamer_name(info) or clean_streamer_name(canal_info.get("nome"))
        print(f"🎙️  Streamer: {STREAMER_NOME or 'não identificado'}")

        video_path, subtitle_path = download_video(url, hashlib.md5(url.encode()).hexdigest()[:12])
        if not video_path:
            return False
        duracao = get_video_duration(video_path)
        if duracao <= 90:
            print(f"❌ O vídeo tem só {duracao:.0f}s: precisa de mais de 90s para recriar.")
            return False
        print(f"📹 Duração do vídeo: {duracao / 60:.1f} min")
        segments, fonte_legenda, _ = load_subtitles_with_fallback(subtitle_path, video_path, TEMP_DIR, groq_api_key)
        if not segments:
            print("❌ Sem transcrição do vídeo (legendas ou áudio): não dá para recriar.")
            return False

        print("\n🤖 Escolhendo a história do vídeo (mesmos passos do vídeo longo)...")
        pool = build_gameplay_candidates(segments, duracao)
        print(f"   🧩 {len(pool)} trechos candidatos com fala suficiente")
        scored = score_bands(pool, duracao, groq_api_key, per_band=LONGO_CANDIDATOS_POR_FAIXA, limit=LONGO_CANDIDATOS_POR_FAIXA)
        if scored:
            scored = assistir_candidatos(video_path, scored, groq_api_key, visao.MAX_LONGO)
        if not scored:
            print("❌ A IA não achou momentos bons neste vídeo.")
            return False
        escolhidos, resumo = _escolher_longo(scored, minutos, curar=True, streamer=STREAMER_NOME)
        if escolhidos is None:
            return False
        for n, cena in enumerate(escolhidos, 1):
            cena['n'] = n
            cena['fala'] = real_text_for_range(segments, cena['start'], cena['end'])[0]

        print("\n👁️  A IA vai ASSISTIR cada cena para narrar o que acontece...")
        descrever_cenas(video_path, escolhidos, groq_api_key)

        historia = resumo.get("historia") or {}
        titulo = historia.get("titulo") or ""
        print("\n✍️  Escrevendo a narração (com as palavras da IA, no tempo de cada cena)...")
        pedido = recriar.montar_prompt(
            [{"n": c['n'], "duracao": c['duration'], "capitulo": c.get('capitulo'), "descricao": c.get('descricao'),
              "fala": c.get('fala')} for c in escolhidos], historia.get("tema") or "", STREAMER_NOME, titulo)
        resposta = groq_chat_with_fallback([{"role": "user", "content": pedido}], groq_api_key, get_text_models_to_try,
                                           max_tokens=4000, temperature=0.5)
        textos = recriar.interpretar(extract_json(resposta), [
            {"n": c['n'], "duracao": c['duration'], "capitulo": c.get('capitulo')} for c in escolhidos])
        if not textos:
            print("❌ A IA não escreveu a narração (sem resposta útil). Tente de novo em instantes.")
            return False

        print("\n🔊 Gerando a voz e encaixando no tempo de cada cena...")
        narradas = narrar_cenas(escolhidos, textos)
        if len(narradas) < 2:
            print("❌ Menos de 2 cenas ficaram com voz: não dá para montar o vídeo recriado.")
            return False

        def extras(montado):
            por_inicio = {round(c['start'], 3): c for c in narradas}
            legenda, falas = [], []
            for momento in montado["momentos"]:
                cena = por_inicio.get(round(momento["inicio_video"], 3))
                if not cena:
                    continue
                legenda += recriar.segmentos_da_narracao(cena['_palavras'], momento["inicio"], cena['narracao']['tempo_audio'])
                falas.append(cena['narracao']['texto'])
            dados = {"legenda_segmentos": legenda, "transcricao": " ".join(falas),
                     "transcricao_fonte": "narração escrita pela IA (vídeo recriado)",
                     "recriado": {"url": url_limpa, "canal": canal_info.get("id"), "nome_canal": canal_info.get("nome"),
                                  "streamer": STREAMER_NOME, "tema": historia.get("tema") or None, "voz": TTS_VOICE,
                                  "espelhado": True, "autorizacao": "canal ativo na lista de autorizados",
                                  "verificado_em": datetime.now().isoformat(timespec="seconds")}}
            if titulo:
                dados["titulo"] = titulo
            return dados

        json_path = _gravar_longo(video_path, narradas, resumo, segments, minutos * 60, url=url_limpa,
                                  video_id=video_key_from_url(url_limpa), streamer=STREAMER_NOME, extra_fn=extras)
        if not json_path:
            return False

        nome = json_path.with_suffix(".mp4").name
        print("\n🎞️  Renderizando a versão final (espelhada, com a legenda da narração e os capítulos)...")
        try:
            pasta_opcoes = Path(longos.PASTA) / EDICOES_DIR_NAME
            pasta_opcoes.mkdir(parents=True, exist_ok=True)
            (pasta_opcoes / f"{json_path.stem}.json").write_text(json.dumps(RECRIAR_OPCOES_FINAIS), encoding="utf-8")
            if not render_edit_longo(nome):
                print("⚠️  A versão final não foi renderizada: o vídeo bruto (sem espelho nem legenda) está em Vídeos longos; "
                      "abra Editar > Renderizar de novo para tentar outra vez.")
        except Exception as erro:                                    # noqa: BLE001 - o bruto já está salvo
            print(f"⚠️  Erro ao renderizar a versão final ({erro}): o vídeo bruto está salvo em Vídeos longos.")
        print(f"✅ Vídeo recriado: {Path(longos.PASTA) / nome}")
        return True
    except Exception as erro:                                       # noqa: BLE001
        print(f"❌ Recriar vídeo: erro inesperado: {erro}")
        return False


def clip_file_title(clip, max_chars=50):
    """Base do nome do arquivo: o título do gancho (se a IA fez um) ou o começo da fala REAL."""
    base = (clip.get('hook_data') or {}).get('titulo_gancho') or clip.get('text', '')
    base = clean_filename(base[:max_chars]).strip(' .')
    return base or "corte"


def generate_viral_script(original_text, target_duration):
    """Gera um roteiro viral resumido a partir do texto original."""
    text = original_text.strip()
    words = text.split()

    if len(words) < 20:
        result = text
        if not re.search(r'[.!?…]$', result):
            result += "."
        return result

    hook_end = max(1, len(words) // 5)
    conclusion_start = max(hook_end + 1, len(words) * 4 // 5)

    hook_part = ' '.join(words[:hook_end])
    middle_part = ' '.join(words[hook_end:conclusion_start])
    conclusion_part = ' '.join(words[conclusion_start:])

    value_keywords = ['passo', 'passos', 'etapa', 'etapas', 'como', 'porque', 'porquê',
                      'resultado', 'resultados', 'antes', 'depois', 'transformou',
                      'mudei', 'aprendi', 'descobri', 'testei', 'funciona', 'prova',
                      'provas', 'números', 'dados', 'estudo', 'pesquisa', 'ciência',
                      'técnica', 'método', 'estratégia', 'segredo', 'truque', 'dica']

    sentences = re.split(r'(?<=[.!?…])\s+', middle_part)
    key_sentences = []
    for sentence in sentences:
        sentence = sentence.strip()
        if not sentence:
            continue
        if not re.search(r'[.!?…]$', sentence):
            sentence += "."
        if any(kw in sentence.lower() for kw in value_keywords):
            key_sentences.append(sentence)

    hook = hook_part.strip()
    if not re.search(r'[.!?…]$', hook):
        hook = hook.rstrip('.') + "!"

    if key_sentences:
        development = ' '.join(key_sentences[:4])
    else:
        fallback_sentences = re.split(r'(?<=[.!?…])\s+', middle_part[:300])
        fallback_sentences = [s.strip() for s in fallback_sentences if s.strip()]
        if fallback_sentences:
            development = ' '.join(fallback_sentences[:3])
            if not re.search(r'[.!?…]$', development):
                development += "."
        else:
            development = ""

    conclusion = conclusion_part.strip()
    if not re.search(r'\b(inscreva|like|comente|siga|compartilhe|baixe|link)\b', conclusion.lower()):
        conclusion = conclusion.rstrip('.') + " — Fica a dica!"
    if not re.search(r'[.!?…]$', conclusion):
        conclusion += "."

    parts = [hook]
    if development:
        parts.append(development)
    parts.append(conclusion)
    script = ' '.join(parts)

    max_words = int(target_duration * 2.5)
    script_words = script.split()

    if len(script_words) > max_words:
        truncated = ' '.join(script_words[:max_words])
        last_punct = max(
            truncated.rfind('.'),
            truncated.rfind('!'),
            truncated.rfind('?'),
            truncated.rfind('…')
        )
        if last_punct > max_words * 0.5:
            script = truncated[:last_punct + 1]
        else:
            script = truncated.rstrip('.!?…') + "."

    if not re.search(r'[.!?…]$', script):
        script += "."

    return script


async def generate_tts_audio(text, output_path, voice=TTS_VOICE, rate=TTS_RATE, volume=TTS_VOLUME):
    """Gera áudio com edge-tts e retorna (sucesso, duração, eventos_word_boundary)."""
    try:
        import edge_tts
    except ImportError:
        print("❌ edge-tts não instalado. Rode: pip install edge-tts")
        return False, 0, []

    try:
        communicate = edge_tts.Communicate(text, voice, rate=rate, volume=volume,
                                           boundary="WordBoundary")

        word_boundary_events = []
        with open(output_path, "wb") as f:
            async for chunk in communicate.stream():
                if chunk["type"] == "audio":
                    f.write(chunk["data"])
                elif chunk["type"] in ("WordBoundary", "SentenceBoundary"):
                    word_boundary_events.append({
                        "text": chunk["text"],
                        "offset": chunk["offset"] / 10_000_000,
                        "duration": chunk["duration"] / 10_000_000,
                        "type": chunk["type"]
                    })

        if not output_path.exists() or output_path.stat().st_size == 0:
            return False, 0, []

        audio_duration = get_audio_duration(output_path)
        return True, audio_duration, word_boundary_events
    except Exception as e:
        print(f"❌ Erro ao gerar TTS: {e}")
        return False, 0, []


def create_ass_subtitle_from_tts_events(word_events, output_path):
    """Cria arquivo ASS usando eventos WordBoundary REAIS do edge-tts."""
    if not word_events:
        return False

    WORDS_PER_CHUNK = 4
    chunks = []
    current_chunk_words = []
    current_chunk_start = None

    for event in word_events:
        word_text = event["text"].strip()
        if not word_text:
            continue

        if current_chunk_start is None:
            current_chunk_start = event["offset"]

        current_chunk_words.append(word_text)

        is_end_of_sentence = word_text.endswith(('.', '!', '?', '...'))
        if len(current_chunk_words) >= WORDS_PER_CHUNK or is_end_of_sentence:
            chunk_text = ' '.join(current_chunk_words)
            chunk_end = event["offset"] + event["duration"]
            chunks.append({
                'start': current_chunk_start,
                'end': chunk_end,
                'text': chunk_text
            })
            current_chunk_words = []
            current_chunk_start = None

    if current_chunk_words:
        last_event = word_events[-1]
        chunk_end = last_event["offset"] + last_event["duration"]
        chunks.append({
            'start': current_chunk_start,
            'end': chunk_end,
            'text': ' '.join(current_chunk_words)
        })

    if not chunks:
        return False

    for i in range(len(chunks) - 1):
        if chunks[i]['end'] > chunks[i + 1]['start']:
            chunks[i]['end'] = chunks[i + 1]['start']

    MAX_CHUNK_DURATION = 3.0
    for chunk in chunks:
        if chunk['end'] - chunk['start'] > MAX_CHUNK_DURATION:
            chunk['end'] = chunk['start'] + MAX_CHUNK_DURATION

    chunks = [c for c in chunks if c['end'] - c['start'] >= 0.3]

    ass_header = f"""[Script Info]
Title: Cortes Virais - Narrado por IA
ScriptType: v4.00+
PlayResX: {VERTICAL_WIDTH}
PlayResY: {VERTICAL_HEIGHT}
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,Arial,62,&H00FFFFFF,&H0000FFFF,&H00000000,&H80000000,-1,0,0,0,100,100,0,0,1,4,2,2,40,40,320,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""

    def format_ass_time(seconds):
        hours = int(seconds // 3600)
        minutes = int((seconds % 3600) // 60)
        secs = seconds % 60
        centiseconds = int((secs - int(secs)) * 100)
        return f"{hours}:{minutes:02d}:{int(secs):02d}.{centiseconds:02d}"

    events = []
    for chunk in chunks:
        start_str = format_ass_time(chunk['start'])
        end_str = format_ass_time(chunk['end'])
        text = chunk['text'].strip()
        events.append(f"Dialogue: 0,{start_str},{end_str},Default,,0,0,0,,{text}")

    ass_content = ass_header + "\n".join(events)

    with open(output_path, 'w', encoding='utf-8') as f:
        f.write(ass_content)

    return True


def create_ass_subtitle(segments, clip_start, clip_end, output_path):
    """Cria arquivo ASS para modo original (legendas do YouTube)."""
    clip_segments = []
    for seg in segments:
        if seg['end'] <= clip_start:
            continue
        if seg['start'] >= clip_end:
            break
        adj_start = max(0, seg['start'] - clip_start)
        adj_end = min(clip_end - clip_start, seg['end'] - clip_start)
        if adj_end > adj_start and seg['text'].strip():
            clip_segments.append({
                'start': adj_start,
                'end': adj_end,
                'text': seg['text'].strip()
            })

    if not clip_segments:
        return False

    WORDS_PER_CHUNK = 4
    chunks = []

    for seg in clip_segments:
        words = seg['text'].split()
        if not words:
            continue
        seg_duration = seg['end'] - seg['start']
        word_duration = seg_duration / len(words) if words else 0

        for i in range(0, len(words), WORDS_PER_CHUNK):
            chunk_words = words[i:i + WORDS_PER_CHUNK]
            chunk_start = seg['start'] + i * word_duration
            chunk_end = min(seg['start'] + (i + len(chunk_words)) * word_duration, seg['end'])
            chunks.append({
                'start': chunk_start,
                'end': chunk_end,
                'text': ' '.join(chunk_words)
            })

    if not chunks:
        return False

    for i in range(len(chunks) - 1):
        if chunks[i]['end'] > chunks[i + 1]['start']:
            chunks[i]['end'] = chunks[i + 1]['start']

    MAX_CHUNK_DURATION = 3.0
    for chunk in chunks:
        if chunk['end'] - chunk['start'] > MAX_CHUNK_DURATION:
            chunk['end'] = chunk['start'] + MAX_CHUNK_DURATION

    chunks = [c for c in chunks if c['end'] - c['start'] >= 0.3]

    ass_header = f"""[Script Info]
Title: Cortes Virais - Áudio Original
ScriptType: v4.00+
PlayResX: {VERTICAL_WIDTH}
PlayResY: {VERTICAL_HEIGHT}
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,Arial,62,&H00FFFFFF,&H0000FFFF,&H00000000,&H80000000,-1,0,0,0,100,100,0,0,1,4,2,2,40,40,320,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""

    def format_ass_time(seconds):
        hours = int(seconds // 3600)
        minutes = int((seconds % 3600) // 60)
        secs = seconds % 60
        centiseconds = int((secs - int(secs)) * 100)
        return f"{hours}:{minutes:02d}:{int(secs):02d}.{centiseconds:02d}"

    events = []
    for chunk in chunks:
        start_str = format_ass_time(chunk['start'])
        end_str = format_ass_time(chunk['end'])
        text = chunk['text'].strip()
        events.append(f"Dialogue: 0,{start_str},{end_str},Default,,0,0,0,,{text}")

    ass_content = ass_header + "\n".join(events)

    with open(output_path, 'w', encoding='utf-8') as f:
        f.write(ass_content)

    return True


def get_audio_duration(audio_path):
    """Obtém duração do áudio via ffmpeg."""
    _, out, err = run_cmd([FFMPEG.as_posix(), "-i", str(audio_path)])
    match = re.search(r'Duration: (\d+):(\d+):(\d+\.\d+)', f"{out}\n{err}")
    if match:
        h, m, s = match.groups()
        return int(h) * 3600 + int(m) * 60 + float(s)
    return 0


def extract_video_segment(video_path, start_time, duration, output_path):
    """Extrai um segmento curto do vídeo para evitar decodificação completa no FFmpeg."""
    print(f"   ✂️  Pré-cortando segmento: {start_time:.1f}s - {start_time+duration:.1f}s ({duration:.1f}s)")

    cmd = [
        FFMPEG.as_posix(), "-y",
        "-hide_banner", "-loglevel", "error",
        "-ss", str(start_time),
        "-t", str(duration),
        "-i", str(video_path),
        "-c:v", "libx264", "-preset", "veryfast", "-crf", str(INTERMEDIATE_CRF),
        "-c:a", "aac", "-b:a", "192k",
        "-vf", "setpts=PTS-STARTPTS",
        "-af", "asetpts=PTS-STARTPTS",
        "-fps_mode", "cfr",
        "-avoid_negative_ts", "make_zero",
        "-fflags", "+genpts",
        str(output_path)
    ]

    ok, _, err = run_cmd(cmd, timeout=120)
    if not ok:
        print(f"   ❌ Falha no pré-corte: {err[:200]}")
        return False

    if not output_path.exists() or output_path.stat().st_size < 1024:
        print(f"   ❌ Arquivo de segmento inválido ou vazio")
        return False

    print(f"   ✅ Segmento extraído: {output_path} ({output_path.stat().st_size/1024/1024:.1f} MB)")
    return True


def save_clip_metadata(output_path, clip, hook_data, modo, extra=None):
    """Grava o .json ao lado do corte (título, texto real, tempos). Nunca derruba a geração do corte.

    `extra`: campos a mais (o modo áudio original guarda a legenda e o estado da edição, para o menu Editar)."""
    try:
        meta = {
            "titulo_gancho": (hook_data or {}).get("titulo_gancho", ""),
            "pergunta_cta": (hook_data or {}).get("pergunta_cta", ""),
            "nota": (hook_data or {}).get("nota", 0),
            "transcricao": clip.get("text", ""),
            "transcricao_fonte": "transcrição real do intervalo do corte",
            "modo": modo,
            "video_id": HISTORICO.video_key if HISTORICO else None,
            "video_url": HISTORICO.video_url if HISTORICO else None,
            "score_selecao": clip.get("score"),
            "score_fala": clip.get("score_fala"),
            "visao": clip.get("visao"),
            "clip_start": clip.get("start"),
            "clip_end": clip.get("end"),
            "clip_duration": clip.get("duration"),
            "timestamp": datetime.now().isoformat(),
        }
        if extra:
            meta.update(extra)
        Path(output_path).with_suffix(".json").write_text(
            json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception as e:
        print(f"   ⚠️  Não foi possível salvar o .json do corte: {e}")


def guardar_bruto_original(segment_path, output_path, clip, segments):
    """Modo áudio original: guarda o pré-corte (sem layout, legenda nem título) em _brutos/ para o menu Editar.

    O corte final continua como sempre; o bruto só serve de ponto de partida quando o QA/usuário edita (layout,
    linha do tempo, legenda, título...). Devolve os campos extras do .json, ou None se não deu para guardar.
    """
    try:
        raw_dir = OUTPUT_DIR / BRUTOS_DIR_NAME
        raw_dir.mkdir(parents=True, exist_ok=True)
        destino = raw_dir / Path(output_path).name
        tmp = destino.with_name(destino.name + ".tmp")
        shutil.copy2(str(segment_path), str(tmp))
        os.replace(str(tmp), str(destino))
    except OSError as e:
        print(f"   ⚠️  Não foi possível guardar a versão bruta (o corte sai igual, mas sem o menu Editar): {e}")
        return None
    extra = {
        "legenda_segmentos": relative_segments(segments, clip['start'], clip['end']),
        "streamer": STREAMER_NOME,
        "fonte_resolucao": FONTE_RESOLUCAO,
        "duracao_final_s": round(clip['duration'], 2),
        "edicao": {"estado": "bruto"},                 # nunca editado: o botão diz "Editar"
    }
    if segments:
        texto, _, _ = real_text_for_range(segments, clip['start'], clip['end'])
        if texto:
            extra["transcricao"] = texto                # a fala real do intervalo (a janela do modo original é aproximada)
    print("   🗂️  Versão bruta guardada: dá para editar este corte (Cortes prontos > Editar)")
    return extra


NARRACAO_IA_EDITAVEL = True     # modo Narração por IA: vídeo no tempo real + voz por cima, editável (False = o modo antigo, que acelera o vídeo)
NARRACAO_AUDIO = "substituir"   # som original no modo Narração por IA: "substituir" (só a voz) ou "abaixar" (--narracao-audio)


def roteiro_do_corte_ia(clip):
    """Roteiro da narração por IA de um corte, já do tamanho que cabe nele (a voz não acelera nem estica o vídeo)."""
    import recriar
    texto = None
    api_key = get_groq_key()
    if api_key:
        print(f"🧠 Escrevendo o roteiro da narração com IA ({get_text_model()})...")
        texto = generate_viral_script_ai(clip.get('text', ''), clip['duration'], api_key)
        if not texto:
            print("⚠️  IA indisponível, usando o roteiro por regras...")
    if not texto:
        texto = generate_viral_script(clip.get('text', ''), clip['duration'])
    import narracao
    texto = narracao.limpar_texto(texto)
    return recriar.cortar_texto(texto, recriar.limite_palavras(clip['duration'])) if texto else ""


def narrar_corte_ia(clip, segments, clip_num):
    """Gera o roteiro e a voz da narração por IA de um corte, no tamanho dele. None se não deu (o corte sai com o áudio original).

    Devolve {"texto", "prep" (de preparar_narracao), "legenda" (segmentos já misturados, relativos ao início do corte)}.
    """
    import narracao
    import recriar
    texto = roteiro_do_corte_ia(clip)
    if len(texto.split()) < 3:
        return None
    print(f"📝 Roteiro ({len(texto.split())} palavras): {texto[:150]}...")
    duracao = float(clip['duration'])
    opts = {"narracoes": [{"texto": texto, "inicio": 0.0}], "audio_original": NARRACAO_AUDIO}
    prep, erro = preparar_narracao(opts, None, duracao, f"corte_ia_{clip_num}")
    if prep and prep["vozes"] and prep["vozes"][0]["cortado"]:       # a voz passou do fim do corte: encurta e fala de novo
        voz = prep["vozes"][0]
        _apagar_arquivos(prep["arquivos"])
        fracao = 0.95 * max(duracao - narracao.SOBRA_FIM_S, 1.0) / max(voz["dur"], 0.01)
        texto = recriar.encurtar(texto, fracao)
        print(f"   ✂️  Roteiro encurtado para caber no corte ({len(texto.split())} palavras).")
        opts["narracoes"][0]["texto"] = texto
        prep, erro = preparar_narracao(opts, None, duracao, f"corte_ia_{clip_num}")
    if erro or not prep or not prep["vozes"]:
        if prep:
            _apagar_arquivos(prep["arquivos"])
        print(f"⚠️  {erro or 'A voz da narração não saiu.'}")
        return None
    originais = relative_segments(segments, clip['start'], clip['end'])
    legenda = narracao.mesclar_legendas(originais, prep["segmentos"], prep["janelas"], prep["modo"] == "substituir")
    return {"texto": texto, "prep": prep, "legenda": legenda}


def edicao_do_corte_ia(narracao_ia):
    """Campos do .json de um corte com narração por IA: as opções que reabrem no Editar (tela inteira + o roteiro num bloco)."""
    prep = narracao_ia["prep"]
    opcoes = {"layout": "inteiro", "tarja": True, "legenda": True, "resumo": False, "cta": False, "fade": True, "espelhar": False,
              "narracoes": [{"texto": narracao_ia["texto"], "inicio": 0.0}], "audio_original": prep["modo"]}
    return {"edicao": {"estado": "renderizado", "opcoes": opcoes, "em": datetime.now().isoformat()},
            "narracao": info_da_narracao(prep), "roteiro_ia": narracao_ia["texto"]}


def cut_and_export_vertical(video_path, clip, segments, output_path, clip_num, audio_mode="original", webcam_pos=None, groq_api_key=None):
    """Corta vídeo usando layout ClipFlow 3 camadas (1080x1920) para TODOS os modos."""
    print(f"\n🎬 Processando corte {clip_num}: {clip['start']:.1f}s - {clip['end']:.1f}s ({clip['duration']:.1f}s) [Modo: {audio_mode}]")

    clip_start = clip['start']
    clip_duration = clip['duration']
    temp_segment_path = TEMP_DIR / f"segment_clip_{clip_num}_{int(clip_start)}s_{int(clip_duration)}s.mp4"

    if not extract_video_segment(video_path, clip_start, clip_duration, temp_segment_path):
        print(f"   ⚠️  Falha no pré-corte, tentando usar vídeo original (pode causar timeout)...")
        input_video_path = video_path
        use_temp_segment = False
    else:
        input_video_path = temp_segment_path
        use_temp_segment = True

    ass_path = None
    tts_audio_path = None
    final_duration = clip['duration']
    tts_word_events = []
    viral_script = None
    speed_ratio = 1.0

    clip_text = clip.get('text', '')
    if groq_api_key:
        print("   🤖 Gerando gancho viral e CTA com IA...")
        hook_data = generate_hook_and_question(clip_text, clip['duration'], groq_api_key)
    else:
        print("   ⚠️  Sem GROQ_API_KEY, usando gancho padrão")
        hook_data = {
            "titulo_gancho": "MOMENTO INCRÍVEL",
            "pergunta_cta": "O QUE ACHOU?",
            "nota": 75
        }

    narracao_ia = None
    if audio_mode == "ia" and NARRACAO_IA_EDITAVEL:
        # Narração por IA editável: o vídeo fica no tempo real (sem acelerar nem desacelerar), a voz lê um roteiro do
        # tamanho do corte e o som original abaixa ou sai (NARRACAO_AUDIO). O bruto é guardado e o corte abre no Editar
        # com o roteiro num bloco de narração, para ajustar o texto, o ponto e o modo do som.
        narracao_ia = narrar_corte_ia(clip, segments, clip_num)
        if narracao_ia is None:
            print("⚠️  A narração por IA não saiu: este corte usa o áudio original.")
        audio_mode = "original"
    elif audio_mode == "ia":
        print(f"🤖 Gerando roteiro viral e narração com edge-tts ({TTS_VOICE})...")

        api_key = get_groq_key()
        if api_key:
            print(f"🧠 Reescrevendo o roteiro com IA ({get_text_model()})...")
            viral_script = generate_viral_script_ai(clip['text'], clip['duration'], api_key)
            if not viral_script:
                print("⚠️  IA indisponível, usando o roteiro por regras...")
        if not viral_script:
            viral_script = generate_viral_script(clip['text'], clip['duration'])
        print(f"📝 Roteiro gerado ({len(viral_script.split())} palavras): {viral_script[:150]}...")

        tts_audio_path = TEMP_DIR / f"clip_{clip_num}_tts.mp3"
        success, tts_duration, word_events = asyncio.run(generate_tts_audio(viral_script, tts_audio_path))

        if not success or not tts_audio_path.exists():
            print("⚠️  Falha no TTS, usando áudio original...")
            audio_mode = "original"
        elif narration_too_short(tts_duration, clip['duration']):
            print(f"🔊 Áudio TTS gerado: {tts_duration:.1f}s")
            print(f"⚠️  Narração curta demais para um trecho de {clip['duration']:.0f}s "
                  f"(mínimo {max(MIN_NARRATION_SECONDS, clip['duration'] / MAX_VIDEO_SPEEDUP):.0f}s); "
                  f"usando o áudio original deste corte.")
            audio_mode = "original"
        else:
            print(f"🔊 Áudio TTS gerado: {tts_duration:.1f}s ({len(word_events)} eventos WordBoundary)")
            final_duration = tts_duration
            speed_ratio = clip['duration'] / final_duration if final_duration > 0 else 1.0
            tts_word_events = word_events

            ass_path = TEMP_DIR / f"clip_{clip_num}_subs.ass"
            if not create_ass_subtitle_from_tts_events(tts_word_events, ass_path):
                print("⚠️  Falha ao criar legendas sincronizadas com WordBoundary")
                ass_path = None

    if audio_mode == "original" and narracao_ia:
        ass_path = TEMP_DIR / f"clip_{clip_num}_subs.ass"
        if not create_karaoke_ass_subtitle(narracao_ia["legenda"], 0.0, clip['duration'], clip['duration'], ass_path):
            print("⚠️  Falha ao criar a legenda da narração, exportando sem...")
            ass_path = None
    elif audio_mode == "original":
        ass_path = TEMP_DIR / f"clip_{clip_num}_subs.ass"
        if not create_karaoke_ass_subtitle(segments, clip['start'], clip['end'], clip['duration'], ass_path):
            print("⚠️  Falha ao criar legendas karaokê, exportando sem...")
            ass_path = None

    success = process_clipflow_layout(
        input_path=input_video_path,
        output_path=output_path,
        webcam_pos=webcam_pos,
        ass_path=ass_path,
        hook_data=hook_data,
        clip_duration=clip['duration'],
        groq_api_key=groq_api_key,
        clip_text=clip_text,
        audio_mode=audio_mode,
        tts_audio_path=tts_audio_path,
        final_duration=final_duration,
        speed_ratio=speed_ratio
    )

    ok = success
    if not success:
        print(f"   ❌ Falha no layout ClipFlow, tentando fallback simplificado...")
        ok = cut_simple_vertical(video_path, clip, segments, ass_path, output_path, clip_num, audio_mode, tts_audio_path, final_duration)

    if ok and narracao_ia:
        narrou = aplicar_narracao(output_path, narracao_ia["prep"], FADE_CORTE_S)
        _apagar_arquivos(narracao_ia["prep"]["arquivos"])
        if not narrou:                       # sem a voz, a legenda da narração não faz sentido: o corte não sai
            print("   ❌ Não consegui colocar a narração neste corte.")
            _apagar_arquivos([output_path])
            ok = False
    elif narracao_ia:
        _apagar_arquivos(narracao_ia["prep"]["arquivos"])

    extra = None
    if ok and use_temp_segment and audio_mode == "original" and temp_segment_path.exists():
        extra = guardar_bruto_original(temp_segment_path, output_path, clip, segments)
        if extra is not None and narracao_ia:
            extra.update(edicao_do_corte_ia(narracao_ia))

    if use_temp_segment and temp_segment_path.exists():
        try:
            temp_segment_path.unlink()
        except OSError:
            pass

    if ok:
        save_clip_metadata(output_path, clip, hook_data, "ia" if narracao_ia else audio_mode, extra)
        if success:
            print(f"✅ Corte salvo: {output_path}")
    return ok


def cut_simple_vertical(video_path, clip, segments, ass_path, output_path, clip_num, audio_mode="original", tts_audio_path=None, tts_duration=None):
    """Versão simplificada do fallback (fit: trecho certo do vídeo completo; clipflow: 3 camadas)."""
    if uses_fit_family():
        print("🔄 Tentando versão simplificada (layout fit)...")
        return fit_fallback(video_path, clip['start'], clip['duration'], output_path, ass_path,
                            audio_mode=audio_mode, tts_audio_path=tts_audio_path, tts_duration=tts_duration)
    print(f"🔄 Tentando versão simplificada (fallback ClipFlow 3 camadas vertical 1080x1920)...")

    ffmpeg_cmd = FFMPEG.as_posix()
    watermark_path = Path(GAMEPLAY_WATERMARK_PATH)
    has_watermark = watermark_path.exists()

    effective_duration = tts_duration if audio_mode == "ia" and tts_duration else clip['duration']

    cmd = [
        ffmpeg_cmd, "-y",
        "-hide_banner", "-loglevel", "error",
        "-fflags", "+genpts",
        "-i", str(video_path),
    ]
    if audio_mode == "ia" and tts_audio_path and tts_audio_path.exists():
        cmd.extend(["-i", str(tts_audio_path)])

    filter_complex = (
        f"[0:v]setpts=PTS-STARTPTS,crop=ih*9/16:ih:(iw-ih*9/16)/2:0,"
        f"scale={VERTICAL_WIDTH}:{CLIPFLOW_WEBAM_HEIGHT}:force_original_aspect_ratio=increase,"
        f"crop={VERTICAL_WIDTH}:{CLIPFLOW_WEBAM_HEIGHT}[top];"
        f"[0:v]setpts=PTS-STARTPTS,crop=ih*9/16:ih:(iw-ih*9/16)/2:0,"
        f"scale={VERTICAL_WIDTH}:{CLIPFLOW_GAMEPLAY_HEIGHT}:force_original_aspect_ratio=increase,"
        f"crop={VERTICAL_WIDTH}:{CLIPFLOW_GAMEPLAY_HEIGHT}[base]"
    )

    if ass_path and ass_path.exists():
        ass_path_escaped = ass_path.as_posix().replace(":", "\\:")
        filter_complex += f";[base]subtitles='{ass_path_escaped}'[base_sub]"
        base_label = "[base_sub]"
    else:
        base_label = "[base]"

    filter_complex += f";color=c=#D91E18:s={VERTICAL_WIDTH}x{CLIPFLOW_HOOK_BAR_HEIGHT}[hook_bar]"
    filter_complex += f";[top][hook_bar]{base_label}vstack=inputs=3[vout]"

    if has_watermark:
        wm_path_escaped = watermark_path.as_posix().replace(":", "\\:")
        filter_complex += f";movie='{wm_path_escaped}'[wm];[vout][wm]overlay=20:20[wmarked]"
        map_v = "[wmarked]"
    else:
        map_v = "[vout]"

    fade_start = max(0, effective_duration - 1.5)
    filter_complex += f";{map_v}fade=t=out:st={fade_start:.2f}:d=1.5[vout_fade]"
    map_v = "[vout_fade]"

    if audio_mode == "ia" and tts_audio_path and tts_audio_path.exists():
        actual_tts_duration = tts_duration if tts_duration else get_audio_duration(tts_audio_path)
        if actual_tts_duration <= 0:
            actual_tts_duration = clip['duration']
        speed_ratio = clip['duration'] / actual_tts_duration if actual_tts_duration > 0 else 1.0
        filter_complex = filter_complex.replace(
            "[0:v]setpts=PTS-STARTPTS,crop=",
            f"[0:v]setpts=PTS-STARTPTS,setpts={1/speed_ratio:.6f}*PTS, crop="
        )
        af = f"asetpts=PTS-STARTPTS,loudnorm=I=-16:TP=-1.5:LRA=11:print_format=summary,afade=t=out:st={fade_start:.2f}:d=1.5"
        cmd.extend([
            "-filter_complex", filter_complex,
            "-map", map_v,
            "-map", "1:a",
            "-af", af,
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "22",
            "-c:a", "aac", "-b:a", "128k",
            "-fps_mode", "cfr",
            "-movflags", "+faststart",
            str(output_path)
        ])
    else:
        af = f"asetpts=PTS-STARTPTS,loudnorm=I=-16:TP=-1.5:LRA=11:print_format=summary,afade=t=out:st={fade_start:.2f}:d=1.5"
        cmd.extend([
            "-filter_complex", filter_complex,
            "-map", map_v,
            "-map", "0:a?",
            "-af", af,
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "22",
            "-c:a", "aac", "-b:a", "128k",
            "-fps_mode", "cfr",
            "-movflags", "+faststart",
            str(output_path)
        ])

    ok, _, err = run_cmd(cmd, timeout=600)
    if ok:
        print(f"✅ Corte salvo (fallback ClipFlow 3 camadas vertical 1080x1920): {output_path}")
        return True
    else:
        print(f"❌ Falha total no fallback: {err[:500]}")
        return False


def _ask_webcam_choice():
    """Mostra o menu da webcam no terminal e devolve '1'..'7' (None se cancelado)."""
    print("\n🎮 Posicionamento da Webcam (Facecam do Streamer)")
    print("   O vídeo original é 16:9 (horizontal). Onde fica a câmera do streamer?")
    print()
    print("   [1] Canto inferior esquerdo (padrão)")
    print("   [2] Canto superior esquerdo")
    print("   [3] Canto inferior direito")
    print("   [4] Canto superior direito")
    print("   [5] Meio-direita / acima do minimapa (x=0.772, y=0.450, w=0.222, h=0.242)")
    print("   [6] Detectar automaticamente com IA (analisa 1 frame via Groq Vision)")
    print("   [7] Sem webcam (apenas zoom central 9:16 no gameplay)")
    print()

    while True:
        try:
            choice = input("   Escolha uma opção [1-7]: ").strip()
            if choice in ('1', '2', '3', '4', '5', '6', '7'):
                return choice
            print("   ❌ Opção inválida. Digite 1, 2, 3, 4, 5, 6 ou 7.")
        except (EOFError, KeyboardInterrupt):
            print("\n   Cancelado pelo usuário.")
            return None


def ask_webcam_position(video_path=None, api_key=None, choice=None):
    """Define onde fica a facecam do streamer no vídeo 16:9 original.

    choice ('1'..'7'): resposta já conhecida (opção --webcam), sem perguntar no terminal.
    Retorna o dict da posição, None para "sem webcam" (opção 7) ou False se foi cancelado/inválido.
    """
    if choice is not None:
        choice = str(choice).strip()
        if choice not in ('1', '2', '3', '4', '5', '6', '7'):
            print(f"   ❌ --webcam inválido: {choice}. Use de 1 a 7.")
            return False
        print(f"\n🎮 Posicionamento da Webcam: opção {choice} (definida por --webcam)")
    else:
        choice = _ask_webcam_choice()
        if choice is None:
            return False

    if choice == '7':
        print("   ✅ Modo: Apenas gameplay (crop central 9:16)")
        return None

    predefined_positions = {
        '1': {'name': 'Canto inferior esquerdo', 'x': 0.0, 'y': 0.72, 'w': 0.26, 'h': 0.28},
        '2': {'name': 'Canto superior esquerdo', 'x': 0.0, 'y': 0.0, 'w': 0.26, 'h': 0.28},
        '3': {'name': 'Canto inferior direito', 'x': 0.74, 'y': 0.72, 'w': 0.26, 'h': 0.28},
        '4': {'name': 'Canto superior direito', 'x': 0.74, 'y': 0.0, 'w': 0.26, 'h': 0.28},
        '5': {'name': 'Meio-direita / acima do minimapa', 'x': 0.772, 'y': 0.450, 'w': 0.222, 'h': 0.242},
    }

    if choice in predefined_positions:
        pos = predefined_positions[choice]
        print(f"   ✅ Modo: Tela dividida com webcam no {pos['name']}")
        return pos

    if choice == '6':
        if not api_key:
            print("   ⚠️  GROQ_API_KEY não configurada. Fallback para sem webcam.")
            return None
        if not video_path:
            print("   ⚠️  Caminho do vídeo não disponível. Fallback para sem webcam.")
            return None

        print("   🤖 Detectando posição da webcam com IA (Groq Vision)...")
        detected_pos = detect_webcam_position_ai(video_path, api_key)
        if detected_pos:
            print(f"   ✅ Webcam detectada: x={detected_pos['x']:.3f}, y={detected_pos['y']:.3f}, w={detected_pos['w']:.3f}, h={detected_pos['h']:.3f}")
            return detected_pos
        else:
            print("   ⚠️  IA não encontrou webcam. Fallback para sem webcam.")
            return None

    return None


def detect_webcam_position_ai(video_path, api_key):
    """Extrai 1 frame do vídeo e usa Groq Vision para detectar a posição da webcam."""
    import tempfile

    try:
        video_duration = get_video_duration(video_path)
        if video_duration <= 0:
            return None

        timestamp = video_duration * 0.1

        with tempfile.NamedTemporaryFile(suffix='.jpg', delete=False) as tmp:
            frame_path = tmp.name

        cmd = [
            FFMPEG.as_posix(), "-y",
            "-ss", str(timestamp),
            "-i", str(video_path),
            "-vframes", "1",
            "-q:v", "2",
            "-vf", "scale=1280:720",
            frame_path
        ]
        ok, _, _ = run_cmd(cmd)
        if not ok:
            return None

        try:
            with open(frame_path, 'rb') as f:
                b64 = base64.b64encode(f.read()).decode('utf-8')
        finally:
            try:
                os.unlink(frame_path)
            except:
                pass

        prompt = (
            "Analise esta imagem de um vídeo de gameplay/streamer (16:9). "
            "Procure pela facecam/webcam do streamer - uma janela retangular menor "
            "sobreposta ao gameplay, geralmente mostrando o rosto do jogador.\n\n"
            "Se ENCONTRAR uma facecam/webcam, responda APENAS com JSON:\n"
            '{"found": true, "x": 0.XX, "y": 0.YY, "w": 0.WW, "h": 0.HH}\n'
            "Onde x,y são o canto superior esquerdo normalizado (0.0 a 1.0) e w,h são "
            "largura e altura normalizadas da facecam.\n\n"
            "Se NÃO ENCONTRAR facecam/webcam visível (apenas gameplay puro, sem câmera do streamer), "
            'responda APENAS: {"found": false}\n\n'
            "Não adicione texto extra, markdown ou explicações."
        )

        content = [{
            "type": "text",
            "text": prompt
        }, {
            "type": "image_url",
            "image_url": {"url": f"data:image/jpeg;base64,{b64}"}
        }]

        vision_models = get_vision_models_to_try(api_key)
        answer = None
        for model in vision_models:
            answer = groq_chat([{"role": "user", "content": content}], api_key, model, temperature=0.1, max_tokens=200, retries=1)
            if answer:
                if model != vision_models[0]:
                    print(f"      ✅ Fallback visão funcionou com: {model}")
                break
            print(f"      ⚠️  Modelo visão {model} falhou, tentando próximo...")

        if not answer:
            return None

        result = extract_json(answer)
        if not result or not isinstance(result, dict):
            return None

        if not result.get('found', False):
            return None

        x = float(result.get('x', 0))
        y = float(result.get('y', 0))
        w = float(result.get('w', 0))
        h = float(result.get('h', 0))

        if not (0.0 <= x <= 1.0 and 0.0 <= y <= 1.0 and 0.0 < w <= 1.0 and 0.0 < h <= 1.0):
            return None

        if x + w > 1.0 or y + h > 1.0:
            return None

        return {'x': x, 'y': y, 'w': w, 'h': h, 'name': 'Detecção automática (IA)'}

    except Exception as e:
        print(f"   ⚠️  Erro na detecção automática: {e}")
        return None


def censor_profanity(text: str) -> str:
    """Aplica censura simples a palavrões comuns no texto da legenda."""
    PROFANITY_WORDS = [
        "caralho", "porra", "puta", "merda", "foda", "cacete", "buceta", "pau", "rola",
        "cu", "bosta", "arrombado", "otario", "otária", "filho da puta", "filha da puta",
        "vai se foder", "vao se foder", "fodase", "foda-se", "carai", "krl", "cr", "putz"
    ]
    censored = text
    for word in PROFANITY_WORDS:
        pattern = re.compile(re.escape(word), re.IGNORECASE)
        def replace_func(match):
            w = match.group()
            if len(w) <= 2:
                return "*" * len(w)
            return w[0] + "*" * (len(w) - 1)
        censored = pattern.sub(replace_func, censored)
    return censored


def banner_cta_line():
    """Linha fixa da tarja do layout fit (curta/comente/compartilhe). None = sem a linha (CORTES_BANNER_CTA=0)."""
    value = (os.environ.get("CORTES_BANNER_CTA") or "").strip()
    if value.lower() in ("0", "false", "nao", "não", "off", "no"):
        return None
    text = re.sub(r"\s+", " ", value)[:60] if value else ""
    return (text or FIT_BANNER_CTA_TEXT).upper()


def create_hook_banner_image(titulo_gancho: str, pergunta_cta: str, output_path: Path, cta_line=None) -> bool:
    """Gera uma imagem PNG 1080x180 com o banner do gancho usando Pillow.

    cta_line (layout fit): segunda linha fixa, menor, abaixo do título (o título fica maior). Sem ela, o banner
    é o de sempre (o layout antigo usa a faixa para a legenda karaokê no meio, então não ganha a linha).
    """
    try:
        from PIL import Image, ImageDraw, ImageFont
    except ImportError:
        print("   ❌ Pillow não instalado. Instale com: pip install pillow")
        return False

    WIDTH, HEIGHT = VERTICAL_WIDTH, CLIPFLOW_HOOK_BAR_HEIGHT
    BG_COLOR = (0xD9, 0x1E, 0x18)
    BORDER_COLOR = (0xB0, 0x18, 0x14)

    img = Image.new('RGB', (WIDTH, HEIGHT), BG_COLOR)
    draw = ImageDraw.Draw(img)

    draw.line([(0, 0), (WIDTH, 0)], fill=BORDER_COLOR, width=1)
    draw.line([(0, HEIGHT - 1), (WIDTH, HEIGHT - 1)], fill=BORDER_COLOR, width=1)

    font_title = None
    font_paths = [
        "C:/Windows/Fonts/arialbd.ttf",
        "C:/Windows/Fonts/impact.ttf",
        "C:/Windows/Fonts/ariblk.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    ]

    for fp in font_paths:
        try:
            font_title = ImageFont.truetype(fp, 28)
            print(f"   📝 Fonte carregada: {fp}")
            break
        except OSError:
            continue

    if font_title is None:
        print("   ⚠️  Nenhuma fonte TrueType encontrada, usando fallback")
        font_title = ImageFont.load_default()

    def fit_font(text, size):
        """Fonte do tamanho pedido, encolhida até o texto caber na largura máxima."""
        while size > 14:
            for fp in font_paths:
                try:
                    f = ImageFont.truetype(fp, size)
                except OSError:
                    continue
                box = draw.textbbox((0, 0), text, font=f)
                if box[2] - box[0] <= FIT_BANNER_MAX_TEXT_WIDTH:
                    return f
                break
            else:
                return None
            size -= 2
        return None

    def draw_centered(text, font, y, fill):
        box = draw.textbbox((0, 0), text, font=font)
        x = (WIDTH - (box[2] - box[0])) // 2
        for dx, dy in [(-1, 0), (1, 0), (0, -1), (0, 1)]:
            draw.text((x + dx, y + dy), text, font=font, fill=(0, 0, 0))
        draw.text((x, y), text, font=font, fill=fill)

    if cta_line:
        big = fit_font(titulo_gancho, FIT_BANNER_TITLE_SIZE) if titulo_gancho else None
        small = fit_font(cta_line, FIT_BANNER_CTA_SIZE)
        if (big or not titulo_gancho) and small:
            if big:
                draw_centered(titulo_gancho, big, 22, (0xFF, 0xD7, 0x00))
            draw_centered(cta_line, small, 112 if big else 70, (0xFF, 0xFF, 0xFF))
            titulo_gancho = ""          # já desenhado; o desenho simples abaixo não repete
        # sem fonte TrueType: segue com o desenho simples do título (sem a linha)

    if titulo_gancho:
        bbox = draw.textbbox((0, 0), titulo_gancho, font=font_title)
        text_width = bbox[2] - bbox[0]
        x = (WIDTH - text_width) // 2
        y = 12

        outline_offset = 1
        for dx, dy in [(-outline_offset, 0), (outline_offset, 0), (0, -outline_offset), (0, outline_offset)]:
            draw.text((x + dx, y + dy), titulo_gancho, font=font_title, fill=(0, 0, 0))
        draw.text((x, y), titulo_gancho, font=font_title, fill=(0xFF, 0xD7, 0x00))

    try:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        img.save(output_path, 'PNG')
        print(f"   🖼️  Banner do gancho gerado (faixa limpa para karaokê): {output_path}")
        return True
    except Exception as e:
        print(f"   ❌ Erro ao salvar banner PNG: {e}")
        return False


ENGLISH_STOPWORDS = {
    'the', 'and', 'you', 'your', 'is', 'are', 'to', 'of', 'in', 'on', 'for',
    'with', 'this', 'that', 'police', 'suspect', 'driving', 'report', 'advised',
    'officer', 'unit', 'dispatch', 'code', 'respond', 'backup', 'emergency',
    'vehicle', 'pursuit', 'arrest', 'crime', 'scene', 'investigation', 'witness',
    'statement', 'evidence', 'detective', 'sergeant', 'lieutenant', 'captain',
    'call', 'calling', 'called', 'calls', 'go', 'going', 'went', 'gone',
    'come', 'coming', 'came', 'get', 'getting', 'got', 'gotten',
    'take', 'taking', 'took', 'taken', 'make', 'making', 'made',
    'do', 'doing', 'did', 'done', 'say', 'saying', 'said',
    'see', 'seeing', 'saw', 'seen', 'know', 'knowing', 'knew', 'known',
    'think', 'thinking', 'thought', 'want', 'wanting', 'wanted',
    'need', 'needing', 'needed', 'use', 'using', 'used',
    'find', 'finding', 'found', 'give', 'giving', 'gave', 'given',
    'tell', 'telling', 'told', 'ask', 'asking', 'asked',
    'work', 'working', 'worked', 'seem', 'seeming', 'seemed',
    'feel', 'feeling', 'felt', 'try', 'trying', 'tried',
    'leave', 'leaving', 'left'
}

GAMEPLAY_ALLOWED = {'gg', 'clip', 'fps', 'hp', 'mp', 'xp', 'lvl', 'lvlup',
                    'op', 'nerf', 'buff', 'meta', 'build', 'combo', 'kd',
                    'wp', 'gl', 'hf', 'ez', 'gr', 'ff', 'afk', 'dc', 'lag'}


def filter_portuguese_segments(segments, min_segment_duration=0.5, max_segment_duration=10.0):
    """Filtra segmentos para manter APENAS fala em português do streamer."""
    if not segments:
        return []

    filtered = []

    for seg in segments:
        text = seg['text'].strip()
        if not text:
            continue

        words = text.split()
        if not words:
            continue

        seg_duration = seg['end'] - seg['start']
        if seg_duration < min_segment_duration or seg_duration > max_segment_duration:
            continue

        filtered_words = []
        for w in words:
            w_lower = w.lower().strip('.,!?;:')
            if w_lower in GAMEPLAY_ALLOWED:
                filtered_words.append(w)
            elif w_lower in ENGLISH_STOPWORDS:
                continue
            elif len(w) > 2 and w[0].isupper() and w.isalpha() and w_lower in ENGLISH_STOPWORDS:
                continue
            else:
                filtered_words.append(w)

        if len(filtered_words) < max(1, len(words) * 0.3):
            continue

        filtered_text = ' '.join(filtered_words)
        pt_indicators = sum(1 for w in filtered_words if any(c in w.lower() for c in 'ãõâêôçáéíóúà'))
        common_pt_words = {'que', 'de', 'da', 'do', 'na', 'no', 'em', 'um', 'uma', 'para', 'com', 'não', 'é', 'eu', 'você', 'ele', 'ela', 'nós', 'vocês', 'eles', 'elas', 'meu', 'minha', 'seu', 'sua', 'nosso', 'nossa', 'o', 'a', 'os', 'as', 'e', 'ou', 'mas', 'por', 'como', 'quando', 'onde', 'porque', 'porquê', 'por que'}
        common_pt_count = sum(1 for w in filtered_words if w.lower() in common_pt_words)

        if pt_indicators == 0 and common_pt_count == 0 and len(filtered_words) > 3:
            english_like = sum(1 for w in filtered_words if len(w) > 2 and w[0].isupper() and w.isalpha())
            if english_like >= len(filtered_words) * 0.5:
                continue

        filtered.append({
            'start': seg['start'],
            'end': seg['end'],
            'text': filtered_text,
            'words': seg.get('words')
        })

    print(f"   🔍 Filtro anti-inglês: {len(segments)} -> {len(filtered)} segmentos")
    return filtered


def create_karaoke_ass_subtitle(segments, clip_start, clip_end, clip_duration, output_path):
    """Cria legenda .ass estilo KARAOKÊ centralizada na faixa vermelha."""
    if not segments:
        return False

    segments = filter_portuguese_segments(segments)
    if not segments:
        print("   ⚠️  Nenhum segmento em português válido após filtro")
        return False

    WORDS_PER_CHUNK = CLIPFLOW_KARAOKE_WORDS_PER_CHUNK
    chunks = []

    for seg in segments:
        if seg['end'] <= clip_start:
            continue
        if seg['start'] >= clip_end:
            break

        adj_start = max(0, seg['start'] - clip_start)
        adj_end = min(clip_duration, seg['end'] - clip_start)
        if adj_end <= adj_start:
            continue

        words = seg['text'].split()
        if not words:
            continue

        if 'words' in seg and seg['words']:
            seg_words = seg['words']
            clip_words = []
            for w in seg_words:
                w_start = w['start'] - clip_start
                w_end = w['end'] - clip_start
                if w_end > 0 and w_start < clip_duration:
                    clip_words.append({
                        'word': w['word'],
                        'start': max(0, w_start),
                        'end': min(clip_duration, w_end)
                    })
            if clip_words:
                for i in range(0, len(clip_words), WORDS_PER_CHUNK):
                    chunk_words = clip_words[i:i + WORDS_PER_CHUNK]
                    chunk_start = chunk_words[0]['start']
                    chunk_end = chunk_words[-1]['end']
                    censored_words = [censor_profanity(w['word']).upper() for w in chunk_words]
                    chunks.append({
                        'start': chunk_start,
                        'end': chunk_end,
                        'text': ' '.join(censored_words),
                        'words': censored_words
                    })
                continue

        seg_duration = adj_end - adj_start
        word_duration = seg_duration / len(words) if words else 0

        for i in range(0, len(words), WORDS_PER_CHUNK):
            chunk_words = words[i:i + WORDS_PER_CHUNK]
            chunk_start = adj_start + i * word_duration
            chunk_end = min(adj_start + (i + len(chunk_words)) * word_duration, adj_end)

            censored_words = [censor_profanity(w).upper() for w in chunk_words]
            chunk_text = ' '.join(censored_words)

            chunks.append({
                'start': chunk_start,
                'end': chunk_end,
                'text': chunk_text,
                'words': censored_words
            })

    if not chunks:
        return False

    for i in range(len(chunks) - 1):
        if chunks[i]['end'] > chunks[i + 1]['start']:
            chunks[i]['end'] = chunks[i + 1]['start']

    MAX_CHUNK_DURATION = 3.0
    for chunk in chunks:
        if chunk['end'] - chunk['start'] > MAX_CHUNK_DURATION:
            chunk['end'] = chunk['start'] + MAX_CHUNK_DURATION

    chunks = [c for c in chunks if c['end'] - c['start'] >= 0.3]

    KARAOKE_FONT_SIZE = 54
    KARAOKE_ALIGNMENT = 5
    KARAOKE_MARGIN_V = 0
    KARAOKE_OUTLINE = 3
    KARAOKE_SHADOW = 1
    KARAOKE_POS_X = 540
    KARAOKE_POS_Y = 835

    ass_header = f"""[Script Info]
Title: ClipFlow Gameplay - Karaoke Subtitles (Centered in Red Bar)
ScriptType: v4.00+
PlayResX: {VERTICAL_WIDTH}
PlayResY: {VERTICAL_HEIGHT}
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Karaoke,Impact,{KARAOKE_FONT_SIZE},&H00FFFFFF,&H00FFFF00,&H00000000,&H80000000,-1,0,0,0,100,100,0,0,1,{KARAOKE_OUTLINE},{KARAOKE_SHADOW},{KARAOKE_ALIGNMENT},20,20,{KARAOKE_MARGIN_V},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""

    def format_ass_time(seconds):
        hours = int(seconds // 3600)
        minutes = int((seconds % 3600) // 60)
        secs = int(seconds % 60)
        centisecs = int((seconds - int(seconds)) * 100)
        return f"{hours}:{minutes:02d}:{secs:02d}.{centisecs:02d}"

    events = []

    for chunk in chunks:
        chunk_start = chunk['start']
        chunk_end = chunk['end']
        chunk_words = chunk['words']

        karaoke_parts = []
        chunk_total_duration = chunk_end - chunk_start
        word_duration = chunk_total_duration / len(chunk_words) if chunk_words else 0

        for word in chunk_words:
            word_dur_cs = int(word_duration * 100)
            if word_dur_cs < 1:
                word_dur_cs = 1
            karaoke_parts.append(f"{{\\k{word_dur_cs}\\t(\\c&H00D7FF&)}}{word}{{\\t(\\c&HFFFFFF&)}}")

        karaoke_text = " ".join(karaoke_parts)
        start_fmt = format_ass_time(chunk_start)
        end_fmt = format_ass_time(chunk_end)

        events.append(f"Dialogue: 0,{start_fmt},{end_fmt},Karaoke,,0,0,0,karaoke,{{\\pos({KARAOKE_POS_X},{KARAOKE_POS_Y})}}{karaoke_text}")

    try:
        with open(output_path, 'w', encoding='utf-8') as f:
            f.write(ass_header)
            f.write('\n'.join(events))
        print(f"   📝 Legenda karaokê criada: {output_path} ({len(events)} blocos)")
        return True
    except Exception as e:
        print(f"   ❌ Erro ao criar legenda karaokê: {e}")
        return False


def create_karaoke_ass_subtitle_from_tts(word_events, output_path, clip_duration):
    """Cria legenda .ass estilo KARAOKÊ a partir de eventos WordBoundary do edge-tts."""
    if not word_events:
        return False

    WORDS_PER_CHUNK = CLIPFLOW_KARAOKE_WORDS_PER_CHUNK
    chunks = []
    current_chunk_words = []
    current_chunk_start = None

    for event in word_events:
        word_text = event["text"].strip()
        if not word_text:
            continue

        if current_chunk_start is None:
            current_chunk_start = event["offset"]

        current_chunk_words.append(word_text)

        is_end_of_sentence = word_text.endswith(('.', '!', '?', '...'))
        if len(current_chunk_words) >= WORDS_PER_CHUNK or is_end_of_sentence:
            chunk_text = ' '.join(current_chunk_words)
            chunk_end = event["offset"] + event["duration"]
            censored_words = [censor_profanity(w).upper() for w in current_chunk_words]
            chunks.append({
                'start': current_chunk_start,
                'end': chunk_end,
                'text': chunk_text,
                'words': censored_words
            })
            current_chunk_words = []
            current_chunk_start = None

    if current_chunk_words:
        last_event = word_events[-1]
        chunk_end = last_event["offset"] + last_event["duration"]
        censored_words = [censor_profanity(w).upper() for w in current_chunk_words]
        chunks.append({
            'start': current_chunk_start,
            'end': chunk_end,
            'text': ' '.join(current_chunk_words),
            'words': censored_words
        })

    if not chunks:
        return False

    for i in range(len(chunks) - 1):
        if chunks[i]['end'] > chunks[i + 1]['start']:
            chunks[i]['end'] = chunks[i + 1]['start']

    MAX_CHUNK_DURATION = 3.0
    for chunk in chunks:
        if chunk['end'] - chunk['start'] > MAX_CHUNK_DURATION:
            chunk['end'] = chunk['start'] + MAX_CHUNK_DURATION

    chunks = [c for c in chunks if c['end'] - c['start'] >= 0.3]

    KARAOKE_FONT_SIZE = 54
    KARAOKE_ALIGNMENT = 5
    KARAOKE_MARGIN_V = 0
    KARAOKE_OUTLINE = 3
    KARAOKE_SHADOW = 1
    KARAOKE_POS_X = 540
    KARAOKE_POS_Y = 835

    ass_header = f"""[Script Info]
Title: ClipFlow - Karaoke Subtitles from TTS (Centered in Red Bar)
ScriptType: v4.00+
PlayResX: {VERTICAL_WIDTH}
PlayResY: {VERTICAL_HEIGHT}
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Karaoke,Impact,{KARAOKE_FONT_SIZE},&H00FFFFFF,&H00FFFF00,&H00000000,&H80000000,-1,0,0,0,100,100,0,0,1,{KARAOKE_OUTLINE},{KARAOKE_SHADOW},{KARAOKE_ALIGNMENT},20,20,{KARAOKE_MARGIN_V},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""

    def format_ass_time(seconds):
        hours = int(seconds // 3600)
        minutes = int((seconds % 3600) // 60)
        secs = int(seconds % 60)
        centisecs = int((seconds - int(seconds)) * 100)
        return f"{hours}:{minutes:02d}:{secs:02d}.{centisecs:02d}"

    events = []

    for chunk in chunks:
        chunk_start = chunk['start']
        chunk_end = chunk['end']
        chunk_words = chunk['words']

        karaoke_parts = []
        chunk_total_duration = chunk_end - chunk_start
        word_duration = chunk_total_duration / len(chunk_words) if chunk_words else 0

        for word in chunk_words:
            word_dur_cs = int(word_duration * 100)
            if word_dur_cs < 1:
                word_dur_cs = 1
            karaoke_parts.append(f"{{\\k{word_dur_cs}\\t(\\c&H00D7FF&)}}{word}{{\\t(\\c&HFFFFFF&)}}")

        karaoke_text = " ".join(karaoke_parts)
        start_fmt = format_ass_time(chunk_start)
        end_fmt = format_ass_time(chunk_end)

        events.append(f"Dialogue: 0,{start_fmt},{end_fmt},Karaoke,,0,0,0,karaoke,{{\\pos({KARAOKE_POS_X},{KARAOKE_POS_Y})}}{karaoke_text}")

    try:
        with open(output_path, 'w', encoding='utf-8') as f:
            f.write(ass_header)
            f.write('\n'.join(events))
        print(f"   📝 Legenda karaokê (TTS) criada: {output_path} ({len(events)} blocos)")
        return True
    except Exception as e:
        print(f"   ❌ Erro ao criar legenda karaokê (TTS): {e}")
        return False


def generate_hook_and_question(transcription_text: str, clip_duration: float, api_key: str) -> dict:
    """Envia a transcrição para o Groq LLM para gerar gancho/pergunta/nota."""
    if not transcription_text.strip():
        print("   ⚠️  Transcrição vazia, não é possível gerar gancho")
        return {
            "titulo_gancho": "MOMENTO INCRÍVEL NA LIVE",
            "pergunta_cta": "O QUE VOCÊ ACHOU?",
            "nota": 75
        }

    prompt = (
        "Você é um especialista em criar clips virais para Shorts/Reels/TikTok. "
        f"Analise a transcrição abaixo de um momento de gameplay/streamer ({clip_duration:.0f} segundos).\n\n"
        "RETORNE APENAS JSON VÁLIDO com exatamente estas chaves:\n"
        '{"titulo_gancho": "FRASE CURTA DE IMPACTO EM CAIXA ALTA (MÁX 5 PALAVRAS)", '
        '"pergunta_cta": "PERGUNTA CURTA PARA GERAR COMENTÁRIOS (MÁX 4 PALAVRAS)", '
        '"nota": 85}\n\n'
        "REGRAS OBRIGATÓRIAS:\n"
        "- titulo_gancho: MAIÚSCULAS, impacto imediato, máximo 5 palavras, sem pontuação final\n"
        "- pergunta_cta: pergunta direta, máximo 4 palavras, termina com ?\n"
        "- nota: inteiro 0-100, baseada no potencial viral do momento\n\n"
        f"TRANSCRIÇÃO:\n{transcription_text[:2000]}"
    )

    models_to_try = get_text_models_to_try(api_key)

    for model in models_to_try:
        try:
            result = groq_chat([{"role": "user", "content": prompt}], api_key, model, temperature=0.7, max_tokens=200)
            if not result:
                print(f"   ⚠️  Groq ({model}) não retornou resposta, tentando próximo...")
                continue

            hook_data = extract_json(result)
            if not hook_data or not isinstance(hook_data, dict):
                print(f"   ⚠️  Resposta inválida do Groq ({model}): {result[:200]}")
                continue

            required_keys = ["titulo_gancho", "pergunta_cta", "nota"]
            if any(key not in hook_data for key in required_keys):
                print(f"   ⚠️  Campos obrigatórios ausentes na resposta do Groq ({model})")
                continue

            titulo = str(hook_data["titulo_gancho"]).strip()
            pergunta = str(hook_data["pergunta_cta"]).strip()
            nota = int(hook_data["nota"])

            print(f"   [IA] Análise ({model}): Nota {nota}/100 | Título: '{titulo}' | Pergunta: '{pergunta}'")

            if nota < CLIPFLOW_HOOK_MIN_SCORE:
                print(f"   ⚠️  Nota {nota}/100 abaixo do mínimo ({CLIPFLOW_HOOK_MIN_SCORE}), tentando próximo modelo...")
                continue

            titulo_words = titulo.split()
            if len(titulo_words) > 5:
                titulo = " ".join(titulo_words[:5])

            pergunta_words = pergunta.split()
            if len(pergunta_words) > 4:
                pergunta = " ".join(pergunta_words[:4])

            if not pergunta.endswith("?"):
                pergunta += "?"

            titulo = titulo.upper()

            print(f"   ✅ Gancho APROVADO ({model}): '{titulo}' | Pergunta: '{pergunta}' | Nota: {nota}")
            return {
                "titulo_gancho": titulo,
                "pergunta_cta": pergunta,
                "nota": nota
            }

        except Exception as e:
            error_str = str(e)
            if "404" in error_str or "400" in error_str or "does not exist" in error_str:
                print(f"   ⚠️  Modelo {model} indisponível (404/400), tentando fallback...")
                continue
            print(f"   ❌ Erro ao gerar gancho/pergunta com {model}: {e}")
            continue

    print("   ⚠️  [FALLBACK] Todos os modelos LLM falharam. Usando gancho padrão para não perder o clipe.")
    return {
        "titulo_gancho": "MOMENTO INCRÍVEL NA LIVE",
        "pergunta_cta": "O QUE VOCÊ ACHOU?",
        "nota": 75
    }


def repair_clip(input_clip_path, output_path=None, groq_api_key=None):
    """Repara/Reprocessa um clipe existente."""
    input_path = Path(input_clip_path)
    if not input_path.exists():
        print(f"❌ Arquivo não encontrado: {input_path}")
        return False

    if output_path is None:
        output_path = input_path.parent / f"{input_path.stem}_reparado{input_path.suffix}"
    else:
        output_path = Path(output_path)

    print(f"\n🔧 Reparando clipe:")
    print(f"   Origem:  {input_path.resolve()}")
    print(f"   Saída:   {output_path.resolve()}")

    clip_duration = get_video_duration(input_path)
    if clip_duration <= 0:
        print("❌ Não foi possível obter duração do clipe")
        return False
    print(f"   Duração: {clip_duration:.1f}s")

    width, height = get_video_dimensions(input_path)
    print(f"   Dimensões: {width}x{height}")

    has_vertical_layout = (width == VERTICAL_WIDTH and height == VERTICAL_HEIGHT)
    if has_vertical_layout:
        print("   ✅ Vídeo já possui layout vertical 1080x1920 (ClipFlow)")
        print("   🔧 Aplicando APENAS correção de sincronia A/V (sem re-empilhar camadas)")
    else:
        print(f"   🔄 Vídeo não é vertical 1080x1920 — aplicando layout ClipFlow 3 camadas completo")

    if groq_api_key is None:
        load_env_file()
        groq_api_key = get_groq_key()

    if groq_api_key:
        print("   🤖 Gerando gancho viral e CTA com IA...")
        hook_data = generate_hook_and_question("", clip_duration, groq_api_key)
    else:
        print("   ⚠️  Sem GROQ_API_KEY, usando gancho padrão")
        hook_data = {
            "titulo_gancho": "MOMENTO INCRÍVEL",
            "pergunta_cta": "O QUE ACHOU?",
            "nota": 75
        }

    ass_path = None

    if has_vertical_layout:
        success = repair_sync_only(input_path, output_path, clip_duration, hook_data, groq_api_key)
    else:
        success = process_clipflow_layout(
            input_path=input_path,
            output_path=output_path,
            webcam_pos=None,
            ass_path=ass_path,
            hook_data=hook_data,
            clip_duration=clip_duration,
            groq_api_key=groq_api_key,
            clip_text="",
            audio_mode="original",
            tts_audio_path=None,
            final_duration=clip_duration,
            speed_ratio=1.0
        )

    if success:
        print(f"✅ Clipe reparado com sucesso: {output_path}")
        return True
    else:
        print(f"❌ Falha ao reparar clipe")
        return False


def get_video_dimensions(video_path):
    """Obtém largura e altura do vídeo via ffmpeg (não depende de ffprobe no PATH)."""
    _, out, err = run_cmd([FFMPEG.as_posix(), "-hide_banner", "-i", str(video_path)])
    combined = f"{out}\n{err}"
    match = re.search(r'Video:.*?(\d{2,5})x(\d{2,5})', combined)
    if match:
        try:
            return int(match.group(1)), int(match.group(2))
        except ValueError:
            pass
    return 0, 0


def repair_sync_only(input_path, output_path, clip_duration, hook_data, groq_api_key):
    """Aplica APENAS correção de sincronia A/V em vídeo que já tem layout vertical 1080x1920."""
    print("   🔧 Modo reparo de sincronia (sem re-layout)...")

    ffmpeg_cmd = FFMPEG.as_posix()
    effective_duration = clip_duration
    fade_start = max(0, effective_duration - 1.5)

    banner_path = TEMP_DIR / "banner_gancho.png"
    titulo_gancho = hook_data.get("titulo_gancho", "") if hook_data else ""
    pergunta_cta = hook_data.get("pergunta_cta", "") if hook_data else ""

    if not create_hook_banner_image(titulo_gancho, pergunta_cta, banner_path):
        print("   ⚠️  Falha ao gerar banner do gancho, prosseguindo sem banner")
        banner_path = None

    if banner_path and banner_path.exists():
        filter_complex = (
            f"[1:v]scale={VERTICAL_WIDTH}:{CLIPFLOW_HOOK_BAR_HEIGHT}:force_original_aspect_ratio=increase,crop={VERTICAL_WIDTH}:{CLIPFLOW_HOOK_BAR_HEIGHT}[banner];"
            f"[0:v][banner]overlay=0:{CLIPFLOW_WEBAM_HEIGHT}:enable='between(t,0,{effective_duration})'[vout]"
        )
        banner_input = ["-loop", "1", "-framerate", "30", "-t", str(effective_duration), "-i", str(banner_path)]
    else:
        filter_complex = (
            f"color=c=#D91E18:s={VERTICAL_WIDTH}x{CLIPFLOW_HOOK_BAR_HEIGHT}[banner];"
            f"[0:v][banner]overlay=0:{CLIPFLOW_WEBAM_HEIGHT}:enable='between(t,0,{effective_duration})'[vout]"
        )
        banner_input = []

    filter_complex += f";[vout]fade=t=out:st={fade_start:.2f}:d=1.5[vout_fade]"
    af = f"asetpts=PTS-STARTPTS,aresample=async=1:first_pts=0,loudnorm=I=-16:TP=-1.5:LRA=11:print_format=summary,afade=t=out:st={fade_start:.2f}:d=1.5"

    cmd = [
        ffmpeg_cmd, "-y",
        "-hide_banner", "-loglevel", "error",
        "-fflags", "+genpts",
        "-i", str(input_path),
    ]
    cmd.extend(banner_input)
    cmd.extend([
        "-filter_complex", filter_complex,
        "-map", "[vout_fade]",
        "-map", "0:a?",
        "-af", af,
        "-fps_mode", "cfr",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "22",
        "-c:a", "aac", "-b:a", "128k",
        "-movflags", "+faststart",
        str(output_path)
    ])

    print("   ⚙️  Executando ffmpeg (correção de sincronia + overlay banner)...")
    ok, _, err = run_cmd(cmd, timeout=600)

    if not ok:
        err_tail = err[-800:] if len(err) > 800 else err
        print(f"   ❌ Erro no FFmpeg (sync only): {err_tail}")
        return False

    print(f"   ✅ Correção de sincronia aplicada com sucesso")
    return True


def get_layout():
    """Layout escolhido: 'cam' (padrão), 'fit' ou 'clipflow'. Troca pelo .env (CORTES_LAYOUT)."""
    value = (os.environ.get("CORTES_LAYOUT") or DEFAULT_LAYOUT).strip().lower()
    if value == "custom":                     # só vale com um layout salvo carregado (--layout-salvo)
        return "custom" if CUSTOM_LAYOUT else DEFAULT_LAYOUT
    return value if value in ("cam", "fit", "clipflow") else DEFAULT_LAYOUT


def uses_fit_family():
    """True para 'cam', 'custom' e 'fit': mantêm o vídeo inteiro e usam o fit como plano B (fallbacks)."""
    return get_layout() in ("cam", "custom", "fit")


def fit_background_mode():
    """Fundo do layout fit: 'blur' ou 'black'. Troca pelo .env (CORTES_FUNDO)."""
    value = (os.environ.get("CORTES_FUNDO") or FIT_BACKGROUND).strip().lower()
    if value in ("black", "preto"):
        return "black"
    if value in ("blur", "desfocado"):
        return "blur"
    return FIT_BACKGROUND


def fit_geometry(src_w, src_h):
    """Tamanho (largura, altura), pares, do vídeo dentro de 1080x1920 sem cortar nada."""
    if src_w <= 0 or src_h <= 0:
        return 0, 0
    scale = min(VERTICAL_WIDTH / src_w, VERTICAL_HEIGHT / src_h)
    w = int(round(src_w * scale / 2)) * 2
    h = int(round(src_h * scale / 2)) * 2
    return min(w, VERTICAL_WIDTH), min(h, VERTICAL_HEIGHT)


def retarget_ass_for_fit(ass_path, out_path, alignment="2", margin_v=None, pos_y=None):
    """Copia o .ass trocando alinhamento e altura da legenda para a área abaixo do vídeo.

    Cada modo gera o .ass para o seu próprio layout; no layout fit a legenda fica sempre
    centralizada, FIT_SUBTITLE_MARGIN_V px acima da base. A legenda karaokê (gameplay) fixa a posição com
    \\pos(x,y) em cada fala, o que anula alinhamento e margem: com pos_y (layout cam) o y desse \\pos é trocado.
    Se algo falhar, usa o original.
    """
    if margin_v is None:
        margin_v = FIT_SUBTITLE_MARGIN_V
    try:
        text = Path(ass_path).read_text(encoding="utf-8-sig")
    except OSError:
        return Path(ass_path)

    def fix(match):
        fields = match.group(2).split(",")
        if len(fields) >= 23:
            fields[18] = str(alignment)               # Alignment (2 = baixo-centro, 8 = topo-centro)
            fields[21] = str(int(margin_v))           # MarginV
        return match.group(1) + ",".join(fields)

    try:
        text = re.sub(r"^(Style:\s*)(.*)$", fix, text, flags=re.M)
        if pos_y is not None:
            text = re.sub(r"\\pos\((-?\d+(?:\.\d+)?),\s*-?\d+(?:\.\d+)?\)", lambda m: f"\\pos({m.group(1)},{int(pos_y)})", text)
        Path(out_path).write_text(text, encoding="utf-8")
    except OSError:
        return Path(ass_path)
    return Path(out_path)


def export_fit_layout(input_path, output_path, ass_path, hook_data, effective_duration,
                      audio_mode="original", tts_audio_path=None, speed_ratio=1.0,
                      trim_start=None, trim_duration=None, simple=False):
    """Exporta o vídeo ORIGINAL inteiro em 1080x1920, sem recorte e sem zoom.

    - O vídeo é só reduzido para caber (lanczos); nunca é cortado nem esticado.
    - Fundo: cópia desfocada do vídeo (CORTES_FUNDO=blur) ou preto.
    - trim_start/trim_duration: cortam o trecho direto do vídeo completo (usado nos fallbacks;
      no fluxo normal o input já é o trecho pré-cortado).
    - simple=True: fundo preto, sem faixa de gancho nem marca d'água (fallback).
    Retorna (ok, stderr).
    """
    w, h = VERTICAL_WIDTH, VERTICAL_HEIGHT
    is_ia = bool(audio_mode == "ia" and tts_audio_path and Path(tts_audio_path).exists())

    video = "[0:v]setpts=PTS-STARTPTS"
    if is_ia and speed_ratio and speed_ratio > 0:
        video += f",setpts={1 / speed_ratio:.6f}*PTS"
    if ESPELHAR:
        video += ",hflip"
    fit_scale = f"scale={w}:{h}:force_original_aspect_ratio=decrease:force_divisible_by=2:flags=lanczos"

    if not simple and fit_background_mode() == "blur":
        graph = (
            f"{video},split=2[a][b];"
            f"[a]scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},gblur=sigma=30[bg];"
            f"[b]{fit_scale}[fg];"
            f"[bg][fg]overlay=(W-w)/2:(H-h)/2[canvas]"
        )
    else:
        graph = f"{video},{fit_scale},pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:color=black[canvas]"
    label = "[canvas]"

    cmd = [FFMPEG.as_posix(), "-y", "-hide_banner", "-loglevel", "error", "-fflags", "+genpts"]
    if trim_start is not None:
        cmd += ["-ss", str(trim_start), "-t", str(trim_duration)]
    cmd += ["-i", str(input_path)]
    next_input = 1

    if not simple and FIT_SHOW_HOOK and hook_data:
        src_w, src_h = get_video_dimensions(input_path)
        _, fg_h = fit_geometry(src_w, src_h)
        free_top = (h - fg_h) // 2 if fg_h else 0
        tarja = tarja_animada()
        if tarja and free_top >= TARJA_ALTURA + FIT_HOOK_GAP:          # a arte em loop, com o título em branco por cima
            y = free_top - TARJA_ALTURA - FIT_HOOK_GAP
            y -= y % 2                                                  # posição par (yuv420p)
            cmd += entrada_tarja(tarja, effective_duration)
            graph += f";{filtro_tarja(f'[{next_input}:v]', 'tarja')};{label}[tarja]overlay=0:{y}[comtarja]"
            label = "[comtarja]"
            next_input += 1
            titulo_png = TEMP_DIR / "tarja_titulo.png"
            if create_tarja_title_image(hook_data.get("titulo_gancho", ""), titulo_png):
                cmd += ["-loop", "1", "-framerate", "30", "-t", str(effective_duration), "-i", str(titulo_png)]
                graph += f";{label}[{next_input}:v]overlay=0:{y}[withhook]"
                label = "[withhook]"
                next_input += 1
        elif not tarja and free_top >= CLIPFLOW_HOOK_BAR_HEIGHT + FIT_HOOK_GAP:
            banner_path = TEMP_DIR / "banner_gancho.png"
            if create_hook_banner_image(hook_data.get("titulo_gancho", ""), hook_data.get("pergunta_cta", ""), banner_path,
                                        cta_line=banner_cta_line()):
                y = free_top - CLIPFLOW_HOOK_BAR_HEIGHT - FIT_HOOK_GAP
                cmd += ["-loop", "1", "-framerate", "30", "-t", str(effective_duration), "-i", str(banner_path)]
                graph += f";{label}[{next_input}:v]overlay=0:{y}[withhook]"
                label = "[withhook]"
                next_input += 1

    if ass_path and Path(ass_path).exists():
        sub_y = None
        if FIT_SUBTITLE_BELOW_VIDEO and not simple:
            sw, sh = get_video_dimensions(input_path)
            _, fgh = fit_geometry(sw, sh)
            if fgh:
                sub_y = min((h + fgh) // 2 + FIT_SUBTITLE_BELOW_GAP, h - 120)
        fit_ass = retarget_ass_for_fit(ass_path, TEMP_DIR / f"{Path(ass_path).stem}_fit.ass", pos_y=sub_y)
        graph += f";{label}subtitles='{Path(fit_ass).as_posix().replace(':', chr(92) + ':')}'[withsubs]"
        label = "[withsubs]"

    watermark_path = Path(GAMEPLAY_WATERMARK_PATH)
    if not simple and watermark_path.exists():
        graph += (f";movie='{watermark_path.as_posix().replace(':', chr(92) + ':')}'[wm];"
                  f"{label}[wm]overlay=20:20[wmarked]")
        label = "[wmarked]"

    fade_start = max(0, effective_duration - 1.5)
    graph += f";{label}{filtro_fade_video(fade_start)}[vout]"

    if is_ia:
        cmd += ["-i", str(tts_audio_path)]
        audio_map = f"{next_input}:a"
    else:
        audio_map = "0:a?"
    af = ("asetpts=PTS-STARTPTS,aresample=async=1:first_pts=0,"
          "loudnorm=I=-16:TP=-1.5:LRA=11:print_format=summary"
          + filtro_fade_audio(fade_start))

    cmd += [
        "-filter_complex", graph,
        "-map", "[vout]", "-map", audio_map,
        "-af", af,
        "-c:v", "libx264", "-preset", QUALITY_PRESET, "-crf", str(QUALITY_CRF),
        "-profile:v", "high", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "192k",
        "-fps_mode", "cfr",
        "-movflags", "+faststart",
        str(output_path),
    ]
    ok, _, err = run_cmd(cmd, timeout=900)
    return ok, err


def process_fit_layout(input_path, output_path, webcam_pos, ass_path, hook_data, clip_duration, groq_api_key, clip_text,
                       audio_mode="original", tts_audio_path=None, final_duration=None, speed_ratio=1.0):
    """Layout fit no fluxo normal (mesma assinatura do process_clipflow_layout)."""
    print("   🎨 Layout fit: vídeo original inteiro em 1080x1920, sem recorte nem zoom...")
    if webcam_pos is not None:
        print("   ℹ️  A webcam já aparece dentro do vídeo; o layout fit não a recorta nem a amplia.")
    ok, err = export_fit_layout(
        input_path, output_path, ass_path, hook_data,
        final_duration if final_duration else clip_duration,
        audio_mode=audio_mode, tts_audio_path=tts_audio_path, speed_ratio=speed_ratio)
    if not ok:
        print(f"   ❌ Erro no FFmpeg (layout fit): {err[-800:]}")
        return False
    global LAYOUT_APLICADO
    LAYOUT_APLICADO = "fit"
    print(f"   ✅ Corte salvo: {output_path}")
    return True


LAYOUT_APLICADO = None   # layout realmente usado no corte atual ("cam", "fit" ou "clipflow"); vai para o .json
CAM_AMPLIACAO = None     # quantas vezes a câmera foi ampliada no corte atual (layout cam); vai para o .json


def _even(value):
    return int(value) // 2 * 2


def parse_camera_box(text):
    """'x,y,largura,altura' (frações de 0 a 1 do vídeo) -> dict como o da webcam, ou None se inválido."""
    try:
        x, y, w, h = (float(p) for p in str(text).replace(";", ",").split(","))
    except (TypeError, ValueError):
        return None
    if not (0.0 <= x < 1.0 and 0.0 <= y < 1.0 and 0.0 < w <= 1.0 and 0.0 < h <= 1.0 and x + w <= 1.0001 and y + h <= 1.0001):
        return None
    return {"x": x, "y": y, "w": w, "h": h, "name": "Câmera manual (--camera)"}


CAMERA_PREVIEW_NAME = "_previa_camera.jpg"


def save_camera_preview(video_path, webcam_pos, out_path):
    """Salva um quadro do vídeo com a caixa da câmera (amarelo) e o que vai aparecer em cima (verde),
    para conferir a detecção. Falhar aqui nunca atrapalha os cortes."""
    try:
        from PIL import Image, ImageDraw
        duration = get_video_duration(video_path)
        frame = TEMP_DIR / "previa_camera_frame.jpg"
        TEMP_DIR.mkdir(parents=True, exist_ok=True)
        ok, _, _ = run_cmd([FFMPEG.as_posix(), "-y", "-hide_banner", "-loglevel", "error",
                            "-ss", str(max(0.0, duration * 0.1)), "-i", str(video_path),
                            "-vframes", "1", "-q:v", "3", str(frame)])
        if not ok or not frame.exists():
            return None
        img = Image.open(frame).convert("RGB")
        w, h = img.size
        geo = cam_geometry(w, h, webcam_pos)
        d = ImageDraw.Draw(img)
        d.rectangle([webcam_pos["x"] * w, webcam_pos["y"] * h,
                     (webcam_pos["x"] + webcam_pos["w"]) * w, (webcam_pos["y"] + webcam_pos["h"]) * h],
                    outline=(255, 215, 0), width=max(3, w // 300))
        if geo:
            d.rectangle([geo["crop_x"], geo["crop_y"], geo["crop_x"] + geo["crop_w"], geo["crop_y"] + geo["crop_h"]],
                        outline=(0, 230, 90), width=max(3, w // 300))
        Path(out_path).parent.mkdir(parents=True, exist_ok=True)
        img.save(out_path, quality=88)
        print(f"   🖼️  Prévia da câmera (amarelo = detectada, verde = o que aparece em cima): {out_path}")
        print("      Se errou, rode de novo com --camera X,Y,LARG,ALT (frações do vídeo) ou escolha a posição em --webcam.")
        return Path(out_path)
    except Exception as e:
        print(f"   ⚠️  Não foi possível salvar a prévia da câmera: {e}")
        return None


def cam_geometry(src_w, src_h, webcam_pos):
    """Medidas do layout cam, ou None se não der para montá-lo (sem câmera ou caixa inválida).

    O recorte da câmera tem a proporção do bloco (1080 x CAM_TOP_HEIGHT) e contém a caixa indicada, com uma
    folga (CAM_CROP_MARGIN); caixas pequenas demais (só o rosto) crescem até CAM_MIN_CROP_FRAC da largura do
    vídeo. O recorte sempre fica dentro do vídeo. 'ampliacao' = quantas vezes a câmera é esticada.
    """
    if src_w <= 0 or src_h <= 0 or not isinstance(webcam_pos, dict):
        return None
    try:
        fx, fy, fw, fh = (float(webcam_pos[k]) for k in ("x", "y", "w", "h"))
    except (KeyError, TypeError, ValueError):
        return None
    if not (0.0 <= fx < 1.0 and 0.0 <= fy < 1.0 and fw > 0 and fh > 0):
        return None
    aspect = VERTICAL_WIDTH / CAM_TOP_HEIGHT
    bw, bh = min(fw, 1.0 - fx) * src_w, min(fh, 1.0 - fy) * src_h
    if bw < 8 or bh < 8:
        return None
    bw, bh = bw * (1 + 2 * CAM_CROP_MARGIN), bh * (1 + 2 * CAM_CROP_MARGIN)
    crop_w = max(bw, bh * aspect, CAM_MIN_CROP_FRAC * src_w)
    crop_h = crop_w / aspect
    if crop_w > src_w or crop_h > src_h:                      # não cabe: encolhe mantendo a proporção
        k = min(src_w / crop_w, src_h / crop_h)
        crop_w, crop_h = crop_w * k, crop_h * k
    cx = (fx + fw / 2) * src_w
    cy = (fy + fh / 2) * src_h
    x0 = min(max(cx - crop_w / 2, 0), src_w - crop_w)
    y0 = min(max(cy - crop_h / 2, 0), src_h - crop_h)
    crop_w, crop_h, x0, y0 = _even(crop_w), _even(crop_h), _even(x0), _even(y0)
    if crop_w < 16 or crop_h < 16:
        return None
    return {
        "crop_x": x0, "crop_y": y0, "crop_w": crop_w, "crop_h": crop_h,
        "ampliacao": round(VERTICAL_WIDTH / crop_w, 2),
        "band_h": CAM_BAND_HEIGHT,
        "cam_h": CAM_TOP_HEIGHT, "game_h": CAM_GAME_HEIGHT, "game_crop": None,   # None = recorte central
        "y_cam": 0, "y_band": CAM_TOP_HEIGHT, "y_game": CAM_TOP_HEIGHT + CAM_BAND_HEIGHT,
    }


def layout_slug(name):
    """Nome de arquivo seguro para um layout salvo (minúsculas, sem acento, só a-z 0-9 _ -)."""
    slug = re.sub(r"[^a-z0-9_-]+", "-", _plain(name or "")).strip("-_")
    return slug[:40]


def _valid_box(box):
    try:
        x, y, w, h = (float(box[k]) for k in ("x", "y", "w", "h"))
    except (KeyError, TypeError, ValueError):
        return None
    if not (0.0 <= x < 1.0 and 0.0 <= y < 1.0 and 0.0 < w <= 1.0 and 0.0 < h <= 1.0
            and x + w <= 1.0001 and y + h <= 1.0001):
        return None
    return {"x": x, "y": y, "w": min(w, 1.0 - x), "h": min(h, 1.0 - y)}


def normalize_saved_layout(data):
    """Valida o conteúdo de um layout salvo e devolve a versão limpa, ou None se algo estiver errado.

    Dois formatos: `blocos` (de 1 a 4 caixas empilhadas, ver blocos.py) ou o antigo, câmera + gameplay (cam/game/cam_altura/ordem).
    """
    if not isinstance(data, dict):
        return None
    if data.get("blocos") is not None:
        import blocos as modulo_blocos
        tarja = data.get("tarja", True)
        if not isinstance(tarja, bool):
            return None
        lista = modulo_blocos.normalizar(data["blocos"], tarja)
        if lista is None:
            return None
        return {"nome": str(data.get("nome") or "")[:60], "blocos": lista, "tarja": tarja}
    cam, game = _valid_box(data.get("cam") or {}), _valid_box(data.get("game") or {})
    if cam is None or game is None:
        return None
    try:
        cam_altura = int(data.get("cam_altura", CAM_TOP_HEIGHT))
    except (TypeError, ValueError):
        return None
    if not CUSTOM_CAM_MIN_HEIGHT <= cam_altura <= CUSTOM_CAM_MAX_HEIGHT:
        return None
    ordem = data.get("ordem", "cam_primeiro")
    if ordem not in CUSTOM_ORDERS:
        return None
    tarja = data.get("tarja", True)                 # faixa vermelha entre os blocos (sem ela, os blocos ficam colados)
    if not isinstance(tarja, bool):
        return None
    return {"nome": str(data.get("nome") or "")[:60], "cam": cam, "game": game,
            "cam_altura": cam_altura, "ordem": ordem, "tarja": tarja}


def load_saved_layout(name):
    """Lê layouts_salvos/<slug>.json. None se não existir ou for inválido."""
    slug = layout_slug(name)
    if not slug:
        return None
    try:
        data = json.loads((LAYOUTS_DIR / f"{slug}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    layout = normalize_saved_layout(data)
    if layout is not None:
        layout["slug"] = slug
    return layout


CUSTOM_LAYOUT = None     # layout salvo em uso nesta execução (preenchido por activate_saved_layout)


def activate_saved_layout(name):
    """Carrega o layout salvo e passa a usá-lo nos cortes do modo gameplay. False se não achar."""
    global CUSTOM_LAYOUT
    layout = load_saved_layout(name)
    if layout is None:
        return False
    CUSTOM_LAYOUT = layout
    os.environ["CORTES_LAYOUT"] = "custom"
    return True


def precisa_encaixe(cw, ch, w, h, tolerancia=None):
    """True quando a proporção do recorte (cw x ch) difere do espaço (w x h) além da tolerância.

    Nesse caso o recorte inteiro é encaixado no espaço (sem cortar nada), com o resto preenchido por um fundo desfocado;
    dentro da tolerância ele só preenche o espaço, como sempre foi."""
    if min(cw, ch, w, h) <= 0:
        return False
    tolerancia = ENCAIXE_TOLERANCIA if tolerancia is None else tolerancia
    return abs((cw / ch) / (w / h) - 1) > tolerancia


def graph_bloco(entrada, rotulo, w, h, recorte="", encaixe=False, espelhar=False, extra=""):
    """Trecho do filtro que leva `[entrada]` (já com `recorte`, ex.: "crop=1:2:3:4,") a um bloco w x h chamado `[rotulo]`.

    encaixe=False: preenche o bloco (corta o que sobrar). encaixe=True: mostra o recorte INTEIRO, centralizado, sobre uma
    cópia desfocada dele mesmo. espelhar: inverte direita e esquerda do conteúdo (a legenda e a tarja não são afetadas)."""
    pre = recorte + ("hflip," if espelhar else "")
    if not encaixe:
        return (f"{entrada}{pre}scale={w}:{h}:force_original_aspect_ratio=increase:flags=lanczos,"
                f"crop={w}:{h}{extra},setsar=1[{rotulo}]")
    return (f"{entrada}{pre}split=2[{rotulo}_a][{rotulo}_b];"
            f"[{rotulo}_a]scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},gblur=sigma=30[{rotulo}_fundo];"
            f"[{rotulo}_b]scale={w}:{h}:force_original_aspect_ratio=decrease:force_divisible_by=2:flags=lanczos{extra}[{rotulo}_frente];"
            f"[{rotulo}_fundo][{rotulo}_frente]overlay=(W-w)/2:(H-h)/2,setsar=1[{rotulo}]")


def blocos_geometry(src_w, src_h, layout):
    """Medidas do layout de 1 a 4 caixas (blocos.py): um item por bloco, de cima para baixo, ou None se não der."""
    import blocos as modulo_blocos
    tarja = layout.get("tarja", True)
    lista = modulo_blocos.normalizar(layout.get("blocos"), tarja)
    if lista is None:
        return None
    lugares, y_band, legenda_y = modulo_blocos.posicoes(lista, tarja)
    itens = []
    for b, (y, h) in zip(lista, lugares):
        x0, y0 = _even(b["x"] * src_w), _even(b["y"] * src_h)
        cw, ch = _even(min(b["w"] * src_w, src_w - x0)), _even(min(b["h"] * src_h, src_h - y0))
        if min(cw, ch) < 16:
            return None
        encaixe = precisa_encaixe(cw, ch, VERTICAL_WIDTH, h)           # caixa de qualquer formato: aparece INTEIRA no bloco
        ampliacao = round(min(VERTICAL_WIDTH / cw, h / ch) if encaixe else VERTICAL_WIDTH / cw, 2)
        itens.append({"crop": (x0, y0, cw, ch), "h": h, "y": y, "encaixe": encaixe, "ampliacao": ampliacao})
    return {"blocos": itens, "band_h": modulo_blocos.FAIXA_ALTURA if tarja else 0, "y_band": y_band,
            "legenda_y": legenda_y, "ampliacao": max(i["ampliacao"] for i in itens)}


def custom_geometry(src_w, src_h, layout):
    """Medidas do layout personalizado (mesmo formato do cam_geometry), ou None se não der."""
    if src_w <= 0 or src_h <= 0 or not layout:
        return None
    if layout.get("blocos"):
        return blocos_geometry(src_w, src_h, layout)

    def crop(box):
        x0, y0 = _even(box["x"] * src_w), _even(box["y"] * src_h)
        w = _even(min(box["w"] * src_w, src_w - x0))
        h = _even(min(box["h"] * src_h, src_h - y0))
        return x0, y0, w, h

    cx, cy, cw, ch = crop(layout["cam"])
    gx, gy, gw, gh = crop(layout["game"])
    if min(cw, ch, gw, gh) < 16:
        return None
    cam_h = int(layout["cam_altura"])
    cam_h -= cam_h % 2                        # par: o yuv420p não aceita bloco de altura ímpar (layout salvo com 325 de tarja)
    band_h = CAM_BAND_HEIGHT if layout.get("tarja", True) else 0
    game_h = VERTICAL_HEIGHT - cam_h - band_h
    cam_encaixe = precisa_encaixe(cw, ch, VERTICAL_WIDTH, cam_h)          # caixa de qualquer formato: aparece INTEIRA no bloco
    game_encaixe = precisa_encaixe(gw, gh, VERTICAL_WIDTH, game_h)
    if layout.get("ordem") == "game_primeiro":
        y_game, y_band, y_cam = 0, game_h, game_h + band_h
    else:
        y_cam, y_band, y_game = 0, cam_h, cam_h + band_h
    return {
        "crop_x": cx, "crop_y": cy, "crop_w": cw, "crop_h": ch,
        "ampliacao": round(min(VERTICAL_WIDTH / cw, cam_h / ch) if cam_encaixe else VERTICAL_WIDTH / cw, 2),
        "cam_encaixe": cam_encaixe, "game_encaixe": game_encaixe,
        "band_h": band_h, "cam_h": cam_h, "game_h": game_h, "game_crop": (gx, gy, gw, gh),
        "y_cam": y_cam, "y_band": y_band, "y_game": y_game,
    }


def tarja_animada():
    """Caminho do vídeo da tarja animada, ou None (arquivo ausente ou CORTES_TARJA_ANIMADA=0: faixa vermelha)."""
    if (os.environ.get("CORTES_TARJA_ANIMADA") or "").strip().lower() in ("0", "false", "nao", "não", "off", "no"):
        return None
    return TARJA_VIDEO if Path(TARJA_VIDEO).is_file() else None


def entrada_tarja(caminho, duracao):
    """Opções de entrada do ffmpeg para a tarja animada tocar em loop pelo tempo do corte."""
    return ["-stream_loop", "-1", "-t", f"{float(duracao):.3f}", "-i", str(caminho)]


def filtro_tarja(entrada, rotulo, altura=None):
    """Leva a tarja animada a 1080 x altura, quadrado (sar 1), 30 fps e yuv420p, pronta para empilhar/sobrepor."""
    return (f"{entrada}scale={VERTICAL_WIDTH}:{altura or TARJA_ALTURA}:flags=lanczos,setsar=1,fps=30,"
            f"format=yuv420p[{rotulo}]")


def create_tarja_title_image(titulo, output_path):
    """PNG transparente 1080 x TARJA_ALTURA com o título em BRANCO (contorno preto) no meio da arte animada.
    Encolhe a fonte até caber em TARJA_TITULO_MAX_LARGURA; se nem assim couber, quebra em 2 linhas."""
    titulo = re.sub(r"\s+", " ", str(titulo or "")).strip()
    if not titulo:
        return False
    try:
        from PIL import Image, ImageDraw, ImageFont
    except ImportError:
        print("   ❌ Pillow não instalado. Instale com: pip install pillow")
        return False
    img = Image.new("RGBA", (VERTICAL_WIDTH, TARJA_ALTURA), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    font_paths = ["C:/Windows/Fonts/arialbd.ttf", "C:/Windows/Fonts/impact.ttf", "C:/Windows/Fonts/ariblk.ttf",
                  "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
                  "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf"]

    def fonte(tamanho):
        for fp in font_paths:
            try:
                return ImageFont.truetype(fp, tamanho)
            except OSError:
                continue
        return None

    def largura(texto, f):
        box = draw.textbbox((0, 0), texto, font=f, stroke_width=3)
        return box[2] - box[0]

    linhas, f = None, None
    for tamanho in range(TARJA_TITULO_TAMANHO, 39, -2):          # 1 linha, de 64 até 40 px
        f = fonte(tamanho)
        if f is None:
            break
        if largura(titulo, f) <= TARJA_TITULO_MAX_LARGURA:
            linhas = [titulo]
            break
    if linhas is None and f is not None:                          # 2 linhas, cortando no espaço mais perto do meio
        palavras = titulo.split(" ")
        if len(palavras) > 1:
            meio = min(range(1, len(palavras)),
                       key=lambda i: abs(len(" ".join(palavras[:i])) - len(" ".join(palavras[i:]))))
            par = [" ".join(palavras[:meio]), " ".join(palavras[meio:])]
        else:
            par = [titulo]
        for tamanho in range(54, 23, -2):
            f = fonte(tamanho)
            if all(largura(l, f) <= TARJA_TITULO_MAX_LARGURA for l in par):
                linhas = par
                break
    if f is None:
        print("   ⚠️  Nenhuma fonte TrueType encontrada para o título da tarja")
        f = ImageFont.load_default()
    if linhas is None:
        linhas = [titulo]
    alturas = [draw.textbbox((0, 0), l, font=f, stroke_width=3) for l in linhas]
    passo = max(b[3] - b[1] for b in alturas) + 8
    y = TARJA_TITULO_CENTRO_Y - (passo * len(linhas) - 8) // 2
    for linha, box in zip(linhas, alturas):
        x = (VERTICAL_WIDTH - (box[2] - box[0])) // 2 - box[0]
        draw.text((x, y - box[1]), linha, font=f, fill=(255, 255, 255, 255), stroke_width=3, stroke_fill=(0, 0, 0, 255))
        y += passo
    try:
        Path(output_path).parent.mkdir(parents=True, exist_ok=True)
        img.save(output_path, "PNG")
        return True
    except Exception as e:
        print(f"   ❌ Erro ao salvar o título da tarja: {e}")
        return False


def preparar_tarja(origem, destino=None, executar=None):
    """--preparar-tarja: transforma o vídeo da arte (qualquer tamanho, com ou sem borda preta em volta) no arquivo da
    tarja animada, 1080 x TARJA_ALTURA, sem som, 30 fps, quase sem perda (CRF 16). Acha a arte com o cropdetect do
    ffmpeg; se não achar, usa o quadro inteiro. Encaixa preenchendo (sem achatar): se a arte não tiver a proporção de
    3,3:1, corta o mínimo nas bordas e avisa. Só troca o destino quando o novo arquivo fica pronto. True se deu certo."""
    executar = executar or run_cmd
    origem, destino = Path(origem), Path(destino or TARJA_VIDEO)
    if not origem.is_file():
        print(f"❌ Vídeo da tarja não encontrado: {origem}")
        return False
    ok, _, err = executar([FFMPEG.as_posix(), "-hide_banner", "-i", str(origem),
                           "-vf", "cropdetect=limit=20:round=2:reset=0", "-f", "null", "-"], timeout=300)
    achados = re.findall(r"crop=(\d+):(\d+):(\d+):(\d+)", err or "")
    largura, altura = get_video_dimensions(origem)
    recorte = ""
    if achados:
        cw, ch, cx, cy = (int(v) for v in achados[-1])                # reset=0: o último é a área que junta todos os quadros
        if cw >= 0.3 * (largura or cw) and ch >= 40 and (cw, ch) != (largura, altura):
            recorte = f"crop={cw}:{ch}:{cx}:{cy},"
            print(f"   🔎 Arte encontrada no vídeo: {cw}x{ch} a partir de ({cx}, {cy}) (o resto é borda)")
        else:
            cw, ch = largura, altura
    else:
        cw, ch = largura, altura
    if cw and ch:
        alvo = VERTICAL_WIDTH / TARJA_ALTURA
        diferenca = (cw / ch) / alvo - 1
        if abs(diferenca) > 0.08:
            lado = "nas laterais" if diferenca > 0 else "em cima e embaixo"
            print(f"   ⚠️  A arte tem proporção {cw / ch:.2f}:1 e a tarja {alvo:.2f}:1: corto um pouco {lado} para não achatar.")
    tmp = destino.with_name(destino.stem + "_tmp" + destino.suffix)
    destino.parent.mkdir(parents=True, exist_ok=True)
    filtro = (f"{recorte}scale={VERTICAL_WIDTH}:{TARJA_ALTURA}:force_original_aspect_ratio=increase:flags=lanczos,"
              f"crop={VERTICAL_WIDTH}:{TARJA_ALTURA},setsar=1,fps=30,format=yuv420p")
    ok, _, err = executar([FFMPEG.as_posix(), "-y", "-hide_banner", "-loglevel", "error", "-i", str(origem),
                           "-vf", filtro, "-an", "-c:v", "libx264", "-preset", "slow", "-crf", "16",
                           "-profile:v", "high", "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(tmp)], timeout=600)
    if not ok or not tmp.is_file() or tmp.stat().st_size == 0:
        print(f"❌ Não foi possível preparar a tarja: {(err or '')[-500:]}")
        try:
            tmp.unlink()
        except OSError:
            pass
        return False
    os.replace(str(tmp), str(destino))
    print(f"✅ Tarja animada pronta: {destino} ({VERTICAL_WIDTH}x{TARJA_ALTURA}, em loop nos próximos cortes)")
    return True


def create_cam_band_image(cta_line, output_path):
    """Faixa vermelha 1080 x CAM_BAND_HEIGHT do layout cam: a legenda é desenhada sobre ela pelo ffmpeg
    (parte de cima) e a linha fixa (curta/comente/compartilhe) fica na parte de baixo. cta_line=None: só a faixa."""
    try:
        from PIL import Image, ImageDraw, ImageFont
    except ImportError:
        print("   ❌ Pillow não instalado. Instale com: pip install pillow")
        return False
    width, height = VERTICAL_WIDTH, CAM_BAND_HEIGHT
    img = Image.new("RGB", (width, height), (0xD9, 0x1E, 0x18))
    draw = ImageDraw.Draw(img)
    border = (0xB0, 0x18, 0x14)
    draw.line([(0, 0), (width, 0)], fill=border, width=2)
    draw.line([(0, height - 1), (width, height - 1)], fill=border, width=2)
    if cta_line:
        font_paths = ["C:/Windows/Fonts/arialbd.ttf", "C:/Windows/Fonts/impact.ttf", "C:/Windows/Fonts/ariblk.ttf",
                      "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
                      "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf"]
        font = None
        size = CAM_BAND_CTA_SIZE
        while font is None and size > 14:
            for fp in font_paths:
                try:
                    candidate = ImageFont.truetype(fp, size)
                except OSError:
                    continue
                box = draw.textbbox((0, 0), cta_line, font=candidate)
                if box[2] - box[0] <= FIT_BANNER_MAX_TEXT_WIDTH:
                    font = candidate
                break
            else:
                break            # nenhuma fonte TrueType disponível
            size -= 2
        if font is not None:
            box = draw.textbbox((0, 0), cta_line, font=font)
            x = (width - (box[2] - box[0])) // 2
            for dx, dy in [(-1, 0), (1, 0), (0, -1), (0, 1)]:
                draw.text((x + dx, CAM_BAND_CTA_Y + dy), cta_line, font=font, fill=(0, 0, 0))
            draw.text((x, CAM_BAND_CTA_Y), cta_line, font=font, fill=(0xFF, 0xFF, 0xFF))
    try:
        Path(output_path).parent.mkdir(parents=True, exist_ok=True)
        img.save(output_path, "PNG")
        return True
    except Exception as e:
        print(f"   ❌ Erro ao salvar a faixa PNG: {e}")
        return False


def build_cam_cmd(input_path, output_path, ass_path, band_path, geo, effective_duration):
    """Comando do ffmpeg do layout cam (câmera em cima, faixa vermelha com legenda, gameplay embaixo)."""
    w = VERTICAL_WIDTH
    if geo.get("game_crop"):                  # layout personalizado: o usuário escolheu a caixa do gameplay
        gx, gy, gw, gh = geo["game_crop"]
        game_src = f"crop={gw}:{gh}:{gx}:{gy},"
    else:                                     # layout cam: recorte central
        game_src = ""
    band_h = geo.get("band_h", CAM_BAND_HEIGHT)
    animada = band_h > 0 and Path(band_path).suffix.lower() == ".mp4"     # tarja animada em loop (senão, a PNG vermelha)
    faixa = "[faixa]" if animada else "[1:v]"
    if geo.get("blocos"):                     # de 1 a 4 caixas empilhadas (a tarja entre a 1ª e a 2ª)
        n = len(geo["blocos"])
        partes = ["[0:v]setpts=PTS-STARTPTS" + (f",split={n}" + "".join(f"[s{i}]" for i in range(n)) if n > 1 else "[s0]")]
        for i, b in enumerate(geo["blocos"]):
            bx, by, bw, bh = b["crop"]
            extra = f",{CAM_SHARPEN}" if b["ampliacao"] > CAM_SHARPEN_ABOVE else ""
            partes.append(graph_bloco(f"[s{i}]", f"b{i}", w, b["h"], f"crop={bw}:{bh}:{bx}:{by},", b["encaixe"], ESPELHAR, extra))
        if animada:
            partes.append(filtro_tarja("[1:v]", "faixa", band_h))
        rotulos = [f"[b{i}]" for i in range(n)]
        if band_h > 0:
            rotulos.insert(1, faixa)
        partes.append(f"{''.join(rotulos)}vstack=inputs={len(rotulos)}[canvas]" if len(rotulos) > 1 else f"{rotulos[0]}null[canvas]")
        graph = ";".join(partes)
        pos_legenda = geo["legenda_y"]
    else:
        primeiro, segundo = ("[cam]", "[game]") if geo["y_cam"] < geo["y_game"] else ("[game]", "[cam]")
        ordem = f"{primeiro}{faixa}{segundo}" if band_h > 0 else f"{primeiro}{segundo}"
        cam_extra = f",{CAM_SHARPEN}" if geo.get("ampliacao", 1) > CAM_SHARPEN_ABOVE else ""
        graph = (
            "[0:v]setpts=PTS-STARTPTS,split=2[a][b];"
            + graph_bloco("[a]", "cam", w, geo["cam_h"],
                          f"crop={geo['crop_w']}:{geo['crop_h']}:{geo['crop_x']}:{geo['crop_y']},",
                          geo.get("cam_encaixe", False), ESPELHAR, cam_extra) + ";"
            + graph_bloco("[b]", "game", w, geo["game_h"], game_src, geo.get("game_encaixe", False), ESPELHAR) + ";"
            + (filtro_tarja("[1:v]", "faixa", band_h) + ";" if animada else "")
            + f"{ordem}vstack=inputs={3 if band_h > 0 else 2}[canvas]"
        )
        pos_legenda = geo["y_band"] + (CAM_SUBTITLE_CENTER_Y if band_h > 0 else 0)
    label = "[canvas]"

    if ass_path and Path(ass_path).exists():
        # a legenda karaokê usa \pos fixo: é ele que precisa ir para dentro da faixa
        cam_ass = retarget_ass_for_fit(ass_path, TEMP_DIR / f"{Path(ass_path).stem}_cam.ass",
                                       alignment="5", margin_v=0, pos_y=pos_legenda)
        graph += f";{label}subtitles='{Path(cam_ass).as_posix().replace(':', chr(92) + ':')}'[withsubs]"
        label = "[withsubs]"

    watermark_path = Path(GAMEPLAY_WATERMARK_PATH)
    if watermark_path.exists():
        graph += (f";movie='{watermark_path.as_posix().replace(':', chr(92) + ':')}'[wm];"
                  f"{label}[wm]overlay=20:20[wmarked]")
        label = "[wmarked]"

    fade_start = max(0, effective_duration - 1.5)
    graph += f";{label}{filtro_fade_video(fade_start)}[vout]"
    af = ("asetpts=PTS-STARTPTS,aresample=async=1:first_pts=0,"
          "loudnorm=I=-16:TP=-1.5:LRA=11:print_format=summary"
          + filtro_fade_audio(fade_start))
    return [
        FFMPEG.as_posix(), "-y", "-hide_banner", "-loglevel", "error", "-fflags", "+genpts",
        "-i", str(input_path),
        *((entrada_tarja(band_path, effective_duration) if animada
           else ["-loop", "1", "-framerate", "30", "-t", str(effective_duration), "-i", str(band_path)]) if band_h > 0 else []),
        "-filter_complex", graph,
        "-map", "[vout]", "-map", "0:a?",
        "-af", af,
        "-c:v", "libx264", "-preset", QUALITY_PRESET, "-crf", str(QUALITY_CRF),
        "-profile:v", "high", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "192k",
        "-fps_mode", "cfr",
        "-movflags", "+faststart",
        str(output_path),
    ]


def process_cam_layout(input_path, output_path, webcam_pos, ass_path, hook_data, clip_duration, groq_api_key, clip_text,
                       audio_mode="original", tts_audio_path=None, final_duration=None, speed_ratio=1.0):
    """Layout cam no fluxo normal. Se não der para montá-lo (sem câmera, caixa inválida), usa o fit."""
    def to_fit(motivo):
        print(f"   ℹ️  Layout cam não aplicado ({motivo}); usando o layout fit.")
        return process_fit_layout(input_path, output_path, None, ass_path, hook_data, clip_duration, groq_api_key,
                                  clip_text, audio_mode=audio_mode, tts_audio_path=tts_audio_path,
                                  final_duration=final_duration, speed_ratio=speed_ratio)

    global LAYOUT_APLICADO, CAM_AMPLIACAO
    CAM_AMPLIACAO = None
    if audio_mode != "original":
        return to_fit("só vale para o modo gameplay")
    custom = CUSTOM_LAYOUT if get_layout() == "custom" else None
    if not custom and not webcam_pos:
        return to_fit("câmera do streamer não indicada/encontrada")
    src_w, src_h = get_video_dimensions(input_path)
    geo = custom_geometry(src_w, src_h, custom) if custom else cam_geometry(src_w, src_h, webcam_pos)
    if geo is None:
        return to_fit("caixa da câmera/gameplay inválida")
    band_path = tarja_animada()                                   # a arte em loop; sem ela, a faixa vermelha
    if band_path is None:
        band_path = TEMP_DIR / "faixa_cam.png"
        if geo.get("band_h", CAM_BAND_HEIGHT) > 0 and not create_cam_band_image(banner_cta_line(), band_path):
            return to_fit("não foi possível desenhar a faixa vermelha")
    nome_faixa = "tarja animada" if Path(band_path).suffix.lower() == ".mp4" else "faixa vermelha"

    if custom and geo.get("blocos"):
        print(f"   🎨 Layout de caixas '{custom.get('nome') or custom.get('slug')}': {len(geo['blocos'])} bloco(s) empilhado(s), "
              f"{nome_faixa + ' com legenda' if geo['band_h'] else 'sem tarja'}, maior ampliação {geo['ampliacao']:.2f}x...")
    elif custom:
        print(f"   🎨 Layout personalizado '{custom.get('nome') or custom.get('slug')}': câmera ampliada {geo['ampliacao']:.2f}x, "
              f"{nome_faixa} com legenda, gameplay na caixa escolhida...")
    else:
        print(f"   🎨 Layout cam: câmera em cima (ampliada {geo['ampliacao']:.2f}x), {nome_faixa} com legenda, gameplay embaixo...")
    if geo["ampliacao"] > CAM_WARN_UPSCALE:
        print(f"   ⚠️  A câmera é pequena no vídeo e foi ampliada {geo['ampliacao']:.1f}x: pode ficar borrada.")
    effective = final_duration if final_duration else clip_duration
    ok, _, err = run_cmd(build_cam_cmd(input_path, output_path, ass_path, band_path, geo, effective), timeout=900)
    if not ok:
        print(f"   ❌ Erro no FFmpeg (layout cam): {err[-800:]}")
        return False
    LAYOUT_APLICADO = "custom" if custom else "cam"
    CAM_AMPLIACAO = geo["ampliacao"]
    print(f"   ✅ Corte salvo: {output_path}")
    return True


def fit_fallback(video_path, start, duration, output_path, ass_path, audio_mode="original",
                 tts_audio_path=None, tts_duration=None):
    """Fallback do layout fit: corta o trecho certo (-ss/-t) direto do vídeo completo.

    Tenta fundo preto com legenda; se falhar, tenta sem legenda. Nunca codifica o vídeo inteiro.
    """
    is_ia = bool(audio_mode == "ia" and tts_audio_path and Path(tts_audio_path).exists())
    if is_ia:
        real = tts_duration if tts_duration else get_audio_duration(tts_audio_path)
        if not real or real <= 0:
            real = duration
        speed_ratio = duration / real
        effective = real
    else:
        speed_ratio, effective = 1.0, duration
    for subs in ([ass_path, None] if ass_path else [None]):
        ok, err = export_fit_layout(video_path, output_path, subs, None, effective,
                                    audio_mode=audio_mode, tts_audio_path=tts_audio_path,
                                    speed_ratio=speed_ratio, trim_start=start, trim_duration=duration,
                                    simple=True)
        if ok:
            print(f"   ✅ Corte salvo (fallback fit{'' if subs else ', sem legenda'}): {output_path}")
            return True
        print(f"   ❌ Falha no fallback fit: {err[-500:]}")
    return False


def process_clipflow_layout(input_path, output_path, webcam_pos, ass_path, hook_data, clip_duration, groq_api_key, clip_text,
                            audio_mode="original", tts_audio_path=None, final_duration=None, speed_ratio=1.0):
    """Aplica o layout dos cortes (todos os modos). Padrão: fit (vídeo inteiro, sem zoom);
    CORTES_LAYOUT=clipflow usa o layout de 3 camadas (webcam recortada + gameplay com zoom)."""
    layout = get_layout()
    if layout in ("cam", "custom"):
        return process_cam_layout(input_path, output_path, webcam_pos, ass_path, hook_data, clip_duration,
                                  groq_api_key, clip_text, audio_mode=audio_mode,
                                  tts_audio_path=tts_audio_path, final_duration=final_duration,
                                  speed_ratio=speed_ratio)
    if layout == "fit":
        return process_fit_layout(input_path, output_path, webcam_pos, ass_path, hook_data, clip_duration,
                                  groq_api_key, clip_text, audio_mode=audio_mode,
                                  tts_audio_path=tts_audio_path, final_duration=final_duration,
                                  speed_ratio=speed_ratio)
    global LAYOUT_APLICADO
    LAYOUT_APLICADO = "clipflow"
    print("   🎨 Aplicando layout ClipFlow 3 camadas (1080x1920)...")

    ffmpeg_cmd = FFMPEG.as_posix()
    watermark_path = Path(GAMEPLAY_WATERMARK_PATH)
    has_watermark = watermark_path.exists()

    titulo_gancho = hook_data.get("titulo_gancho", "") if hook_data else ""
    pergunta_cta = hook_data.get("pergunta_cta", "") if hook_data else ""

    effective_duration = final_duration if final_duration else clip_duration

    banner_path = TEMP_DIR / "banner_gancho.png"
    if not create_hook_banner_image(titulo_gancho, pergunta_cta, banner_path):
        print("   ⚠️  Falha ao gerar banner do gancho, prosseguindo sem banner")
        banner_path = None

    if webcam_pos is None:
        filter_complex = (
            f"[0:v]setpts=PTS-STARTPTS,crop=ih*9/16:ih:(iw-ih*9/16)/2:0,"
            f"scale={VERTICAL_WIDTH}:{CLIPFLOW_WEBAM_HEIGHT}:force_original_aspect_ratio=increase,"
            f"crop={VERTICAL_WIDTH}:{CLIPFLOW_WEBAM_HEIGHT}[top];"
            f"[0:v]setpts=PTS-STARTPTS,crop=ih*9/16:ih:(iw-ih*9/16)/2:0,"
            f"scale={VERTICAL_WIDTH}:{CLIPFLOW_GAMEPLAY_HEIGHT}:force_original_aspect_ratio=increase,"
            f"crop={VERTICAL_WIDTH}:{CLIPFLOW_GAMEPLAY_HEIGHT}[base]"
        )
    else:
        wc_x = f"iw*{webcam_pos['x']:.6f}"
        wc_y = f"ih*{webcam_pos['y']:.6f}"
        wc_w = f"iw*{webcam_pos['w']:.6f}"
        wc_h = f"ih*{webcam_pos['h']:.6f}"

        filter_complex = (
            f"[0:v]setpts=PTS-STARTPTS,crop={wc_w}:{wc_h}:{wc_x}:{wc_y},"
            f"scale={VERTICAL_WIDTH}:{CLIPFLOW_WEBAM_HEIGHT}:force_original_aspect_ratio=increase,"
            f"crop={VERTICAL_WIDTH}:{CLIPFLOW_WEBAM_HEIGHT}[top];"
            f"[0:v]setpts=PTS-STARTPTS,crop=ih*9/16:ih:(iw-ih*9/16)/2:0,"
            f"scale={VERTICAL_WIDTH}:{CLIPFLOW_GAMEPLAY_HEIGHT}:force_original_aspect_ratio=increase,"
            f"crop={VERTICAL_WIDTH}:{CLIPFLOW_GAMEPLAY_HEIGHT}[base]"
        )

    if banner_path and banner_path.exists():
        filter_complex += f";[1:v]scale={VERTICAL_WIDTH}:{CLIPFLOW_HOOK_BAR_HEIGHT}:force_original_aspect_ratio=increase,crop={VERTICAL_WIDTH}:{CLIPFLOW_HOOK_BAR_HEIGHT}[hook_bar]"
        bar_label = "[hook_bar]"
        banner_input = ["-loop", "1", "-framerate", "30", "-t", str(effective_duration), "-i", str(banner_path)]
    else:
        filter_complex += f";color=c=#D91E18:s={VERTICAL_WIDTH}x{CLIPFLOW_HOOK_BAR_HEIGHT}[hook_bar]"
        bar_label = "[hook_bar]"
        banner_input = []

    filter_complex += f";[top]{bar_label}[base]vstack=inputs=3[stacked]"

    if ass_path and ass_path.exists():
        ass_path_escaped = ass_path.as_posix().replace(":", "\\:")
        filter_complex += f";[stacked]subtitles='{ass_path_escaped}'[vout]"
    else:
        filter_complex += ";[stacked]copy[vout]"

    fade_start = max(0, effective_duration - 1.5)
    filter_complex += f";[vout]fade=t=out:st={fade_start:.2f}:d=1.5[vout_fade]"
    map_v = "[vout_fade]"

    if has_watermark:
        wm_path_escaped = watermark_path.as_posix().replace(":", "\\:")
        filter_complex = filter_complex.replace(
            "[vout]fade=t=out:st=",
            f"movie='{wm_path_escaped}'[wm];[vout][wm]overlay=20:20[wmarked];[wmarked]fade=t=out:st="
        )
        map_v = "[vout_fade]"

    af = f"asetpts=PTS-STARTPTS,aresample=async=1:first_pts=0,loudnorm=I=-16:TP=-1.5:LRA=11:print_format=summary,afade=t=out:st={fade_start:.2f}:d=1.5"

    has_banner_input = len(banner_input) > 0
    tts_audio_index = 2 if has_banner_input else 1

    cmd = [
        ffmpeg_cmd, "-y",
        "-hide_banner", "-loglevel", "error",
        "-fflags", "+genpts",
        "-i", str(input_path),
    ]
    cmd.extend(banner_input)

    if audio_mode == "ia" and tts_audio_path and tts_audio_path.exists():
        cmd.extend(["-i", str(tts_audio_path)])
        if speed_ratio > 0:
            filter_complex = filter_complex.replace(
                "[0:v]setpts=PTS-STARTPTS,crop=",
                f"[0:v]setpts=PTS-STARTPTS,setpts={1/speed_ratio:.6f}*PTS,crop="
            )
        audio_map = f"{tts_audio_index}:a"
    else:
        audio_map = "0:a?"

    cmd.extend([
        "-filter_complex", filter_complex,
        "-map", map_v,
        "-map", audio_map,
        "-af", af,
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "22",
        "-c:a", "aac", "-b:a", "128k",
        "-fps_mode", "cfr",
        "-movflags", "+faststart",
        str(output_path)
    ])

    print("   ⚙️  Executando ffmpeg (ClipFlow 3 camadas)...")
    ok, _, err = run_cmd(cmd, timeout=600)

    if not ok:
        err_tail = err[-800:] if len(err) > 800 else err
        print(f"   ❌ Erro no FFmpeg layout 3 camadas: {err_tail}")
        return False

    print(f"   ✅ Layout ClipFlow 3 camadas aplicado com sucesso: {output_path}")
    return True


# ---------------------------------------------------------------------------------------------
# Resumo narrado no início do corte (vídeo parado no primeiro quadro + voz resumindo o assunto)
# ---------------------------------------------------------------------------------------------
# Por que um corte saiu SEM resumo/chamada final (para o relatório no fim da execução)
EXTRAS_MOTIVO = {}
EXTRAS_RELATORIO = []


def _skip(tipo, motivo):
    """Anota o motivo de um recurso opcional não ter sido aplicado e devolve None."""
    EXTRAS_MOTIVO[tipo] = motivo
    return None


def summary_intro_enabled():
    """Resumo no início: ligado por padrão. Desliga com CORTES_RESUMO=0 (ou --sem-resumo)."""
    value = os.environ.get("CORTES_RESUMO")
    if value is None or not value.strip():
        return SUMMARY_INTRO_DEFAULT
    return value.strip().lower() not in ("0", "false", "nao", "não", "off", "no")


def _content_stems(text):
    """Radicais (5 letras, sem acento) das palavras de conteúdo de um texto."""
    import unicodedata
    plain = unicodedata.normalize("NFKD", str(text).lower())
    plain = "".join(c for c in plain if not unicodedata.combining(c))
    return {w[:5] for w in re.findall(r"[a-z0-9]+", plain) if len(w) >= 5}


def summary_is_grounded(summary, source_text, minimum=SUMMARY_MIN_GROUNDING):
    """Confere se o resumo usa palavras que existem na fala real (barreira contra invenção)."""
    mine = _content_stems(summary)
    if len(mine) < 2:
        return True
    theirs = _content_stems(source_text)
    return len(mine & theirs) / len(mine) >= minimum


def _plain(text):
    """Minúsculas e sem acento, para comparar nomes."""
    import unicodedata
    plain = unicodedata.normalize("NFKD", str(text).lower())
    return "".join(c for c in plain if not unicodedata.combining(c))


def clean_streamer_name(raw):
    """Nome do streamer em texto simples (sem @, emojis ou lixo); None se não sobrar nada útil."""
    text = re.sub(r"[^\w\s.\-À-ÿ]", " ", str(raw or ""))
    text = re.sub(r"\s+", " ", text).strip(" .-_")
    return text[:40] if len(text) >= 2 else None


def looks_like_cuts_channel(name):
    """Canal de cortes/compilações (o nome do canal não é o do streamer)."""
    plain = _plain(name)
    return any(re.search(rf"\b{re.escape(h)}", plain) for h in SUMMARY_CUT_CHANNEL_HINTS)


def fetch_video_info(url):
    """Metadados do vídeo (título, canal, ...) via yt-dlp, sem baixar nada. {} se falhar."""
    cmd = [sys.executable, "-m", "yt_dlp", "--no-playlist", "--skip-download", "--no-warnings", "-J"]
    if is_youtube_url(url):
        cmd += ytdlp_js_args()
    cmd.append(url)
    try:
        ok, out, _ = run_cmd(cmd, timeout=120)
        start = out.find("{") if out else -1
        data = json.loads(out[start:]) if ok and start >= 0 else {}
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def resolve_streamer_name(info, override=None):
    """Nome do streamer para o resumo: o informado (--streamer) ou o do canal; None se não der para saber."""
    name = clean_streamer_name(override)
    if name:
        return name
    for key in ("channel", "uploader"):
        name = clean_streamer_name((info or {}).get(key))
        if name and not looks_like_cuts_channel(name):
            return name
    return None


def apply_streamer_name(summary, name):
    """Garante o nome no resumo: se a IA escreveu "o streamer", troca pelo nome."""
    if not name or _plain(name) in _plain(summary):
        return summary
    for pattern, repl in ((r"\bdo streamer\b", f"de {name}"), (r"\bao streamer\b", f"a {name}"),
                          (r"\bpelo streamer\b", f"por {name}"), (r"\bo streamer\b", name),
                          (r"\bda streamer\b", f"de {name}"), (r"\ba streamer\b", name)):
        new, n = re.subn(pattern, repl, summary, count=1, flags=re.I)
        if n:
            return new
    return summary


def _clean_summary(raw):
    """Tira aspas, emojis, hashtags e espaços repetidos do resumo devolvido pela IA."""
    text = str(raw or "")
    text = re.sub(r"#\w+", " ", text)
    text = re.sub(r"[^\w\s.,!?:;'\-%/()À-ÿ]", " ", text)   # emojis, aspas, símbolos
    return re.sub(r"\s+", " ", text).strip()


def generate_summary_intro_text(clip_text, api_key, streamer=None, longo=False):
    """Pede à IA 1-2 frases que apresentam o trecho, usando SOMENTE o que foi dito nele.

    `longo=True`: o texto é a lista dos momentos de um vídeo de melhores momentos (título + fala de cada um).
    Devolve o texto ou None (sem fala, sem chave, resposta fora das regras ou inventada).
    """
    source = (clip_text or "").strip()
    if not source or not api_key:
        return None
    abertura = (
        "Você escreve a ABERTURA NARRADA de um vídeo de MELHORES MOMENTOS de uma live/gameplay, a partir da lista "
        "dos momentos (o título de cada um e o que foi dito nele). O vídeo fica parado no primeiro quadro enquanto "
        "um narrador apresenta o que vem aí; depois os momentos começam.\n\n"
        if longo else
        "Você escreve a ABERTURA NARRADA de um Short a partir da transcrição de um trecho de live/gameplay. "
        "O vídeo fica parado no primeiro quadro enquanto um narrador resume o assunto; depois o trecho começa.\n\n")
    prompt = (
        abertura +
        f"REGRAS OBRIGATÓRIAS:\n- 1 a 2 frases, de {SUMMARY_MIN_WORDS} a {SUMMARY_MAX_WORDS} palavras no total\n"
        "- use SOMENTE o que está dito na transcrição: não invente nomes, números, jogos, lugares ou fatos que não aparecem nela\n"
        + (f"- o streamer se chama {streamer}: use esse NOME na frase (nunca \"o streamer\"); não invente nenhum outro nome\n"
           if streamer else "- fale em terceira pessoa (\"o streamer...\"), sem inventar nome\n")
        + "- tom animado mas natural, em português do Brasil\n"
        "- apresente o assunto e crie curiosidade; NÃO conte o desfecho nem a piada final\n"
        "- sem emojis, hashtags, aspas ou palavrões\n\n"
        'RETORNE APENAS JSON VÁLIDO: {"resumo": "texto da abertura"}\n\n'
        f"TRANSCRIÇÃO:\n{source[:2500]}"
    )
    for model in get_text_models_to_try(api_key):
        try:
            result = groq_chat([{"role": "user", "content": prompt}], api_key, model, temperature=0.4, max_tokens=250)
        except Exception as e:
            print(f"   ⚠️  Resumo: erro no Groq ({model}): {e}")
            continue
        data = extract_json(result) if result else None
        if not isinstance(data, dict):
            continue
        summary = _clean_summary(data.get("resumo"))
        words = summary.split()
        if len(words) > SUMMARY_MAX_WORDS:
            # tenta ficar só com a primeira frase
            first = re.match(r"^(.+?[.!?])(\s|$)", summary)
            summary = first.group(1) if first else ""
            words = summary.split()
        if not (SUMMARY_MIN_WORDS <= len(words) <= SUMMARY_MAX_WORDS):
            print(f"   ⚠️  Resumo fora do tamanho ({len(words)} palavras) em {model}, tentando outro modelo...")
            continue
        summary = apply_streamer_name(summary, streamer)
        if not summary_is_grounded(summary, f"{source} {streamer or ''}"):
            print(f"   ⚠️  Resumo descartado: usa assuntos que não estão na fala do trecho ({model}).")
            continue
        return summary
    return None


def _speak_summary(text, tts_path, rate):
    """Gera a voz do resumo. Devolve (ok, duração_em_segundos, eventos_de_palavra)."""
    try:
        ok, duration, events = asyncio.run(generate_tts_audio(text, Path(tts_path), rate=rate))
    except Exception as e:
        print(f"   ⚠️  Resumo: falha ao gerar a voz: {e}")
        return False, 0, []
    return bool(ok), float(duration or 0), events or []


def intro_word_timings(events):
    """(início, fim, palavra) de cada palavra falada, a partir dos eventos do edge-tts."""
    kinds = {e.get("type") for e in events}
    use = [e for e in events if e.get("type") == "WordBoundary"] if "WordBoundary" in kinds else list(events)
    words = []
    for ev in use:
        parts = str(ev.get("text", "")).split()
        if not parts:
            continue
        start = float(ev.get("offset", 0))
        dur = max(float(ev.get("duration", 0)), 0.05)
        step = dur / len(parts)
        for i, part in enumerate(parts):
            words.append((start + i * step, start + (i + 1) * step, part))
    return words


def create_intro_ass(word_events, output_path, total_duration, per_chunk=3, formato=None):
    """Legenda da narração do resumo: blocos de poucas palavras, na mesma altura da legenda do corte.

    `formato="longo"`: para o vídeo longo horizontal (1920x1080, letra e margem do tamanho da legenda dele).
    """
    largura, altura, fonte, margem = VERTICAL_WIDTH, VERTICAL_HEIGHT, SUMMARY_SUBTITLE_FONT_SIZE, FIT_SUBTITLE_MARGIN_V
    if formato == "longo":
        largura, altura, fonte, margem, per_chunk = 1920, 1080, 64, 64, 4
    words = intro_word_timings(word_events)
    if not words:
        return False
    chunks = [words[i:i + per_chunk] for i in range(0, len(words), per_chunk)]

    def stamp(sec):
        sec = max(0.0, sec)
        return f"{int(sec // 3600)}:{int(sec % 3600 // 60):02d}:{int(sec % 60):02d}.{int((sec - int(sec)) * 100):02d}"

    lines = []
    for i, chunk in enumerate(chunks):
        start = chunk[0][0]
        end = chunks[i + 1][0][0] if i + 1 < len(chunks) else min(chunk[-1][1] + 0.25, total_duration)
        if end - start < 0.15:
            end = start + 0.15
        text = " ".join(w[2] for w in chunk).upper()
        text = re.sub(r"[{}\\]", "", text)
        lines.append(f"Dialogue: 0,{stamp(start)},{stamp(end)},Intro,,0,0,0,,{text}")
    header = (
        "[Script Info]\nTitle: Resumo narrado\nScriptType: v4.00+\n"
        f"PlayResX: {largura}\nPlayResY: {altura}\nWrapStyle: 0\nScaledBorderAndShadow: yes\n\n"
        "[V4+ Styles]\nFormat: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
        "Alignment, MarginL, MarginR, MarginV, Encoding\n"
        f"Style: Intro,Impact,{fonte},&H00FFFFFF,&H00FFFF00,&H00000000,&H80000000,"
        f"-1,0,0,0,100,100,0,0,1,4,1,2,40,40,{margem},1\n\n"
        "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )
    try:
        Path(output_path).write_text(header + "\n".join(lines) + "\n", encoding="utf-8")
    except OSError as e:
        print(f"   ⚠️  Resumo: não consegui criar a legenda da narração: {e}")
        return False
    return True


_FPS_EXATOS = (("23.98", "24000/1001"), ("29.97", "30000/1001"), ("59.94", "60000/1001"))


def normalize_fps(raw):
    """Taxa de quadros em texto para o ffmpeg; 29.97 vira 30000/1001 (igual ao vídeo de origem)."""
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return "30"
    for approx, exact in _FPS_EXATOS:
        if abs(value - float(approx)) < 0.02:
            return exact
    return str(int(round(value))) if abs(value - round(value)) < 0.01 else str(raw)


def probe_stream_info(path):
    """fps, taxa de amostragem e canais do corte pronto (a intro precisa sair idêntica para juntar sem recodificar)."""
    _, out, err = run_cmd([FFMPEG.as_posix(), "-hide_banner", "-i", str(path)])
    text = f"{out}\n{err}"
    info = {"fps": "30", "sample_rate": 44100, "channels": 2, "has_audio": False}
    m = re.search(r"Video:.*?,\s*([\d.]+) fps", text)
    if m:
        info["fps"] = normalize_fps(m.group(1))
    m = re.search(r"Audio:[^\n]*?,\s*(\d{4,6}) Hz,\s*([^,\n]+)", text)
    if m:
        info["has_audio"] = True
        info["sample_rate"] = int(m.group(1))
        info["channels"] = 1 if m.group(2).strip().lower() == "mono" else 2
    elif "Audio:" in text:
        info["has_audio"] = True
    return info


def build_intro_cmd(frame_png, tts_path, ass_path, output_path, duration, info, pre_filter=""):
    """ffmpeg que cria a intro: primeiro quadro parado + legenda + voz, com os parâmetros do corte."""
    subs = Path(ass_path).as_posix().replace(":", "\\:")
    graph = (f"[0:v]{pre_filter + ',' if pre_filter else ''}subtitles='{subs}'[v];"
             f"[1:a]loudnorm=I=-16:TP=-1.5:LRA=11,aresample={info['sample_rate']},apad[a]")
    return [
        FFMPEG.as_posix(), "-y", "-hide_banner", "-loglevel", "error",
        "-loop", "1", "-framerate", info["fps"], "-i", str(frame_png),
        "-i", str(tts_path),
        "-filter_complex", graph, "-map", "[v]", "-map", "[a]",
        "-t", f"{duration:.3f}", "-r", info["fps"],
        "-c:v", "libx264", "-preset", QUALITY_PRESET, "-crf", str(QUALITY_CRF),
        "-profile:v", "high", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "192k", "-ar", str(info["sample_rate"]), "-ac", str(info["channels"]),
        "-movflags", "+faststart", str(output_path),
    ]


def build_concat_copy_cmd(list_path, output_path):
    """Junta intro + corte SEM recodificar (o corte mantém exatamente a qualidade que já tinha)."""
    return [FFMPEG.as_posix(), "-y", "-hide_banner", "-loglevel", "error",
            "-f", "concat", "-safe", "0", "-i", str(list_path),
            "-c", "copy", "-movflags", "+faststart", str(output_path)]


def build_concat_reencode_cmd(intro_path, main_path, output_path):
    """Plano B da junção: recodifica (qualidade do corte um pouco menor, mas sempre funciona)."""
    return [FFMPEG.as_posix(), "-y", "-hide_banner", "-loglevel", "error",
            "-i", str(intro_path), "-i", str(main_path),
            "-filter_complex", "[0:v][0:a][1:v][1:a]concat=n=2:v=1:a=1[v][a]",
            "-map", "[v]", "-map", "[a]",
            "-c:v", "libx264", "-preset", QUALITY_PRESET, "-crf", str(QUALITY_CRF),
            "-profile:v", "high", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k",
            "-movflags", "+faststart", str(output_path)]


def _concat_with_fallback(first, second, joined_path, list_path, expected, reencode_timeout=900):
    """Junta first + second em joined_path. Devolve ("copia" | "reencode", "") ou (None, erro)."""
    def quoted(p):
        return "file '" + Path(p).resolve().as_posix().replace("'", "'\\''") + "'"
    Path(list_path).write_text(quoted(first) + "\n" + quoted(second) + "\n", encoding="utf-8")
    ok, _, err = run_cmd(build_concat_copy_cmd(list_path, joined_path), timeout=max(300, int(expected)))
    if ok and Path(joined_path).exists() and _duration_matches(joined_path, expected):
        return "copia", ""
    print("   ⚠️  Junção sem recodificar não ficou boa; refazendo recodificando (qualidade um pouco menor).")
    ok, _, err = run_cmd(build_concat_reencode_cmd(first, second, joined_path), timeout=reencode_timeout)
    if ok and Path(joined_path).exists() and _duration_matches(joined_path, expected):
        return "reencode", ""
    return None, err


def _duration_matches(path, expected, tolerance=0.6):
    real = get_video_duration(path)
    return real > 0 and abs(real - expected) <= tolerance


def add_summary_intro(output_path, clip_text, api_key, streamer=None, formato=None):
    """Coloca o resumo narrado no começo de um corte já pronto (1080x1920).

    Devolve um dict com o que foi feito (para o .json) ou None se não houve intro. NUNCA levanta
    erro nem estraga o corte: o arquivo só é trocado quando a versão com intro está completa.
    `formato="longo"`: vídeo longo horizontal (1920x1080; sem o limite de 60 s no total; `clip_text` é a lista dos momentos).
    A escolha de ligar ou não vem de quem chama no formato longo (a opção da edição), não do CORTES_RESUMO.
    """
    longo = formato == "longo"
    EXTRAS_MOTIVO.pop("resumo", None)
    if not longo and not summary_intro_enabled():
        return None
    output_path = Path(output_path)
    if not api_key:
        print("   ℹ️  Resumo no início: sem GROQ_API_KEY, o corte sai sem ele.")
        return _skip("resumo", "sem GROQ_API_KEY")
    stem = re.sub(r"[^A-Za-z0-9_-]+", "_", output_path.stem)[:60]
    tts_path = TEMP_DIR / f"resumo_{stem}.mp3"
    ass_path = TEMP_DIR / f"resumo_{stem}.ass"
    frame_path = TEMP_DIR / f"resumo_{stem}.png"
    intro_path = TEMP_DIR / f"resumo_{stem}_intro.mp4"
    list_path = TEMP_DIR / f"resumo_{stem}_lista.txt"
    joined_path = TEMP_DIR / f"resumo_{stem}_final.mp4"
    temporarios = [tts_path, ass_path, frame_path, intro_path, list_path, joined_path]
    try:
        print("   🎙️  Resumo narrado no início do corte...")
        summary = generate_summary_intro_text(clip_text, api_key, streamer, longo=longo)
        if not summary:
            print("   ℹ️  Sem um resumo bom o bastante para este trecho: o corte sai sem intro.")
            return _skip("resumo", "a IA não deu um resumo fiel à fala do trecho")
        print(f"   📝 Resumo: \"{summary}\"")

        ok, spoken, events = _speak_summary(summary, tts_path, TTS_RATE)
        if ok and spoken > SUMMARY_MAX_SPOKEN_SECONDS:
            ok, spoken, events = _speak_summary(summary, tts_path, SUMMARY_FAST_RATE)
        if not ok or spoken <= 0 or spoken > SUMMARY_MAX_SPOKEN_SECONDS:
            print("   ℹ️  Não consegui uma narração curta o bastante: o corte sai sem intro.")
            return _skip("resumo", "não saiu uma narração curta o bastante")
        intro_seconds = spoken + SUMMARY_PAUSE_AFTER

        main_seconds = get_video_duration(output_path)
        if main_seconds <= 0:
            return _skip("resumo", "não consegui ler a duração do corte")
        if not longo and main_seconds + intro_seconds > SUMMARY_MAX_TOTAL_SECONDS:
            print(f"   ℹ️  Intro + corte passariam de {SUMMARY_MAX_TOTAL_SECONDS}s: o corte sai sem intro.")
            return _skip("resumo", "intro + corte passariam de 60 s")
        info = probe_stream_info(output_path)
        if not info["has_audio"]:
            print("   ℹ️  O corte não tem áudio para juntar com a intro: sai sem ela.")
            return _skip("resumo", "o corte não tem áudio")

        ok, _, err = run_cmd([FFMPEG.as_posix(), "-y", "-hide_banner", "-loglevel", "error",
                              "-i", str(output_path), "-frames:v", "1", str(frame_path)], timeout=120)
        if not ok or not frame_path.exists():
            print(f"   ⚠️  Resumo: não consegui pegar o primeiro quadro: {err[-300:]}")
            return _skip("resumo", "falha ao pegar o primeiro quadro")
        if not create_intro_ass(events, ass_path, intro_seconds, formato=formato):
            return _skip("resumo", "falha ao criar a legenda da narração")
        ok, _, err = run_cmd(build_intro_cmd(frame_path, tts_path, ass_path, intro_path, intro_seconds, info), timeout=300)
        if not ok or not intro_path.exists():
            print(f"   ⚠️  Resumo: erro ao montar a intro: {err[-400:]}")
            return _skip("resumo", "erro do ffmpeg ao montar a intro")
        intro_real = get_video_duration(intro_path)
        expected = (intro_real or intro_seconds) + main_seconds

        mode, err = _concat_with_fallback(intro_path, output_path, joined_path, list_path, expected,
                                          reencode_timeout=max(900, int(main_seconds * 4)))
        if not mode:
            print(f"   ⚠️  Resumo: a junção falhou ({err[-300:]}). O corte sai sem intro.")
            return _skip("resumo", "a junção da intro falhou")

        os.replace(joined_path, output_path)
        print(f"   ✅ Resumo narrado aplicado ({intro_seconds:.1f}s no início, junção: {mode}).")
        return {"texto": summary, "voz": TTS_VOICE, "streamer": streamer,
                "duracao_s": round(intro_seconds, 2), "juncao": mode}
    except Exception as e:
        print(f"   ⚠️  Resumo no início ignorado por erro: {e}")
        return _skip("resumo", "erro inesperado")
    finally:
        for p in temporarios:
            try:
                p.unlink()
            except OSError:
                pass


def cta_outro_enabled():
    """Chamada final (like, compartilhar, inscrever-se): ligada por padrão. Desliga com CORTES_CTA=0 (ou --sem-cta)."""
    value = os.environ.get("CORTES_CTA")
    if value is None or not value.strip():
        return CTA_DEFAULT
    return value.strip().lower() not in ("0", "false", "nao", "não", "off", "no")


def cta_text():
    """Frase da chamada final: a do .env (CORTES_CTA_TEXT), se razoável, senão a padrão."""
    custom = _clean_summary(os.environ.get("CORTES_CTA_TEXT"))
    if custom and 3 <= len(custom.split()) <= CTA_MAX_WORDS:
        return custom
    return CTA_TEXT


def add_cta_outro(output_path, formato=None, fade=True):
    """Acrescenta no FIM de um corte pronto uma chamada narrada (like, compartilhar, inscrever-se).

    `formato="longo"`: vídeo longo horizontal (sem o limite de 60 s; quem chama decide se liga).

    O último quadro (de antes do fade final) fica parado, levemente escurecido, com a frase na legenda e na
    voz. Junção sem recodificar (plano B: recodificar). Devolve um dict para o .json ou None; nunca levanta
    erro nem estraga o corte (o arquivo só é trocado com o resultado completo).
    """
    longo = formato == "longo"
    EXTRAS_MOTIVO.pop("cta", None)
    if not longo and not cta_outro_enabled():
        return None
    output_path = Path(output_path)
    stem = re.sub(r"[^A-Za-z0-9_-]+", "_", output_path.stem)[:60]
    tts_path = TEMP_DIR / f"cta_{stem}.mp3"
    ass_path = TEMP_DIR / f"cta_{stem}.ass"
    frame_path = TEMP_DIR / f"cta_{stem}.png"
    outro_path = TEMP_DIR / f"cta_{stem}_outro.mp4"
    list_path = TEMP_DIR / f"cta_{stem}_lista.txt"
    joined_path = TEMP_DIR / f"cta_{stem}_final.mp4"
    temporarios = [tts_path, ass_path, frame_path, outro_path, list_path, joined_path]
    try:
        text = cta_text()
        print("   📣 Chamada final (like, compartilhar, inscrever-se)...")
        ok, spoken, events = _speak_summary(text, tts_path, TTS_RATE)
        if ok and spoken > CTA_MAX_SPOKEN_SECONDS:
            ok, spoken, events = _speak_summary(text, tts_path, SUMMARY_FAST_RATE)
        if not ok or spoken <= 0 or spoken > CTA_MAX_SPOKEN_SECONDS:
            print("   ℹ️  Não consegui a narração da chamada final: o corte sai sem ela.")
            return _skip("cta", "não saiu a narração da chamada")
        outro_seconds = spoken + CTA_PAUSE_AFTER

        main_seconds = get_video_duration(output_path)
        if main_seconds <= 0:
            return _skip("cta", "não consegui ler a duração do corte")
        if not longo and main_seconds + outro_seconds > SUMMARY_MAX_TOTAL_SECONDS:
            print(f"   ℹ️  Corte + chamada final passariam de {SUMMARY_MAX_TOTAL_SECONDS}s: sai sem a chamada final.")
            return _skip("cta", "corte + chamada passariam de 60 s")
        info = probe_stream_info(output_path)
        if not info["has_audio"]:
            print("   ℹ️  O corte não tem áudio para juntar com a chamada final: sai sem ela.")
            return _skip("cta", "o corte não tem áudio")

        at = max(0.0, main_seconds - CTA_FRAME_BEFORE_END)
        ok, _, err = run_cmd([FFMPEG.as_posix(), "-y", "-hide_banner", "-loglevel", "error", "-ss", f"{at:.2f}",
                              "-i", str(output_path), "-frames:v", "1", str(frame_path)], timeout=120)
        if not ok or not frame_path.exists():
            print(f"   ⚠️  Chamada final: não consegui pegar o quadro: {err[-300:]}")
            return _skip("cta", "falha ao pegar o quadro")
        if not create_intro_ass(events, ass_path, outro_seconds, formato=formato):
            return _skip("cta", "falha ao criar a legenda da chamada")
        fade_out_at = max(0.0, outro_seconds - CTA_FADE_SECONDS)
        pre = "eq=brightness=-0.12"
        if fade:                                     # sem fade (opção da edição): o final não escurece nem clareia
            pre += (f",fade=t=in:st=0:d={CTA_FADE_SECONDS},"
                    f"fade=t=out:st={fade_out_at:.2f}:d={CTA_FADE_SECONDS}")
        ok, _, err = run_cmd(build_intro_cmd(frame_path, tts_path, ass_path, outro_path, outro_seconds, info, pre),
                             timeout=300)
        if not ok or not outro_path.exists():
            print(f"   ⚠️  Chamada final: erro ao montar o final: {err[-400:]}")
            return _skip("cta", "erro do ffmpeg ao montar o final")
        expected = main_seconds + (get_video_duration(outro_path) or outro_seconds)
        mode, err = _concat_with_fallback(output_path, outro_path, joined_path, list_path, expected,
                                          reencode_timeout=max(900, int(main_seconds * 4)))
        if not mode:
            print(f"   ⚠️  Chamada final: a junção falhou ({err[-300:]}). O corte sai sem ela.")
            return _skip("cta", "a junção do final falhou")

        os.replace(joined_path, output_path)
        print(f"   ✅ Chamada final aplicada ({outro_seconds:.1f}s no fim, junção: {mode}).")
        return {"texto": text, "voz": TTS_VOICE, "duracao_s": round(outro_seconds, 2), "juncao": mode}
    except Exception as e:
        print(f"   ⚠️  Chamada final ignorada por erro: {e}")
        return _skip("cta", "erro inesperado")
    finally:
        for p in temporarios:
            try:
                p.unlink()
            except OSError:
                pass


def relatorio_extras(itens=None):
    """Linhas do relatório: quais cortes saíram sem resumo no início / chamada final, e por quê."""
    itens = EXTRAS_RELATORIO if itens is None else itens
    if not itens:
        return []
    linhas = []
    for chave, rotulo, ligado in (("resumo", "resumo no início", "resumo_ligado"),
                                  ("cta", "chamada final", "cta_ligado")):
        if not any(i[ligado] for i in itens):
            linhas.append(f"   {rotulo}: desligado")
            continue
        com = [i["corte"] for i in itens if i[chave]]
        linhas.append(f"   {rotulo}: {len(com)} de {len(itens)} cortes")
        for i in itens:
            if i[ligado] and not i[chave]:
                linhas.append(f"      ⚠️  corte {i['corte']} saiu SEM {rotulo}: {i['motivo_' + chave] or 'motivo não registrado'}")
    return linhas


def imprimir_relatorio_extras():
    linhas = relatorio_extras()
    if linhas:
        print("\n🎙️  Resumo no início e chamada final:")
        print("\n".join(linhas))


STREAMER_NOME = None   # nome do streamer do vídeo atual (preenchido no main; usado no resumo)

# Modo gameplay "bruto" (padrão): a geração só RECORTA o trecho (tela completa, sem fundo desfocado, tarja, legenda,
# resumo nem chamada final) e guarda o necessário para editar depois (menu Editar da interface, --renderizar):
#   cortes_prontos/NOME.mp4            versão atual (começa igual ao bruto; vira a versão editada)
#   cortes_prontos/_brutos/NOME.mp4    o bruto original, que nunca é alterado (cada edição parte dele)
#   cortes_prontos/_edicoes/NOME.json  as últimas opções de edição
#   cortes_prontos/NOME.json           metadados + legenda (palavras com tempo, relativas ao início do corte)
# Volta ao comportamento antigo (renderiza o layout na hora) com CORTES_GAMEPLAY_BRUTO=0 no .env.
GAMEPLAY_BRUTO_DEFAULT = True
BRUTOS_DIR_NAME = "_brutos"
EDICOES_DIR_NAME = "_edicoes"


def gameplay_bruto_enabled():
    value = os.environ.get("CORTES_GAMEPLAY_BRUTO")
    if value is None or not value.strip():
        return GAMEPLAY_BRUTO_DEFAULT
    return value.strip().lower() not in ("0", "false", "nao", "não", "off", "no")


def relative_segments(segments, start, end):
    """Segmentos da transcrição que tocam [start, end], com os tempos relativos ao início do corte."""
    length = end - start
    out = []
    for seg in segments or []:
        if seg['end'] <= start or seg['start'] >= end:
            continue
        item = {'start': round(seg['start'] - start, 3), 'end': round(seg['end'] - start, 3), 'text': seg['text']}
        words = []
        for w in seg.get('words') or []:
            ws, we = w['start'] - start, w['end'] - start
            if we > 0 and ws < length:
                words.append({'word': w['word'], 'start': round(max(0.0, ws), 3), 'end': round(min(length, we), 3)})
        if words:
            item['words'] = words
        out.append(item)
    return out


def export_raw_gameplay(clip, segments, output_path, segment_path, hook_data, hook_source, clip_text, clip_words, clip_wps):
    """Guarda o corte BRUTO (o pré-corte, sem nenhum efeito) e o .json com tudo para editar depois."""
    if segment_path is None or not Path(segment_path).exists():
        print("   ❌ Não foi possível recortar o trecho do vídeo.")
        return False
    output_path = Path(output_path)
    raw_dir = OUTPUT_DIR / BRUTOS_DIR_NAME
    try:
        raw_dir.mkdir(parents=True, exist_ok=True)
        raw_path = raw_dir / output_path.name
        shutil.move(str(segment_path), str(raw_path))
        shutil.copy2(str(raw_path), str(output_path))
    except OSError as e:
        print(f"   ❌ Não foi possível guardar o corte bruto: {e}")
        return False
    metadata = {
        "titulo_gancho": hook_data.get("titulo_gancho", ""),
        "pergunta_cta": hook_data.get("pergunta_cta", ""),
        "nota": hook_data.get("nota", 0),
        "transcricao": clip_text,
        "transcricao_fonte": "transcrição real do intervalo do corte",
        "video_id": HISTORICO.video_key if HISTORICO else None,
        "video_url": HISTORICO.video_url if HISTORICO else None,
        "palavras": clip_words,
        "palavras_por_segundo": round(clip_wps, 2) if clip_wps is not None else None,
        "fonte_titulo": hook_source,
        "score_selecao": clip.get('score'),
        "motivo_selecao": clip.get('reason'),
        "fonte_selecao": clip.get('fonte'),
        "faixa_do_video": clip.get('band'),
        "score_fala": clip.get('score_fala'),
        "visao": clip.get('visao'),
        "clip_start": clip['start'],
        "clip_end": clip['end'],
        "clip_duration": clip['duration'],
        "streamer": STREAMER_NOME,
        "fonte_resolucao": FONTE_RESOLUCAO,
        "bruto": True,
        "edicao": {"estado": "bruto"},
        "legenda_segmentos": relative_segments(segments, clip['start'], clip['end']),
        "duracao_final_s": round(clip['duration'], 2),
        "timestamp": datetime.now().isoformat(),
    }
    try:
        with open(output_path.with_suffix('.json'), 'w', encoding='utf-8') as f:
            json.dump(metadata, f, ensure_ascii=False, indent=2)
        print(f"   📄 Metadados salvos: {output_path.with_suffix('.json').name}")
    except Exception as e:
        print(f"   ⚠️  Erro ao salvar JSON: {e}")
    print(f"✅ Corte bruto salvo: {output_path}  (edite o layout, a tarja e a legenda na aba Cortes prontos)")
    return True


EDIT_MAX_TRECHOS = 60          # pedaços mantidos na linha do tempo
EDIT_MIN_TRECHO_S = 0.2        # um pedaço menor que isso não tem utilidade
EDIT_MIN_TOTAL_S = 1.0         # o corte aparado precisa durar pelo menos isso


def normalize_trechos(value):
    """Trechos MANTIDOS do corte bruto ([[ini, fim], ...] em segundos, em ordem e sem sobreposição).

    Devolve (lista, ok): None sem trechos = corte inteiro; ok=False se algo estiver errado.
    """
    if value is None:
        return None, True
    if not isinstance(value, (list, tuple)) or not 1 <= len(value) <= EDIT_MAX_TRECHOS:
        return None, False
    out, ultimo = [], 0.0
    for item in value:
        if not isinstance(item, (list, tuple)) or len(item) != 2:
            return None, False
        a, b = item
        if isinstance(a, bool) or isinstance(b, bool) or not isinstance(a, (int, float)) or not isinstance(b, (int, float)):
            return None, False
        a, b = float(a), float(b)
        if not (math.isfinite(a) and math.isfinite(b)) or a < ultimo - 1e-6 or b - a < EDIT_MIN_TRECHO_S:
            return None, False
        out.append([round(a, 3), round(b, 3)])
        ultimo = b
    if sum(b - a for a, b in out) < EDIT_MIN_TOTAL_S:
        return None, False
    return out, True


def clamp_trechos(trechos, duration):
    """Limita os trechos à duração real do bruto; descarta o que ficar vazio. None = corte inteiro."""
    if not trechos:
        return None
    out = []
    for a, b in trechos:
        a, b = max(0.0, a), min(duration, b)
        if b - a >= EDIT_MIN_TRECHO_S:
            out.append([a, b])
    if not out or (len(out) == 1 and out[0][0] <= 0.05 and out[0][1] >= duration - 0.05):
        return None
    return out


def remap_segments(segments, trechos):
    """Reposiciona a transcrição (tempos relativos ao bruto) na linha do tempo aparada.

    Palavras fora dos trechos mantidos somem; as demais andam para a esquerda pelo que foi cortado antes delas.
    """
    def locate(mid):
        deslocamento = 0.0
        for a, b in trechos:
            if a <= mid <= b:
                return a, b, deslocamento
            deslocamento += b - a
        return None

    out = []
    for seg in segments or []:
        words = []
        for w in seg.get("words") or []:
            pos = locate((w["start"] + w["end"]) / 2)
            if pos is None:
                continue
            a, b, off = pos
            ws, we = max(w["start"], a) - a + off, min(w["end"], b) - a + off
            if we > ws:
                words.append({"word": w["word"], "start": round(ws, 3), "end": round(we, 3)})
        if words:
            out.append({"start": words[0]["start"], "end": words[-1]["end"],
                        "text": " ".join(str(w["word"]).strip() for w in words), "words": words})
        elif not seg.get("words"):
            pos = locate((seg["start"] + seg["end"]) / 2)
            if pos is not None:
                a, b, off = pos
                out.append({"start": round(max(seg["start"], a) - a + off, 3), "end": round(min(seg["end"], b) - a + off, 3),
                            "text": seg["text"]})
    return [s for s in out if s["end"] > s["start"]]


def trim_raw_video(raw, trechos, output_path):
    """Monta um vídeo só com os trechos mantidos do bruto (re-codifica com qualidade alta; o resultado final é codificado de novo)."""
    partes, rotulos = [], []
    for i, (a, b) in enumerate(trechos):
        partes.append(f"[0:v]trim=start={a:.3f}:end={b:.3f},setpts=PTS-STARTPTS[v{i}];"
                      f"[0:a]atrim=start={a:.3f}:end={b:.3f},asetpts=PTS-STARTPTS[a{i}]")
        rotulos.append(f"[v{i}][a{i}]")
    graph = ";".join(partes) + f";{''.join(rotulos)}concat=n={len(trechos)}:v=1:a=1[v][a]"
    cmd = [FFMPEG.as_posix(), "-y", "-hide_banner", "-loglevel", "error", "-i", str(raw),
           "-filter_complex", graph, "-map", "[v]", "-map", "[a]",
           "-c:v", "libx264", "-preset", "veryfast", "-crf", str(INTERMEDIATE_CRF),
           "-c:a", "aac", "-b:a", "192k", "-fps_mode", "cfr", str(output_path)]
    ok, _, err = run_cmd(cmd, timeout=300)
    if not ok:
        print(f"   ❌ Falha ao aparar o corte: {err[:300]}")
        return False
    if not Path(output_path).exists() or Path(output_path).stat().st_size < 1024:
        print("   ❌ O corte aparado saiu vazio.")
        return False
    return True


HOOK_TEXT_MAX_CHARS = 60


def clean_hook_text(value):
    """Texto digitado para a tarja: sem caracteres de controle, espaços simples, no máximo HOOK_TEXT_MAX_CHARS."""
    value = "".join(c for c in str(value) if ord(c) >= 32 and ord(c) != 127)
    return " ".join(value.split())[:HOOK_TEXT_MAX_CHARS].strip()


def normalize_edit_options(data):
    """Valida as opções de edição de um corte. None se algo estiver errado (nunca levanta erro)."""
    if not isinstance(data, dict) or data.get("layout") not in ("inteiro", "empilhado"):
        return None
    opts = {"layout": data["layout"]}
    trechos, ok = normalize_trechos(data.get("trechos"))
    if not ok:
        return None
    if trechos:
        opts["trechos"] = trechos
    for key in ("tarja", "legenda", "resumo", "cta", "fade"):    # "fade": fade de vídeo e áudio no fim (ligado por padrão)
        value = data.get(key, True)
        if not isinstance(value, bool):
            return None
        opts[key] = value
    espelhar = data.get("espelhar", False)                  # espelha o vídeo na horizontal (desligado por padrão)
    if not isinstance(espelhar, bool):
        return None
    opts["espelhar"] = espelhar
    for key in ("titulo", "pergunta"):                      # texto da tarja escrito pelo usuário (vazio/ausente = mantém o do corte)
        value = data.get(key)
        if value is None:
            continue
        if not isinstance(value, str):
            return None
        value = clean_hook_text(value)
        if value:
            opts[key] = value
    if opts["layout"] == "empilhado" and data.get("blocos") is not None:      # de 1 a 4 caixas (o formato novo)
        lay = normalize_saved_layout({"blocos": data["blocos"], "tarja": opts["tarja"]})
        if lay is None:
            return None
        opts["blocos"] = lay["blocos"]
    elif opts["layout"] == "empilhado":
        lay = normalize_saved_layout({"nome": data.get("nome_layout") or "", "cam": data.get("cam"), "game": data.get("game"),
                                      "cam_altura": data.get("cam_altura", CAM_TOP_HEIGHT),
                                      "ordem": data.get("ordem", "cam_primeiro"), "tarja": opts["tarja"]})
        if lay is None:
            return None
        opts.update({"cam": lay["cam"], "game": lay["game"], "cam_altura": lay["cam_altura"], "ordem": lay["ordem"]})
    import narracao                                         # roteiro narrado e chamada final num ponto do vídeo
    extra = narracao.normalizar(data)
    if extra is None:
        return None
    opts.update(extra)
    return opts


SUGESTOES_TITULOS = 5


def suggest_titles(text, current_title, api_key, count=SUGESTOES_TITULOS):
    """Alternativas de título/pergunta para um corte, escritas SÓ com base na fala dele. [] se a IA não respondeu."""
    text = (text or "").strip()
    if not text or not api_key:
        return []
    atual = f'Título atual (NÃO repita nem copie): "{current_title}"\n\n' if current_title else ""
    prompt = (
        "Você é um especialista em títulos virais para Shorts/Reels/TikTok. Abaixo está a transcrição EXATA da fala de "
        f"um corte de live/gameplay. Escreva {count} opções de título DIFERENTES entre si, cada uma com um estilo: "
        "curiosidade, humor, choque/reação, pergunta, resultado/final surpreendente.\n\n"
        f"{atual}"
        f"TRANSCRIÇÃO:\n{text[:2400]}\n\n"
        "Responda APENAS com JSON válido, uma lista de objetos:\n"
        '[{"titulo_gancho": "TÍTULO EM CAIXA ALTA, MÁX 5 PALAVRAS", "pergunta_cta": "PERGUNTA CURTA?"}]\n\n'
        "Regras:\n"
        "- Baseie-se SOMENTE no que foi dito na transcrição. NÃO invente fatos, nomes nem acontecimentos.\n"
        "- O título precisa combinar com o que acontece no trecho, sem exagerar nem prometer o que não foi dito.\n"
        "- titulo_gancho: máximo 5 palavras, sem pontuação final. pergunta_cta: máximo 4 palavras."
    )
    answer = groq_chat_with_fallback([{"role": "user", "content": prompt}], api_key, get_text_models_to_try,
                                     max_tokens=900, temperature=0.9)
    data = extract_json(answer) if answer else None
    if not isinstance(data, list):
        return []
    out, vistos = [], {(current_title or "").strip().upper()}
    for item in data:
        if not isinstance(item, dict):
            continue
        titulo, pergunta = _clean_hook_title(item.get("titulo_gancho")), _clean_hook_question(item.get("pergunta_cta"))
        if not titulo or titulo in vistos:
            continue
        vistos.add(titulo)
        out.append({"titulo": titulo, "pergunta": pergunta})
        if len(out) >= count:
            break
    return out


def suggest_titles_for_clip(name, biblioteca="cortes"):
    """--sugerir-titulos: imprime 'TITULOS_JSON=[...]' com opções para o corte (lê a transcrição do .json). True se deu certo.

    `biblioteca="longos"`: títulos de YouTube para um vídeo longo, escritos a partir dos momentos dele.
    """
    name = Path(str(name)).name
    if not name.lower().endswith(".mp4") or name.startswith((".", "_")):
        print(f"❌ Nome de corte inválido: {name!r}")
        return False
    pasta = Path("videos_longos") if biblioteca == "longos" else OUTPUT_DIR
    try:
        meta = json.loads((pasta / name).with_suffix(".json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        meta = None
    if biblioteca == "longos":
        momentos = meta.get("momentos") if isinstance(meta, dict) else None
        if not momentos:
            print("❌ Este vídeo longo não tem os momentos guardados; não dá para sugerir títulos.")
            return False
        load_env_file()
        api_key = get_groq_key()
        if not api_key:
            print("❌ Sem GROQ_API_KEY no .env: não dá para sugerir títulos.")
            return False
        options = suggest_long_titles(momentos, str(meta.get("titulo") or ""), api_key)
        if not options:
            print("❌ A IA não devolveu sugestões agora (limite ou instabilidade). Tente de novo em instantes.")
            return False
        print("TITULOS_JSON=" + json.dumps(options, ensure_ascii=False))
        return True
    if not isinstance(meta, dict) or not str(meta.get("transcricao") or "").strip():
        print("❌ Este corte não tem a transcrição guardada; não dá para sugerir títulos.")
        return False
    load_env_file()
    api_key = get_groq_key()
    if not api_key:
        print("❌ Sem GROQ_API_KEY no .env: não dá para sugerir títulos.")
        return False
    options = suggest_titles(str(meta["transcricao"]), str(meta.get("titulo_gancho") or ""), api_key)
    if not options:
        print("❌ A IA não devolveu sugestões agora (limite ou instabilidade). Tente de novo em instantes.")
        return False
    print("TITULOS_JSON=" + json.dumps(options, ensure_ascii=False))
    return True


SUGESTOES_DESCRICOES = 3
DESCRICAO_MAX_CORTE = 900         # caracteres da descrição de um corte (cabe em Shorts, Reels e TikTok)
DESCRICAO_MAX_LONGO = 2500        # e a de um vídeo longo (capítulos incluídos; o YouTube aceita até 5000)


def clean_description(raw, maximo=DESCRICAO_MAX_CORTE):
    """Texto da descrição: sem caracteres de controle, linhas sem espaços repetidos, no máximo uma linha em branco seguida."""
    texto = "".join(c for c in str(raw or "") if c == "\n" or (ord(c) >= 32 and ord(c) != 127))
    linhas, vazias = [], 0
    for linha in texto.split("\n"):
        linha = " ".join(linha.split())
        vazias = 0 if linha else vazias + 1
        if linha or (vazias == 1 and linhas):
            linhas.append(linha)
    return "\n".join(linhas)[:maximo].strip()


def suggest_descriptions(text, current_title, api_key, count=SUGESTOES_DESCRICOES, streamer=None, current=""):
    """Opções de descrição (para colar no post) de um corte, escritas SÓ com a fala dele. [] se a IA não respondeu."""
    text = (text or "").strip()
    if not text or not api_key:
        return []
    titulo = f'Título do corte: "{current_title}"\n' if current_title else ""
    nome = f"Streamer (pode citar este nome, nenhum outro): {streamer}\n" if streamer else ""
    prompt = (
        "Você escreve descrições de posts para Shorts, Reels e TikTok. Abaixo está a transcrição EXATA da fala de um corte "
        f"de live/gameplay. Escreva {count} opções de descrição DIFERENTES entre si (uma com curiosidade, uma com humor, "
        "uma que convida a comentar), cada uma com 1 a 2 frases curtas e, no fim, de 3 a 5 hashtags.\n\n"
        f"{titulo}{nome}TRANSCRIÇÃO:\n{text[:2400]}\n\n"
        'Responda APENAS com JSON válido, uma lista: [{"descricao": "texto da descrição com as hashtags no fim"}]\n\n'
        "Regras:\n"
        "- Português do Brasil, no máximo 280 caracteres por opção, sem emojis.\n"
        "- Baseie-se SOMENTE no que foi dito na transcrição. NÃO invente fatos, nomes, jogos nem acontecimentos.\n"
        "- Não prometa o que o trecho não mostra. As hashtags devem combinar com o assunto real do trecho."
    )
    return _opcoes_de_descricao(prompt, api_key, count, DESCRICAO_MAX_CORTE, current, 900)


def suggest_long_descriptions(momentos, current_title, api_key, count=SUGESTOES_DESCRICOES, current=""):
    """Opções de descrição para o vídeo longo, escritas SÓ com os títulos, motivos e streamers reais dos momentos."""
    nomes = list(dict.fromkeys(str(m.get("streamer") or "").strip() for m in momentos or [] if str(m.get("streamer") or "").strip()))
    linhas = []
    for m in momentos or []:
        titulo = str(m.get("titulo") or "").strip()
        if not titulo:
            continue
        quem = str(m.get("streamer") or "").strip()
        linhas.append(f"{m.get('n') or len(linhas) + 1}. {titulo}" + (f" ({m['motivo']})" if m.get("motivo") else "")
                      + (f" [{quem}]" if quem and len(nomes) > 1 else ""))
    if not linhas or not api_key:
        return []
    titulo = f'Título do vídeo: "{current_title}"\n' if current_title else ""
    quem = f"Streamers (pode citar estes nomes, nenhum outro): {', '.join(nomes)}\n" if nomes else ""
    prompt = (
        "Você escreve descrições para vídeos de MELHORES MOMENTOS de lives/gameplay no YouTube. Abaixo estão os momentos do "
        f"vídeo, já resumidos. Escreva {count} opções de descrição DIFERENTES entre si, cada uma com 2 a 4 frases (o que o "
        "espectador vai ver, sem exagerar) e, no fim, de 4 a 6 hashtags. NÃO escreva marcas de tempo nem lista de "
        "capítulos: o programa coloca isso depois.\n\n"
        f"{titulo}{quem}MOMENTOS:\n" + "\n".join(linhas[:40]) + "\n\n"
        'Responda APENAS com JSON válido, uma lista: [{"descricao": "texto da descrição com as hashtags no fim"}]\n\n'
        "Regras:\n"
        "- Português do Brasil, no máximo 600 caracteres por opção, sem emojis.\n"
        "- Baseie-se SOMENTE nos momentos listados. NÃO invente fatos, nomes, jogos nem acontecimentos.\n"
        "- Não prometa o que os momentos não mostram."
    )
    return _opcoes_de_descricao(prompt, api_key, count, DESCRICAO_MAX_LONGO, current, 1200)


def _opcoes_de_descricao(prompt, api_key, count, maximo, current, max_tokens):
    answer = groq_chat_with_fallback([{"role": "user", "content": prompt}], api_key, get_text_models_to_try,
                                     max_tokens=max_tokens, temperature=0.9)
    data = extract_json(answer) if answer else None
    if not isinstance(data, list):
        return []
    out, vistos = [], {clean_description(current, maximo).lower()}
    for item in data:
        texto = item.get("descricao") if isinstance(item, dict) else item
        if not isinstance(texto, str):
            continue
        texto = clean_description(texto, maximo)
        if len(texto) < 10 or texto.lower() in vistos:
            continue
        vistos.add(texto.lower())
        out.append({"descricao": texto})
        if len(out) >= count:
            break
    return out


def long_chapter_lines(meta):
    """Capítulos do vídeo longo no formato da descrição do YouTube ("0:00 Abertura\\n0:12 Título..."), com os tempos do arquivo
    que está na pasta (editado: com o resumo do início e sem os trechos cortados). "" se não houver capítulos suficientes."""
    import longos
    momentos = meta.get("momentos") if isinstance(meta.get("momentos"), list) else []
    editado = isinstance(meta.get("edicao"), dict) and meta["edicao"].get("estado") == "renderizado"
    intro = meta.get("resumo_intro") if editado and isinstance(meta.get("resumo_intro"), dict) else None
    cta = meta.get("cta_final") if editado and isinstance(meta.get("cta_final"), dict) else None
    deslocamento = float(intro.get("duracao_s") or 0) if intro else 0.0
    if editado:
        duracao = float(meta.get("duracao_final_s") or 0) - deslocamento - (float(cta.get("duracao_s") or 0) if cta else 0)
    else:
        duracao = float(meta.get("clip_duration") or meta.get("duracao_final_s") or 0)
    trechos = meta.get("trechos_mantidos") if editado and meta.get("trechos_mantidos") else None
    if duracao <= 0:
        return ""
    return longos.capitulos_para_descricao(longos.capitulos(momentos, trechos, duracao), deslocamento)


def suggest_descriptions_for_clip(name, biblioteca="cortes"):
    """--sugerir-descricoes: imprime 'DESCRICOES_JSON=[...]' com opções de descrição (lê o .json do corte/vídeo). True se deu certo.

    No vídeo longo, os capítulos (marcas de tempo) são acrescentados pelo código a partir dos momentos reais do vídeo.
    """
    name = Path(str(name)).name
    if not name.lower().endswith(".mp4") or name.startswith((".", "_")):
        print(f"❌ Nome de arquivo inválido: {name!r}")
        return False
    longo = biblioteca == "longos"
    pasta = Path("videos_longos") if longo else OUTPUT_DIR
    try:
        meta = json.loads((pasta / name).with_suffix(".json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        meta = None
    if not isinstance(meta, dict):
        print("❌ Não encontrei os dados deste vídeo (.json); não dá para sugerir descrições.")
        return False
    if longo and not meta.get("momentos"):
        print("❌ Este vídeo longo não tem os momentos guardados; não dá para sugerir descrições.")
        return False
    if not longo and not str(meta.get("transcricao") or "").strip():
        print("❌ Este corte não tem a transcrição guardada; não dá para sugerir descrições.")
        return False
    load_env_file()
    api_key = get_groq_key()
    if not api_key:
        print("❌ Sem GROQ_API_KEY no .env: não dá para sugerir descrições.")
        return False
    atual = str(meta.get("descricao") or "")
    if longo:
        options = suggest_long_descriptions(meta["momentos"], str(meta.get("titulo") or ""), api_key, current=atual)
        capitulos = long_chapter_lines(meta)
        if capitulos:
            for opcao in options:
                opcao["descricao"] = clean_description(opcao["descricao"] + "\n\n" + capitulos, DESCRICAO_MAX_LONGO + 1500)
    else:
        options = suggest_descriptions(str(meta["transcricao"]), str(meta.get("titulo_gancho") or ""), api_key,
                                       streamer=meta.get("streamer") or None, current=atual)
    if not options:
        print("❌ A IA não devolveu sugestões agora (limite ou instabilidade). Tente de novo em instantes.")
        return False
    print("DESCRICOES_JSON=" + json.dumps(options, ensure_ascii=False))
    return True


ROTEIRO_PALAVRAS_MOMENTO = 22     # cada bloco do roteiro de um vídeo longo apresenta um momento em 1 ou 2 frases


def suggest_script(text, duracao, api_key, titulo="", streamer=None):
    """Roteiro de narração para um corte (um bloco, do tamanho do corte), escrito SÓ com a fala dele. "" se a IA não respondeu."""
    import narracao
    import recriar
    text = (text or "").strip()
    if not text or not api_key:
        return ""
    limite = recriar.limite_palavras(max(float(duracao) * 0.9, 3.0))
    nome = f"Streamer (pode citar este nome, nenhum outro): {streamer}\n" if streamer else ""
    tit = f'Título do corte: "{titulo}"\n' if titulo else ""
    prompt = (
        "Você é narrador de vídeos curtos (Shorts, Reels, TikTok) sobre lives e gameplay. Escreva o ROTEIRO de uma narração "
        f"em português do Brasil para um corte de {float(duracao):.0f} segundos, com no máximo {limite} palavras, contando com "
        "as suas palavras o que acontece no trecho, num tom animado e natural, para ser lido por uma voz.\n\n"
        f"{tit}{nome}TRANSCRIÇÃO DA FALA DO TRECHO:\n{text[:2400]}\n\n"
        'Responda APENAS com JSON válido: {"roteiro": "texto da narração"}\n\n'
        "Regras:\n"
        "- Baseie-se SOMENTE na transcrição. NÃO invente fatos, nomes, jogos nem acontecimentos.\n"
        "- Sem emojis, sem hashtags, sem marcações; frases curtas, fáceis de falar."
    )
    answer = groq_chat_with_fallback([{"role": "user", "content": prompt}], api_key, get_text_models_to_try,
                                     max_tokens=700, temperature=0.8)
    data = extract_json(answer) if answer else None
    texto = data.get("roteiro") if isinstance(data, dict) else None
    texto = narracao.limpar_texto(texto) if isinstance(texto, str) else ""
    return recriar.cortar_texto(texto, limite) if len(texto.split()) >= 3 else ""


def suggest_long_script(momentos, api_key, tema=""):
    """Roteiro de um vídeo longo: um bloco curto no começo de cada momento (máx. narracao.MAX_BLOCOS). [] se a IA não respondeu."""
    import narracao
    import recriar
    itens = []
    for m in momentos or []:
        try:
            inicio = float(m["inicio"])
        except (KeyError, TypeError, ValueError):
            continue
        if str(m.get("titulo") or "").strip():
            itens.append({"n": len(itens) + 1, "inicio": inicio, "titulo": str(m["titulo"]).strip(), "motivo": str(m.get("motivo") or "").strip()})
        if len(itens) >= narracao.MAX_BLOCOS:
            break
    if not itens or not api_key:
        return []
    linhas = "\n".join(f"{i['n']}. {i['titulo']}" + (f" ({i['motivo']})" if i["motivo"] else "") for i in itens)
    prompt = (
        "Você é narrador de vídeos de MELHORES MOMENTOS de lives/gameplay no YouTube. Para cada momento abaixo, escreva uma "
        f"narração curta (1 ou 2 frases, no máximo {ROTEIRO_PALAVRAS_MOMENTO} palavras) que apresenta o momento, para ser lida "
        "por uma voz no começo dele, em português do Brasil, tom animado e natural.\n\n"
        + (f"Tema do vídeo: {tema}\n" if tema else "") + f"MOMENTOS:\n{linhas}\n\n"
        'Responda APENAS com JSON válido, uma lista: [{"n": 1, "texto": "narração do momento 1"}]\n\n'
        "Regras:\n- Baseie-se SOMENTE nos momentos listados. NÃO invente fatos, nomes, jogos nem acontecimentos.\n"
        "- Sem emojis, sem hashtags, sem marcações."
    )
    answer = groq_chat_with_fallback([{"role": "user", "content": prompt}], api_key, get_text_models_to_try,
                                     max_tokens=1500, temperature=0.8)
    data = extract_json(answer) if answer else None
    if not isinstance(data, list):
        return []
    por_n = {i["n"]: i for i in itens}
    out, usados = [], set()
    for d in data:
        if not isinstance(d, dict) or d.get("n") not in por_n or d["n"] in usados or not isinstance(d.get("texto"), str):
            continue
        texto = recriar.cortar_texto(narracao.limpar_texto(d["texto"]), ROTEIRO_PALAVRAS_MOMENTO)
        if len(texto.split()) >= 3:
            usados.add(d["n"])
            out.append({"inicio": round(por_n[d["n"]]["inicio"], 3), "texto": texto})
    return sorted(out, key=lambda b: b["inicio"])


def suggest_script_for_clip(name, biblioteca="cortes"):
    """--sugerir-roteiro: imprime 'ROTEIRO_JSON=[{inicio, texto}]' (inicio no tempo do bruto). True se deu certo."""
    name = Path(str(name)).name
    if not name.lower().endswith(".mp4") or name.startswith((".", "_")):
        print(f"❌ Nome de arquivo inválido: {name!r}")
        return False
    longo = biblioteca == "longos"
    pasta = Path("videos_longos") if longo else OUTPUT_DIR
    try:
        meta = json.loads((pasta / name).with_suffix(".json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        meta = None
    if not isinstance(meta, dict):
        print("❌ Não encontrei os dados deste vídeo (.json); não dá para sugerir um roteiro.")
        return False
    if longo and not meta.get("momentos"):
        print("❌ Este vídeo longo não tem os momentos guardados; não dá para sugerir um roteiro.")
        return False
    if not longo and not str(meta.get("transcricao") or "").strip():
        print("❌ Este corte não tem a transcrição guardada; não dá para sugerir um roteiro.")
        return False
    load_env_file()
    api_key = get_groq_key()
    if not api_key:
        print("❌ Sem GROQ_API_KEY no .env: não dá para sugerir um roteiro.")
        return False
    if longo:
        blocos = suggest_long_script(meta["momentos"], api_key, str(meta.get("tema") or ""))
    else:
        duracao = float(meta.get("clip_duration") or 0) or get_video_duration(OUTPUT_DIR / BRUTOS_DIR_NAME / name) or 30.0
        texto = suggest_script(str(meta["transcricao"]), duracao, api_key, str(meta.get("titulo_gancho") or ""),
                               meta.get("streamer") or None)
        blocos = [{"inicio": 0.0, "texto": texto}] if texto else []
    if not blocos:
        print("❌ A IA não devolveu um roteiro agora (limite ou instabilidade). Tente de novo em instantes.")
        return False
    print("ROTEIRO_JSON=" + json.dumps(blocos, ensure_ascii=False))
    return True


def _manter_descricao(meta_path, meta):
    """A descrição é salva pela interface a qualquer momento (sem renderizar): a renderização não pode apagar nem
    desfazer uma descrição salva ENQUANTO ela rodava."""
    try:
        atual = json.loads(Path(meta_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    if isinstance(atual, dict):
        if atual.get("descricao"):
            meta["descricao"] = atual["descricao"]
        else:
            meta.pop("descricao", None)


FADE_CORTE_S = 1.5               # duração do fade de áudio no fim de um corte (o mesmo de filtro_fade_audio)


def _apagar_arquivos(caminhos):
    for p in caminhos or []:
        try:
            Path(p).unlink()
        except OSError:
            pass


def preparar_narracao(opts, trechos, duracao, stem):
    """Gera a voz de cada bloco do roteiro (e da chamada final num ponto do vídeo), ANTES de renderizar (a legenda dela
    entra junto). Devolve (prep, erro): prep None = nada a narrar; erro = texto do motivo (a edição não segue).

    prep = {"vozes": [{texto, inicio, fim, arquivo, cta?}] (no tempo do vídeo aparado), "segmentos": legenda da voz,
            "janelas": [(ini, fim)], "modo": "abaixar"|"substituir", "arquivos": [...], "cta": dict|None, "cta_motivo"}
    """
    import narracao
    import recriar
    pedidos = []
    for i, b in enumerate(opts.get("narracoes") or [], 1):
        inicio = narracao.tempo_editado(b["inicio"], trechos)
        if inicio is None:
            print(f"   ⚠️  Narração {i}: começa depois do último trecho mantido da linha do tempo; fica de fora.")
            continue
        pedidos.append({"n": i, "texto": b["texto"], "inicio": inicio})
    cta_ponto = bool(opts.get("cta")) and opts.get("cta_modo") == "ponto"
    if cta_ponto:
        pedidos.append({"n": 0, "cta": True, "texto": cta_text(), "inicio": narracao.tempo_editado(opts["cta_inicio"], trechos)})
    if not pedidos:
        return None, None
    arquivos, vozes, cta_motivo = [], [], None
    print(f"   🎙️  Narração: gerando a voz de {len(pedidos)} bloco(s)...")
    for k, p in enumerate(pedidos):
        caminho = TEMP_DIR / f"narracao_{stem}_{k}.mp3"
        arquivos.append(caminho)
        ok, dur, eventos = _speak_summary(p["texto"], caminho, TTS_RATE)
        if not ok or dur <= 0:
            if p.get("cta"):
                cta_motivo = "não saiu a narração da chamada"
                print("   ⚠️  Chamada final no ponto: a voz não saiu; o vídeo sai sem a chamada.")
                continue
            _apagar_arquivos(arquivos)
            return None, f"Não consegui gerar a voz da narração {p['n']} (confira a internet: a voz vem do edge-tts)."
        if p["inicio"] is None:                       # ponto da chamada numa parte cortada no fim: ela termina com o vídeo
            p["inicio"] = max(0.0, duracao - dur - 0.3)
        p.update({"arquivo": caminho, "dur": dur, "eventos": eventos})
        vozes.append(p)
    posicionadas = narracao.posicionar(vozes, duracao)
    entraram = {p["arquivo"] for p in posicionadas}
    for v in vozes:
        if v["arquivo"] not in entraram:
            rotulo = "Chamada final no ponto" if v.get("cta") else f"Narração {v['n']}"
            print(f"   ⚠️  {rotulo}: começaria no fim do vídeo; fica de fora.")
            if v.get("cta"):
                cta_motivo = "o ponto da chamada fica no fim do vídeo"
    segmentos = []
    for v in posicionadas:
        rotulo = "Chamada" if v.get("cta") else f"Narração {v['n']}"
        if v["empurrado"]:
            print(f"   ℹ️  {rotulo}: começa em {v['inicio']:.1f}s para não falar junto com a anterior.")
        if v["cortado"]:
            print(f"   ⚠️  {rotulo}: a voz passa do fim do vídeo e foi cortada no fim (encurte o texto).")
        palavras = recriar.palavras_com_tempo(v["texto"], v["eventos"], v["dur"])
        segmentos += narracao.legenda_da_voz(recriar.segmentos_da_narracao(palavras, v["inicio"], atraso_s=0.0), v["fim"])
    cta = next(({"texto": v["texto"], "voz": TTS_VOICE, "duracao_s": 0, "no_ponto_s": v["inicio"], "juncao": "por cima"}
                for v in posicionadas if v.get("cta")), None)
    if cta_ponto and cta is None and cta_motivo is None:
        cta_motivo = "a chamada ficou de fora"
    return {"vozes": [{"texto": v["texto"], "inicio": v["inicio"], "fim": v["fim"], "arquivo": v["arquivo"], "n": v["n"],
                       "dur": v["dur"], "cortado": v["cortado"], **({"cta": True} if v.get("cta") else {})} for v in posicionadas],
            "segmentos": segmentos, "janelas": [(v["inicio"], v["fim"]) for v in posicionadas],
            "modo": opts.get("audio_original", narracao.AUDIO_PADRAO) if opts.get("narracoes") else narracao.AUDIO_PADRAO,
            "arquivos": arquivos, "cta": cta, "cta_motivo": cta_motivo}, None


def aplicar_narracao(video_path, prep, fade_s=None):
    """Mistura as vozes da narração no vídeo já renderizado (o vídeo é copiado, só o áudio é refeito). True se deu certo.

    Modo "abaixar": o som original cai para 20% enquanto a voz fala; "substituir": o som original sai do vídeo inteiro.
    """
    import narracao
    video_path = Path(video_path)
    if not prep or not prep["vozes"]:
        return True
    duracao = get_video_duration(video_path)
    if duracao <= 0:
        print("   ❌ Narração: não consegui ler a duração do vídeo.")
        return False
    info = probe_stream_info(video_path)
    entradas = ["-i", str(video_path)]
    for v in prep["vozes"]:
        entradas += ["-i", str(v["arquivo"])]
    original = "0:a"
    if not info["has_audio"]:                          # vídeo sem som: a voz entra sobre um silêncio do tamanho do vídeo
        entradas += ["-f", "lavfi", "-t", f"{duracao:.3f}", "-i", f"anullsrc=r={info['sample_rate']}:cl=stereo"]
        original = f"{len(prep['vozes']) + 1}:a"
    grafo = narracao.filtro_mistura(prep["vozes"], prep["modo"], duracao, info["sample_rate"], fade_s, original)
    saida = video_path.with_name(video_path.stem + "_narrado.mp4")
    cmd = [FFMPEG.as_posix(), "-y", "-hide_banner", "-loglevel", "error", *entradas, "-filter_complex", grafo,
           "-map", "0:v", "-map", "[a]", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-ar", str(info["sample_rate"]),
           "-movflags", "+faststart", str(saida)]
    print(f"   🎙️  Misturando a narração ({'som original substituído' if prep['modo'] == 'substituir' else 'som original abaixado enquanto a voz fala'})...")
    ok, _, err = run_cmd(cmd, timeout=max(600, int(duracao * 2)))
    if not ok or not saida.is_file() or saida.stat().st_size < 1024:
        print(f"   ❌ Narração: o ffmpeg não conseguiu misturar as vozes: {err[-400:]}")
        _apagar_arquivos([saida])
        return False
    os.replace(saida, video_path)
    return True


def info_da_narracao(prep):
    """O que vai para o .json do vídeo: o modo do áudio e onde cada voz ficou (no tempo do vídeo aparado)."""
    if not prep or not prep["vozes"]:
        return None
    return {"audio_original": prep["modo"],
            "blocos": [{"texto": v["texto"], "inicio": v["inicio"], "fim": v["fim"], **({"cta": True} if v.get("cta") else {})}
                       for v in prep["vozes"]]}


def _log_narracao(opts):
    if opts.get("narracoes"):
        modo = "substitui o som original" if opts.get("audio_original") == "substituir" else "som original abaixa enquanto a voz fala"
        print(f"   Narração: {len(opts['narracoes'])} bloco(s), {modo}")
    if opts.get("cta") and opts.get("cta_modo") == "ponto":
        print(f"   Chamada final: por cima do vídeo, em {opts['cta_inicio']:.1f}s do bruto")


def render_edit(name):
    """Renderiza de novo um corte a partir do BRUTO, com as opções de _edicoes/NOME.json. True se deu certo.

    Só troca o arquivo visível (cortes_prontos/NOME.mp4) quando o resultado completo está pronto: se algo falhar,
    o corte continua como estava.
    """
    global CUSTOM_LAYOUT, STREAMER_NOME, FIT_SUBTITLE_BELOW_VIDEO, ESPELHAR, FADE_FINAL
    name = Path(str(name)).name
    if not name.lower().endswith(".mp4") or name.startswith((".", "_")):
        print(f"❌ Nome de corte inválido: {name!r}")
        return False
    visible = OUTPUT_DIR / name
    raw = OUTPUT_DIR / BRUTOS_DIR_NAME / name
    meta_path = visible.with_suffix(".json")
    opts_path = OUTPUT_DIR / EDICOES_DIR_NAME / f"{visible.stem}.json"
    if not raw.is_file():
        print(f"❌ O corte bruto não foi encontrado ({raw}). Só dá para editar cortes gerados no modo bruto.")
        return False
    try:
        opts = normalize_edit_options(json.loads(opts_path.read_text(encoding="utf-8")))
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        opts, meta = None, None
    if opts is None or not isinstance(meta, dict):
        print("❌ Opções de edição ou metadados inválidos.")
        return False

    print(f"🎬 Renderizando de novo: {name}")
    caixas = f"{len(opts['blocos'])} caixa(s) empilhada(s)" if opts.get("blocos") else "câmera + gameplay (caixas)"
    print(f"   Layout: {caixas if opts['layout'] == 'empilhado' else 'tela inteira'} | "
          f"tarja: {'sim' if opts['tarja'] else 'não'} | legenda: {'sim' if opts['legenda'] else 'não'} | "
          f"resumo: {'sim' if opts['resumo'] else 'não'} | chamada final: {'sim' if opts['cta'] else 'não'} | "
          f"espelhado: {'sim' if opts['espelhar'] else 'não'} | fade no fim: {'sim' if opts['fade'] else 'não'}")
    _log_narracao(opts)
    ESPELHAR = opts["espelhar"]
    FADE_FINAL = opts["fade"]
    load_env_file()
    groq_api_key = get_groq_key()
    ensure_dirs()
    duration = float(meta.get("clip_duration") or 0) or get_video_duration(raw)
    text = str(meta.get("transcricao") or "")
    hook = {"titulo_gancho": meta.get("titulo_gancho", ""), "pergunta_cta": meta.get("pergunta_cta", ""), "nota": meta.get("nota", 0)}
    novo_titulo = opts.get("titulo") or opts.get("pergunta")
    if opts.get("titulo"):
        hook["titulo_gancho"] = opts["titulo"].upper()                  # a tarja usa caixa alta
    if opts.get("pergunta"):
        hook["pergunta_cta"] = opts["pergunta"]
    if novo_titulo:
        print(f"   ✏️  Título da tarja: {hook['titulo_gancho']!r} | pergunta: {hook['pergunta_cta']!r}")
    STREAMER_NOME = meta.get("streamer") or None
    os.environ["CORTES_RESUMO"] = "1" if opts["resumo"] else "0"
    os.environ["CORTES_CTA"] = "1" if opts["cta"] else "0"

    # Linha do tempo: só os trechos mantidos entram. A legenda e o texto do resumo acompanham o que sobrou.
    segs = meta.get("legenda_segmentos") or []
    source = raw
    trimmed = None
    trechos = clamp_trechos(opts["trechos"], get_video_duration(raw) or duration) if opts.get("trechos") else None
    if trechos:
        print(f"   ✂️  Linha do tempo: {len(trechos)} trecho(s) mantido(s) ({sum(b - a for a, b in trechos):.1f}s de {duration:.1f}s)")
        trimmed = TEMP_DIR / f"edicao_{visible.stem}_aparado.mp4"
        if not trim_raw_video(raw, trechos, trimmed):
            print("❌ Falha ao aparar: o corte continua como estava.")
            return False
        source = trimmed
        duration = get_video_duration(trimmed) or sum(b - a for a, b in trechos)
        segs = remap_segments(segs, trechos)
        if segs:
            text = " ".join(s["text"] for s in segs)

    # Narração (roteiro) e chamada no ponto: a voz é gerada antes, porque a legenda dela entra na renderização.
    prep, erro = preparar_narracao(opts, trechos, duration, visible.stem)
    if erro:
        print(f"❌ {erro} O corte continua como estava.")
        _apagar_arquivos([trimmed] if trimmed else [])
        return False
    if prep:
        import narracao
        segs = narracao.mesclar_legendas(segs, prep["segmentos"], prep["janelas"], prep["modo"] == "substituir")
        if prep["modo"] == "substituir":                                   # o resumo conta o que a narração diz
            text = " ".join(v["texto"] for v in prep["vozes"] if not v.get("cta")) or text

    ass_path = None
    if opts["legenda"]:
        ass_path = TEMP_DIR / f"edicao_{visible.stem}_subs.ass"
        if not segs or not create_karaoke_ass_subtitle(segs, 0.0, duration, duration, ass_path):
            print("   ⚠️  Sem legenda disponível para este corte; renderizando sem ela.")
            ass_path = None

    if opts["layout"] == "empilhado":
        if opts.get("blocos"):
            CUSTOM_LAYOUT = {"nome": "edição do corte", "slug": "edicao", "blocos": opts["blocos"], "tarja": opts["tarja"]}
        else:
            CUSTOM_LAYOUT = {"nome": "edição do corte", "slug": "edicao", "cam": opts["cam"], "game": opts["game"],
                             "cam_altura": opts["cam_altura"], "ordem": opts["ordem"], "tarja": opts["tarja"]}
        os.environ["CORTES_LAYOUT"] = "custom"
    else:
        CUSTOM_LAYOUT = None
        os.environ["CORTES_LAYOUT"] = "fit"
        FIT_SUBTITLE_BELOW_VIDEO = True

    tmp_out = TEMP_DIR / f"edicao_{visible.stem}.mp4"
    ok = process_clipflow_layout(input_path=source, output_path=tmp_out, webcam_pos=None, ass_path=ass_path,
                                 hook_data=hook if opts["tarja"] else None, clip_duration=duration,
                                 groq_api_key=groq_api_key, clip_text=text, audio_mode="original")
    if trimmed is not None:
        try:
            trimmed.unlink()
        except OSError:
            pass
    if not ok or not tmp_out.exists():
        print("❌ Falha ao renderizar: o corte continua como estava.")
        _apagar_arquivos(prep["arquivos"] if prep else [])
        return False
    if prep:
        narrou = aplicar_narracao(tmp_out, prep, FADE_CORTE_S if opts["fade"] else None)
        _apagar_arquivos(prep["arquivos"])
        if not narrou:
            _apagar_arquivos([tmp_out])
            print("❌ Falha ao colocar a narração: o corte continua como estava.")
            return False
    intro_info = add_summary_intro(tmp_out, text, groq_api_key, STREAMER_NOME)
    if opts.get("cta_modo") == "ponto":                                  # a chamada já foi falada por cima do vídeo
        cta_info = prep["cta"] if prep else None
        if cta_info is None:
            print(f"   ⚠️  O corte saiu SEM a chamada final: {(prep or {}).get('cta_motivo') or 'a voz não saiu'}")
    else:
        cta_info = add_cta_outro(tmp_out, fade=opts["fade"])
    FADE_FINAL = True                                                    # o resto da execução volta ao padrão
    try:
        os.replace(str(tmp_out), str(visible))
    except OSError as e:
        print(f"❌ Não foi possível trocar o corte: {e}")
        return False
    if novo_titulo:                                                      # o card passa a mostrar o texto escolhido
        meta.setdefault("titulo_original", {"titulo_gancho": meta.get("titulo_gancho", ""), "pergunta_cta": meta.get("pergunta_cta", ""),
                                            "fonte_titulo": meta.get("fonte_titulo")})
        meta.update({"titulo_gancho": hook["titulo_gancho"], "pergunta_cta": hook["pergunta_cta"], "fonte_titulo": "manual"})
    meta.update({
        "bruto": False, "layout": LAYOUT_APLICADO, "camera_ampliacao": CAM_AMPLIACAO,
        "layout_salvo": None, "resumo_intro": intro_info, "cta_final": cta_info,
        "trechos_mantidos": trechos, "narracao": info_da_narracao(prep),
        "duracao_final_s": round(duration + (intro_info["duracao_s"] if intro_info else 0)
                                 + (cta_info["duracao_s"] if cta_info else 0), 2),
        "edicao": {"estado": "renderizado", "opcoes": opts, "em": datetime.now().isoformat()},
    })
    _manter_descricao(meta_path, meta)
    try:
        meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError as e:
        print(f"   ⚠️  Erro ao salvar JSON: {e}")
    for pendente in (ass_path, ):
        if pendente:
            try:
                Path(pendente).unlink()
            except OSError:
                pass
    print(f"✅ Corte renderizado: {visible}")
    return True


def run_ffmpeg_progress(cmd, total_s, rotulo="Renderizando", stall_s=300, passo=5):
    """Roda o ffmpeg mostrando o andamento (a cada `passo` %) e só desiste se ele ficar PARADO por `stall_s` segundos.

    Sem limite fixo de tempo: um vídeo de 12 minutos demora o quanto precisar, desde que continue andando.
    `cmd[0]` é o ffmpeg. Devolve (ok, texto_do_erro).
    """
    import threading
    from collections import deque
    completo = [cmd[0], "-progress", "pipe:1", "-nostats", *cmd[1:]]
    try:
        proc = subprocess.Popen(completo, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                text=True, encoding="utf-8", errors="replace")
    except OSError as e:
        return False, str(e)
    estado = {"ultimo": time.monotonic(), "pct": -float(passo)}
    erros = deque(maxlen=40)
    total_s = max(float(total_s or 0), 0.001)

    def mm_ss(seg):
        return f"{int(seg // 60)}:{int(seg % 60):02d}"

    def ler_saida():
        for linha in proc.stdout:
            estado["ultimo"] = time.monotonic()
            chave, _, valor = linha.strip().partition("=")
            if chave not in ("out_time_us", "out_time_ms"):          # os dois vêm em microssegundos
                continue
            try:
                seg = int(valor) / 1_000_000
            except ValueError:
                continue                                              # "N/A" no começo
            pct = min(100.0, max(0.0, seg / total_s * 100))
            if pct >= estado["pct"] + passo or (pct >= 100 and estado["pct"] < 100):
                estado["pct"] = pct
                print(f"   ⏳ {rotulo}: {pct:.0f}% ({mm_ss(min(seg, total_s))} de {mm_ss(total_s)})", flush=True)

    def ler_erros():
        for linha in proc.stderr:
            erros.append(linha.rstrip())

    fios = [threading.Thread(target=ler_saida, daemon=True), threading.Thread(target=ler_erros, daemon=True)]
    for fio in fios:
        fio.start()
    travou = False
    while True:
        try:
            proc.wait(timeout=1)
            break
        except subprocess.TimeoutExpired:
            if time.monotonic() - estado["ultimo"] > stall_s:
                travou = True
                proc.kill()
                proc.wait()
                break
    for fio in fios:
        fio.join(timeout=5)
    if travou:
        return False, f"o ffmpeg ficou {stall_s}s sem andar e foi interrompido"
    return proc.returncode == 0, "\n".join(erros)


def suggest_long_titles(momentos, current_title, api_key, count=SUGESTOES_TITULOS):
    """Títulos para o vídeo longo (estilo YouTube), escritos SÓ com os títulos e motivos reais dos momentos. [] se falhar."""
    linhas = []
    for m in momentos or []:
        titulo = str(m.get("titulo") or "").strip()
        if titulo:
            linhas.append(f"{m.get('n') or len(linhas) + 1}. {titulo}" + (f" ({m['motivo']})" if m.get("motivo") else ""))
    if not linhas or not api_key:
        return []
    atual = f'Título atual (NÃO repita nem copie): "{current_title}"\n\n' if current_title else ""
    prompt = (
        "Você é um especialista em títulos para vídeos de MELHORES MOMENTOS de lives/gameplay no YouTube. Abaixo estão os "
        f"momentos do vídeo, já resumidos. Escreva {count} títulos DIFERENTES entre si (curiosidade, humor, reação, "
        "desafio, resultado), com no máximo 70 caracteres cada, em português do Brasil.\n\n"
        f"{atual}MOMENTOS:\n" + "\n".join(linhas[:40]) + "\n\n"
        "Responda APENAS com JSON válido, uma lista: "
        '[{"titulo": "TÍTULO DO VÍDEO"}]\n\n'
        "Regras:\n"
        "- Baseie-se SOMENTE nos momentos listados. NÃO invente fatos, nomes, jogos nem acontecimentos.\n"
        "- Sem emojis, hashtags nem aspas; não prometa o que os momentos não mostram."
    )
    answer = groq_chat_with_fallback([{"role": "user", "content": prompt}], api_key, get_text_models_to_try,
                                     max_tokens=700, temperature=0.9)
    data = extract_json(answer) if answer else None
    if not isinstance(data, list):
        return []
    out, vistos = [], {(current_title or "").strip().lower()}
    for item in data:
        titulo = item.get("titulo") if isinstance(item, dict) else None
        if not isinstance(titulo, str):
            continue
        titulo = re.sub(r"[^\w\s.,!?:;'\-%/()À-ÿ]", " ", titulo)
        titulo = " ".join(titulo.split())[:70].strip(" .")
        if not titulo or titulo.lower() in vistos:
            continue
        vistos.add(titulo.lower())
        out.append({"titulo": titulo, "pergunta": ""})
        if len(out) >= count:
            break
    return out


def render_edit_longo(name):
    """Renderiza de novo um vídeo longo (horizontal) a partir do BRUTO, com as opções de videos_longos/_edicoes/NOME.json.

    O bruto nunca é alterado e o arquivo visível (videos_longos/NOME.mp4) só é trocado com o resultado completo.
    """
    import longos
    import narracao
    global STREAMER_NOME
    name = Path(str(name)).name
    if not name.lower().endswith(".mp4") or name.startswith((".", "_")):
        print(f"❌ Nome de vídeo inválido: {name!r}")
        return False
    pasta = Path(longos.PASTA)
    visible = pasta / name
    raw = pasta / longos.PASTA_BRUTOS / name
    meta_path = visible.with_suffix(".json")
    opts_path = pasta / EDICOES_DIR_NAME / f"{visible.stem}.json"
    if not raw.is_file():
        print(f"❌ O vídeo bruto não foi encontrado ({raw}).")
        return False
    try:
        dados = json.loads(opts_path.read_text(encoding="utf-8"))
        opts = longos.normalizar_opcoes(dados, normalize_trechos)
        extra = narracao.normalizar(dados) if opts is not None else None   # roteiro narrado e chamada num ponto
        if extra is None:
            opts = None
        else:
            opts.update(extra)
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        opts, meta = None, None
    if opts is None or not isinstance(meta, dict) or meta.get("origem") != "longo":
        print("❌ Opções de edição ou metadados inválidos.")
        return False
    sim = lambda v: "sim" if v else "não"
    print(f"🎞️  Renderizando o vídeo longo de novo: {name}")
    print(f"   Formato: horizontal 1920x1080 | legenda: {sim(opts['legenda'])} | títulos dos momentos: {sim(opts['capitulos'])} | "
          f"resumo: {sim(opts['resumo'])} | chamada final: {sim(opts['cta'])} | espelhado: {sim(opts['espelhar'])} | recorte: {sim(opts.get('recorte'))} | "
          f"fade no fim: {sim(opts['fade'])}")
    _log_narracao(opts)
    load_env_file()
    groq_api_key = get_groq_key()
    TEMP_DIR.mkdir(parents=True, exist_ok=True)
    STREAMER_NOME = meta.get("streamer") or None
    stem = re.sub(r"[^A-Za-z0-9_-]+", "_", visible.stem)[:60]

    real = get_video_duration(raw) or float(meta.get("clip_duration") or 0)
    if real <= 0:
        print("❌ Não consegui ler a duração do vídeo bruto.")
        return False
    segs = meta.get("legenda_segmentos") or []
    source, trimmed, duration = raw, None, real
    trechos = clamp_trechos(opts.get("trechos"), real) if opts.get("trechos") else None
    temporarios = []
    try:
        if trechos:
            total = sum(b - a for a, b in trechos)
            print(f"   ✂️  Linha do tempo: {len(trechos)} trecho(s) mantido(s) ({total:.1f}s de {real:.1f}s)")
            trimmed = TEMP_DIR / f"longo_{stem}_aparado.mp4"
            temporarios.append(trimmed)
            ok, erro = run_ffmpeg_progress(longos.comando_aparar(FFMPEG.as_posix(), raw, trechos, trimmed), total, "Aparando")
            if not ok or not trimmed.is_file() or trimmed.stat().st_size < 1024:
                print(f"❌ Falha ao aparar o vídeo: o vídeo longo continua como estava. {erro[-300:]}")
                return False
            source, duration = trimmed, get_video_duration(trimmed) or total
            segs = remap_segments(segs, trechos)

        prep, erro = preparar_narracao(opts, trechos, duration, stem)     # a voz vem antes: a legenda dela entra no vídeo
        if erro:
            print(f"❌ {erro} O vídeo longo continua como estava.")
            return False
        if prep:
            temporarios.extend(prep["arquivos"])

        caps = longos.capitulos(meta.get("momentos"), trechos, duration)
        ass_path = None
        if opts["legenda"] or opts["capitulos"]:
            falas = filter_portuguese_segments(segs) if opts["legenda"] and segs else []
            if prep and opts["legenda"]:
                falas = narracao.mesclar_legendas(falas, prep["segmentos"], prep["janelas"], prep["modo"] == "substituir")
            texto_ass = longos.montar_ass(falas, duration, caps if opts["capitulos"] else [], censor_profanity)
            if texto_ass:
                ass_path = TEMP_DIR / f"longo_{stem}.ass"
                temporarios.append(ass_path)
                ass_path.write_text(texto_ass, encoding="utf-8")
            else:
                print("   ⚠️  Sem fala nem títulos de momento disponíveis: renderizando sem legenda.")

        tmp_out = TEMP_DIR / f"longo_{stem}.mp4"
        temporarios.append(tmp_out)
        origem = get_video_dimensions(source) if opts.get("recorte") else None
        comando = longos.comando_final(FFMPEG.as_posix(), source, ass_path, duration, tmp_out, espelhar=opts["espelhar"], fade=opts["fade"],
                                       recorte=opts.get("recorte"), origem=origem if origem and all(origem) else None)
        ok, erro = run_ffmpeg_progress(comando, duration, "Renderizando")
        if not ok or not tmp_out.is_file() or tmp_out.stat().st_size < 1024:
            print(f"❌ Falha ao renderizar: o vídeo longo continua como estava. {erro[-400:]}")
            return False
        if prep and not aplicar_narracao(tmp_out, prep, longos.edicao.FADE_FINAL_S if opts["fade"] else None):
            print("❌ Falha ao colocar a narração: o vídeo longo continua como estava.")
            return False

        resumo_info = cta_info = None
        resumo_motivo = cta_motivo = None
        if opts["resumo"]:
            texto = longos.texto_para_resumo(caps, segs, duration, tema=meta.get("tema"))
            resumo_info = add_summary_intro(tmp_out, texto, groq_api_key, STREAMER_NOME, formato="longo")
            resumo_motivo = None if resumo_info else EXTRAS_MOTIVO.get("resumo")
        if opts["cta"] and opts.get("cta_modo") == "ponto":              # a chamada já foi falada por cima do vídeo
            cta_info = prep["cta"] if prep else None
            cta_motivo = None if cta_info else ((prep or {}).get("cta_motivo") or "a voz não saiu")
        elif opts["cta"]:
            cta_info = add_cta_outro(tmp_out, formato="longo", fade=opts["fade"])
            cta_motivo = None if cta_info else EXTRAS_MOTIVO.get("cta")
        for etiqueta, info, motivo in (("resumo", resumo_info, resumo_motivo), ("chamada final", cta_info, cta_motivo)):
            if motivo:
                print(f"   ⚠️  O vídeo saiu SEM {etiqueta}: {motivo}")

        try:
            os.replace(str(tmp_out), str(visible))
        except OSError as e:
            print(f"❌ Não foi possível trocar o vídeo: {e}")
            return False
        if opts.get("titulo"):
            meta.setdefault("titulo_original", meta.get("titulo"))
            meta["titulo"] = opts["titulo"]
        final_s = get_video_duration(visible) or (duration + (resumo_info["duracao_s"] if resumo_info else 0)
                                                  + (cta_info["duracao_s"] if cta_info else 0))
        meta.update({
            "bruto": False, "trechos_mantidos": trechos,
            "capitulos": caps if opts["capitulos"] else [],
            "resumo_intro": resumo_info, "resumo_motivo": resumo_motivo, "cta_final": cta_info, "cta_motivo": cta_motivo,
            "narracao": info_da_narracao(prep),
            "duracao_final_s": round(final_s, 2),
            "edicao": {"estado": "renderizado", "opcoes": opts, "em": datetime.now().isoformat()},
        })
        _manter_descricao(meta_path, meta)
        try:
            tmp_meta = meta_path.with_name(meta_path.name + ".tmp")
            tmp_meta.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(str(tmp_meta), str(meta_path))
        except OSError as e:
            print(f"   ⚠️  Erro ao salvar JSON: {e}")
        print(f"✅ Vídeo longo renderizado: {visible} ({final_s / 60:.1f} min)")
        return True
    finally:
        for arquivo in temporarios:
            try:
                Path(arquivo).unlink()
            except OSError:
                pass


def cut_and_export_gameplay(video_path, clip, segments, output_path, clip_num, webcam_pos, groq_api_key=None):
    """Corta vídeo no modo Gameplay/Streamer (layout cam por padrão; fit e clipflow disponíveis), 1080x1920."""
    global LAYOUT_APLICADO
    LAYOUT_APLICADO = None
    webcam_name = "Sem webcam (gameplay only)" if webcam_pos is None else webcam_pos.get('name', 'Posição personalizada')
    print(f"\n🎬 Processando corte GAMEPLAY {clip_num}: {clip['start']:.1f}s - {clip['end']:.1f}s ({clip['duration']:.1f}s)")
    print(f"   Webcam: {webcam_name}")
    if webcam_pos and 'x' in webcam_pos:
        print(f"   Coordenadas: x={webcam_pos['x']:.3f}, y={webcam_pos['y']:.3f}, w={webcam_pos['w']:.3f}, h={webcam_pos['h']:.3f}")

    # O texto do corte é SEMPRE a fala real do intervalo (nunca um texto escrito pela IA).
    clip_words, clip_wps = None, None
    if segments:
        real_text, clip_words, clip_wps = real_text_for_range(segments, clip['start'], clip['end'])
        if not clip.get('sem_checagem_fala') and not has_enough_speech(clip_words, clip_wps):
            print(f"   ⏭️  Corte descartado: fala insuficiente neste trecho "
                  f"({clip_words} palavras, {clip_wps:.2f}/s; mínimo {GAMEPLAY_MIN_CLIP_WORDS} palavras e "
                  f"{GAMEPLAY_MIN_WORDS_PER_SECOND}/s). Sem fala, a legenda e o título não fariam sentido.")
            return False
        clip['text'] = real_text

    clip_start = clip['start']
    clip_duration = clip['duration']
    temp_segment_path = TEMP_DIR / f"segment_gameplay_{clip_num}_{int(clip_start)}s_{int(clip_duration)}s.mp4"

    if not extract_video_segment(video_path, clip_start, clip_duration, temp_segment_path):
        print(f"   ⚠️  Falha no pré-corte, tentando usar vídeo original (pode causar timeout)...")
        input_video_path = video_path
        use_temp_segment = False
    else:
        input_video_path = temp_segment_path
        use_temp_segment = True

    ass_path = TEMP_DIR / f"gameplay_clip_{clip_num}_subs.ass"
    if gameplay_bruto_enabled():
        ass_path = None                         # corte bruto: a legenda só entra na edição
    elif not create_karaoke_ass_subtitle(segments, clip['start'], clip['end'], clip['duration'], ass_path):
        print("   ⚠️  Falha ao criar legendas karaokê, exportando sem...")
        ass_path = None

    clip_text = clip.get('text', '')
    hook_source = "ia_trecho_real"
    if clip.get('hook_data'):
        hook_data = clip['hook_data']
        print(f"   🏷️  Título da IA (baseado só na fala real do trecho): '{hook_data['titulo_gancho']}'")
    elif groq_api_key:
        print("   🤖 Gerando gancho viral e CTA com IA (a partir da fala real do trecho)...")
        hook_data = generate_hook_and_question(clip_text, clip['duration'], groq_api_key)
        hook_source = "ia_texto_real"
    else:
        print("   ⚠️  Sem GROQ_API_KEY, usando gancho padrão")
        hook_data = {
            "titulo_gancho": "MOMENTO INCRÍVEL NA LIVE",
            "pergunta_cta": "O QUE VOCÊ ACHOU?",
            "nota": 75
        }
        hook_source = "padrao"

    if gameplay_bruto_enabled():
        return export_raw_gameplay(clip, segments, output_path, temp_segment_path if use_temp_segment else None,
                                   hook_data, hook_source, clip_text, clip_words, clip_wps)

    success = process_clipflow_layout(
        input_path=input_video_path,
        output_path=output_path,
        webcam_pos=webcam_pos,
        ass_path=ass_path,
        hook_data=hook_data,
        clip_duration=clip['duration'],
        groq_api_key=groq_api_key,
        clip_text=clip_text,
        audio_mode="original"
    )

    if use_temp_segment and temp_segment_path.exists():
        try:
            temp_segment_path.unlink()
        except:
            pass

    if not success:
        print(f"   ❌ Falha no layout ClipFlow, tentando fallback simplificado...")
        return cut_simple_gameplay(video_path, clip, ass_path, output_path, clip_num, webcam_pos)

    # Resumo narrado no início (vídeo parado + voz). Se falhar por qualquer motivo, o corte fica como está.
    intro_info = add_summary_intro(output_path, clip_text, groq_api_key, STREAMER_NOME)
    # Chamada final narrada (like, compartilhar, inscrever-se) no fim do corte; mesma regra: falhou, fica como está.
    cta_info = add_cta_outro(output_path)
    EXTRAS_RELATORIO.append({
        "corte": clip_num,
        "resumo": intro_info is not None, "resumo_ligado": summary_intro_enabled(),
        "motivo_resumo": EXTRAS_MOTIVO.get("resumo"),
        "cta": cta_info is not None, "cta_ligado": cta_outro_enabled(),
        "motivo_cta": EXTRAS_MOTIVO.get("cta"),
    })

    json_path = output_path.with_suffix('.json')
    metadata = {
        "titulo_gancho": hook_data.get("titulo_gancho", ""),
        "pergunta_cta": hook_data.get("pergunta_cta", ""),
        "nota": hook_data.get("nota", 0),
        "transcricao": clip_text,
        "transcricao_fonte": "transcrição real do intervalo do corte",
        "video_id": HISTORICO.video_key if HISTORICO else None,
        "video_url": HISTORICO.video_url if HISTORICO else None,
        "palavras": clip_words,
        "palavras_por_segundo": round(clip_wps, 2) if clip_wps is not None else None,
        "fonte_titulo": hook_source,
        "score_selecao": clip.get('score'),
        "motivo_selecao": clip.get('reason'),
        "fonte_selecao": clip.get('fonte'),
        "faixa_do_video": clip.get('band'),
        "score_fala": clip.get('score_fala'),
        "visao": clip.get('visao'),
        "clip_start": clip['start'],
        "clip_end": clip['end'],
        "clip_duration": clip['duration'],
        "webcam_position": webcam_pos,
        "layout": LAYOUT_APLICADO,
        "layout_salvo": CUSTOM_LAYOUT.get("nome") if (CUSTOM_LAYOUT and LAYOUT_APLICADO == "custom") else None,
        "camera_ampliacao": CAM_AMPLIACAO,
        "streamer": STREAMER_NOME,
        "resumo_intro": intro_info,
        "cta_final": cta_info,
        "duracao_final_s": round(clip['duration'] + (intro_info["duracao_s"] if intro_info else 0)
                                 + (cta_info["duracao_s"] if cta_info else 0), 2),
        "timestamp": datetime.now().isoformat()
    }
    try:
        with open(json_path, 'w', encoding='utf-8') as f:
            json.dump(metadata, f, ensure_ascii=False, indent=2)
        print(f"   📄 Metadados salvos: {json_path.name}")
    except Exception as e:
        print(f"   ⚠️  Erro ao salvar JSON: {e}")

    print(f"✅ Corte ClipFlow salvo: {output_path}")
    return True


def cut_simple_gameplay(video_path, clip, ass_path, output_path, clip_num, webcam_pos):
    """Versão simplificada do modo gameplay - fallback que SEMPRE gera vertical 1080x1920."""
    if uses_fit_family():
        print("🔄 Tentando versão simplificada (layout fit)...")
        return fit_fallback(video_path, clip['start'], clip['duration'], output_path, ass_path)
    print(f"🔄 Tentando versão simplificada (gameplay - fallback vertical 1080x1920)...")

    ffmpeg_cmd = FFMPEG.as_posix()

    if webcam_pos is None:
        filter_complex = (
            f"[0:v]setpts=PTS-STARTPTS,crop=ih*9/16:ih:(iw-ih*9/16)/2:0,"
            f"scale={VERTICAL_WIDTH}:{CLIPFLOW_WEBAM_HEIGHT}:force_original_aspect_ratio=increase,"
            f"crop={VERTICAL_WIDTH}:{CLIPFLOW_WEBAM_HEIGHT}[top];"
            f"[0:v]setpts=PTS-STARTPTS,crop=ih*9/16:ih:(iw-ih*9/16)/2:0,"
            f"scale={VERTICAL_WIDTH}:{CLIPFLOW_GAMEPLAY_HEIGHT}:force_original_aspect_ratio=increase,"
            f"crop={VERTICAL_WIDTH}:{CLIPFLOW_GAMEPLAY_HEIGHT}[base]"
        )
    else:
        wc_x = f"iw*{webcam_pos['x']:.6f}"
        wc_y = f"ih*{webcam_pos['y']:.6f}"
        wc_w = f"iw*{webcam_pos['w']:.6f}"
        wc_h = f"ih*{webcam_pos['h']:.6f}"

        filter_complex = (
            f"[0:v]setpts=PTS-STARTPTS,crop={wc_w}:{wc_h}:{wc_x}:{wc_y},"
            f"scale={VERTICAL_WIDTH}:{CLIPFLOW_WEBAM_HEIGHT}:force_original_aspect_ratio=increase,"
            f"crop={VERTICAL_WIDTH}:{CLIPFLOW_WEBAM_HEIGHT}[top];"
            f"[0:v]setpts=PTS-STARTPTS,crop=ih*9/16:ih:(iw-ih*9/16)/2:0,"
            f"scale={VERTICAL_WIDTH}:{CLIPFLOW_GAMEPLAY_HEIGHT}:force_original_aspect_ratio=increase,"
            f"crop={VERTICAL_WIDTH}:{CLIPFLOW_GAMEPLAY_HEIGHT}[base]"
        )

    if ass_path and ass_path.exists():
        ass_path_escaped = ass_path.as_posix().replace(":", "\\:")
        filter_complex += f";[base]subtitles='{ass_path_escaped}'[base_sub]"
        base_label = "[base_sub]"
    else:
        base_label = "[base]"

    filter_complex += f";color=c=#D91E18:s={VERTICAL_WIDTH}x{CLIPFLOW_HOOK_BAR_HEIGHT}[hook_bar]"
    filter_complex += f";[top][hook_bar]{base_label}vstack=inputs=3[vout]"

    fade_start = max(0, clip['duration'] - 1.5)
    filter_complex += f";[vout]fade=t=out:st={fade_start:.2f}:d=1.5[vout_fade]"
    map_v = "[vout_fade]"

    af = f"asetpts=PTS-STARTPTS,loudnorm=I=-16:TP=-1.5:LRA=11:print_format=summary,afade=t=out:st={fade_start:.2f}:d=1.5"

    cmd = [
        ffmpeg_cmd, "-y",
        "-hide_banner", "-loglevel", "error",
        "-fflags", "+genpts",
        "-ss", str(clip['start']),
        "-t", str(clip['duration']),
        "-i", str(video_path),
        "-filter_complex", filter_complex,
        "-map", map_v,
        "-map", "0:a?",
        "-af", af,
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "22",
        "-c:a", "aac", "-b:a", "128k",
        "-fps_mode", "cfr",
        "-movflags", "+faststart",
        str(output_path)
    ]

    ok, _, err = run_cmd(cmd, timeout=600)
    if ok:
        print(f"✅ Corte salvo (fallback vertical 1080x1920): {output_path}")
        return True
    else:
        print(f"❌ Falha total no fallback: {err[:500]}")
        return False


def create_ass_subtitle_gameplay(segments, clip_start, clip_end, output_path):
    """Cria arquivo ASS para modo gameplay."""
    if not segments:
        return False

    segments = filter_portuguese_segments(segments)
    if not segments:
        print("   ⚠️  Nenhum segmento em português válido após filtro")
        return False

    clip_segments = []
    for seg in segments:
        if seg['end'] <= clip_start:
            continue
        if seg['start'] >= clip_end:
            break
        adj_start = max(0, seg['start'] - clip_start)
        adj_end = min(clip_end - clip_start, seg['end'] - clip_start)
        if adj_end > adj_start and seg['text'].strip():
            clip_segments.append({
                'start': adj_start,
                'end': adj_end,
                'text': seg['text'].strip()
            })

    if not clip_segments:
        return False

    WORDS_PER_CHUNK = GAMEPLAY_SUBTITLE_WORDS_PER_CHUNK
    chunks = []

    for seg in clip_segments:
        words = seg['text'].split()
        if not words:
            continue
        seg_duration = seg['end'] - seg['start']
        word_duration = seg_duration / len(words) if words else 0

        for i in range(0, len(words), WORDS_PER_CHUNK):
            chunk_words = words[i:i + WORDS_PER_CHUNK]
            chunk_start = seg['start'] + i * word_duration
            chunk_end = min(seg['start'] + (i + len(chunk_words)) * word_duration, seg['end'])
            chunks.append({
                'start': chunk_start,
                'end': chunk_end,
                'text': ' '.join(chunk_words)
            })

    if not chunks:
        return False

    for i in range(len(chunks) - 1):
        if chunks[i]['end'] > chunks[i + 1]['start']:
            chunks[i]['end'] = chunks[i + 1]['start']

    chunks = [c for c in chunks if c['end'] - c['start'] >= 0.3]

    ass_header = f"""[Script Info]
Title: Cortes Gameplay - Áudio Original
ScriptType: v4.00+
PlayResX: {VERTICAL_WIDTH}
PlayResY: {VERTICAL_HEIGHT}
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,Arial,72,&H00FFFF00,&H0000FFFF,&H00000000,&H80000000,-1,0,0,0,100,100,0,0,1,6,3,5,40,40,1100,1
Style: Highlight,Arial,72,&H0000FF00,&H0000FFFF,&H00000000,&H80000000,-1,0,0,0,100,100,0,0,1,6,3,5,40,40,1100,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""

    def format_ass_time(seconds):
        hours = int(seconds // 3600)
        minutes = int((seconds % 3600) // 60)
        secs = seconds % 60
        centiseconds = int((secs - int(secs)) * 100)
        return f"{hours}:{minutes:02d}:{int(secs):02d}.{centiseconds:02d}"

    events = []
    for chunk in chunks:
        start_str = format_ass_time(chunk['start'])
        end_str = format_ass_time(chunk['end'])
        text = chunk['text'].strip()
        events.append(f"Dialogue: 0,{start_str},{end_str},Default,,0,0,0,,{text}")

    ass_content = ass_header + "\n".join(events)

    with open(output_path, 'w', encoding='utf-8') as f:
        f.write(ass_content)

    return True


def get_video_duration(video_path):
    """Obtém duração do vídeo via ffmpeg."""
    _, out, err = run_cmd([FFMPEG.as_posix(), "-i", str(video_path)])
    match = re.search(r'Duration: (\d+):(\d+):(\d+\.\d+)', f"{out}\n{err}")
    if match:
        h, m, s = match.groups()
        return int(h) * 3600 + int(m) * 60 + float(s)
    return 0


def show_interactive_menu():
    """Exibe menu interativo e retorna (url, audio_mode, repair_path) ou None para sair."""
    while True:
        print("\n" + "=" * 60)
        print("✂️  GERADOR DE CORTES VIRAIS - TikTok / YouTube Shorts")
        print("=" * 60)
        print("Layout: ClipFlow 3 camadas (Webcam 730px + Hook Bar 180px + Gameplay 1010px = 1080x1920)")
        print()
        print("[1] Gerar cortes com áudio original (legendas YouTube sincronizadas)")
        print("[2] Reparar/Reprocessar clipe existente (corrigir sincronia + layout ClipFlow)")
        print("[3] Gerar cortes com narração IA (edge-tts, voz pt-BR-AntonioNeural)")
        print("[4] Modo Gameplay / Streamer (Tela Dividida + Áudio Original)")
        print("[5] Sair")
        print()
        choice = input("Escolha uma opção [1-5]: ").strip()

        if choice == "1":
            url = input("Cole a URL do vídeo do YouTube: ").strip()
            if url:
                return url, "original", None
        elif choice == "2":
            clip_path = input("Caminho do clipe (ex: cortes_prontos/corte_1.mp4): ").strip()
            if clip_path:
                return None, "repair", clip_path
        elif choice == "3":
            url = input("Cole a URL do vídeo do YouTube: ").strip()
            if url:
                return url, "ia", None
        elif choice == "4":
            url = input("Cole a URL do vídeo do YouTube: ").strip()
            if url:
                return url, "gameplay", None
        elif choice == "5":
            return None, "exit", None
        else:
            print("Opção inválida. Tente novamente.")

    return None, "exit", None


def main():
    parser = argparse.ArgumentParser(description="Gerador de cortes virais para TikTok/YouTube Shorts")
    parser.add_argument("url", nargs="?", help="URL do vídeo do YouTube")
    parser.add_argument("--audio", choices=["original", "ia", "gameplay"], default="original",
                        help="Modo de áudio: original (padrão), ia (narração com edge-tts) ou gameplay (tela dividida streamer)")
    parser.add_argument("--webcam", choices=["1", "2", "3", "4", "5", "6", "7"],
                        help="Modo gameplay: posição da webcam (1-7), sem perguntar no terminal")
    parser.add_argument("--camera", metavar="X,Y,LARG,ALT",
                        help="Modo gameplay (layout cam): caixa da câmera do streamer em frações do vídeo (0 a 1), "
                             "ex.: 0.78,0.37,0.21,0.22. Tem prioridade sobre --webcam e a detecção por IA")
    parser.add_argument("--layout-salvo", metavar="NOME",
                        help="Modo gameplay: usa um layout criado no editor da interface (pasta layouts_salvos/)")
    parser.add_argument("--biblioteca", choices=["cortes", "longos"], default="cortes",
                        help="Com --renderizar e --sugerir-titulos: de qual biblioteca é o arquivo (cortes_prontos/ ou videos_longos/)")
    parser.add_argument("--sugerir-titulos", metavar="CORTE.mp4", dest="sugerir_titulos",
                        help="Sugere títulos para um corte pronto (a IA lê a transcrição guardada) e imprime TITULOS_JSON=[...]")
    parser.add_argument("--sugerir-descricoes", metavar="CORTE.mp4", dest="sugerir_descricoes",
                        help="Sugere descrições para um corte ou vídeo longo prontos (a IA lê a transcrição/os momentos guardados) e imprime DESCRICOES_JSON=[...]")
    parser.add_argument("--narracao-audio", choices=["substituir", "abaixar"], default="substituir", dest="narracao_audio",
                        help="Modo Narração por IA: o som original sai (substituir, padrão) ou fica baixo enquanto a voz fala (abaixar)")
    parser.add_argument("--sugerir-roteiro", metavar="CORTE.mp4", dest="sugerir_roteiro",
                        help="Sugere um roteiro de narração para um corte ou vídeo longo (a IA lê a fala/os momentos) e imprime ROTEIRO_JSON=[...]")
    parser.add_argument("--preparar-tarja", metavar="ARTE.mp4", dest="preparar_tarja",
                        help="Prepara o vídeo da tarja animada (recorta a arte, 1080x326, sem som) e salva em assets/tarja_animada.mp4")
    parser.add_argument("--renderizar", metavar="CORTE.mp4",
                        help="Renderiza de novo um corte bruto com as opções salvas em cortes_prontos/_edicoes/ (usado pelo menu Editar da interface)")
    parser.add_argument("--cortes", type=int, metavar="N",
                        help="Modo gameplay: quantidade de cortes (1-10), sem perguntar no terminal")
    parser.add_argument("--video-longo", type=int, metavar="MIN", dest="video_longo",
                        help="Modo gameplay: além dos cortes, monta um vídeo longo horizontal (1920x1080) com os melhores "
                             "momentos do vídeo, de 4 a 12 minutos (salvo em videos_longos/). Com --cortes 0 gera só o longo")
    parser.add_argument("--segundo-link", metavar="URL", dest="segundo_link",
                        help="Com --video-longo: segundo vídeo (de OUTRO streamer); os melhores momentos dos dois se intercalam "
                             "no vídeo longo. Os cortes curtos continuam saindo só do primeiro vídeo")
    parser.add_argument("--streamer2", metavar="NOME",
                        help="Com --segundo-link: nome do segundo streamer (padrão: nome do canal do segundo vídeo)")
    parser.add_argument("--longo-da-live", metavar="PLATAFORMA:CANAL", dest="longo_da_live",
                        help="Monta um vídeo longo (com --video-longo MIN) juntando os melhores cortes que o monitor de lives já fez desse canal")
    parser.add_argument("--recriar", action="store_true",
                        help="Recria o vídeo do link com a narração da IA (com --video-longo MIN). SÓ de canais ATIVOS na lista de autorizados")
    parser.add_argument("--verificar-video", action="store_true", dest="verificar_video",
                        help="Diz (em JSON) se o vídeo do link é de um canal autorizado; usado pela interface")
    parser.add_argument("--live-horas", type=int, metavar="H", dest="live_horas",
                        help="Com --longo-da-live: só os cortes detectados nas últimas H horas (padrão: todos)")
    parser.add_argument("--repetir", action="store_true",
                        help="Permite repetir trechos que já viraram corte em execuções anteriores deste vídeo")
    parser.add_argument("--importar-existentes", action="store_true",
                        help="Marca como já usados os cortes que estão em cortes_prontos/ (use só se todos vieram deste vídeo)")
    parser.add_argument("--sem-resumo", action="store_true",
                        help="Desliga o resumo narrado no início do corte (vem ligado por padrão no modo gameplay)")
    parser.add_argument("--sem-cta", action="store_true",
                        help="Desliga a chamada final narrada (like, compartilhar, inscrever-se); vem ligada no modo gameplay")
    parser.add_argument("--streamer", metavar="NOME",
                        help="Nome do streamer, usado no resumo narrado (padrão: nome do canal, se não for um canal de cortes)")
    parser.add_argument("--repair", metavar="CLIP_PATH", help="Reparar/Reprocessar clipe existente: corrige sincronia A/V e aplica layout ClipFlow 3 camadas")
    args = parser.parse_args()
    if args.video_longo is not None:
        from longos import DURACAO_MAX_MIN, DURACAO_MIN_MIN, duracao_valida
        if not duracao_valida(args.video_longo):
            print(f"❌ --video-longo deve ser um número de minutos de {DURACAO_MIN_MIN} a {DURACAO_MAX_MIN}.")
            sys.exit(1)
        if args.audio != "gameplay" and not args.longo_da_live and not args.recriar:
            print("⚠️  --video-longo só vale no modo gameplay: ignorado.")
            args.video_longo = None
    if args.segundo_link:
        args.segundo_link = args.segundo_link.strip()
        if args.video_longo is None:
            print("⚠️  --segundo-link só vale com --video-longo (modo gameplay): ignorado.")
            args.segundo_link = None
        elif not re.match(r"^https?://\S+$", args.segundo_link, re.I):
            print(f"❌ --segundo-link inválido: {args.segundo_link!r} (use um link que comece com http:// ou https://).")
            sys.exit(1)
        elif args.url and video_key_from_url(clean_youtube_url(args.segundo_link)) == video_key_from_url(clean_youtube_url(args.url)):
            print("⚠️  O segundo link é o mesmo vídeo do primeiro: ignorado (use o link de outro streamer).")
            args.segundo_link = None
    if args.sem_resumo:
        os.environ["CORTES_RESUMO"] = "0"
    if args.sem_cta:
        os.environ["CORTES_CTA"] = "0"
    if args.layout_salvo:
        if not activate_saved_layout(args.layout_salvo):
            print(f"❌ Layout salvo não encontrado ou inválido: {args.layout_salvo!r} (procurei em {LAYOUTS_DIR}{os.sep}).")
            sys.exit(1)
        print(f"🎨 Layout personalizado: {CUSTOM_LAYOUT.get('nome') or CUSTOM_LAYOUT['slug']}")

    if args.verificar_video:
        if not args.url:
            print("❌ Informe o link do vídeo.")
            sys.exit(1)
        resultado, _ = verificar_video_autorizado(args.url)
        print(MARCA_VERIFICACAO + json.dumps(resultado, ensure_ascii=False), flush=True)
        sys.exit(0)

    if args.recriar:
        from longos import DURACAO_PADRAO_MIN
        if not args.url or not re.match(r"^https?://\S+$", args.url, re.I):
            print("❌ Informe o link do vídeo (começando com http:// ou https://).")
            sys.exit(1)
        if not resolve_ffmpeg():
            print(f"❌ ffmpeg não encontrado em {FFMPEG} nem no PATH")
            sys.exit(1)
        ensure_dirs()
        ok = recriar_video(args.url, args.video_longo or DURACAO_PADRAO_MIN)
        if TEMP_DIR.exists():
            shutil.rmtree(TEMP_DIR, ignore_errors=True)
        sys.exit(0 if ok else 1)

    if args.longo_da_live:
        if args.video_longo is None:
            print("❌ Informe a duração com --video-longo MIN (de 4 a 12 minutos).")
            sys.exit(1)
        if not resolve_ffmpeg():
            print(f"❌ ffmpeg não encontrado em {FFMPEG} nem no PATH")
            sys.exit(1)
        ensure_dirs()
        sys.exit(0 if build_long_from_live(args.longo_da_live, args.video_longo, args.live_horas) else 1)

    if args.sugerir_titulos:
        sys.exit(0 if suggest_titles_for_clip(args.sugerir_titulos, args.biblioteca) else 1)

    if args.sugerir_descricoes:
        sys.exit(0 if suggest_descriptions_for_clip(args.sugerir_descricoes, args.biblioteca) else 1)

    if args.sugerir_roteiro:
        sys.exit(0 if suggest_script_for_clip(args.sugerir_roteiro, args.biblioteca) else 1)

    if args.preparar_tarja:
        if not resolve_ffmpeg():
            print(f"❌ ffmpeg não encontrado em {FFMPEG} nem no PATH")
            sys.exit(1)
        sys.exit(0 if preparar_tarja(args.preparar_tarja) else 1)

    if args.renderizar:
        if not resolve_ffmpeg():
            print(f"❌ ffmpeg não encontrado em {FFMPEG} nem no PATH")
            sys.exit(1)
        sys.exit(0 if (render_edit_longo(args.renderizar) if args.biblioteca == "longos" else render_edit(args.renderizar)) else 1)

    if args.repair:
        print("=" * 60)
        print("🔧 MODO REPARO - Reprocessar clipe existente")
        print("   Corrige sincronia A/V + aplica layout ClipFlow 3 camadas (1080x1920)")
        print("=" * 60)

        if not resolve_ffmpeg():
            print(f"❌ ffmpeg não encontrado em {FFMPEG} nem no PATH")
            sys.exit(1)
        ok, _, _ = run_cmd([FFMPEG.as_posix(), "-version"])
        if not ok:
            print(f"❌ ffmpeg não funciona: {FFMPEG}")
            sys.exit(1)

        load_env_file()
        groq_api_key = get_groq_key()
        if groq_api_key:
            print(f"🔑 GROQ_API_KEY carregada (visão: {get_vision_model()} | texto: {get_text_model()})")
        else:
            print("⚠️  GROQ_API_KEY não encontrada no .env: usando gancho padrão")

        ensure_dirs()
        success = repair_clip(args.repair, groq_api_key=groq_api_key)
        sys.exit(0 if success else 1)

    url = args.url
    audio_mode = args.audio
    global NARRACAO_AUDIO
    NARRACAO_AUDIO = args.narracao_audio

    if not url:
        url, audio_mode, repair_path = show_interactive_menu()

        if audio_mode == "exit":
            print("Saindo...")
            sys.exit(0)

        if audio_mode == "repair":
            print("=" * 60)
            print("🔧 MODO REPARO - Reprocessar clipe existente")
            print("   Corrige sincronia A/V + aplica layout ClipFlow 3 camadas (1080x1920)")
            print("=" * 60)

            if not resolve_ffmpeg():
                print(f"❌ ffmpeg não encontrado em {FFMPEG} nem no PATH")
                sys.exit(1)
            ok, _, _ = run_cmd([FFMPEG.as_posix(), "-version"])
            if not ok:
                print(f"❌ ffmpeg não funciona: {FFMPEG}")
                sys.exit(1)

            load_env_file()
            groq_api_key = get_groq_key()
            if groq_api_key:
                print(f"🔑 GROQ_API_KEY carregada (visão: {get_vision_model()} | texto: {get_text_model()})")
            else:
                print("⚠️  GROQ_API_KEY não encontrada no .env: usando gancho padrão")

            ensure_dirs()
            success = repair_clip(repair_path, groq_api_key=groq_api_key)
            sys.exit(0 if success else 1)

        if not url:
            print("URL não informada. Saindo...")
            sys.exit(1)

    print("=" * 60)
    print("✂️  GERADOR DE CORTES VIRAIS - TikTok / YouTube Shorts")
    audio_mode_display = {
        'original': 'Áudio original',
        'ia': 'Narração IA (edge-tts)',
        'gameplay': 'Gameplay / Streamer (Tela Dividida + Áudio Original)'
    }
    print(f"🔊 Modo de áudio: {audio_mode_display.get(audio_mode, audio_mode)}")
    print("=" * 60)

    if not resolve_ffmpeg():
        print(f"❌ ffmpeg não encontrado em {FFMPEG} nem no PATH")
        print("   Rode 'python verificar_dependencias.py' ou copie o ffmpeg.exe para a pasta 'bin'.")
        sys.exit(1)
    ok, _, _ = run_cmd([FFMPEG.as_posix(), "-version"])
    if not ok:
        print(f"❌ ffmpeg não funciona: {FFMPEG}")
        sys.exit(1)

    ok, _, _ = run_cmd([sys.executable, "-m", "yt_dlp", "--version"])
    if not ok:
        print("❌ yt-dlp não encontrado. Rode: pip install -r requirements.txt")
        sys.exit(1)

    if not find_js_runtime():
        print("⚠️  Nenhum runtime JavaScript (Node.js, Deno ou Bun) encontrado: o download do YouTube pode falhar.")
        print("   Instale o Node.js LTS:  winget install OpenJS.NodeJS.LTS  (e reabra o terminal)")
    else:
        ok, _, _ = run_cmd([sys.executable, "-c", "import yt_dlp_ejs"])
        if not ok:
            print("⚠️  Pacote yt-dlp-ejs não instalado: o download do YouTube pode falhar.")
            print("   Rode: pip install -r requirements.txt")

    if audio_mode == "ia":
        ok, _, _ = run_cmd([sys.executable, "-c", "import edge_tts"])
        if not ok:
            print("❌ edge-tts não encontrado. Rode: pip install edge-tts")
            sys.exit(1)

    load_env_file()
    groq_api_key = get_groq_key()

    if groq_api_key:
        print(f"🔑 GROQ_API_KEY carregada (visão: {get_vision_model()} | texto: {get_text_model()})")
    else:
        print("⚠️  GROQ_API_KEY não encontrada no .env: sem ela não há roteiro por IA (Passo B/C) nem fallback sem legendas")

    ensure_dirs()

    # Histórico: lembra os trechos já cortados deste vídeo para não repeti-los entre execuções
    global HISTORICO
    url_limpa = clean_youtube_url(url)
    HISTORICO = HistoricoCortes(OUTPUT_DIR / HISTORICO_NOME, video_key_from_url(url_limpa), url_limpa,
                                ativo=not args.repetir)
    if args.importar_existentes:
        n = HISTORICO.importar_existentes([OUTPUT_DIR, OUTPUT_DIR / "_descartados"])
        print(f"📚 {n} corte(s) que já estavam na pasta foram marcados como usados deste vídeo.")
    if args.repetir:
        print("📚 Histórico: --repetir ativo, trechos já cortados antes PODEM se repetir.")
    elif HISTORICO.usados():
        print(f"📚 Histórico: {len(HISTORICO.usados())} trecho(s) deste vídeo já foram cortados antes e serão ignorados "
              f"(use --repetir para permitir).")

    prefix = hashlib.md5(url.encode()).hexdigest()[:12]

    video_path, subtitle_path = download_video(url, prefix)
    if not video_path:
        sys.exit(1)

    global STREAMER_NOME
    STREAMER_NOME = None
    if audio_mode == "gameplay" and (summary_intro_enabled() or gameplay_bruto_enabled()):
        STREAMER_NOME = resolve_streamer_name(fetch_video_info(url_limpa), args.streamer)
        if STREAMER_NOME:
            print(f"🎙️  Nome do streamer (usado no resumo narrado da edição): {STREAMER_NOME}")
        else:
            print("🎙️  Nome do streamer não identificado (canal de cortes ou sem dados): o resumo dirá \"o streamer\". "
                  "Informe com --streamer \"NOME\" ou no campo da interface.")

    video_duration = get_video_duration(video_path)
    if video_duration <= 0:
        print("❌ Não foi possível obter duração do vídeo")
        sys.exit(1)
    print(f"📹 Duração do vídeo: {video_duration:.1f}s ({video_duration/60:.1f} min)")

    segments, subtitle_source, extra_data = load_subtitles_with_fallback(subtitle_path, video_path, TEMP_DIR, groq_api_key)

    if subtitle_source == "visual_gameplay":
        print("\n" + "=" * 60)
        print("🎮 MODO VISUAL GAMEPLAY ATIVADO")
        print("   Fluxo: Frames → IA seleciona clímax → TTS → FFmpeg")
        print("=" * 60)

        audio_mode = "ia"
        climax_moments = extra_data.get('climax_moments', [])
        generated_paths = generate_climax_clips_from_visual(
            video_path,
            extra_data.get('frame_paths', []),
            climax_moments,
            OUTPUT_DIR,
            clip_num_start=1
        )

        print("\n🧹 Limpando arquivos temporários...")
        if TEMP_DIR.exists():
            shutil.rmtree(TEMP_DIR)

        print("\n" + "=" * 60)
        print(f"✅ CONCLUÍDO (Visual Gameplay): {len(generated_paths)} cortes gerados")
        for p in generated_paths:
            print(f"   📹 {p}")
        print(f"📁 Pasta de saída: {OUTPUT_DIR.absolute()}")
        print("=" * 60)

        if generated_paths:
            print("\n📋 Próximos passos:")
            print("  1. Revise os cortes na pasta 'cortes_prontos/'")
            print("  2. Adicione hashtags e descrição para TikTok/Shorts")
            print("  3. Publique nos melhores horários (18-21h costuma funcionar bem)")
        return

    if audio_mode == "gameplay":
        print("\n" + "=" * 60)
        print("🎮 MODO GAMEPLAY / STREAMER (TELA DIVIDIDA + ÁUDIO ORIGINAL)")
        print("   Fluxo: Transcrição → IA analisa faixas temporais → Seleção de clímax → Split-screen → FFmpeg")
        print("=" * 60)

        audio_mode = "original"

        if gameplay_bruto_enabled():
            # Corte bruto: nada de câmera/layout agora (a câmera e o gameplay são escolhidos no menu Editar)
            print("\n🎮 Modo bruto: o corte sai com a tela completa; o layout, a tarja e a legenda são escolhidos depois, em Cortes prontos > Editar.")
            webcam_pos = None
        else:
            webcam_choice = args.webcam
            camera_manual = None
            if get_layout() == "custom":
                print("\n🎮 Layout personalizado: a câmera e o gameplay vêm das caixas salvas no editor (pergunta da webcam dispensada).")
                args.camera = None
            if args.camera:
                camera_manual = parse_camera_box(args.camera)
                if camera_manual is None:
                    print(f"❌ --camera inválido: {args.camera!r}. Use X,Y,LARGURA,ALTURA entre 0 e 1 (ex.: 0.78,0.37,0.21,0.22).")
                    sys.exit(1)
            if camera_manual is not None:
                print(f"\n🎮 Câmera do streamer definida por --camera: x={camera_manual['x']:.3f}, y={camera_manual['y']:.3f}, "
                      f"w={camera_manual['w']:.3f}, h={camera_manual['h']:.3f}")
                webcam_pos = camera_manual
            elif get_layout() == "custom":
                webcam_pos = None
            else:
                if webcam_choice is None and get_layout() == "cam":
                    # Layout cam: a câmera vai em cima. Sem --webcam, a IA procura a câmera num quadro do vídeo;
                    # sem chave da Groq, pergunta no terminal (ou, sem terminal, cai no layout fit).
                    if groq_api_key:
                        webcam_choice = "6"
                    elif sys.stdin is not None and sys.stdin.isatty():
                        webcam_choice = None
                    else:
                        print("\n🎮 Layout cam: sem --webcam/--camera e sem GROQ_API_KEY para detectar a câmera; usando o layout fit.")
                        webcam_choice = "7"
                if webcam_choice is None and get_layout() == "fit":
                    # No layout fit o vídeo aparece inteiro (a webcam já está dentro dele): nada a recortar.
                    print("\n🎮 Layout fit: o vídeo aparece inteiro, a webcam não é recortada (pergunta dispensada).")
                    webcam_pos = None
                else:
                    webcam_pos = ask_webcam_position(video_path, groq_api_key, choice=webcam_choice)
                    if webcam_pos is False:
                        print("❌ Posição da webcam inválida ou cancelada. Cancelando.")
                        sys.exit(1)
            if get_layout() == "cam":
                if webcam_pos:
                    save_camera_preview(video_path, webcam_pos, OUTPUT_DIR / CAMERA_PREVIEW_NAME)
                else:
                    print("   ℹ️  Sem câmera definida: os cortes sairão no layout fit.")

        quer_longo = args.video_longo is not None
        pool_longo = None
        longo_json = None
        if quer_longo and video_duration <= 90:
            print(f"\nℹ️  Vídeo com {video_duration:.0f}s (até 90s): é curto demais para um vídeo longo, só o corte único sai.")
            quer_longo = False
        if video_duration <= 90:
            print(f"\n⚡ Vídeo curto detectado ({video_duration:.1f}s <= 90s): usando vídeo inteiro como único corte")
            num_clips = 1
            clips = [{
                'start': 0.0,
                'end': video_duration,
                'duration': video_duration,
                'text': ' '.join(s['text'] for s in segments) if segments else 'Gameplay curto',
                'score': 100,
                'reason': 'Vídeo curto completo',
                'hook_title': 'MOMENTO ÉPICO COMPLETO',
                'sem_checagem_fala': True
            }]
            print(f"   ✅ Clip único criado: 0s - {video_duration:.1f}s ({video_duration:.1f}s)")
        else:
            if args.cortes is not None:
                num_clips = 0 if (args.cortes == 0 and quer_longo) else max(GAMEPLAY_MIN_CLIPS, min(GAMEPLAY_MAX_CLIPS, args.cortes))
                print(f"\n📊 Quantidade de cortes: {num_clips} (definida por --cortes)")
            else:
                print(f"\n📊 Quantidade de cortes (padrão: {GAMEPLAY_DEFAULT_CLIPS}, min: {GAMEPLAY_MIN_CLIPS}, max: {GAMEPLAY_MAX_CLIPS}):")
            while args.cortes is None:
                try:
                    num_clips_input = input(f"   Quantos cortes deseja gerar? [{GAMEPLAY_DEFAULT_CLIPS}]: ").strip()
                    if not num_clips_input:
                        num_clips = GAMEPLAY_DEFAULT_CLIPS
                        break
                    num_clips = int(num_clips_input)
                    if GAMEPLAY_MIN_CLIPS <= num_clips <= GAMEPLAY_MAX_CLIPS:
                        break
                    print(f"   ❌ Digite um número entre {GAMEPLAY_MIN_CLIPS} e {GAMEPLAY_MAX_CLIPS}.")
                except (ValueError, EOFError, KeyboardInterrupt):
                    print("\n   Cancelado ou entrada inválida. Usando padrão.")
                    num_clips = GAMEPLAY_DEFAULT_CLIPS
                    break
            print(f"   ✅ Serão gerados {num_clips} cortes")

            if groq_api_key:
                clips, pool_longo = analyze_gameplay_video(segments, video_duration, groq_api_key, num_clips, quer_longo,
                                                           video_path)
            else:
                if quer_longo:
                    print("   ⚠️  O vídeo longo precisa da GROQ_API_KEY (as notas vêm da IA): ele não será gerado.")
                    quer_longo = False
                if num_clips == 0:
                    print("❌ Sem cortes para gerar e sem vídeo longo: nada a fazer.")
                    sys.exit(1)
                print("   ⚠️  Sem GROQ_API_KEY, usando método tradicional de sliding window...")
                clips = find_best_clips(segments, video_duration, num_clips)

            if num_clips > 0 and not clips and not pool_longo:
                print("❌ Não foi possível identificar trechos viáveis.")
                dica_historico_esgotado()
                sys.exit(1)
            if num_clips > 0 and not clips:
                print("⚠️  Nenhum corte curto novo: segue só com o vídeo longo.")
            elif num_clips > 0 and len(clips) < num_clips:
                print(f"⚠️  Só {len(clips)} trecho(s) novo(s) (você pediu {num_clips}).")
                dica_historico_esgotado()

        if clips:
            print(f"\n🎯 {len(clips)} melhores trechos identificados:")
            for i, clip in enumerate(clips, 1):
                print(f"  {i}. {clip['start']:.1f}s - {clip['end']:.1f}s ({clip['duration']:.1f}s) | Score: {clip['score']:.1f}")
                print(f"     Motivo: {clip.get('reason', 'N/A')}")
                print(f"     Texto: {clip['text'][:120]}...")

            print("\n" + "=" * 60)
            print("🎬 INICIANDO EXPORTAÇÃO DOS CORTES (GAMEPLAY - ClipFlow 3 Camadas)")
            print("=" * 60)

        success_count = 0
        for i, clip in enumerate(clips, 1):
            safe_text = clip_file_title(clip)
            output_name = f"corte_gameplay_{i}_{safe_text}.mp4"
            output_path = OUTPUT_DIR / output_name

            if cut_and_export_gameplay(video_path, clip, segments, output_path, i, webcam_pos, groq_api_key):
                success_count += 1
                registrar_corte_no_historico(clip['start'], clip['end'], "gameplay", output_path,
                                             (clip.get('hook_data') or {}).get('titulo_gancho', ''))

        if quer_longo and pool_longo is not None:           # depois dos cortes: se falhar, eles já estão salvos
            segunda = None
            if args.segundo_link and video_key_from_url(clean_youtube_url(args.segundo_link)) == video_key_from_url(url_limpa):
                print("⚠️  O segundo link é o mesmo vídeo do primeiro: ignorado (use o link de outro streamer).")
            elif args.segundo_link:
                segunda = analyze_second_source(args.segundo_link, groq_api_key, args.streamer2)
            longo_json = build_long_video(video_path, pool_longo, segments, args.video_longo, url_limpa, segunda=segunda)

        print("\n🧹 Limpando arquivos temporários...")
        if TEMP_DIR.exists():
            shutil.rmtree(TEMP_DIR)

        imprimir_relatorio_extras()

        print("\n" + "=" * 60)
        if clips:
            print(f"✅ CONCLUÍDO (Gameplay): {success_count}/{len(clips)} cortes gerados com sucesso")
            print(f"📁 Pasta de saída: {OUTPUT_DIR.absolute()}")
        if quer_longo:
            if longo_json:
                print(f"🎞️  Vídeo longo: gerado em {longo_json.parent.absolute()}")
            else:
                print("⚠️  Vídeo longo: NÃO foi gerado (veja os avisos acima).")
        print("=" * 60)

        if quer_longo and not longo_json and not clips:
            sys.exit(1)
        if success_count > 0:
            print("\n📋 Próximos passos:")
            print("  1. Revise os cortes na pasta 'cortes_prontos/'")
            print("  2. Adicione hashtags e descrição para TikTok/Shorts")
            print("  3. Publique nos melhores horários (18-21h costuma funcionar bem)")
        return

    if not segments:
        print("❌ Não foi possível obter transcrição/legendas do vídeo após todos os fallbacks.")
        print("   Dica: use vídeos com legendas automáticas do YouTube ativadas ou configure GROQ_API_KEY no .env")
        sys.exit(1)

    print(f"📝 Legendas carregadas: {len(segments)} segmentos (fonte: {subtitle_source})")

    if subtitle_source == "groq_audio" and audio_mode == "original":
        total_words = sum(len(s['text'].split()) for s in segments)
        if total_words < MIN_WORDS_FOR_AUDIO_TRANSCRIPTION * 2:
            print(f"⚠️  Poucas palavras detectadas ({total_words}). Considere usar --audio ia")

    print(f"\n🧠 Analisando conteúdo para encontrar {NUM_CLIPS} melhores trechos ({TARGET_DURATION_MIN}-{TARGET_DURATION_MAX}s)...")
    import visao
    if visao.ligada(groq_api_key):                          # a nota daqui é de outra escala: a IA assiste e só veta
        clips = find_best_clips(segments, video_duration, NUM_CLIPS * 2)
        clips = assistir_candidatos(video_path, clips, groq_api_key, NUM_CLIPS * 2, combinar=False)[:NUM_CLIPS]
    else:
        clips = find_best_clips(segments, video_duration)

    if not clips:
        print("❌ Não foi possível identificar trechos viáveis.")
        dica_historico_esgotado()
        sys.exit(1)

    print(f"\n🎯 {len(clips)} melhores trechos identificados:")
    for i, clip in enumerate(clips, 1):
        print(f"  {i}. {clip['start']:.1f}s - {clip['end']:.1f}s ({clip['duration']:.1f}s) | Score: {clip['score']}")
        print(f"     Texto: {clip['text'][:120]}...")

    print("\n" + "=" * 60)
    print("🎬 INICIANDO EXPORTAÇÃO DOS CORTES")
    print("=" * 60)

    success_count = 0
    for i, clip in enumerate(clips, 1):
        safe_text = clean_filename(clip['text'][:50])
        suffix = "_ia" if audio_mode == "ia" else ""
        output_name = f"corte_{i}{suffix}_{safe_text}.mp4"
        output_path = OUTPUT_DIR / output_name

        if cut_and_export_vertical(video_path, clip, segments, output_path, i, audio_mode):
            success_count += 1
            registrar_corte_no_historico(clip['start'], clip['end'], audio_mode, output_path)

    print("\n🧹 Limpando arquivos temporários...")
    if TEMP_DIR.exists():
        shutil.rmtree(TEMP_DIR)

    print("\n" + "=" * 60)
    print(f"✅ CONCLUÍDO: {success_count}/{len(clips)} cortes gerados com sucesso")
    print(f"📁 Pasta de saída: {OUTPUT_DIR.absolute()}")
    print("=" * 60)

    if success_count > 0:
        print("\n📋 Próximos passos:")
        print("  1. Revise os cortes na pasta 'cortes_prontos/'")
        print("  2. Adicione hashtags e descrição para TikTok/Shorts")
        print("  3. Publique nos melhores horários (18-21h costuma funcionar bem)")


if __name__ == "__main__":
    main()
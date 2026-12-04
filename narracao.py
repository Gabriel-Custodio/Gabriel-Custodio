"""Faixa de narração do menu Editar (cortes e vídeos longos): um roteiro lido pela voz da IA em qualquer ponto do vídeo.

Partes puras (testáveis sem ffmpeg, edge-tts nem Groq); quem gera a voz e roda o ffmpeg é o gerar_cortes.py.

  - Cada bloco do roteiro tem um texto e o instante em que a voz começa, no tempo do BRUTO (o mesmo que o player e a linha
    do tempo do editor mostram). Na renderização o instante vai para a linha do tempo aparada (`tempo_editado`).
  - Áudio original: "abaixar" (padrão) = o som do vídeo cai para VOLUME_ABAIXADO só enquanto a voz fala, com uma rampa
    curta; "substituir" = o som original sai do vídeo inteiro e fica só a narração.
  - Chamada final: "fim" (padrão) = como sempre, um final parado depois do vídeo; "ponto" = a frase da chamada é falada
    por cima do vídeo no instante escolhido, com o som abaixado (o vídeo não fica mais longo).
  - A legenda da narração entra no lugar da fala original nos trechos em que a voz fala (e em tudo, no modo substituir).
"""
import math
import re

MAX_BLOCOS = 12                  # blocos de narração por vídeo
TEXTO_MAX = 800                  # caracteres de cada bloco
MODOS_AUDIO = ("abaixar", "substituir")
AUDIO_PADRAO = "abaixar"
CTA_MODOS = ("fim", "ponto")
VOLUME_ABAIXADO = 0.2            # o som original fica em 20% enquanto a voz fala
RAMPA_S = 0.3                    # o som desce e volta em 0,3 s
FOLGA_ENTRE_S = 0.15             # bloco que encostaria no anterior começa um pouco depois dele
SOBRA_FIM_S = 0.4                # bloco que começaria a menos disto do fim do vídeo não entra
MARGEM_LEGENDA_S = 0.1           # palavras da fala original até isto perto da voz também saem da legenda
PALAVRAS_POR_SEGUNDO = 2.5       # estimativa da voz em português (aviso de "não cabe" na tela)


def limpar_texto(valor, maximo=TEXTO_MAX):
    """Texto do roteiro: sem caracteres de controle nem marcações, espaços simples, no máximo `maximo` caracteres."""
    texto = "".join(c if ord(c) >= 32 and ord(c) != 127 else " " for c in str(valor or ""))
    texto = re.sub(r"[{}\\<>*#_`]+", "", texto)
    return " ".join(texto.split())[:maximo].strip()


def _numero(valor):
    if isinstance(valor, bool) or not isinstance(valor, (int, float)):
        return None
    valor = float(valor)
    return valor if math.isfinite(valor) and valor >= 0 else None


def normalizar(dados):
    """Opções de narração de uma edição -> dict com as chaves a acrescentar nas opções ({} = nada), ou None se inválidas.

    Só entram as chaves que mudam alguma coisa: `narracoes` (blocos com texto, em ordem de início) e `audio_original`
    quando há narração; `cta_modo`/`cta_inicio` quando a chamada final está ligada e vai num ponto do vídeo.
    """
    if not isinstance(dados, dict):
        return None
    saida = {}
    blocos = dados.get("narracoes")
    if blocos is not None:
        if not isinstance(blocos, list) or len(blocos) > MAX_BLOCOS:
            return None
        limpos = []
        for b in blocos:
            if not isinstance(b, dict) or not isinstance(b.get("texto", ""), str):
                return None
            inicio = _numero(b.get("inicio", 0))
            if inicio is None:
                return None
            texto = limpar_texto(b.get("texto"))
            if texto:                                            # bloco vazio é ignorado (não é erro)
                limpos.append({"texto": texto, "inicio": round(inicio, 3)})
        if limpos:
            saida["narracoes"] = sorted(limpos, key=lambda b: b["inicio"])
    modo = dados.get("audio_original", AUDIO_PADRAO)
    if modo not in MODOS_AUDIO:
        return None
    if saida.get("narracoes"):
        saida["audio_original"] = modo
    cta_modo = dados.get("cta_modo", "fim")
    if cta_modo not in CTA_MODOS:
        return None
    if cta_modo == "ponto" and dados.get("cta", True) is True:
        inicio = _numero(dados.get("cta_inicio"))
        if inicio is None:
            return None
        saida.update({"cta_modo": "ponto", "cta_inicio": round(inicio, 3)})
    return saida


def tempo_editado(t, trechos):
    """Instante `t` do bruto na linha do tempo aparada.

    Dentro de um trecho mantido: a posição dele. Numa parte cortada: o começo do próximo trecho mantido. Depois do último
    trecho: None (o bloco não entra). Sem trechos, a linha do tempo é a do bruto.
    """
    t = float(t)
    if not trechos:
        return t
    deslocamento = 0.0
    for a, b in trechos:
        if t < a - 1e-6:
            return round(deslocamento, 3)
        if t <= b + 1e-6:
            return round(deslocamento + max(0.0, t - a), 3)
        deslocamento += b - a
    return None


def duracao_estimada(texto):
    """Segundos que a voz deve levar para ler o texto (só para avisos; a duração real vem da voz gerada)."""
    return round(len(str(texto or "").split()) / PALAVRAS_POR_SEGUNDO, 1)


def posicionar(blocos, duracao):
    """Encaixa as vozes no vídeo: [{..., inicio, dur}] -> [{..., inicio, fim, empurrado, cortado}] em ordem.

    Voz que começaria em cima da anterior começa logo depois dela (`empurrado`); voz que passa do fim do vídeo é cortada
    no fim (`cortado`); voz que começaria quase no fim (menos de SOBRA_FIM_S) fica de fora.
    """
    saida, livre = [], 0.0
    for b in sorted(blocos, key=lambda x: x["inicio"]):
        inicio = max(float(b["inicio"]), livre)
        if inicio > duracao - SOBRA_FIM_S:
            continue
        fim = min(inicio + float(b["dur"]), duracao)
        item = dict(b)
        item.update({"inicio": round(inicio, 3), "fim": round(fim, 3),
                     "empurrado": inicio > float(b["inicio"]) + 1e-6, "cortado": fim < inicio + float(b["dur"]) - 1e-6})
        saida.append(item)
        livre = fim + FOLGA_ENTRE_S
    return saida


def expressao_volume(janelas, nivel=VOLUME_ABAIXADO, rampa=RAMPA_S):
    """Expressão do filtro `volume` (eval=frame): 1 fora das vozes, `nivel` durante, com rampa de `rampa` segundos."""
    if not janelas:
        return "1"
    distancias = [f"clip(max(({a:.3f}-t)/{rampa},(t-{b:.3f})/{rampa}),0,1)" for a, b in janelas]
    d = distancias[0]
    for outra in distancias[1:]:
        d = f"min({d},{outra})"
    return f"{nivel}+{1 - nivel:.2f}*{d}"


def filtro_mistura(vozes, modo, duracao, taxa=44100, fade_s=None, original="0:a"):
    """filter_complex que mistura as vozes (entradas 1..N) com o som original e entrega [a].

    `vozes`: [{inicio, fim}] já posicionadas. `modo`: "abaixar" ou "substituir". `fade_s`: fade de áudio no fim (None =
    sem fade). `original`: rótulo do som original (sem áudio, o motor passa um silêncio).
    """
    fmt = f"aformat=sample_rates={taxa}:channel_layouts=stereo"
    if modo == "substituir":
        partes = [f"[{original}]{fmt},volume=0,atrim=0:{duracao:.3f}[orig]"]
    else:
        expr = expressao_volume([(v["inicio"], v["fim"]) for v in vozes])
        partes = [f"[{original}]{fmt},volume='{expr}':eval=frame,atrim=0:{duracao:.3f}[orig]"]
    rotulos = ["[orig]"]
    for i, v in enumerate(vozes, start=1):
        atraso = int(round(v["inicio"] * 1000))
        partes.append(f"[{i}:a]loudnorm=I=-16:TP=-1.5:LRA=11,{fmt},atrim=0:{v['fim'] - v['inicio']:.3f},"
                      f"adelay={atraso}|{atraso}[n{i}]")
        rotulos.append(f"[n{i}]")
    fim = f",afade=t=out:st={max(0.0, duracao - fade_s):.2f}:d={fade_s}" if fade_s else ""
    partes.append(f"{''.join(rotulos)}amix=inputs={len(rotulos)}:duration=first:normalize=0{fim}[a]")
    return ";".join(partes)


def _toca(inicio, fim, janelas, margem=MARGEM_LEGENDA_S):
    return any(inicio < b + margem and fim > a - margem for a, b in janelas)


def mesclar_legendas(originais, narradas, janelas, substituir=False):
    """Legenda final: a fala original (sem as palavras que caem onde a voz fala; nada dela no modo substituir) + a narração."""
    base = []
    if not substituir:
        for seg in originais or []:
            palavras = seg.get("words") or []
            if not palavras:
                if not _toca(seg["start"], seg["end"], janelas):
                    base.append(dict(seg))
                continue
            sobra = [dict(w) for w in palavras if not _toca(w["start"], w["end"], janelas)]
            if not sobra:
                continue
            if len(sobra) == len(palavras):
                base.append(dict(seg))
            else:
                base.append({"start": sobra[0]["start"], "end": sobra[-1]["end"],
                             "text": " ".join(str(w["word"]).strip() for w in sobra), "words": sobra})
    return sorted(base + [dict(s) for s in narradas or []], key=lambda s: s["start"])


def legenda_da_voz(segmentos, fim):
    """Segmentos da narração cortados no fim da voz (a voz pode ter sido cortada no fim do vídeo)."""
    saida = []
    for seg in segmentos:
        palavras = [dict(w, end=min(w["end"], fim)) for w in seg.get("words") or [] if w["start"] < fim - 0.05]
        if palavras:
            saida.append({"start": palavras[0]["start"], "end": palavras[-1]["end"],
                          "text": " ".join(w["word"] for w in palavras), "words": palavras})
    return saida

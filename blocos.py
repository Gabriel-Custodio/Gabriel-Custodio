"""Layout de caixas do corte vertical: de 1 a 4 recortes do vídeo empilhados (de cima para baixo) em 1080x1920.

Partes puras, usadas pelo gerar_cortes.py e pelo servidor da interface (a mesma regra dos dois lados).

  - Cada bloco é {x, y, w, h, altura}: a caixa em frações do quadro original (0 a 1, qualquer formato) e a altura dele
    no vídeo vertical, em pixels. A altura do ÚLTIMO bloco é sempre o que sobra.
  - A tarja (se ligada) fica entre o 1º e o 2º bloco; com um bloco só, fica embaixo dele. A legenda vai no meio da tarja.
  - O layout antigo (câmera + gameplay, `cam`/`game`/`cam_altura`/`ordem`) vira 2 blocos com `do_layout_antigo`.
"""
import math

LARGURA, ALTURA = 1080, 1920
FAIXA_ALTURA = 326               # = TARJA_ALTURA do gerar_cortes.py
MAX_BLOCOS = 4
ALTURA_MIN = 160                 # nenhum bloco fica mais baixo que isto


def caixa(valor):
    """Caixa {x, y, w, h} em frações do quadro, dentro dele (arredondada em 5 casas). None se inválida."""
    if not isinstance(valor, dict):
        return None
    try:
        x, y, w, h = (float(valor[k]) for k in ("x", "y", "w", "h"))
    except (KeyError, TypeError, ValueError):
        return None
    if not all(math.isfinite(v) for v in (x, y, w, h)):
        return None
    if not (0 <= x < 1 and 0 <= y < 1 and 0 < w <= 1 and 0 < h <= 1 and x + w <= 1.0001 and y + h <= 1.0001):
        return None
    return {"x": round(x, 5), "y": round(y, 5), "w": round(min(w, 1 - x), 5), "h": round(min(h, 1 - y), 5)}


def espaco(tarja):
    """Altura que os blocos dividem entre si (o vídeo menos a tarja)."""
    return ALTURA - (FAIXA_ALTURA if tarja else 0)


def normalizar(valor, tarja=True):
    """Lista de 1 a MAX_BLOCOS blocos, de cima para baixo -> lista limpa (alturas pares; a do último = o que sobra) ou None."""
    if not isinstance(valor, list) or not 1 <= len(valor) <= MAX_BLOCOS:
        return None
    saida = []
    for i, b in enumerate(valor):
        c = caixa(b)
        if c is None:
            return None
        if i < len(valor) - 1:
            alt = b.get("altura")
            if isinstance(alt, bool) or not isinstance(alt, (int, float)) or not math.isfinite(alt):
                return None
            alt = int(round(alt))
            alt -= alt % 2                                   # par: o yuv420p não aceita bloco de altura ímpar
            if alt < ALTURA_MIN:
                return None
            c["altura"] = alt
        saida.append(c)
    resto = espaco(tarja) - sum(b["altura"] for b in saida[:-1])
    if resto < ALTURA_MIN:
        return None
    saida[-1]["altura"] = resto
    return saida


def do_layout_antigo(cam, game, cam_altura, ordem="cam_primeiro", tarja=True):
    """Câmera + gameplay (o formato antigo) como 2 blocos na mesma ordem e com as mesmas alturas."""
    cam_h = int(cam_altura) - int(cam_altura) % 2
    game_h = espaco(tarja) - cam_h
    camb, gameb = dict(caixa(cam), altura=cam_h), dict(caixa(game), altura=game_h)
    return [gameb, camb] if ordem == "game_primeiro" else [camb, gameb]


def posicoes(blocos, tarja=True):
    """[(y, altura) de cada bloco], y_tarja (onde a tarja começa) e a altura da legenda (centro dela) no vídeo vertical."""
    faixa = FAIXA_ALTURA if tarja else 0
    saida, y, y_tarja = [], 0, None
    for i, b in enumerate(blocos):
        saida.append((y, b["altura"]))
        y += b["altura"]
        if i == 0:
            y_tarja = y
            y += faixa
    if tarja:
        legenda = y_tarja + 150                              # = CAM_SUBTITLE_CENTER_Y: no meio da arte
    elif len(blocos) > 1:
        legenda = y_tarja                                    # sem tarja: na emenda entre o 1º e o 2º bloco
    else:
        legenda = int(ALTURA * 0.78)                         # um bloco só, sem tarja: na parte de baixo da tela
    return saida, y_tarja, legenda

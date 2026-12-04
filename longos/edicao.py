"""Edição do vídeo longo horizontal: opções, linha do tempo aparada e comandos do ffmpeg (sem rodar nada).

O bruto (`videos_longos/_brutos/NOME.mp4`) nunca é alterado: cada renderização parte dele. Aqui ficam só as partes
puras (validação, contas de tempo, listas de argumentos); quem roda o ffmpeg é o gerar_cortes.py.
"""
import math
from pathlib import Path

TITULO_MAX = 100                 # caracteres do título do vídeo
PRESET_FINAL = "fast"            # a renderização de 12 minutos precisa ser viável em PC comum
CRF_FINAL = 18
FADE_FINAL_S = 0.5               # fade de vídeo e de áudio no fim
LOUDNORM = "loudnorm=I=-16:TP=-1.5:LRA=11"
OPCOES_BOOL = ("legenda", "resumo", "cta", "capitulos", "fade")   # "fade": fade de vídeo e áudio no fim
CAPITULO_DURACAO_S = 4.5         # quanto tempo o título do momento fica na tela
LARGURA, ALTURA = 1920, 1080     # o vídeo final é sempre horizontal 16:9
RECORTE_MIN = 0.05               # o recorte nunca é menor que 5% do quadro em cada sentido
ENCAIXE_TOLERANCIA = 0.03        # recorte até 3% diferente de 16:9 só preenche o quadro (igual ao gerar_cortes.py)


def limpar_titulo(valor, maximo=TITULO_MAX):
    """Texto do título: sem caracteres de controle, espaços simples, no máximo `maximo` caracteres."""
    texto = "".join(c for c in str(valor) if ord(c) >= 32 and ord(c) != 127)
    return " ".join(texto.split())[:maximo].strip()


def normalizar_opcoes(dados, normalizar_trechos):
    """Valida as opções da edição. None se algo estiver errado (nunca levanta erro).

    `normalizar_trechos` é a função do gerar_cortes (devolve (lista|None, ok)): a mesma regra dos cortes curtos.
    Tudo vem ligado por padrão; `trechos` ausente = o vídeo inteiro.
    """
    if not isinstance(dados, dict):
        return None
    opcoes = {}
    for chave in OPCOES_BOOL:
        valor = dados.get(chave, True)
        if not isinstance(valor, bool):
            return None
        opcoes[chave] = valor
    espelhar = dados.get("espelhar", False)                  # inverte direita e esquerda do vídeo (desligado por padrão)
    if not isinstance(espelhar, bool):
        return None
    opcoes["espelhar"] = espelhar
    if dados.get("recorte") is not None:                     # recorte livre do quadro (ausente = o quadro inteiro)
        recorte = normalizar_recorte(dados["recorte"])
        if recorte is None:
            return None
        opcoes["recorte"] = recorte
    trechos, ok = normalizar_trechos(dados.get("trechos"))
    if not ok:
        return None
    if trechos:
        opcoes["trechos"] = trechos
    titulo = dados.get("titulo")
    if titulo is not None:
        if not isinstance(titulo, str):
            return None
        titulo = limpar_titulo(titulo)
        if titulo:
            opcoes["titulo"] = titulo
    return opcoes


def normalizar_recorte(caixa):
    """Caixa de recorte {x, y, w, h} em frações do quadro (0 a 1), dentro dele. None se inválida; arredonda em 5 casas.

    Qualquer formato vale: o que não for 16:9 aparece inteiro sobre um fundo desfocado (ver `comando_final`)."""
    if not isinstance(caixa, dict):
        return None
    try:
        x, y, w, h = (float(caixa[k]) for k in ("x", "y", "w", "h"))
    except (KeyError, TypeError, ValueError):
        return None
    if any(v != v or v in (math.inf, -math.inf) for v in (x, y, w, h)):
        return None
    if not (0 <= x < 1 and 0 <= y < 1 and RECORTE_MIN <= w <= 1 and RECORTE_MIN <= h <= 1
            and x + w <= 1.0001 and y + h <= 1.0001):
        return None
    return {"x": round(x, 5), "y": round(y, 5), "w": round(min(w, 1 - x), 5), "h": round(min(h, 1 - y), 5)}


def precisa_encaixe(largura, altura, tolerancia=ENCAIXE_TOLERANCIA):
    """True se a proporção largura x altura difere de 16:9 além da tolerância (o recorte vai inteiro sobre fundo desfocado)."""
    if largura <= 0 or altura <= 0:
        return False
    return abs((largura / altura) / (LARGURA / ALTURA) - 1) > tolerancia


def duracao_dos_trechos(trechos, total):
    """Duração do vídeo depois de aparado (sem trechos = o vídeo inteiro)."""
    return sum(b - a for a, b in trechos) if trechos else float(total)


def mapear_tempo(t, trechos):
    """Posição do instante `t` (no bruto) na linha do tempo aparada, ou None se esse instante foi cortado.

    Sem trechos a linha do tempo é a do bruto (devolve `t`).
    """
    if not trechos:
        return float(t)
    deslocamento = 0.0
    for a, b in trechos:
        if a - 1e-6 <= t <= b + 1e-6:
            return deslocamento + max(0.0, t - a)
        deslocamento += b - a
    return None


def capitulos(momentos, trechos, duracao):
    """Um título por momento, na linha do tempo aparada: [{n, inicio, fim, titulo}].

    Momento cortado por inteiro não vira capítulo; se só o começo foi cortado, o capítulo aparece onde o momento passa
    a existir. `fim` é o fim do capítulo na tela (CAPITULO_DURACAO_S ou até o próximo capítulo/fim do vídeo).
    """
    itens = []
    for m in momentos or []:
        try:
            a, b = float(m["inicio"]), float(m["fim"])
        except (KeyError, TypeError, ValueError):
            continue
        if not (math.isfinite(a) and math.isfinite(b)) or b <= a:
            continue
        inicio = None
        if not trechos:
            inicio = a
        else:
            for ta, tb in trechos:                              # o primeiro pedaço mantido que toca o momento
                if tb > a + 0.5 and ta < b - 0.5:
                    inicio = mapear_tempo(max(a, ta), trechos)
                    break
        if inicio is None or inicio >= duracao - 1.0:
            continue
        texto = limpar_titulo(m.get("titulo") or "", 60) or f"Momento {m.get('n') or len(itens) + 1}"
        itens.append({"n": int(m.get("n") or len(itens) + 1), "inicio": round(inicio, 3), "titulo": texto})
    itens.sort(key=lambda c: c["inicio"])
    for i, c in enumerate(itens):
        proximo = itens[i + 1]["inicio"] if i + 1 < len(itens) else duracao
        c["fim"] = round(min(c["inicio"] + CAPITULO_DURACAO_S, proximo - 0.1, duracao), 3)
    return [c for c in itens if c["fim"] - c["inicio"] >= 0.8]


def _marca_de_tempo(segundos):
    """0:00 (ou 1:02:03 a partir de uma hora): o formato que o YouTube reconhece nos capítulos da descrição."""
    total = max(0, int(segundos))
    h, resto = divmod(total, 3600)
    m, s = divmod(resto, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def capitulos_para_descricao(caps, deslocamento=0.0, minimo=3):
    """Linhas "m:ss Título" para colar na descrição do YouTube (que vira capítulos), ou "" se não der.

    `caps`: os capítulos de `capitulos()` (linha do tempo aparada, sem o resumo do início); `deslocamento`: a duração do
    resumo narrado colocado antes do vídeo (os tempos andam esse tanto). O YouTube exige o primeiro capítulo em 0:00 e pelo
    menos 3 capítulos, então entra uma linha inicial quando o primeiro momento não começa em 0:00. As marcas vêm só da
    linha do tempo real do vídeo: a IA nunca escreve tempo nenhum.
    """
    linhas = [(float(c["inicio"]) + deslocamento, limpar_titulo(c.get("titulo") or "", 60)) for c in caps or []]
    linhas = [(t, nome) for t, nome in linhas if nome]
    if not linhas:
        return ""
    if linhas[0][0] >= 1:
        linhas.insert(0, (0.0, "Abertura" if deslocamento > 0 else "Início"))
    if len(linhas) < minimo:
        return ""
    return "\n".join(f"{_marca_de_tempo(t)} {nome}" for t, nome in linhas)


def comando_aparar(ffmpeg, bruto, trechos, saida, crf=CRF_FINAL):
    """Junta só os trechos mantidos do bruto num arquivo intermediário (recodifica; o resultado final é codificado de novo)."""
    partes, rotulos = [], []
    for i, (a, b) in enumerate(trechos):
        partes.append(f"[0:v]trim=start={a:.3f}:end={b:.3f},setpts=PTS-STARTPTS[v{i}];"
                      f"[0:a]atrim=start={a:.3f}:end={b:.3f},asetpts=PTS-STARTPTS[a{i}]")
        rotulos.append(f"[v{i}][a{i}]")
    grafo = ";".join(partes) + f";{''.join(rotulos)}concat=n={len(trechos)}:v=1:a=1[v][a]"
    return [str(ffmpeg), "-y", "-hide_banner", "-loglevel", "error", "-i", str(bruto),
            "-filter_complex", grafo, "-map", "[v]", "-map", "[a]",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", str(crf), "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "192k", "-fps_mode", "cfr", str(saida)]


def _caminho_filtro(caminho):
    return Path(caminho).as_posix().replace(":", "\\:").replace("'", "\\'")


def comando_final(ffmpeg, fonte, ass, duracao, saida, preset=PRESET_FINAL, crf=CRF_FINAL, espelhar=False,
                  recorte=None, origem=None, fade=True):
    """Renderização final: legenda/títulos queimados (se houver ASS), volume uniforme e fade no fim. Sempre 1920x1080.

    espelhar: inverte direita e esquerda ANTES da legenda, então o texto continua legível.
    recorte: {x,y,w,h} (frações do quadro) usado no lugar do quadro inteiro. `origem` = (largura, altura) do vídeo de
    entrada (padrão 1920x1080). Recorte quase 16:9 só preenche o quadro; outro formato aparece INTEIRO, centralizado sobre
    uma cópia desfocada dele mesmo (nada é cortado nem esticado).
    fade: False tira o fade de vídeo e de áudio do fim (opção "fade" da edição)."""
    depois = []                                        # o que vem depois do recorte/espelho: legenda e fade
    if ass:
        depois.append(f"subtitles='{_caminho_filtro(ass)}'")
    audio = [LOUDNORM]
    if fade and duracao and duracao >= 2 * FADE_FINAL_S + 1:
        inicio = duracao - FADE_FINAL_S
        depois.append(f"fade=t=out:st={inicio:.2f}:d={FADE_FINAL_S}")
        audio.append(f"afade=t=out:st={inicio:.2f}:d={FADE_FINAL_S}")
    codec = ["-c:v", "libx264", "-preset", preset, "-crf", str(crf), "-pix_fmt", "yuv420p",
             "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-movflags", "+faststart", str(saida)]
    cmd = [str(ffmpeg), "-y", "-hide_banner", "-loglevel", "error", "-i", str(fonte)]
    if not recorte:
        video = (["hflip"] if espelhar else []) + depois
        if video:
            cmd += ["-vf", ",".join(video)]
        return cmd + ["-af", ",".join(audio)] + codec

    x, y, w, h = (recorte[k] for k in ("x", "y", "w", "h"))
    sw, sh = origem or (LARGURA, ALTURA)
    par = lambda frac, total: f"trunc({total}*{frac:.5f}/2)*2"            # medidas pares, em expressão (não depende da origem)
    corte = f"crop={par(w, 'iw')}:{par(h, 'ih')}:{par(x, 'iw')}:{par(y, 'ih')}" + (",hflip" if espelhar else "")
    if precisa_encaixe(w * sw, h * sh):
        grafo = (f"[0:v]{corte},split=2[a][b];"
                 f"[a]scale={LARGURA}:{ALTURA}:force_original_aspect_ratio=increase,crop={LARGURA}:{ALTURA},gblur=sigma=30[fundo];"
                 f"[b]scale={LARGURA}:{ALTURA}:force_original_aspect_ratio=decrease:force_divisible_by=2:flags=lanczos[frente];"
                 f"[fundo][frente]overlay=(W-w)/2:(H-h)/2,setsar=1")
    else:
        grafo = (f"[0:v]{corte},scale={LARGURA}:{ALTURA}:force_original_aspect_ratio=increase:flags=lanczos,"
                 f"crop={LARGURA}:{ALTURA},setsar=1")
    if depois:
        grafo += "," + ",".join(depois)
    return cmd + ["-filter_complex", grafo + "[vout]", "-map", "[vout]", "-map", "0:a?", "-af", ",".join(audio)] + codec


def texto_para_resumo(caps, segmentos, duracao, maximo=2400, tema=None):
    """Texto para a IA escrever a abertura narrada: "Momento N (TÍTULO): o que foi dito", na linha do tempo final.

    Só entram títulos e falas reais do vídeo (a abertura só pode usar o que está aqui). Sem capítulos, devolve a fala toda.
    `tema`: o assunto que a IA viu ao montar a história do vídeo; vai na primeira linha (os capítulos já seguem a história).
    """
    segmentos = [s for s in segmentos or [] if s.get("text")]
    cabecalho = f"ASSUNTO DO VÍDEO: {limpar_titulo(tema, 160)}\n" if tema and limpar_titulo(tema, 160) else ""
    if not caps:
        return cabecalho + " ".join(s["text"].strip() for s in segmentos)[:maximo]
    por_momento = min(300, max(60, maximo // len(caps) - 50))
    linhas = []
    for i, c in enumerate(caps):
        fim = caps[i + 1]["inicio"] if i + 1 < len(caps) else duracao
        fala = " ".join(s["text"].strip() for s in segmentos if s["end"] > c["inicio"] and s["start"] < fim)
        linhas.append(f"Momento {c['n']} ({c['titulo']}): {fala[:por_momento]}")
    return cabecalho + "\n".join(linhas)[:maximo]

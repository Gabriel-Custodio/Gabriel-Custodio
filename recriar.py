"""Recriar vídeo: a IA assiste um vídeo de um canal AUTORIZADO e o conta de novo com a própria narração (só biblioteca padrão).

REGRA DO PROJETO (não afrouxar): só se recria vídeo de canal que está ATIVO na lista de canais autorizados (os que permitem
cortar e postar o conteúdo em outra plataforma). A conferência é feita em três lugares: na tela (botão "Verificar"),
no servidor e, sobretudo, no `gerar_cortes.py --recriar` (quem roda pelo terminal também é barrado).

Como funciona (o motor está no gerar_cortes.py; aqui ficam as partes puras, testáveis sem ffmpeg, Groq nem rede):
  1. a história do vídeo vem da mesma escolha do vídeo longo (momentos que se conectam + capítulos);
  2. a IA assiste cada cena (visao.descrever: o que acontece) e lê a fala;
  3. a IA escreve a NARRAÇÃO de cada cena com as próprias palavras, com um limite de palavras que cabe no tempo da cena;
  4. a voz (edge-tts) narra; o áudio original some; se a voz não cabe na cena, a cena fica um pouco mais lenta
     (até ESTICA_MAX) e, no limite, a voz acelera um pouco (até TEMPO_AUDIO_MAX), então o tempo da narração é coerente com a imagem;
  5. a legenda é a própria narração (palavra por palavra) e o vídeo é espelhado na renderização final.

A IA só pode usar o que está na descrição da cena e na fala; não inventa fatos.
"""
import re

PALAVRAS_POR_SEGUNDO = 2.3       # cadência conservadora da voz em português (a voz real costuma ser um pouco mais rápida)
ATRASO_VOZ_S = 0.25              # a voz entra um pouco depois do começo da cena
MARGEM_FIM_S = 0.35              # sobra no fim da cena depois da voz
ESTICA_MAX = 1.30                # a cena (já sem o som original) pode ficar até 30% mais lenta para caber a voz
TEMPO_AUDIO_MAX = 1.15           # e a voz pode acelerar até 15%, só se a cena já está no limite
PALAVRAS_MIN = 6
GRUPO_LEGENDA = 10               # no máximo isto de palavras por linha de legenda
FALA_MAX = 700                   # caracteres da fala de cada cena no pedido
DESCRICAO_MAX = 500


def limite_palavras(duracao_s):
    """Quantas palavras a narração de uma cena pode ter para caber nela (com o atraso e a margem)."""
    return int(max(PALAVRAS_MIN, (float(duracao_s) - ATRASO_VOZ_S - MARGEM_FIM_S) * PALAVRAS_POR_SEGUNDO))


def _limpo(texto):
    texto = re.sub(r"[*#_`\[\]{}<>\"“”]+", "", str(texto or ""))
    texto = "".join(c for c in texto if ord(c) >= 32 and ord(c) != 127)
    return " ".join(texto.split()).strip()


def cortar_texto(texto, max_palavras):
    """No máximo `max_palavras` palavras, terminando na última frase inteira que couber (ou com um ponto final)."""
    palavras = texto.split()
    if len(palavras) <= max_palavras:
        return texto
    corte = " ".join(palavras[:max_palavras])
    fim = max((corte.rfind(c) for c in ".!?…"), default=-1)
    if fim >= len(corte) * 0.5:
        return corte[:fim + 1]
    return corte.rstrip(",;:- ") + "."


def montar_prompt(cenas, tema="", streamer=None, titulo=""):
    """O pedido à IA. `cenas`: [{n, duracao, capitulo, descricao, fala}] na ordem em que aparecem no vídeo."""
    quem = f" de {streamer}" if streamer else ""
    linhas = []
    for c in cenas:
        fala = " ".join(str(c.get("fala") or "").split())[:FALA_MAX] or "(sem fala)"
        descricao = " ".join(str(c.get("descricao") or "").split())[:DESCRICAO_MAX] or "(não foi possível descrever as imagens)"
        capitulo = f" · capítulo: {c['capitulo']}" if c.get("capitulo") else ""
        linhas.append(f"[CENA {c['n']}] {c['duracao']:.0f}s · no máximo {limite_palavras(c['duracao'])} palavras{capitulo}\n"
                      f"O QUE SE VÊ: {descricao}\nFALA ORIGINAL: {fala}")
    return (
        f"Você é narrador de vídeos de YouTube sobre games e lives, em português do Brasil. Vai narrar, com as SUAS PRÓPRIAS "
        f"PALAVRAS, um vídeo{quem} montado com {len(cenas)} cenas. O áudio original será REMOVIDO: só a sua narração toca, "
        "e o texto de cada cena precisa caber no tempo dela (respeite o máximo de palavras).\n\n"
        + (f"ASSUNTO DA HISTÓRIA: {tema}\n" if tema else "")
        + (f"TÍTULO: {titulo}\n" if titulo else "")
        + "\nCONTE A HISTÓRIA com começo, meio e fim, ligando uma cena à outra (sem repetir o mesmo começo de frase). Fale como "
        "narrador, em terceira pessoa.\n\n"
        "REGRAS:\n"
        "- Use SÓ o que está em O QUE SE VÊ e na FALA ORIGINAL (fatos, nomes, números). NÃO invente nada; se faltar informação, "
        "narre de forma geral.\n"
        "- Reescreva: não copie frases inteiras da fala original.\n"
        "- Sem palavrão, xingamento ou ataque a pessoas; sem saudação, sem pedir like nem inscrição, sem emojis, hashtags, "
        "aspas ou listas.\n"
        "- Se a cena não tem o que narrar, escreva uma frase curta de ligação.\n\n"
        "CENAS:\n" + "\n\n".join(linhas) + "\n\n"
        'Responda APENAS com JSON válido neste formato: {"cenas": [{"n": 1, "texto": "narração da cena 1"}]}'
    )


def interpretar(dados, cenas):
    """{n: texto} a partir do JSON da IA, limitado ao máximo de palavras de cada cena. None se não serve (nunca levanta erro).

    Cena sem texto da IA usa o capítulo dela (se for curto); se nenhuma cena tiver texto, devolve None.
    """
    if not isinstance(dados, dict) or not isinstance(dados.get("cenas"), list):
        return None
    por_n = {}
    for item in dados["cenas"]:
        if not isinstance(item, dict):
            continue
        try:
            n = int(item.get("n"))
        except (TypeError, ValueError):
            continue
        texto = _limpo(item.get("texto"))
        if texto and n not in por_n:
            por_n[n] = texto
    saida = {}
    for c in cenas:
        limite = limite_palavras(c["duracao"])
        texto = por_n.get(c["n"]) or _limpo(c.get("capitulo"))
        if texto and len(texto.split()) >= 2:
            saida[c["n"]] = cortar_texto(texto, limite)
    return saida if any(c["n"] in por_n for c in cenas) else None


def ajustar(duracao_cena, duracao_voz):
    """Como encaixar a voz na cena: {"estica", "tempo_audio", "cortar"}.

    Cabe: nada muda. Não cabe: a cena fica mais lenta até ESTICA_MAX; ainda não cabe: a voz acelera até TEMPO_AUDIO_MAX;
    ainda não cabe: `cortar` = True (o motor encurta o texto e fala de novo).
    """
    d, v = float(duracao_cena), float(duracao_voz)
    sobras = ATRASO_VOZ_S + MARGEM_FIM_S
    if v + sobras <= d:
        return {"estica": 1.0, "tempo_audio": 1.0, "cortar": False}
    estica = (v + sobras) / d
    if estica <= ESTICA_MAX:
        return {"estica": round(estica, 3), "tempo_audio": 1.0, "cortar": False}
    janela = d * ESTICA_MAX - sobras
    tempo = v / janela if janela > 0 else TEMPO_AUDIO_MAX + 1
    if tempo <= TEMPO_AUDIO_MAX:
        return {"estica": ESTICA_MAX, "tempo_audio": round(max(tempo, 1.0), 3), "cortar": False}
    return {"estica": ESTICA_MAX, "tempo_audio": TEMPO_AUDIO_MAX, "cortar": True}


def fracao_que_cabe(duracao_cena, duracao_voz):
    """Que parte da fala cabe na cena no limite (esticada e com a voz acelerada): para encurtar o texto antes de falar de novo."""
    janela = (float(duracao_cena) * ESTICA_MAX - ATRASO_VOZ_S - MARGEM_FIM_S) * TEMPO_AUDIO_MAX
    return max(0.2, min(1.0, 0.95 * janela / max(float(duracao_voz), 0.01)))


def encurtar(texto, fracao):
    """Fica com a primeira `fracao` das palavras (mínimo PALAVRAS_MIN), terminando numa frase inteira se possível."""
    palavras = texto.split()
    manter = max(PALAVRAS_MIN, int(len(palavras) * fracao))
    return cortar_texto(texto, manter)


def palavras_com_tempo(texto, eventos, duracao_voz):
    """[{word, start, end}] relativos ao começo da voz: dos eventos do edge-tts (WordBoundary) ou, sem eles, distribuídos."""
    tokens = texto.split()
    if not tokens:
        return []
    eventos = [e for e in eventos or [] if e.get("type") == "WordBoundary" and str(e.get("text") or "").strip()]
    if len(eventos) >= max(1, int(len(tokens) * 0.6)):
        saida = []
        for e in eventos:
            inicio = max(0.0, float(e["offset"]))
            fim = inicio + max(0.05, float(e.get("duration") or 0.2))
            saida.append({"word": str(e["text"]).strip(), "start": round(inicio, 3), "end": round(fim, 3)})
        return saida
    pesos = [max(1, len(t)) for t in tokens]                                  # sem eventos: o tempo de cada palavra segue o tamanho dela
    total, cursor, saida = float(sum(pesos)), 0.0, []
    for token, peso in zip(tokens, pesos):
        fatia = float(duracao_voz) * peso / total
        saida.append({"word": token, "start": round(cursor, 3), "end": round(cursor + fatia, 3)})
        cursor += fatia
    return saida


def segmentos_da_narracao(palavras, inicio_s, tempo_audio=1.0, atraso_s=ATRASO_VOZ_S):
    """Linhas de legenda (formato do projeto: start/end/text/words) na linha do tempo do vídeo.

    `inicio_s`: onde a cena começa no vídeo final; a voz entra `atraso_s` depois e anda `tempo_audio` vezes mais rápida.
    Cada linha tem no máximo GRUPO_LEGENDA palavras e quebra no fim de frase.
    """
    tempo_audio = max(float(tempo_audio), 0.01)
    saida, grupo = [], []

    def fechar():
        if not grupo:
            return
        saida.append({"start": grupo[0]["start"], "end": grupo[-1]["end"], "text": " ".join(w["word"] for w in grupo),
                      "words": [dict(w) for w in grupo]})
        grupo.clear()

    for w in palavras:
        grupo.append({"word": w["word"], "start": round(inicio_s + atraso_s + w["start"] / tempo_audio, 3),
                      "end": round(inicio_s + atraso_s + w["end"] / tempo_audio, 3)})
        if len(grupo) >= GRUPO_LEGENDA or re.search(r"[.!?…]$", w["word"]):
            fechar()
    fechar()
    return saida

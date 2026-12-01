"""A HISTÓRIA do vídeo longo: a IA escolhe os momentos que se CONECTAM, e o código faz as contas (só biblioteca padrão).

Antes, o vídeo longo era os trechos de maior nota, cada um isolado, em ordem cronológica: virava uma colagem aleatória.
Agora, entre os momentos reais que passaram na nota, a IA monta UMA história (mesmo assunto, mesma situação, causa e
consequência) e deixa de fora os que não têm ligação com o resto, mesmo com nota alta. Para cada escolhido ela escreve um
CAPÍTULO (título curto que diz o que acontece naquele ponto e liga ao anterior); o capítulo vira o título que aparece
no começo do momento, entra na abertura narrada e nos capítulos da descrição.

Regras (iguais às do resto do projeto):
  * a IA só ESCOLHE entre candidatos reais numerados; nunca calcula tempo nem inventa trecho;
  * o código valida tudo (ids, sobreposição, duração-alvo) e completa com os melhores restantes se a IA escolher pouco;
  * a ordem final é cronológica (a história acontece na ordem em que aconteceu);
  * momentos escolhidos com menos de FOLGA_CENA_S entre eles viram UMA cena contínua (sem pulo no meio de uma situação);
  * IA fora do ar ou resposta ruim: quem chama volta à escolha só por nota (`selecao.selecionar`).
"""
from .selecao import FOLGA_ULTIMO_S, NOTA_MINIMA, MIN_MOMENTOS, _intervalo, montar_resumo

MAX_CANDIDATOS = 40              # quantos momentos a IA vê (os de maior nota)
MIN_CANDIDATOS = 3               # com menos que isso não há o que escolher
TEXTO_MAX = 450                  # caracteres da fala de cada momento no pedido
FOLGA_CENA_S = 12.0              # entre dois escolhidos: menos que isso e os dois viram uma cena só
CAPITULO_MAX = 60
TEMA_MAX = 120
TITULO_MAX = 100


def _limpo(valor, maximo):
    texto = "".join(c for c in str(valor or "") if ord(c) >= 32 and ord(c) != 127)
    return " ".join(texto.split()).strip(" \"'“”*#")[:maximo].strip()


def _fala(cand):
    return " ".join(str(cand.get("text") or cand.get("texto") or "").split())


def candidatos_para_ia(candidatos, nota_minima=NOTA_MINIMA, maximo=MAX_CANDIDATOS):
    """Os `maximo` momentos de maior nota (>= nota_minima), em ORDEM CRONOLÓGICA. O id de cada um é a posição (1..n)."""
    elegiveis = []
    for cand in candidatos or []:
        dados = _intervalo(cand)
        if dados is not None and round(dados[2], 1) >= nota_minima:
            elegiveis.append((dados, cand))
    elegiveis.sort(key=lambda item: (-item[0][2], item[0][0]))
    melhores = elegiveis[:maximo]
    melhores.sort(key=lambda item: item[0][0])
    saida = []
    for (inicio, fim, nota), cand in melhores:
        item = dict(cand)
        item["start"], item["end"], item["duration"], item["score"] = inicio, fim, fim - inicio, nota
        saida.append(item)
    return saida


def montar_prompt(lista, alvo_s, streamer=None):
    """O pedido à IA: os momentos numerados (minuto, duração, nota e a fala exata) e como montar a história."""
    base = min(c["start"] for c in lista)
    linhas = []
    for n, c in enumerate(lista, 1):
        fala = _fala(c)[:TEXTO_MAX] or "(sem fala)"
        linhas.append(f"[{n}] minuto {(c['start'] - base) / 60:.1f} · {c['duration']:.0f}s · nota {float(c['score']):.1f}: {fala}")
    minimo, maximo = alvo_s * 0.9 / 60, (alvo_s + FOLGA_ULTIMO_S) / 60
    quem = f" de {streamer}" if streamer else ""
    return (
        f"Você é editor de vídeos de MELHORES MOMENTOS{quem} para o YouTube. Abaixo estão {len(lista)} MOMENTOS REAIS de uma "
        "live/gameplay, numerados, em ordem cronológica. Cada um traz o minuto em que acontece, a duração, a nota de "
        "potencial e a transcrição EXATA do que foi dito.\n\n"
        "Seu trabalho: montar UMA história com começo, meio e fim, e não uma colagem aleatória. Escolha os momentos que se "
        "CONECTAM (mesmo assunto, mesma situação ou desafio, causa e consequência; momentos vizinhos no tempo costumam ser "
        "da mesma cena) e DEIXE DE FORA os que não têm ligação com os outros, mesmo que tenham nota alta. Prefira uma "
        "história clara a muitos assuntos soltos.\n\n"
        f"Duração: a soma das durações dos escolhidos deve ficar entre {minimo:.1f} e {maximo:.1f} minutos (use as durações "
        "indicadas). Os momentos serão exibidos em ordem cronológica.\n\n"
        "MOMENTOS:\n" + "\n".join(linhas) + "\n\n"
        "Responda APENAS com JSON válido neste formato:\n"
        '{"tema": "o assunto da história em uma frase", "titulo": "título do vídeo, até 70 caracteres", '
        '"momentos": [{"id": 3, "capitulo": "TÍTULO CURTO DO CAPÍTULO"}]}\n\n'
        "Regras:\n"
        "- id: o número do momento; use SÓ números da lista e não repita.\n"
        "- capitulo: até 6 palavras, diz o que acontece nesse ponto da história e, quando fizer sentido, liga ao capítulo "
        "anterior (ex.: \"Mas aí o plano falha\"). Baseie-se SÓ na transcrição: NÃO invente fatos, nomes nem acontecimentos.\n"
        "- tema e titulo também só podem usar o que está nas transcrições."
    )


def interpretar(dados, n):
    """{"tema", "titulo", "itens": [(id, capitulo), ...]} a partir do JSON da IA, ou None se não serve (nunca levanta erro)."""
    if not isinstance(dados, dict) or not isinstance(dados.get("momentos"), list):
        return None
    itens, vistos = [], set()
    for item in dados["momentos"]:
        if not isinstance(item, dict):
            continue
        try:
            numero = int(item.get("id"))
        except (TypeError, ValueError):
            continue
        if not 1 <= numero <= n or numero in vistos:
            continue
        vistos.add(numero)
        itens.append((numero, _limpo(item.get("capitulo"), CAPITULO_MAX)))
    if len(itens) < MIN_MOMENTOS:
        return None
    return {"tema": _limpo(dados.get("tema"), TEMA_MAX), "titulo": _limpo(dados.get("titulo"), TITULO_MAX), "itens": itens}


def _sobrepoe(a, b):
    return a["start"] < b["end"] and b["start"] < a["end"]


def juntar_cenas(escolhidos, folga_s=FOLGA_CENA_S):
    """Une em UMA cena os momentos seguidos com menos de `folga_s` entre eles (o trecho do meio entra: não há pulo).

    Só une momentos do mesmo vídeo (`fonte_n`) e que saem do vídeo base (cortes de live são arquivos separados e não se unem).
    """
    cenas = []
    for cand in sorted(escolhidos, key=lambda c: c["start"]):
        anterior = cenas[-1] if cenas else None
        if (anterior is not None and not cand.get("arquivo") and not anterior.get("arquivo")
                and anterior.get("fonte_n") == cand.get("fonte_n") and cand["start"] - anterior["end"] <= folga_s):
            anterior["end"] = max(anterior["end"], cand["end"])
            anterior["duration"] = anterior["end"] - anterior["start"]
            anterior["score"] = max(float(anterior["score"]), float(cand["score"]))
            anterior["cenas"] = anterior.get("cenas", 1) + 1
            if not anterior.get("capitulo") and cand.get("capitulo"):
                anterior["capitulo"] = cand["capitulo"]
            junto = " ".join(t for t in (_fala(anterior), _fala(cand)) if t)
            anterior["text"] = junto
            anterior.pop("texto", None)
        else:
            cenas.append(dict(cand))
    return cenas


def _fechar(itens, folga_s):
    cenas = juntar_cenas(itens, folga_s)
    return cenas, sum(c["duration"] for c in cenas)


def escolher(lista, plano, alvo_s, nota_minima=NOTA_MINIMA, folga_cena_s=FOLGA_CENA_S):
    """Aplica o plano da IA sobre `lista` (de `candidatos_para_ia`). Devolve (escolhidos cronológicos, resumo).

    O `resumo` é o de `selecao.selecionar` mais `historia`: {tema, titulo, ia (quantos a IA escolheu), completados (quantos o
    código acrescentou por nota), cenas_juntas}. Passos: valida e tira sobreposição; se passar do máximo, tira os de menor nota;
    se ficar abaixo de 90% do alvo, completa com os melhores restantes; une as cenas seguidas; cada escolhido leva `capitulo`.
    """
    alvo_s = float(alvo_s)
    maximo = alvo_s + FOLGA_ULTIMO_S
    itens = []
    for numero, capitulo in plano["itens"]:
        cand = dict(lista[numero - 1])
        if any(_sobrepoe(cand, o) for o in itens):
            continue
        cand["capitulo"] = capitulo
        itens.append(cand)
    ia = len(itens)

    cenas, total = _fechar(itens, folga_cena_s)
    while total > maximo and len(itens) > MIN_MOMENTOS:             # passou: tira o de menor nota (a espinha da história fica)
        itens.remove(min(itens, key=lambda c: (float(c["score"]), -c["start"])))
        cenas, total = _fechar(itens, folga_cena_s)

    completados = 0
    if total < alvo_s * 0.9:                                        # a IA escolheu pouco: completa com os melhores que sobram
        sobras = sorted((c for c in lista if not any(_sobrepoe(c, o) for o in itens)),
                        key=lambda c: (-float(c["score"]), c["start"]))
        for cand in sobras:
            if total >= alvo_s:
                break
            if any(_sobrepoe(cand, o) for o in itens):
                continue
            teste = itens + [dict(cand, capitulo="")]
            cenas_teste, total_teste = _fechar(teste, folga_cena_s)
            if total_teste > maximo:
                continue
            itens, cenas, total, completados = teste, cenas_teste, total_teste, completados + 1

    escolhidos = sorted(cenas, key=lambda c: c["start"])
    resumo = montar_resumo(escolhidos, total, alvo_s, nota_minima, len(lista))
    resumo["historia"] = {"tema": plano.get("tema") or "", "titulo": plano.get("titulo") or "", "ia": ia,
                          "completados": completados, "cenas_juntas": sum(c.get("cenas", 1) - 1 for c in escolhidos)}
    return escolhidos, resumo

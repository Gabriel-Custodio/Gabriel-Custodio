"""A IA que ASSISTE o trecho antes de ele virar corte: imagem + fala juntas (a ideia da skill /watch dentro do produto).

A skill /watch (.claude/skills/watch) é para quem desenvolve: ela tira quadros e a transcrição e o Claude Code olha.
No produto não há Claude, então quem olha é o modelo de VISÃO do Groq (a mesma GROQ_API_KEY, nenhuma chave nova):

  1. tira QUADROS quadros espalhados pelo trecho (ffmpeg);
  2. junta todos num MOSAICO numerado com o segundo de cada quadro (Pillow): uma imagem só por chamada, porque o
     modelo de visão aceita poucas imagens por pedido;
  3. manda o mosaico + a fala exata do trecho e pergunta: o que se vê, a nota do trecho COMO VÍDEO, se imagem e fala
     fazem sentido juntas e se ele deve ser descartado (menu, tela de carregamento, tela parada, grito solto sem contexto).

Quem usa:
  * geração normal (modo Gameplay) e vídeo longo: os melhores candidatos são assistidos; a nota final mistura a nota da
    fala (PESO_FALA) com a da visão (PESO_VISAO) e o vetado sai da lista. Uma análise serve aos cortes e ao vídeo longo;
  * modos "áudio original" e "narração IA": a nota deles é de outra escala, então a visão só veta;
  * monitor de lives: cada corte que passou da régua (7,6) é assistido; vetado = descartado como os de nota baixa.

Desligar: CORTES_VISAO=0 no .env (volta ao comportamento de antes). Sem chave do Groq, nada disso roda.
Nada aqui derruba a geração: qualquer falha (ffmpeg, rede, resposta sem JSON) devolve None e o candidato segue como antes.
"""
import base64
import os
import re
import subprocess
from pathlib import Path

QUADROS = 6                     # quadros por trecho (espalhados por igual)
COLUNAS = 3                     # mosaico 3 x 2
QUADRO_LARGURA = 512            # cada quadro no mosaico: 512 x 288 (16:9); o mosaico fica com 1536 x 576
QUADRO_ALTURA = 288
PESO_FALA = 0.6                 # nota final = 0,6 x nota da fala + 0,4 x nota da visão
PESO_VISAO = 0.4
PENALIDADE_INCOERENTE = 1.0     # imagem e fala não batem: tira 1 ponto da nota final
MAX_CORTES = 12                 # quantos candidatos são assistidos para os cortes curtos (cada um = 1 chamada)
MAX_LONGO = 16                  # quantos, quando a mesma análise também alimenta o vídeo longo
TEXTO_MAX_CHARS = 1800          # quanto da fala vai junto
FALHAS_PARA_DESISTIR = 2        # 2 falhas SEGUIDAS (modelo fora do ar, sem rede, limite da Groq): não tenta o resto do lote
DESLIGADO = {"0", "false", "nao", "não", "off", "no"}


def _valor_env(nome, raiz=None):
    """Variável de ambiente ou, se não houver, a linha do .env da pasta do projeto (o monitor não carrega o .env)."""
    valor = os.environ.get(nome)
    if valor is not None:
        return valor
    try:
        for linha in (Path(raiz or Path(__file__).parent) / ".env").read_text(encoding="utf-8-sig", errors="replace").splitlines():
            linha = linha.strip()
            if linha.startswith("export "):
                linha = linha[7:].strip()
            if linha.startswith(nome) and "=" in linha and linha.split("=", 1)[0].strip() == nome:
                return linha.split("=", 1)[1].strip().strip('"').strip("'")
    except OSError:
        pass
    return None


def ligada(chave, raiz=None):
    """True se a IA deve assistir: há chave do Groq e CORTES_VISAO não está desligado."""
    if not chave:
        return False
    return (_valor_env("CORTES_VISAO", raiz) or "1").strip().lower() not in DESLIGADO


def tempos_dos_quadros(inicio, fim, n=QUADROS):
    """n instantes no meio de n fatias iguais do trecho (nunca o primeiro nem o último quadro, que costumam ser corte seco)."""
    inicio, fim = float(inicio), float(fim)
    if fim <= inicio or n <= 0:
        return []
    passo = (fim - inicio) / n
    return [round(inicio + (i + 0.5) * passo, 2) for i in range(n)]


def _executar_padrao(cmd):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=60, encoding="utf-8", errors="replace")
    except (OSError, subprocess.TimeoutExpired):
        return False
    return r.returncode == 0


def extrair_quadros(ffmpeg, video, inicio, fim, pasta, executar=None, n=QUADROS, prefixo="q"):
    """[(segundo, caminho)] dos quadros que saíram. `executar(cmd)` -> verdadeiro se deu certo."""
    executar = executar or _executar_padrao
    pasta = Path(pasta)
    pasta.mkdir(parents=True, exist_ok=True)
    saida = []
    for i, t in enumerate(tempos_dos_quadros(inicio, fim, n)):
        arq = pasta / f"{prefixo}_{i:02d}.jpg"
        cmd = [str(ffmpeg), "-y", "-hide_banner", "-loglevel", "error", "-ss", f"{t:.2f}", "-i", str(video),
               "-frames:v", "1", "-vf", f"scale={QUADRO_LARGURA}:-2", "-q:v", "4", str(arq)]
        try:
            executar(cmd)
        except Exception:                                    # noqa: BLE001 - um quadro a menos não derruba nada
            continue
        if arq.is_file() and arq.stat().st_size > 0:
            saida.append((t, arq))
    return saida


def _rotulo(i, segundo):
    m, s = divmod(int(round(segundo)), 60)
    return f"{i}  {m}:{s:02d}"


def montar_mosaico(quadros, saida, inicio=0.0):
    """Junta os quadros num mosaico numerado (o segundo é contado a partir do início do trecho). Caminho ou None."""
    try:
        from PIL import Image, ImageDraw, ImageFont
    except ImportError:
        return None
    if not quadros:
        return None
    linhas = (len(quadros) + COLUNAS - 1) // COLUNAS
    colunas = min(COLUNAS, len(quadros))
    mosaico = Image.new("RGB", (colunas * QUADRO_LARGURA, linhas * QUADRO_ALTURA), (0, 0, 0))
    try:
        fonte = ImageFont.truetype("arial.ttf", 26)
    except OSError:
        try:
            fonte = ImageFont.truetype("DejaVuSans-Bold.ttf", 26)
        except OSError:
            fonte = ImageFont.load_default()
    desenho = ImageDraw.Draw(mosaico)
    for i, (segundo, caminho) in enumerate(quadros):
        try:
            with Image.open(caminho) as img:
                img = img.convert("RGB")
                img.thumbnail((QUADRO_LARGURA, QUADRO_ALTURA))
                x = (i % COLUNAS) * QUADRO_LARGURA + (QUADRO_LARGURA - img.width) // 2
                y = (i // COLUNAS) * QUADRO_ALTURA + (QUADRO_ALTURA - img.height) // 2
                mosaico.paste(img, (x, y))
        except OSError:
            continue
        x0, y0 = (i % COLUNAS) * QUADRO_LARGURA, (i // COLUNAS) * QUADRO_ALTURA
        texto = _rotulo(i + 1, float(segundo) - float(inicio))
        caixa = desenho.textbbox((0, 0), texto, font=fonte)
        desenho.rectangle([x0, y0, x0 + caixa[2] - caixa[0] + 16, y0 + caixa[3] - caixa[1] + 14], fill=(0, 0, 0))
        desenho.text((x0 + 8 - caixa[0], y0 + 7 - caixa[1]), texto, font=fonte, fill=(255, 255, 0))
    saida = Path(saida)
    saida.parent.mkdir(parents=True, exist_ok=True)
    try:
        mosaico.save(saida, "JPEG", quality=80)
    except OSError:
        return None
    return saida


def montar_mensagens(mosaico, texto, duracao, n_quadros, contexto=""):
    """O pedido para o modelo de visão: instruções + a fala + o mosaico (base64)."""
    b64 = base64.b64encode(Path(mosaico).read_bytes()).decode("ascii")
    fala = (texto or "").strip()[:TEXTO_MAX_CHARS] or "(sem fala no trecho)"
    instrucoes = (
        "Você é um editor especialista em Shorts/TikTok/Reels de games e lives. Você vai ASSISTIR um trecho de "
        f"{duracao:.0f} segundos: a imagem é um mosaico com {n_quadros} quadros do trecho, em ordem, cada um com o número "
        "e o minuto:segundo dentro do trecho. Abaixo está a fala EXATA do trecho. Avalie o trecho COMO VÍDEO, juntando o "
        "que se vê e o que se ouve.\n\n"
        + (f"CONTEXTO (não é fato do vídeo): {contexto}\n\n" if contexto else "")
        + f"FALA:\n{fala}\n\n"
        "Responda APENAS com JSON válido neste formato:\n"
        '{"nota": 7.5, "o_que_se_ve": "1 frase, só o que dá para ver", "coerente": true, "descartar": false, '
        '"motivo": "curto, máx 60 caracteres"}\n\n'
        "Regras:\n"
        "- nota: de 0 a 10, o potencial viral do trecho como vídeo (ação, reação, vitória, fail, susto, risada, algo "
        "surpreendente na tela ou na fala).\n"
        "- o_que_se_ve: descreva SÓ o que aparece nos quadros; não invente nomes nem acontecimentos.\n"
        "- coerente: true se a imagem e a fala fazem sentido juntas e o trecho dá para entender sozinho.\n"
        "- descartar: true SOMENTE se a maior parte dos quadros for menu, tela de carregamento, pausa, tela preta ou "
        "imagem parada sem nada acontecendo E a fala também não tiver graça; ou se o trecho for só um grito/barulho "
        "solto sem contexto nenhum. Na dúvida, false."
    )
    return [{"role": "user", "content": [
        {"type": "text", "text": instrucoes},
        {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}},
    ]}]


def _extrair_json(texto):
    if not texto:
        return None
    limpo = re.sub(r"<think>.*?</think>", "", str(texto), flags=re.DOTALL).strip()
    limpo = re.sub(r"^```(?:json)?\s*|\s*```$", "", limpo)
    inicio, fim = limpo.find("{"), limpo.rfind("}")
    if inicio == -1 or fim <= inicio:
        return None
    try:
        import json
        dados = json.loads(limpo[inicio:fim + 1])
    except ValueError:
        return None
    return dados if isinstance(dados, dict) else None


def _booleano(valor, padrao):
    if isinstance(valor, bool):
        return valor
    if isinstance(valor, str):
        v = valor.strip().lower()
        if v in ("true", "sim", "yes", "1"):
            return True
        if v in ("false", "nao", "não", "no", "0"):
            return False
    return padrao


def interpretar(resposta):
    """{"nota", "o_que_se_ve", "coerente", "descartar", "motivo"} ou None se a resposta não serve."""
    dados = _extrair_json(resposta)
    if not dados:
        return None
    try:
        nota = float(dados.get("nota"))
    except (TypeError, ValueError):
        return None
    if nota != nota:                                         # NaN
        return None
    return {
        "nota": round(max(0.0, min(10.0, nota)), 1),
        "o_que_se_ve": " ".join(str(dados.get("o_que_se_ve") or "").split())[:200],
        "coerente": _booleano(dados.get("coerente"), True),
        "descartar": _booleano(dados.get("descartar"), False),
        "motivo": " ".join(str(dados.get("motivo") or "").split())[:60],
    }


def montar_mensagens_descricao(mosaico, texto, duracao, n_quadros, contexto=""):
    """O pedido para DESCREVER a cena (o que acontece, em ordem): a base da narração do vídeo recriado."""
    b64 = base64.b64encode(Path(mosaico).read_bytes()).decode("ascii")
    fala = (texto or "").strip()[:TEXTO_MAX_CHARS] or "(sem fala no trecho)"
    instrucoes = (
        f"Você vai ASSISTIR uma cena de {duracao:.0f} segundos de um vídeo (jogo/live): a imagem é um mosaico com {n_quadros} "
        "quadros da cena, em ordem, cada um com o número e o minuto:segundo dentro da cena. Abaixo está a fala EXATA da cena.\n\n"
        + (f"CONTEXTO (não é fato do vídeo): {contexto}\n\n" if contexto else "")
        + f"FALA:\n{fala}\n\n"
        "Descreva o que ACONTECE na cena, em ordem, em até 3 frases curtas, em português do Brasil. Conte só o que dá para ver "
        "nos quadros (e o que a fala confirma): ações, resultado, reações, textos na tela. NÃO invente nomes, números nem "
        "acontecimentos que não apareçam.\n\n"
        'Responda APENAS com JSON válido neste formato: {"descricao": "..."}'
    )
    return [{"role": "user", "content": [
        {"type": "text", "text": instrucoes},
        {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}},
    ]}]


def interpretar_descricao(resposta):
    """{"descricao"} ou None se a resposta não serve."""
    dados = _extrair_json(resposta)
    if not dados:
        return None
    texto = " ".join(str(dados.get("descricao") or "").split())[:500]
    return {"descricao": texto} if texto else None


def quadros_da_cena(duracao):
    """Mais quadros para cenas mais longas (1 a cada ~10 s), de 6 a 9 (mosaico 3x2 ou 3x3)."""
    return max(QUADROS, min(9, int(round(float(duracao) / 10.0))))


def descrever(video, inicio, fim, texto, *, ffmpeg, chat, pasta, executar=None, contexto="", prefixo="d"):
    """A IA assiste a cena e diz o que acontece. {"descricao"} ou None (nunca levanta erro)."""
    return assistir(video, inicio, fim, texto, ffmpeg=ffmpeg, chat=chat, pasta=pasta, executar=executar, contexto=contexto,
                    prefixo=prefixo, montar=montar_mensagens_descricao, ler=interpretar_descricao,
                    quadros=quadros_da_cena(float(fim) - float(inicio)))


def assistir(video, inicio, fim, texto, *, ffmpeg, chat, pasta, executar=None, contexto="", prefixo="q",
             montar=None, ler=None, quadros=QUADROS):
    """Assiste o trecho [inicio, fim] do vídeo. `chat(mensagens)` -> texto da resposta (ou None).

    Devolve o veredito (ver `interpretar`) ou None se não deu para assistir. Os quadros e o mosaico são apagados.
    `montar`/`ler`/`quadros`: outro pedido e outro leitor da resposta (a descrição da cena usa os seus).
    """
    montar, ler = montar or montar_mensagens, ler or interpretar
    pasta = Path(pasta)
    frames, mosaico = [], None
    try:
        frames = extrair_quadros(ffmpeg, video, inicio, fim, pasta, executar, n=quadros, prefixo=prefixo)
        if len(frames) < 2:
            return None
        mosaico = montar_mosaico(frames, pasta / f"{prefixo}_mosaico.jpg", inicio)
        if not mosaico:
            return None
        resposta = chat(montar(mosaico, texto, float(fim) - float(inicio), len(frames), contexto))
        return ler(resposta)
    except Exception:                                        # noqa: BLE001 - assistir nunca derruba a geração
        return None
    finally:
        for _, arq in frames:
            try:
                Path(arq).unlink()
            except OSError:
                pass
        if mosaico:
            try:
                Path(mosaico).unlink()
            except OSError:
                pass


def revisar(candidatos, assistir_um, limite, *, combinar=True, log=print):
    """Assiste os `limite` primeiros candidatos (a lista chega ordenada pela nota, maior primeiro).

    `assistir_um(candidato)` -> veredito ou None. Vetado sai da lista; com `combinar`, a nota (`score`, 0-10) vira
    PESO_FALA x nota da fala + PESO_VISAO x nota da visão (- PENALIDADE_INCOERENTE se não bate) e a lista é reordenada.
    Sem `combinar` (nota de outra escala) a ordem fica e a visão só veta. Quem não foi assistido segue como estava.
    """
    saida, vistos, vetados, falhas, desistiu = [], 0, 0, 0, False
    for i, cand in enumerate(candidatos):
        if i >= limite or desistiu:
            saida.append(cand)                               # fora do limite, ou a visão não responde: segue como estava
            continue
        veredito = assistir_um(cand)
        if veredito is None:
            falhas += 1                                      # falhas SEGUIDAS: um sucesso zera a conta
            saida.append(cand)
            if falhas >= FALHAS_PARA_DESISTIR:
                desistiu = True
                if vistos:                                   # (sem nenhum visto, o aviso final já diz tudo)
                    log(f"   ⚠️  A IA parou de assistir: {falhas} trechos seguidos sem resposta (limite da Groq ou rede). "
                        "Os trechos restantes seguem só com a nota da fala.")
            continue
        falhas = 0
        vistos += 1
        inicio = float(cand.get("start") or 0)
        if veredito["descartar"]:
            vetados += 1
            log(f"      🚫 Visão descartou {inicio / 60:.1f}min: {veredito['motivo'] or veredito['o_que_se_ve'] or 'sem motivo'}")
            continue
        cand = dict(cand)
        cand["visao"] = veredito
        if combinar:
            fala = float(cand.get("score") or 0)
            cand["score_fala"] = fala
            nota = PESO_FALA * fala + PESO_VISAO * veredito["nota"] - (0 if veredito["coerente"] else PENALIDADE_INCOERENTE)
            cand["score"] = round(max(0.0, min(10.0, nota)), 2)
        log(f"      👁️  {inicio / 60:.1f}min: visão {veredito['nota']:.1f}"
            + (f" → nota {cand['score']:.1f}" if combinar else "")
            + (" (imagem e fala não batem)" if not veredito["coerente"] else "")
            + (f" | {veredito['o_que_se_ve']}" if veredito["o_que_se_ve"] else ""))
        saida.append(cand)
    if combinar:
        saida.sort(key=lambda c: float(c.get("score") or 0), reverse=True)
    if vistos or vetados:
        log(f"   👁️  A IA assistiu {vistos} trecho(s) (imagem + fala); {vetados} descartado(s) pelo que se viu")
    elif candidatos and limite:
        log("   ⚠️  A IA não conseguiu assistir os trechos (segue só com a nota da fala)")
    return saida

"use strict";
/* Narração do menu Editar (cortes e vídeos longos): blocos de roteiro lidos pela voz da IA, cada um começando num ponto do
   vídeo, e onde entra a chamada final (no fim ou por cima de um ponto). Os tempos são os do vídeo BRUTO (o do player e da
   linha do tempo); o servidor leva cada ponto para o vídeo aparado. Usa $, post, edVideo, edApi, edLongo, ED e tlFormatar. */

const NARR = (() => {
  const MAX_BLOCOS = 12, TEXTO_MAX = 800, PALAVRAS_POR_SEGUNDO = 2.5;   // = narracao.py
  const S = { blocos: [] };
  const lista = $("ed-narr-lista");

  const duracaoVideo = () => (Number.isFinite(edVideo.duration) ? edVideo.duration : 0);
  const agora = () => Math.max(0, Math.round((edVideo.currentTime || 0) * 10) / 10);
  const estimativa = (texto) => (String(texto || "").trim() ? String(texto).trim().split(/\s+/).length / PALAVRAS_POR_SEGUNDO : 0);
  const formatar = (t) => tlFormatar(t, true);

  /* "1:23.4", "01:02:03" ou "83.4" -> segundos (null se não der para ler) */
  function lerTempo(valor) {
    const txt = String(valor || "").trim().replace(",", ".");
    if (!txt) return null;
    const partes = txt.split(":");
    if (partes.length > 3 || partes.some((p) => !/^\d+(\.\d+)?$/.test(p))) return null;
    return partes.reduce((total, p) => total * 60 + parseFloat(p), 0);
  }

  function erro(msg) { $("ed-narr-erro").textContent = msg || ""; $("ed-narr-erro").hidden = !msg; }

  function campoTempo(valor, aoMudar) {
    const inp = document.createElement("input");
    inp.type = "text"; inp.inputMode = "decimal"; inp.size = 8; inp.value = formatar(valor);
    inp.addEventListener("change", () => {
      const t = lerTempo(inp.value);
      if (t === null) { inp.value = formatar(valor); return; }
      aoMudar(t);
    });
    return inp;
  }

  function botao(texto, titulo, fn) {
    const b = document.createElement("button");
    b.type = "button"; b.className = "btn"; b.textContent = texto;
    if (titulo) b.title = titulo;
    b.addEventListener("click", fn);
    return b;
  }

  /* aviso de cada bloco: quanto dura a voz e se ela encosta no próximo ou passa do fim do vídeo */
  function aviso(i) {
    const b = S.blocos[i], dur = estimativa(b.texto), fimVideo = duracaoVideo();
    if (!dur) return "Bloco vazio: não entra no vídeo.";
    let txt = `≈ ${dur.toFixed(0)} s de voz (de ${formatar(b.inicio)} a ${formatar(b.inicio + dur)}).`;
    const prox = S.blocos[i + 1];
    if (prox && b.inicio + dur > prox.inicio) txt += " Encosta no próximo bloco: o próximo começa depois que este terminar.";
    if (fimVideo && b.inicio + dur > fimVideo) txt += " Passa do fim do vídeo: a voz é cortada no fim (encurte o texto).";
    return txt;
  }

  function ordenar() { S.blocos.sort((a, b) => a.inicio - b.inicio); }

  function desenhar() {
    lista.replaceChildren(...S.blocos.map((b, i) => {
      const li = document.createElement("li");
      const topo = document.createElement("div");
      topo.className = "ed-narr-topo";
      const n = document.createElement("strong");
      n.textContent = `Narração ${i + 1}`;
      const rot = document.createElement("span");
      rot.textContent = "Começa em";
      const tempo = campoTempo(b.inicio, (t) => { b.inicio = t; ordenar(); desenhar(); });
      topo.append(n, rot, tempo,
        botao("Usar o ponto do player", "A voz começa no ponto em que o player está", () => { b.inicio = agora(); ordenar(); desenhar(); }),
        botao("Ir", "Leva o player até o começo deste bloco", () => { edVideo.currentTime = Math.min(b.inicio, duracaoVideo() || b.inicio); }),
        botao("Remover", "", () => { S.blocos.splice(i, 1); desenhar(); }));
      const area = document.createElement("textarea");
      area.rows = 3; area.maxLength = TEXTO_MAX; area.value = b.texto;
      area.placeholder = "O que a voz vai falar a partir deste ponto…";
      area.setAttribute("aria-label", `Texto da narração ${i + 1}`);
      const info = document.createElement("p");
      info.className = "ajuda ed-narr-info";
      info.textContent = aviso(i);
      area.addEventListener("input", () => { b.texto = area.value; info.textContent = aviso(i); });
      li.append(topo, area, info);
      return li;
    }));
    $("ed-narr-add").disabled = S.blocos.length >= MAX_BLOCOS;
    $("ed-narr-add").title = S.blocos.length >= MAX_BLOCOS ? `No máximo ${MAX_BLOCOS} blocos de narração.` : "";
  }

  function mostrarCta() {
    const ligado = $("ed-cta").checked, ponto = document.querySelector('input[name="ed-cta-modo"]:checked').value === "ponto";
    for (const r of document.querySelectorAll('input[name="ed-cta-modo"]')) r.disabled = !ligado;
    $("ed-cta-ponto").hidden = !(ligado && ponto);
    $("ed-cta-aviso").hidden = ligado;
  }

  function marcar(nome, valor) {
    const el = document.querySelector(`input[name="${nome}"][value="${valor}"]`);
    if (el) el.checked = true;
  }

  /* abre o editor: `op` = opções da última edição (ou null) */
  function abrir(op) {
    S.blocos = (op && Array.isArray(op.narracoes) ? op.narracoes : [])
      .filter((b) => b && typeof b.texto === "string" && typeof b.inicio === "number")
      .map((b) => ({ texto: b.texto, inicio: b.inicio }));
    ordenar();
    marcar("ed-narr-audio", op && op.audio_original === "substituir" ? "substituir" : "abaixar");
    marcar("ed-cta-modo", op && op.cta_modo === "ponto" ? "ponto" : "fim");
    $("ed-cta-inicio").value = op && typeof op.cta_inicio === "number" ? formatar(op.cta_inicio) : "";
    erro(""); $("ed-narr-estado").hidden = true;
    $("ed-narr-ia").disabled = false; $("ed-narr-ia").textContent = "IA escreve um roteiro";
    desenhar(); mostrarCta();
  }

  /* opções para mandar ao servidor (junto das outras); lança Error com a mensagem se algo estiver errado */
  function opcoes() {
    const o = {};
    const blocos = S.blocos.map((b) => ({ texto: b.texto.trim(), inicio: Math.round(b.inicio * 1000) / 1000 })).filter((b) => b.texto);
    if (blocos.length) {
      o.narracoes = blocos;
      o.audio_original = document.querySelector('input[name="ed-narr-audio"]:checked').value;
    }
    if ($("ed-cta").checked && document.querySelector('input[name="ed-cta-modo"]:checked').value === "ponto") {
      const t = lerTempo($("ed-cta-inicio").value);
      if (t === null) throw new Error("Escolha em que ponto do vídeo entra a chamada final (ex.: 00:12.5), ou deixe ela no fim.");
      o.cta_modo = "ponto"; o.cta_inicio = Math.round(t * 1000) / 1000;
    }
    return o;
  }

  $("ed-narr-add").addEventListener("click", () => {
    if (S.blocos.length >= MAX_BLOCOS) return;
    const novo = { texto: "", inicio: agora() };
    S.blocos.push(novo);
    ordenar(); desenhar();
    const area = lista.querySelectorAll("textarea")[S.blocos.indexOf(novo)];
    if (area) area.focus();
  });

  $("ed-narr-ia").addEventListener("click", async () => {
    const nome = ED.corte && ED.corte.nome;
    if (!nome) return;
    if (S.blocos.some((b) => b.texto.trim()) && !confirm("Trocar os blocos de narração atuais pelo roteiro da IA?")) return;
    erro("");
    $("ed-narr-ia").disabled = true; $("ed-narr-ia").textContent = "Pedindo à IA…";
    $("ed-narr-estado").textContent = edLongo() ? "A IA está lendo os momentos do vídeo" : "A IA está lendo a fala do corte";
    $("ed-narr-estado").hidden = false;
    try {
      const d = await post(edApi("roteiro"), { nome });
      if (!ED.corte || ED.corte.nome !== nome) return;                       // trocou de vídeo enquanto esperava
      S.blocos = (d.roteiro || []).slice(0, MAX_BLOCOS).map((b) => ({ texto: String(b.texto || ""), inicio: Number(b.inicio) || 0 }));
      const trechos = TLUI.trechos();                                         // corte aparado: o 1º bloco começa no 1º trecho mantido
      if (trechos && S.blocos.length && S.blocos[0].inicio < trechos[0][0]) S.blocos[0].inicio = trechos[0][0];
      ordenar(); desenhar();
    } catch (e) {
      erro(e.message);
    } finally {
      $("ed-narr-ia").disabled = false; $("ed-narr-ia").textContent = "IA escreve um roteiro";
      $("ed-narr-estado").hidden = true;
    }
  });

  for (const r of document.querySelectorAll('input[name="ed-cta-modo"]')) r.addEventListener("change", mostrarCta);
  $("ed-cta").addEventListener("change", mostrarCta);
  $("ed-cta-player").addEventListener("click", () => { $("ed-cta-inicio").value = formatar(agora()); });
  $("ed-cta-ir").addEventListener("click", () => {
    const t = lerTempo($("ed-cta-inicio").value);
    if (t !== null) edVideo.currentTime = Math.min(t, duracaoVideo() || t);
  });
  edVideo.addEventListener("loadedmetadata", () => { if (S.blocos.length) desenhar(); });

  return { abrir, opcoes, lerTempo };
})();

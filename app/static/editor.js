"use strict";
/* Menu "Editar" de cada corte: caixas de crop (câmera e gameplay) sobre um quadro do próprio corte bruto, prévia em
   retrato, opções (tarja, legenda, resumo, chamada final) e renderização. Usa $, api, post e carregarCortes de app.js.
   Todo texto vindo do servidor entra na página com textContent. */

const ED_LARGURA = 1080, ED_ALTURA = 1920, ED_FAIXA_ALTURA = 326;   // = TARJA_ALTURA do gerar_cortes.py (a arte animada)
const ED_LEGENDA_Y = 150;                                         // = CAM_SUBTITLE_CENTER_Y: a legenda no meio da arte
const edTarjaImg = new Image();                                   // um quadro da tarja animada, só para a prévia
edTarjaImg.onload = () => { try { edDesenharRetrato(); } catch (_) { /* editor ainda não aberto */ } };
edTarjaImg.src = "/static/tarja_previa.jpg";
const ED_MIN_LARGURA = 0.05;                       // caixa nunca menor que 5% da largura do quadro
const ED_MIN_ALTURA = 0.05;                        // nem que 5% da altura
let ED_Z = 10;

const ED = {
  lib: "cortes",                                   // "cortes" (vertical, caixas) ou "longos" (vídeo longo horizontal)
  momentos: [],                                    // vídeo longo: os momentos (para a lista ao lado da linha do tempo)
  corte: null,                                     // o corte que está sendo editado (objeto da lista)
  blocos: [],                                      // de 1 a 4 caixas empilhadas: {x, y, w, h, altura} (ver geometria)
  rec: { x: 0.1, y: 0.1, w: 0.8, h: 0.8 },        // vídeo longo: recorte livre do quadro
  tarja: true,
  manter: false,                                   // ao trocar de quadro, mantém as caixas
  timer: null,
};

const edImg = $("ed-img");
const edCanvas = $("ed-retrato");
const edCtx = edCanvas.getContext("2d");
const edDlg = $("dlg-editar");
const edVideo = $("ed-video");

const edLongo = () => ED.lib === "longos";
const edApi = (acao) => `/api/${edLongo() ? "longos" : "cortes"}/${acao}`;

/* Mostra só o que vale para o tipo de vídeo: data-so="curto" (cortes verticais) ou data-so="longo" (vídeo longo horizontal) */
function edModo(lib) {
  ED.lib = lib;
  for (const el of document.querySelectorAll("[data-so]")) el.hidden = el.dataset.so !== (lib === "longos" ? "longo" : "curto");
}

function edErro(msg) { $("ed-erro").textContent = msg || ""; $("ed-erro").hidden = !msg; }
function edEstado(msg) { $("ed-estado").textContent = msg || ""; $("ed-estado").hidden = !msg; }

// ---------------------------------------------------------------- geometria
/* De 1 a 4 caixas empilhadas no vídeo vertical, de cima para baixo (= blocos.py). Cada bloco: a caixa no quadro original
   {x, y, w, h} e a altura dele no vídeo (px). A altura do último é sempre o que sobra. A tarja fica entre o 1º e o 2º bloco
   (com um bloco só, embaixo dele). */
const ED_MAX_BLOCOS = 4, ED_BLOCO_MIN = 160;
const ED_CORES = ["#ff3cac", "#19d3da", "#ffb020", "#7cff6b"];
const edFaixa = () => (ED.tarja ? ED_FAIXA_ALTURA : 0);           // sem tarja, os blocos ficam colados
const edEspaco = () => ED_ALTURA - edFaixa();
const edImgOk = () => edImg.naturalWidth > 0 && edImg.naturalHeight > 0;

/* alturas pares, cada uma com o mínimo, e a do último = o que sobra (tirando do maior bloco se faltar espaço) */
function edNormalizarAlturas() {
  const bs = ED.blocos, n = bs.length;
  for (let i = 0; i < n - 1; i++) bs[i].altura = Math.max(ED_BLOCO_MIN, Math.round(bs[i].altura / 2) * 2);
  let resto = edEspaco() - bs.slice(0, -1).reduce((s, b) => s + b.altura, 0);
  while (resto < ED_BLOCO_MIN && n > 1) {
    let maior = 0;
    for (let i = 1; i < n - 1; i++) if (bs[i].altura > bs[maior].altura) maior = i;
    const tirar = Math.min(ED_BLOCO_MIN - resto, bs[maior].altura - ED_BLOCO_MIN);
    if (tirar <= 0) break;
    bs[maior].altura -= tirar + (tirar % 2);
    resto += tirar + (tirar % 2);
  }
  bs[n - 1].altura = resto;
}

/* onde fica cada bloco na prévia: [{y, h}], o começo da tarja e a altura da legenda (igual ao servidor) */
function edLugares() {
  const lugares = [];
  let y = 0, yFaixa = 0;
  ED.blocos.forEach((b, i) => {
    lugares.push({ y, h: b.altura });
    y += b.altura;
    if (i === 0) { yFaixa = y; y += edFaixa(); }
  });
  const legenda = ED.tarja ? yFaixa + ED_LEGENDA_Y : ED.blocos.length > 1 ? yFaixa : Math.round(ED_ALTURA * 0.78);
  return { lugares, yFaixa, legenda };
}

/* linhas de arraste: entre cada bloco e o seguinte (depois do 1º, a linha fica em cima da tarja) */
function edDivisorias() {
  const { lugares } = edLugares();
  return lugares.slice(0, -1).map((l, i) => ({ i, y: l.y + l.h }));
}

/* h/w (em frações do quadro) que mantém a proporção do espaço do bloco no vídeo vertical (caixa nova) */
function edRazao(altura) {
  return edImg.naturalWidth / ((ED_LARGURA / altura) * edImg.naturalHeight);
}

/* A caixa pode ter QUALQUER formato (uma webcam retangular, por exemplo). Se o formato for diferente do espaço dela no
   vídeo, o recorte inteiro é encaixado no espaço, com o resto preenchido por um fundo desfocado (nada é cortado nem esticado).
   Dentro de 3% de diferença ele só preenche o espaço, igual ao servidor (ENCAIXE_TOLERANCIA). */
const ED_ENCAIXE_TOLERANCIA = 0.03;
const ED_LARGURA_LONGO = 1920, ED_ALTURA_LONGO = 1080;
function edProporcaoDiferente(b) {
  if (!edImgOk() || b.w <= 0 || b.h <= 0) return false;
  const caixa = (b.w * edImg.naturalWidth) / (b.h * edImg.naturalHeight);
  return Math.abs(caixa / (ED_LARGURA / b.altura) - 1) > ED_ENCAIXE_TOLERANCIA;
}

/* Mantém a caixa dentro do quadro (largura e altura livres, com um mínimo). `c`: o objeto da caixa ou "rec". */
function edAjustar(c) {
  if (typeof c === "string") c = ED[c];
  c.w = Math.min(Math.max(c.w, ED_MIN_LARGURA), 1);
  c.h = Math.min(Math.max(c.h, ED_MIN_ALTURA), 1);
  c.x = Math.min(Math.max(c.x, 0), 1 - c.w);
  c.y = Math.min(Math.max(c.y, 0), 1 - c.h);
}

/* layout antigo (câmera + gameplay) -> 2 blocos na mesma ordem e com as mesmas alturas (= blocos.do_layout_antigo) */
function edBlocosDoAntigo(l, tarja) {
  const camH = Math.round((l.cam_altura || 600) / 2) * 2, gameH = ED_ALTURA - (tarja ? ED_FAIXA_ALTURA : 0) - camH;
  const cam = { ...l.cam, altura: camH }, game = { ...l.game, altura: gameH };
  return l.ordem === "game_primeiro" ? [game, cam] : [cam, game];
}

// ---------------------------------------------------------------- desenho
/* uma caixa por bloco sobre o quadro original, com a cor e o número dele */
function edPosicionarCaixas() {
  const area = $("ed-paisagem");
  const antigas = [...area.querySelectorAll(".ed-caixa.bloco")];
  antigas.slice(ED.blocos.length).forEach((el) => el.remove());
  ED.blocos.forEach((b, i) => {
    let el = antigas[i];
    if (!el) {
      el = document.createElement("div");
      el.className = "ed-caixa bloco";
      const rot = document.createElement("span");
      rot.className = "ed-rotulo";
      el.appendChild(rot);
      edCriarAlcas(el);
      el.addEventListener("pointerdown", (ev) => edIniciarArraste(ev, () => ED.blocos[Number(el.dataset.i)], el, false));
      area.appendChild(el);
    }
    el.dataset.i = String(i);
    const cor = ED_CORES[i % ED_CORES.length];
    el.style.borderColor = cor; el.style.color = cor; el.style.background = `${cor}1f`;
    el.querySelector(".ed-rotulo").textContent = `Caixa ${i + 1}`;
    el.title = `Caixa ${i + 1}: arraste para mover; cantos e lados mudam o tamanho (Shift mantém a proporção)`;
    el.style.left = `${b.x * 100}%`;
    el.style.top = `${b.y * 100}%`;
    el.style.width = `${b.w * 100}%`;
    el.style.height = `${b.h * 100}%`;
  });
}

/* Desenha o recorte `c` no bloco (dx, dy, dw, dh) da prévia: preenchendo o bloco, ou (encaixe) inteiro sobre um fundo desfocado.
   Com "Espelhar" ligado o conteúdo sai invertido, como no vídeo final (tarja e legenda não). */
function edDesenharBloco(c, W, H, dx, dy, dw, dh, encaixe, ctx = edCtx, img = edImg) {
  const sx = c.x * W, sy = c.y * H, sw = c.w * W, sh = c.h * H;
  ctx.save();
  ctx.beginPath(); ctx.rect(dx, dy, dw, dh); ctx.clip();
  if ($("ed-espelhar").checked) { ctx.translate(dx + dw, 0); ctx.scale(-1, 1); ctx.translate(-dx, 0); }
  if (!encaixe) {
    ctx.drawImage(img, sx, sy, sw, sh, dx, dy, dw, dh);
  } else {
    const cobre = Math.max(dw / sw, dh / sh);                // fundo: o mesmo recorte esticado até cobrir o bloco, desfocado
    try { ctx.filter = "blur(6px)"; } catch (_) { /* sem filtro: fica só mais escuro */ }
    ctx.drawImage(img, sx, sy, sw, sh, dx + (dw - sw * cobre) / 2, dy + (dh - sh * cobre) / 2, sw * cobre, sh * cobre);
    ctx.filter = "none";
    ctx.fillStyle = "rgba(0,0,0,.25)";
    ctx.fillRect(dx, dy, dw, dh);
    const cabe = Math.min(dw / sw, dh / sh);                 // frente: o recorte inteiro, centralizado
    ctx.drawImage(img, sx, sy, sw, sh, dx + (dw - sw * cabe) / 2, dy + (dh - sh * cabe) / 2, sw * cabe, sh * cabe);
  }
  ctx.restore();
}

function edTextoNaPrevia(texto, y, tamanho) {
  edCtx.fillStyle = "#fff";
  edCtx.textAlign = "center";
  edCtx.font = `bold ${tamanho}px system-ui, sans-serif`;
  edCtx.strokeStyle = "#000"; edCtx.lineWidth = 3;
  edCtx.strokeText(texto, edCanvas.width / 2, y);
  edCtx.fillText(texto, edCanvas.width / 2, y);
}

function edDesenharRetrato() {
  const k = edCanvas.width / ED_LARGURA, { lugares, yFaixa, legenda } = edLugares();
  edCtx.fillStyle = "#000";
  edCtx.fillRect(0, 0, edCanvas.width, edCanvas.height);
  if (edImgOk()) {
    const W = edImg.naturalWidth, H = edImg.naturalHeight;
    ED.blocos.forEach((b, i) => {
      edDesenharBloco(b, W, H, 0, lugares[i].y * k, edCanvas.width, lugares[i].h * k, edProporcaoDiferente(b));
      edCtx.fillStyle = ED_CORES[i % ED_CORES.length];                 // número do bloco no canto (a cor da caixa)
      edCtx.fillRect(4, lugares[i].y * k + 4, 16, 14);
      edCtx.fillStyle = "#000"; edCtx.font = "bold 11px system-ui, sans-serif"; edCtx.textAlign = "center";
      edCtx.fillText(String(i + 1), 12, lugares[i].y * k + 15);
    });
  }
  if (ED.tarja) {
    const arte = edTarjaImg.naturalWidth > 0;                     // a arte já traz "inscreva-se, curta, comente"
    if (arte) edCtx.drawImage(edTarjaImg, 0, yFaixa * k, edCanvas.width, ED_FAIXA_ALTURA * k);
    else { edCtx.fillStyle = "#d91e18"; edCtx.fillRect(0, yFaixa * k, edCanvas.width, ED_FAIXA_ALTURA * k); }
    if (!arte) edTextoNaPrevia("CURTA · COMENTE · COMPARTILHE", (yFaixa + 270) * k, 9);
  }
  if ($("ed-legenda").checked) edTextoNaPrevia("LEGENDA", legenda * k + 4, 13);
  for (const d of edDivisorias()) {                               // linhas de arraste entre os blocos
    const y = d.y * k;
    edCtx.strokeStyle = "#fff";
    edCtx.lineWidth = 2;
    edCtx.setLineDash([6, 4]);
    edCtx.beginPath(); edCtx.moveTo(0, y); edCtx.lineTo(edCanvas.width, y); edCtx.stroke();
    edCtx.setLineDash([]);
    edCtx.fillStyle = "#fff";
    edCtx.fillRect(edCanvas.width / 2 - 16, y - 3, 32, 6);
  }
}

/* Quantas vezes o recorte de um bloco é esticado até a largura da tela (1080 px). Acima de ~2,2x ele perde definição. */
function edAmpliacao(b) {
  if (!edImgOk() || b.w <= 0 || b.h <= 0) return 0;
  const largura = b.w * edImg.naturalWidth, altura = b.h * edImg.naturalHeight;
  return edProporcaoDiferente(b) ? Math.min(ED_LARGURA / largura, b.altura / altura) : ED_LARGURA / largura;
}

/* nitidez: vale a do bloco mais ampliado (o que mais perde definição) */
function edNitidez() {
  let pior = 0, a = 0;
  ED.blocos.forEach((b, i) => { const x = edAmpliacao(b); if (x > a) { a = x; pior = i; } });
  const W = edImg.naturalWidth, H = edImg.naturalHeight, qual = ED.blocos.length > 1 ? `Caixa ${pior + 1}` : "A caixa";
  let nivel = "ok", texto = `${qual} ampliada ${a.toFixed(1)}x: nítida.`;
  if (a > 3.2) {
    nivel = "erro";
    texto = `${qual} ampliada ${a.toFixed(1)}x: vai ficar borrada. Puxe os cantos dela para pegar uma área maior.`;
  } else if (a > 2.2) {
    nivel = "aviso";
    texto = `${qual} ampliada ${a.toFixed(1)}x: pode ficar um pouco macia. Uma caixa maior fica mais nítida.`;
  } else if (a > 1.6) {
    texto = `${qual} ampliada ${a.toFixed(1)}x: boa.`;
  }
  if (W < 1800 && H < 1000) {
    texto += ` O vídeo de origem tem só ${W}x${H}; com 1080p ficaria bem mais nítido (instale o Node.js e gere o corte de novo).`;
    if (nivel === "ok") nivel = "aviso";
  } else {
    texto += ` (origem ${W}x${H})`;
  }
  return { nivel, texto };
}

/* lista dos blocos ao lado da prévia: subir, descer, ajustar a altura ao formato da caixa, remover; e "+ Adicionar caixa" */
function edDesenharListaBlocos() {
  const n = ED.blocos.length;
  $("ed-blocos-lista").replaceChildren(...ED.blocos.map((b, i) => {
    const li = document.createElement("li");
    const cor = document.createElement("span");
    cor.className = "ed-bloco-cor";
    cor.style.background = ED_CORES[i % ED_CORES.length];
    const nome = document.createElement("span");
    nome.className = "ed-bloco-nome";
    nome.textContent = `Caixa ${i + 1} · ${b.altura} px${i === 0 && n > 1 ? " (em cima)" : ""}`;
    const mk = (texto, titulo, fn, desligado) => {
      const bt = document.createElement("button");
      bt.type = "button"; bt.className = "btn"; bt.textContent = texto; bt.title = titulo; bt.disabled = !!desligado;
      bt.addEventListener("click", fn);
      return bt;
    };
    li.append(cor, nome,
      mk("↑", "Sobe este bloco", () => edMoverBloco(i, -1), i === 0),
      mk("↓", "Desce este bloco", () => edMoverBloco(i, 1), i === n - 1),
      mk("Ajustar altura", "Muda a altura do bloco para o formato da caixa: o recorte preenche o bloco, sem fundo desfocado", () => edAjustarAltura(i), n === 1),
      mk("Remover", "Tira esta caixa do vídeo", () => edRemoverBloco(i), n === 1));
    return li;
  }));
  $("ed-bloco-add").disabled = n >= ED_MAX_BLOCOS;
}

function edAtualizar() {
  if (!edImgOk()) return;
  if (!ED.blocos.length) edCaixasPadrao();
  ED.blocos.forEach(edAjustar);
  edNormalizarAlturas();
  edPosicionarCaixas();
  edDesenharRetrato();
  edDesenharListaBlocos();
  const n = edNitidez();
  const el = $("ed-nitidez");
  el.className = `ed-nitidez ${n.nivel}`;
  el.textContent = n.texto;
}

// ---------------------------------------------------------------- adicionar, mover, remover e ajustar blocos
function edMoverBloco(i, passo) {
  const j = i + passo, bs = ED.blocos;
  if (j < 0 || j >= bs.length) return;
  [bs[i], bs[j]] = [bs[j], bs[i]];                             // o bloco leva a altura junto
  edAtualizar();
}

function edRemoverBloco(i) {
  const bs = ED.blocos;
  if (bs.length <= 1) return;
  const [fora] = bs.splice(i, 1);
  const vizinho = bs[Math.min(i, bs.length - 1)];
  vizinho.altura += fora.altura;                                // a altura dele vai para o vizinho
  edAtualizar();
}

function edAdicionarBloco() {
  const bs = ED.blocos;
  if (bs.length >= ED_MAX_BLOCOS || !edImgOk()) return;
  let maior = 0;
  bs.forEach((b, i) => { if (b.altura > bs[maior].altura) maior = i; });
  const altura = Math.max(ED_BLOCO_MIN, Math.round(bs[maior].altura / 4) * 2);   // metade do maior bloco
  bs[maior].altura -= altura;
  const w = 0.3, h = Math.min(0.9, w * edRazao(altura));
  bs.push({ x: 0.35, y: Math.max(0, (1 - h) / 2), w, h, altura });
  edAtualizar();
}

/* altura do bloco i no formato da caixa dele; a diferença sai do vizinho (o de baixo, ou o de cima no último) */
function edAjustarAltura(i) {
  const bs = ED.blocos, b = bs[i];
  if (!edImgOk() || bs.length < 2) return;
  const j = i < bs.length - 1 ? i + 1 : i - 1;
  const alvo = Math.round((ED_LARGURA * (b.h * edImg.naturalHeight) / (b.w * edImg.naturalWidth)) / 2) * 2;
  const total = b.altura + bs[j].altura;
  b.altura = Math.min(Math.max(alvo, ED_BLOCO_MIN), total - ED_BLOCO_MIN);
  bs[j].altura = total - b.altura;
  edAtualizar();
}
$("ed-bloco-add").addEventListener("click", edAdicionarBloco);

// ---------------------------------------------------------------- mover e redimensionar caixas
function edCriarAlcas(el) {
  for (const canto of ["nw", "ne", "sw", "se", "n", "s", "e", "w"]) {
    const h = document.createElement("span");
    h.className = `ed-alca ${canto}`;
    h.dataset.canto = canto;
    el.appendChild(h);
  }
}
edCriarAlcas($("ed-rec"));
$("ed-rec").addEventListener("pointerdown", (ev) => edIniciarArraste(ev, () => ED.rec, $("ed-rec"), true));

function edPonto(ev, rec) {
  const r = $(rec ? "ed-rec-paisagem" : "ed-paisagem").getBoundingClientRect();
  return { x: (ev.clientX - r.left) / r.width, y: (ev.clientY - r.top) / r.height };
}

/* `caixa()`: devolve o objeto da caixa que está sendo mexida; `rec`: o recorte do vídeo longo */
function edIniciarArraste(ev, caixa, el, rec) {
  if (rec ? !edRecImgOk() : !edImgOk()) return;
  ev.preventDefault();
  const canto = ev.target.dataset ? ev.target.dataset.canto : undefined;
  const p0 = edPonto(ev, rec), c0 = { ...caixa() };
  ED_Z += 1;
  el.style.zIndex = String(ED_Z);                     // a caixa mexida fica por cima (sem mexer no DOM: isso pode interromper o arraste)
  try { el.setPointerCapture(ev.pointerId); } catch (_) { /* sem captura: os eventos seguem no próprio elemento */ }
  const mover = (e) => {
    const p = edPonto(e, rec), c = caixa();
    if (!c) return;
    if (!canto) {
      c.x = c0.x + (p.x - p0.x);
      c.y = c0.y + (p.y - p0.y);
    } else {
      // o lado (ou canto) oposto fica fixo; cada lado puxado mexe só no seu eixo. Com Shift, a proporção da caixa é mantida.
      const dx = canto.includes("e") ? 1 : canto.includes("w") ? -1 : 0, dy = canto.includes("s") ? 1 : canto.includes("n") ? -1 : 0;
      const ax = dx > 0 ? c0.x : c0.x + c0.w, ay = dy > 0 ? c0.y : c0.y + c0.h;
      const folgaX = dx > 0 ? 1 - ax : ax, folgaY = dy > 0 ? 1 - ay : ay;
      let w = dx ? Math.min(Math.max(ED_MIN_LARGURA, dx * (p.x - ax)), folgaX) : c0.w;
      let h = dy ? Math.min(Math.max(ED_MIN_ALTURA, dy * (p.y - ay)), folgaY) : c0.h;
      if (e.shiftKey && dx && dy) {
        const R = c0.h / c0.w;
        w = Math.min(w, folgaY / R); h = w * R;
        if (h > folgaY) { h = folgaY; w = h / R; }
      }
      c.w = w; c.h = h;
      c.x = dx > 0 ? ax : dx < 0 ? ax - w : c0.x;
      c.y = dy > 0 ? ay : dy < 0 ? ay - h : c0.y;
    }
    if (rec) edAtualizarRecorte(); else edAtualizar();
  };
  const soltar = () => {
    el.removeEventListener("pointermove", mover);
    el.removeEventListener("pointerup", soltar);
    el.removeEventListener("pointercancel", soltar);
  };
  el.addEventListener("pointermove", mover);
  el.addEventListener("pointerup", soltar);
  el.addEventListener("pointercancel", soltar);
}

// ---------------------------------------------------------------- linhas divisórias no retrato
function edDivisoriaPerto(ev) {
  const r = edCanvas.getBoundingClientRect(), k = edCanvas.width / ED_LARGURA, esc = r.height / edCanvas.height;
  const yTela = (ev.clientY - r.top) / esc;
  return edDivisorias().find((d) => Math.abs(yTela - d.y * k) <= 12) || null;
}

edCanvas.addEventListener("pointerdown", (ev) => {
  if (!edImgOk()) return;
  const d = edDivisoriaPerto(ev);
  if (!d) return;
  ev.preventDefault();
  try { edCanvas.setPointerCapture(ev.pointerId); } catch (_) { /* idem */ }
  const r = edCanvas.getBoundingClientRect(), k = edCanvas.width / ED_LARGURA, esc = r.height / edCanvas.height;
  const i = d.i, inicio = edLugares().lugares[i].y, total = ED.blocos[i].altura + ED.blocos[i + 1].altura;
  const mover = (e) => {                                     // a linha divide a altura entre o bloco de cima e o de baixo
    const y = Math.round(((e.clientY - r.top) / esc) / k / 2) * 2;
    ED.blocos[i].altura = Math.min(Math.max(y - inicio, ED_BLOCO_MIN), total - ED_BLOCO_MIN);
    ED.blocos[i + 1].altura = total - ED.blocos[i].altura;
    edAtualizar();
  };
  const soltar = () => {
    edCanvas.removeEventListener("pointermove", mover);
    edCanvas.removeEventListener("pointerup", soltar);
    edCanvas.removeEventListener("pointercancel", soltar);
  };
  edCanvas.addEventListener("pointermove", mover);
  edCanvas.addEventListener("pointerup", soltar);
  edCanvas.addEventListener("pointercancel", soltar);
});
edCanvas.addEventListener("pointermove", (ev) => {
  if (!edImgOk()) return;
  edCanvas.style.cursor = edDivisoriaPerto(ev) ? "row-resize" : "default";
});

$("ed-tarja").addEventListener("change", () => { ED.tarja = $("ed-tarja").checked; edAtualizar(); });
$("ed-legenda").addEventListener("change", edAtualizar);
$("ed-espelhar").addEventListener("change", () => { edAtualizar(); edAtualizarRecorte(); });

// ---------------------------------------------------------------- layout: tela inteira ou câmera + gameplay
const edLayout = () => document.querySelector('input[name="ed-layout"]:checked').value;

function edMostrarLayout() {
  if (edLongo()) return;                                    // o vídeo longo não tem layout: é sempre a tela inteira, na horizontal
  const empilhado = edLayout() === "empilhado";
  $("ed-caixas").hidden = !empilhado;
  $("ed-inteiro-info").hidden = empilhado;
  $("ed-pegar-quadro").hidden = !empilhado;                 // o vídeo e a linha do tempo servem aos dois layouts
  $("ed-tarja-rotulo").textContent = empilhado
    ? "Tarja animada logo abaixo da 1ª caixa (a arte “Play & Cena” em loop, com a legenda no meio)"
    : "Tarja animada acima do vídeo (a arte “Play & Cena” em loop, com o título do corte em branco)";
  if (empilhado) edAtualizar();
}
document.querySelectorAll('input[name="ed-layout"]').forEach((el) => el.addEventListener("change", edMostrarLayout));

// ---------------------------------------------------------------- quadro do próprio corte bruto
function edCaixasPadrao() {
  // duas caixas iniciais (câmera em cima, gameplay embaixo) com a proporção do espaço delas; dá para mudar tudo depois
  const camH = 600, gameH = edEspaco() - camH;
  const cam = { x: 0.74, y: 0.35, w: 0.24, h: 0.24 * edRazao(camH), altura: camH };
  const larguraGame = 0.8 / edRazao(gameH);                        // 80% da altura: sobra espaço para mover nos dois sentidos
  const game = { x: 0, y: 0, w: larguraGame, h: larguraGame * edRazao(gameH), altura: gameH };
  edAjustar(cam);
  edAjustar(game);
  game.x = (1 - game.w) / 2;
  game.y = (1 - game.h) / 2;
  ED.blocos = [cam, game];
}

function edMostrarImagem(src, manter) {
  edImg.onload = () => {
    if (!manter) edCaixasPadrao();
    $("ed-area-caixas").hidden = false;
    edAtualizar();
    edEstado("Quadro carregado");
  };
  edImg.onerror = () => { edErro("Não foi possível usar esse quadro."); edEstado(""); };
  edImg.src = src;
}

/* Congela o quadro que o vídeo está mostrando (o navegador desenha o quadro; nada é baixado) */
function edPegarQuadro(manter) {
  const w = edVideo.videoWidth, h = edVideo.videoHeight;
  if (!w || !h) { edErro("O vídeo ainda está carregando."); return; }
  edErro("");
  const c = document.createElement("canvas");
  c.width = w; c.height = h;
  c.getContext("2d").drawImage(edVideo, 0, 0, w, h);
  edMostrarImagem(c.toDataURL("image/jpeg", 0.92), manter);
}
$("ed-pegar-quadro").addEventListener("click", () => edPegarQuadro(true));

// ---------------------------------------------------------------- vídeo longo: recorte livre do quadro
/* Uma única caixa, de qualquer formato, vale para o vídeo inteiro. 16:9 (ou quase) preenche o quadro; outro formato aparece
   inteiro, centralizado sobre uma cópia desfocada dele mesmo (igual ao servidor e aos blocos dos cortes). */
const edRecImg = $("ed-rec-img");
const edRecCanvas = $("ed-rec-previa");
const edRecCtx = edRecCanvas.getContext("2d");
const edRecImgOk = () => edRecImg.naturalWidth > 0 && edRecImg.naturalHeight > 0;
const ED_REC_PADRAO = { x: 0.1, y: 0.1, w: 0.8, h: 0.8 };

function edRecProporcaoDiferente() {
  const c = ED.rec;
  if (!edRecImgOk() || c.w <= 0 || c.h <= 0) return false;
  const caixa = (c.w * edRecImg.naturalWidth) / (c.h * edRecImg.naturalHeight);
  return Math.abs(caixa / (ED_LARGURA_LONGO / ED_ALTURA_LONGO) - 1) > ED_ENCAIXE_TOLERANCIA;
}

function edRecNitidez() {
  const cw = ED.rec.w * edRecImg.naturalWidth, ch = ED.rec.h * edRecImg.naturalHeight;
  const fator = edRecProporcaoDiferente() ? Math.min(ED_LARGURA_LONGO / cw, ED_ALTURA_LONGO / ch)
                                           : Math.max(ED_LARGURA_LONGO / cw, ED_ALTURA_LONGO / ch);
  let nivel = "ok", texto = `Recorte ampliado ${fator.toFixed(1)}x: nítido.`;
  if (fator > 3.2) { nivel = "erro"; texto = `Recorte ampliado ${fator.toFixed(1)}x: vai ficar borrado. Puxe os cantos da caixa para pegar uma área maior.`; }
  else if (fator > 2.2) { nivel = "aviso"; texto = `Recorte ampliado ${fator.toFixed(1)}x: pode ficar um pouco macio. Uma caixa maior fica mais nítida.`; }
  else if (fator > 1.6) texto = `Recorte ampliado ${fator.toFixed(1)}x: bom.`;
  return { nivel, texto: `${texto} (origem ${edRecImg.naturalWidth}x${edRecImg.naturalHeight})` };
}

function edAtualizarRecorte() {
  if (!edLongo() || !$("ed-rec-usar").checked || !edRecImgOk()) return;
  edAjustar("rec");
  const el = $("ed-rec"), c = ED.rec;
  el.style.left = `${c.x * 100}%`; el.style.top = `${c.y * 100}%`;
  el.style.width = `${c.w * 100}%`; el.style.height = `${c.h * 100}%`;
  edRecCtx.fillStyle = "#000";
  edRecCtx.fillRect(0, 0, edRecCanvas.width, edRecCanvas.height);
  edDesenharBloco(c, edRecImg.naturalWidth, edRecImg.naturalHeight, 0, 0, edRecCanvas.width, edRecCanvas.height,
                  edRecProporcaoDiferente(), edRecCtx, edRecImg);
  const n = edRecNitidez();
  $("ed-rec-nitidez").className = `ed-nitidez ${n.nivel}`;
  $("ed-rec-nitidez").textContent = n.texto;
}

/* Congela o quadro que o vídeo está mostrando (o navegador desenha o quadro; nada é baixado) */
function edRecPegarQuadro(manter) {
  const w = edVideo.videoWidth, h = edVideo.videoHeight;
  if (!w || !h) { edErro("O vídeo ainda está carregando."); return false; }
  edErro("");
  const c = document.createElement("canvas");
  c.width = w; c.height = h;
  c.getContext("2d").drawImage(edVideo, 0, 0, w, h);
  edRecImg.onload = () => {
    if (!manter) ED.rec = { ...ED_REC_PADRAO };
    $("ed-rec-quadro-area").hidden = false;
    edAtualizarRecorte();
  };
  edRecImg.src = c.toDataURL("image/jpeg", 0.92);
  return true;
}

function edRecMostrar() {
  const ligado = $("ed-rec-usar").checked;
  $("ed-rec-area").hidden = !ligado;
  if (ligado && !edRecImgOk()) edRecPegarQuadro(false);
  else edAtualizarRecorte();
}
$("ed-rec-usar").addEventListener("change", edRecMostrar);
$("ed-rec-quadro").addEventListener("click", () => edRecPegarQuadro(true));
$("ed-rec-tudo").addEventListener("click", () => { ED.rec = { x: 0, y: 0, w: 1, h: 1 }; edAtualizarRecorte(); });

// ---------------------------------------------------------------- abrir e fechar
function edMarcar(nome, valor) {
  const el = document.querySelector(`input[name="${nome}"][value="${valor}"]`);
  if (el) el.checked = true;
}

function edAbrir(corte, lib = "cortes") {
  edModo(lib);
  ED.corte = corte;
  edErro(""); edEstado("");
  $("ed-log").hidden = true;
  $("ed-log").textContent = "";
  if (edLongo()) { edAbrirLongo(corte); return; }
  const op = corte.edicao && corte.edicao.opcoes;           // opções da última edição (se houve)
  $("dlg-titulo").textContent = `${op ? "Reeditar" : "Editar"}: ${corte.titulo || corte.nome}`;
  $("ed-recomecar").hidden = !op;
  edTituloAbrir(corte);
  edMarcar("ed-layout", op ? op.layout : "empilhado");
  $("ed-tarja").checked = op ? op.tarja : true;
  $("ed-legenda").checked = op ? op.legenda : true;
  $("ed-resumo").checked = op ? op.resumo : true;
  $("ed-cta").checked = op ? op.cta : true;
  $("ed-fade").checked = !op || op.fade !== false;          // edições antigas (sem a opção) tinham fade
  $("ed-espelhar").checked = !!(op && op.espelhar);
  NARR.abrir(op);
  ED.tarja = $("ed-tarja").checked;
  ED.manter = false;
  if (op && op.layout === "empilhado") {                    // edição antiga (câmera + gameplay) vira 2 caixas
    ED.blocos = Array.isArray(op.blocos) ? op.blocos.map((b) => ({ ...b })) : edBlocosDoAntigo(op, ED.tarja);
    ED.manter = true;
  } else {
    ED.blocos = [];
  }
  $("ed-nome").value = "";
  $("ed-area-caixas").hidden = true;
  edImg.removeAttribute("src");
  edMostrarLayout();
  $("ed-renderizar").disabled = false;
  edVideo.onloadedmetadata = () => { edVideo.currentTime = Math.max(0.1, edVideo.duration * 0.4); };
  edVideo.onseeked = () => { edVideo.onseeked = null; edPegarQuadro(ED.manter); };   // 1º quadro: o meio do corte
  const src = `/video?nome=${encodeURIComponent(corte.nome)}&bruto=1&t=${Date.now()}`;
  TLUI.abrir(src, op && op.trechos);                         // linha do tempo: refaz os cortes da última edição
  edVideo.src = src;
  edCarregarLista();
  if (edDlg.open) return;                                   // reaberto por "Recomeçar do bruto": a janela já está aberta
  if (typeof edDlg.showModal === "function") edDlg.showModal(); else edDlg.setAttribute("open", "");
}

/* Vídeo longo: sem quadro nem caixas; a linha do tempo mostra um marcador por momento e a onda do áudio vem do servidor */
function edAbrirLongo(v) {
  const op = v.edicao && v.edicao.opcoes;
  $("dlg-titulo").textContent = `${op ? "Reeditar" : "Editar"} vídeo longo: ${v.titulo || v.nome}`;
  $("ed-recomecar").hidden = !op;
  edTituloAbrir(v);
  $("ed-legenda").checked = op ? op.legenda : true;
  $("ed-capitulos").checked = op ? op.capitulos : true;
  $("ed-resumo").checked = op ? op.resumo : true;
  $("ed-cta").checked = op ? op.cta : true;
  $("ed-fade").checked = !op || op.fade !== false;
  $("ed-espelhar").checked = !!(op && op.espelhar);
  NARR.abrir(op);
  $("ed-renderizar").disabled = false;
  edRecImg.removeAttribute("src");
  ED.rec = op && op.recorte ? { ...op.recorte } : { ...ED_REC_PADRAO };
  $("ed-rec-usar").checked = !!(op && op.recorte);
  $("ed-rec-area").hidden = !$("ed-rec-usar").checked;
  $("ed-rec-quadro-area").hidden = true;
  ED.momentos = (v.momentos || []).filter((m) => typeof m.inicio === "number" && typeof m.fim === "number");
  const nome = encodeURIComponent(v.nome);
  const src = `/video?nome=${nome}&lib=longos&bruto=1&t=${Date.now()}`;
  edVideo.onloadedmetadata = null;
  edVideo.onseeked = null;
  if (op && op.recorte) {                                   // reabre o recorte da última edição: pega um quadro do meio do vídeo
    edVideo.onloadedmetadata = () => { edVideo.currentTime = Math.max(0.1, edVideo.duration * 0.4); };
    edVideo.onseeked = () => { edVideo.onseeked = null; edRecPegarQuadro(true); };
  }
  TLUI.abrir(src, op && op.trechos, {
    ondaUrl: `/api/longos/onda?nome=${nome}`, zoomMax: 40,
    marcas: ED.momentos.map((m) => ({ n: m.n, a: m.inicio, b: m.fim, titulo: m.titulo })),
  });
  TLUI.aoMudar(edAtualizarMomentos);
  edVideo.src = src;
  edDesenharMomentos();
  if (edDlg.open) return;                                   // reaberto por "Recomeçar do bruto": a janela já está aberta
  if (typeof edDlg.showModal === "function") edDlg.showModal(); else edDlg.setAttribute("open", "");
}

/* lista de momentos ao lado da linha do tempo: ir até ele, excluir ou restaurar o momento inteiro */
function edDesenharMomentos() {
  $("ed-bloco-momentos").hidden = !ED.momentos.length;
  $("ed-momentos").replaceChildren(...ED.momentos.map((m, i) => {
    const li = document.createElement("li");
    const ir = document.createElement("button");
    ir.type = "button"; ir.className = "btn"; ir.textContent = `Ir · ${tlFormatar(m.inicio)}`;
    ir.addEventListener("click", () => TLUI.irPara(m.inicio));
    const txt = document.createElement("span");
    txt.className = "ed-mom-txt";
    const nota = typeof m.nota === "number" ? ` (nota ${m.nota.toFixed(1)})` : "";
    txt.textContent = `${m.n || i + 1}. ${m.titulo || "Momento"}${m.streamer ? ` [${m.streamer}]` : ""}${nota}`;      // texto vindo do servidor: só textContent
    if (m.motivo) txt.title = m.motivo;
    const alt = document.createElement("button");
    alt.type = "button"; alt.className = "btn alternar";
    alt.addEventListener("click", () => {
      edErro("");
      if (!TLUI.alternarIntervalo(m.inicio, m.fim)) edErro("O vídeo precisa ficar com pelo menos 1 segundo (e há um limite de trechos).");
    });
    li.append(ir, txt, alt);
    return li;
  }));
  edAtualizarMomentos();
}

function edAtualizarMomentos() {
  const itens = $("ed-momentos").children;
  for (let i = 0; i < itens.length; i++) {
    const m = ED.momentos[i], fora = TLUI.pronto() && TLUI.fracaoMantida(m.inicio, m.fim) < 0.5;
    itens[i].classList.toggle("excluido", fora);
    itens[i].querySelector(".alternar").textContent = fora ? "Restaurar momento" : "Excluir momento";
  }
}

function edFechar() {
  edVideo.pause();
  TLUI.fechar();
  edDlg.close();
}
/* Recomeçar do bruto: reabre o editor como se o vídeo nunca tivesse sido editado (layout, caixas, linha do tempo e opções
   voltam ao padrão). Nada é renderizado até clicar em "Renderizar de novo", e o título/descrição continuam como estão. */
$("ed-recomecar").addEventListener("click", () => {
  if (!ED.corte || !ED.corte.edicao) return;
  if (!confirm("Recomeçar do bruto?\n\nAs opções da última edição (layout, caixas, cortes da linha do tempo, legenda, resumo...) voltam ao padrão. Nada é refeito até você clicar em Renderizar de novo.")) return;
  const lib = ED.lib, sem = { ...ED.corte, edicao: null };
  edVideo.pause();
  TLUI.fechar();
  edAbrir(sem, lib);
});
$("ed-fechar").addEventListener("click", edFechar);
$("ed-fechar-x").addEventListener("click", edFechar);
edDlg.addEventListener("close", () => { edVideo.pause(); TLUI.fechar(); });

// ---------------------------------------------------------------- título do corte (campo e sugestões da IA)
function edTituloAbrir(corte) {
  const longo = edLongo();
  $("ed-titulo-h3").textContent = longo ? "Título do vídeo" : "Título do corte";
  $("ed-titulo-rotulo").textContent = longo ? "Título (até 100 caracteres)" : "Título (até 60 caracteres)";
  $("ed-titulo").maxLength = longo ? 100 : 60;
  $("ed-titulo-ajuda").textContent = longo
    ? "O título aparece no card do vídeo (e no botão “Copiar título”, para colar ao postar). Escreva o seu ou peça sugestões à IA, que lê só os títulos e os motivos dos momentos. Vale ao clicar em Renderizar de novo."
    : "O título e a pergunta aparecem na tarja do vídeo (se a tarja estiver ligada) e no card do corte. Escreva o seu ou peça sugestões à IA, que lê só a fala do corte. Vale ao clicar em Renderizar de novo.";
  ED.tituloInicial = corte.titulo || ""; ED.perguntaInicial = longo ? "" : (corte.pergunta || "");
  $("ed-titulo").value = ED.tituloInicial; $("ed-pergunta").value = ED.perguntaInicial;
  $("ed-sugestoes").replaceChildren();
  $("ed-sug-erro").hidden = true; $("ed-sug-estado").hidden = true;
  $("ed-sugerir").disabled = false; $("ed-sugerir").textContent = "Sugerir outros títulos";
  edTituloMudou();
}

function edTituloMudou() {
  $("ed-titulo-voltar").hidden = $("ed-titulo").value === ED.tituloInicial && $("ed-pergunta").value === ED.perguntaInicial;
}
$("ed-titulo").addEventListener("input", edTituloMudou);
$("ed-pergunta").addEventListener("input", edTituloMudou);
$("ed-titulo-voltar").addEventListener("click", () => {
  $("ed-titulo").value = ED.tituloInicial; $("ed-pergunta").value = ED.perguntaInicial;
  for (const b of document.querySelectorAll("#ed-sugestoes .btn")) b.classList.remove("escolhido");
  edTituloMudou();
});

function edMostrarSugestoes(itens) {
  $("ed-sugestoes").replaceChildren(...itens.map((s) => {
    const li = document.createElement("li");
    const b = document.createElement("button");
    b.type = "button"; b.className = "btn";
    b.textContent = s.pergunta ? `${s.titulo} · ${s.pergunta}` : s.titulo;     // texto vindo do servidor: só textContent
    b.addEventListener("click", () => {
      $("ed-titulo").value = s.titulo; $("ed-pergunta").value = s.pergunta || "";
      for (const o of document.querySelectorAll("#ed-sugestoes .btn")) o.classList.toggle("escolhido", o === b);
      edTituloMudou();
    });
    li.append(b);
    return li;
  }));
}

$("ed-sugerir").addEventListener("click", async () => {
  const nome = ED.corte && ED.corte.nome;
  if (!nome) return;
  $("ed-sug-erro").hidden = true;
  $("ed-sugerir").disabled = true; $("ed-sugerir").textContent = "Pedindo à IA…";
  $("ed-sug-estado").textContent = edLongo() ? "A IA está lendo os momentos do vídeo" : "A IA está lendo a fala do corte"; $("ed-sug-estado").hidden = false;
  try {
    const d = await post(edApi("titulos"), { nome });
    if (!ED.corte || ED.corte.nome !== nome) return;                          // trocou de corte enquanto esperava
    edMostrarSugestoes(d.titulos || []);
  } catch (e) {
    $("ed-sug-erro").textContent = e.message; $("ed-sug-erro").hidden = false;
  } finally {
    $("ed-sugerir").disabled = false; $("ed-sugerir").textContent = "Sugerir outros títulos";
    $("ed-sug-estado").hidden = true;
  }
});

// ---------------------------------------------------------------- renderizar de novo
function edOpcoes() {
  if (edLongo()) {
    const lo = { legenda: $("ed-legenda").checked, capitulos: $("ed-capitulos").checked,
                 resumo: $("ed-resumo").checked, cta: $("ed-cta").checked, fade: $("ed-fade").checked, espelhar: $("ed-espelhar").checked };
    if ($("ed-rec-usar").checked) lo.recorte = ED.rec;         // sem a opção ligada, o quadro inteiro
    const aparado = TLUI.trechos();                           // null = vídeo inteiro
    if (aparado) lo.trechos = aparado;
    const t = $("ed-titulo").value.trim();
    if (t && t !== ED.tituloInicial) lo.titulo = t;
    return Object.assign(lo, NARR.opcoes());
  }
  const o = { layout: edLayout(), tarja: $("ed-tarja").checked, legenda: $("ed-legenda").checked,
              resumo: $("ed-resumo").checked, cta: $("ed-cta").checked, fade: $("ed-fade").checked, espelhar: $("ed-espelhar").checked };
  if (o.layout === "empilhado") {
    o.blocos = ED.blocos.map((b) => ({ x: b.x, y: b.y, w: b.w, h: b.h, altura: b.altura }));
  }
  const trechos = TLUI.trechos();                             // null = vídeo inteiro
  if (trechos) o.trechos = trechos;
  const titulo = $("ed-titulo").value.trim(), pergunta = $("ed-pergunta").value.trim();
  if (titulo && titulo !== ED.tituloInicial) o.titulo = titulo;                // só manda o que o usuário mudou
  if (pergunta && pergunta !== ED.perguntaInicial) o.pergunta = pergunta;
  return Object.assign(o, NARR.opcoes());
}

$("ed-renderizar").addEventListener("click", async () => {
  edErro("");
  if (!TLUI.pronto()) { edErro("Espere o vídeo carregar."); return; }
  if (!edLongo() && edLayout() === "empilhado" && !edImgOk()) { edErro("Espere o quadro carregar."); return; }
  if (edLongo() && $("ed-rec-usar").checked && !edRecImgOk()) { edErro("Espere o quadro do recorte carregar (ou clique em Usar este quadro)."); return; }
  let opcoes;
  try { opcoes = edOpcoes(); } catch (e) { edErro(e.message); return; }
  $("ed-renderizar").disabled = true;
  try {
    await post(edApi("editar"), { nome: ED.corte.nome, opcoes });
  } catch (e) {
    edErro(e.message);
    $("ed-renderizar").disabled = false;
    return;
  }
  edEstado(edLongo()
    ? "Renderizando… um vídeo longo leva vários minutos (o andamento aparece abaixo; o resumo e a chamada final usam voz da IA)"
    : "Renderizando… pode levar alguns minutos (o resumo e a chamada final usam voz da IA)");
  $("ed-log").hidden = false;
  $("ed-log").textContent = "";
  edAcompanhar();
});

function edAcompanhar() {
  if (ED.timer) clearInterval(ED.timer);
  let desde = 0, linhas = [];
  const consultar = async () => {
    try {
      const d = await api(`/api/log?desde=${desde}`);
      desde = d.proximo;
      linhas = linhas.concat(d.linhas).slice(-12);
      $("ed-log").textContent = linhas.join("\n");
      $("ed-log").scrollTop = $("ed-log").scrollHeight;
      const job = d.job;
      if (job && job.estado === "rodando") {                        // "⏳ Renderizando: 35% (4:12 de 12:00)": mostra a porcentagem no selo
        for (let i = linhas.length - 1; i >= 0; i--) {
          const m = /⏳ ([^:]+): (\d+)%/.exec(linhas[i]);
          if (m) { edEstado(`${m[1]}… ${m[2]}%`); break; }
        }
      }
      if (!job || job.estado === "rodando") return;
      clearInterval(ED.timer); ED.timer = null;
      $("ed-renderizar").disabled = false;
      if (job.estado === "concluido") {
        edEstado(edLongo() ? "Pronto! O vídeo longo foi renderizado de novo. Confira e aprove na lista."
                           : "Pronto! O corte foi renderizado de novo. Confira e aprove na lista.");
        await (edLongo() ? carregarLongos() : carregarCortes());
      } else {
        edEstado("");
        edErro(job.estado === "cancelado" ? "A renderização foi cancelada." : "A renderização falhou: o corte continua como estava. Veja o texto abaixo.");
      }
    } catch (e) {
      clearInterval(ED.timer); ED.timer = null;
      edErro(e.message);
      $("ed-renderizar").disabled = false;
    }
  };
  ED.timer = setInterval(consultar, 1000);
  consultar();
}

// ---------------------------------------------------------------- layouts salvos (por streamer)
let edLayouts = [];

$("ed-salvar").addEventListener("click", async () => {
  edErro("");
  const nome = $("ed-nome").value.trim();
  if (!nome) { edErro("Dê um nome ao layout para salvá-lo."); return; }
  if (!edImgOk()) { edErro("Espere o quadro carregar."); return; }
  try {
    const r = await post("/api/layouts", { nome, tarja: ED.tarja,
                                           blocos: ED.blocos.map((b) => ({ x: b.x, y: b.y, w: b.w, h: b.h, altura: b.altura })) });
    edEstado(`Layout “${r.layout.nome}” salvo`);
    await edCarregarLista();
  } catch (e) {
    edErro(e.message);
  }
});

async function edCarregarLista() {
  try {
    edLayouts = (await api("/api/layouts")).layouts || [];
  } catch (_) {
    edLayouts = [];
  }
  const lista = $("ed-lista");
  lista.replaceChildren();
  $("ed-vazio").hidden = edLayouts.length > 0;
  for (const l of edLayouts) {
    const li = document.createElement("li");
    const nome = document.createElement("span");
    nome.className = "ed-nome-item";
    nome.textContent = l.nome || l.slug;
    const mk = (texto, classe, fn) => {
      const b = document.createElement("button");
      b.type = "button"; b.className = `btn ${classe || ""}`.trim(); b.textContent = texto;
      b.addEventListener("click", fn);
      return b;
    };
    li.append(nome, mk("Aplicar", "", () => edAplicar(l)), mk("Apagar", "perigo", () => edApagar(l)));
    lista.appendChild(li);
  }
}

function edAplicar(l) {
  edMarcar("ed-layout", "empilhado");
  ED.tarja = l.tarja !== false;
  ED.blocos = Array.isArray(l.blocos) ? l.blocos.map((b) => ({ ...b })) : edBlocosDoAntigo(l, ED.tarja);
  ED.manter = true;
  $("ed-tarja").checked = ED.tarja;
  $("ed-nome").value = l.nome || "";
  edErro("");
  edMostrarLayout();
  edEstado(`Layout “${l.nome || l.slug}” aplicado`);
}

async function edApagar(l) {
  if (!confirm(`Apagar o layout salvo “${l.nome || l.slug}”?`)) return;
  try {
    await post("/api/layouts/apagar", { slug: l.slug });
    await edCarregarLista();
  } catch (e) {
    edErro(e.message);
  }
}

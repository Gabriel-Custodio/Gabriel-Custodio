"use strict";
/* Aba "Recriar vídeo": confere se o vídeo é de um canal AUTORIZADO, deixa gerenciar a lista de canais autorizados
   num pop-up (adicionar / remover) e inicia a recriação com a narração da IA.
   Usa $, api, post, mostrarAba, iniciarConsulta, selo e as variáveis de log de app.js.
   Todo texto vindo do servidor entra na página com textContent, nunca como HTML. */

const RC = { canais: [], maximo: 20, verificado: null, urlVerificada: "", sugerido: null, ocupado: false };

function rcErro(msg) { $("rc-erro").textContent = msg || ""; $("rc-erro").hidden = !msg; }
function rcMsg(msg) { $("rc-msg").textContent = msg || ""; $("rc-msg").hidden = !msg; }
function rcStatus(texto, nivel) {
  const el = $("rc-status");
  el.textContent = texto || ""; el.hidden = !texto;
  el.className = `selo ${nivel || ""}`.trim();
}

/* ---- a caixa de canais e a lista do pop-up */
function rcPlataforma(p) { return p === "twitch" ? "Twitch" : "YouTube"; }

function rcPintarCaixa() {
  const n = RC.canais.length;
  const ativos = RC.canais.filter((c) => c.situacao === "ativo");
  $("rc-canais-resumo").textContent = n === 0 ? "Nenhum canal autorizado ainda" : `${n} canal(is) na lista (${ativos.length} ativo(s))`;
  const nomes = RC.canais.slice(0, 4).map((c) => c.nome || c.canal).join(", ");
  $("rc-canais-nomes").textContent = n ? nomes + (n > 4 ? ` e mais ${n - 4}` : "") : "Sem canais, nenhum vídeo é recriado.";
}

function rcLinhaCanal(c) {
  const li = document.createElement("li");
  li.className = `cn-item ${c.situacao}`;
  const topo = document.createElement("div");
  topo.className = "cn-topo";
  const nome = document.createElement("span"); nome.className = "cn-nome"; nome.textContent = c.nome || c.canal;
  const canal = document.createElement("span"); canal.className = "cn-canal"; canal.textContent = `${rcPlataforma(c.plataforma)} · ${c.canal}`;
  const suspenso = c.situacao !== "ativo";
  topo.append(nome, canal, selo(suspenso ? "suspenso" : "ativo", suspenso ? "cancelado" : "concluido"));
  const acoes = document.createElement("div");
  acoes.className = "cn-acoes";
  const remover = document.createElement("button");
  remover.type = "button"; remover.className = "btn perigo"; remover.textContent = "Remover";
  remover.addEventListener("click", () => rcRemover(c));
  acoes.append(remover);
  li.append(topo, acoes);
  return li;
}

function rcPintarLista() {
  $("dc-lista").replaceChildren(...RC.canais.map(rcLinhaCanal));
  $("dc-vazio").hidden = RC.canais.length > 0;
  $("dc-contagem").textContent = `${RC.canais.length} de ${RC.maximo}`;
  const cheia = RC.canais.length >= RC.maximo;
  $("dc-adicionar").disabled = cheia;
  if (cheia) dcEstado(`Lista cheia (máximo ${RC.maximo}): remova um canal para adicionar outro`);
  else if ($("dc-estado").textContent.startsWith("Lista cheia")) dcEstado("");
}

function dcErro(msg) { $("dc-erro").textContent = msg || ""; $("dc-erro").hidden = !msg; }
function dcEstado(msg) { $("dc-estado").textContent = msg || ""; $("dc-estado").hidden = !msg; }

async function rcCarregarCanais() {
  try {
    const d = await api("/api/canais");
    RC.canais = Array.isArray(d.canais) ? d.canais : [];
    RC.maximo = Number(d.maximo) || 20;
  } catch (e) {
    $("rc-canais-resumo").textContent = "Não consegui carregar a lista de canais";
    return;
  }
  rcPintarCaixa();
  rcPintarLista();
}

function carregarRecriar() { return rcCarregarCanais(); }

async function rcRemover(c) {
  if (!confirm(`Remover o canal ${c.nome || c.canal} da lista de autorizados?\n\nOs vídeos dele deixam de poder ser recriados e, se o monitor de lives estiver assistindo esse canal, ele para.`)) return;
  dcErro("");
  try {
    await post("/api/canais/apagar", { id: c.id });
  } catch (e) {
    dcErro(e.message);
    return;
  }
  dcEstado("Canal removido");
  await rcCarregarCanais();
}

async function rcAdicionar(ev) {
  ev.preventDefault();
  dcErro(""); dcEstado("");
  const canal = $("dc-canal").value.trim();
  if (!canal) { dcErro("Cole o link do canal."); return; }
  const corpo = { canal };
  if ($("dc-plataforma").value) corpo.plataforma = $("dc-plataforma").value;
  if ($("dc-nome").value.trim()) corpo.nome = $("dc-nome").value.trim();
  $("dc-adicionar").disabled = true;
  let r;
  try {
    r = await post("/api/canais", corpo);
  } catch (e) {
    dcErro(e.message);
    $("dc-adicionar").disabled = false;
    return;
  }
  $("dc-canal").value = ""; $("dc-nome").value = ""; $("dc-plataforma").value = "";
  const c = r && r.canal;
  if (c && c.ja_existia && c.situacao !== "ativo") dcEstado("Este canal já estava na lista e continua SUSPENSO. Para reativar, use a aba Monitor de lives.");
  else if (c && c.ja_existia) dcEstado("Este canal já estava na lista (nada foi alterado)");
  else dcEstado("Canal adicionado");
  await rcCarregarCanais();
  $("dc-adicionar").disabled = RC.canais.length >= RC.maximo;
}

function rcAbrirPopup(sugerido) {
  dcErro(""); dcEstado("");
  if (sugerido) {
    $("dc-canal").value = sugerido.url || sugerido.canal || "";
    $("dc-nome").value = sugerido.nome || "";
    dcEstado("Confirme que o dono do canal permite cortar e postar o conteúdo, e clique em Adicionar");
  }
  rcCarregarCanais();
  const dlg = $("dlg-canais");
  if (!dlg.open) dlg.showModal();
}

function rcFecharPopup() {
  const dlg = $("dlg-canais");
  if (dlg.open) dlg.close();
}

/* ---- verificar o link e iniciar */
function rcZerarVerificacao() {
  RC.verificado = null; RC.sugerido = null;
  $("rc-iniciar").disabled = true;
  $("rc-adicionar").hidden = true;
  rcStatus(""); rcMsg("");
}

async function rcVerificar() {
  rcErro("");
  const url = $("rc-url").value.trim();
  if (!/^https?:\/\/\S+$/i.test(url)) { rcErro("Cole um link que comece com http:// ou https://"); return; }
  rcZerarVerificacao();
  $("rc-verificar").disabled = true;
  rcStatus("Verificando…", "rodando");
  let r;
  try {
    r = await post("/api/recriar/verificar", { url });
  } catch (e) {
    rcStatus("", ""); rcErro(e.message);
    $("rc-verificar").disabled = false;
    return;
  }
  $("rc-verificar").disabled = false;
  RC.verificado = r; RC.urlVerificada = url; RC.sugerido = r.sugerido || null;
  if (r.permitido) {
    rcStatus("Canal autorizado", "concluido");
    const quem = (r.canal_info && r.canal_info.nome) || r.nome_canal || r.canal || "";
    const dur = r.duracao_s ? ` (${Math.round(r.duracao_s / 60)} min)` : "";
    rcMsg(`${quem}${r.titulo ? ` · ${r.titulo}` : ""}${dur}`);
    $("rc-iniciar").disabled = false;
  } else {
    rcStatus("Bloqueado", "erro");
    rcMsg(r.motivo || "Este vídeo não é de um canal autorizado.");
    $("rc-adicionar").hidden = !RC.sugerido;
    if (RC.sugerido) $("rc-adicionar-btn").textContent = `Adicionar o canal ${RC.sugerido.nome || RC.sugerido.canal} à lista…`;
  }
}

async function rcIniciar(ev) {
  ev.preventDefault();
  rcErro("");
  const url = $("rc-url").value.trim();
  if (!RC.verificado || !RC.verificado.permitido || RC.urlVerificada !== url) { rcErro("Verifique o link antes: só vídeos de canais autorizados são recriados."); return; }
  $("rc-iniciar").disabled = true;
  try {
    await post("/api/recriar", { url, minutos: Number($("rc-minutos").value) });
  } catch (e) {
    rcErro(e.message);
    $("rc-iniciar").disabled = false;
    return;
  }
  mostrarAba("gerar");                                  // o andamento aparece no log da aba "Gerar cortes"
  proximoLog = 0; linhasNaTela = []; $("log").textContent = "";
  iniciarConsulta();
  $("rc-iniciar").disabled = false;
}

$("rc-canais-abrir").addEventListener("click", () => rcAbrirPopup(null));
$("rc-verificar").addEventListener("click", rcVerificar);
$("rc-form").addEventListener("submit", rcIniciar);
$("rc-url").addEventListener("input", () => { if ($("rc-url").value.trim() !== RC.urlVerificada) rcZerarVerificacao(); });
$("rc-adicionar-btn").addEventListener("click", () => rcAbrirPopup(RC.sugerido));
$("dc-form").addEventListener("submit", rcAdicionar);
$("dc-fechar").addEventListener("click", rcFecharPopup);
$("dc-fechar-x").addEventListener("click", rcFecharPopup);
$("dlg-canais").addEventListener("close", () => {
  rcPintarCaixa();
  /* Adicionou o canal que estava bloqueando? Confere o mesmo link de novo, sem o usuário precisar clicar. */
  const url = $("rc-url").value.trim();
  if (RC.verificado && !RC.verificado.permitido && RC.urlVerificada === url && /^https?:\/\/\S+$/i.test(url)) rcVerificar();
});

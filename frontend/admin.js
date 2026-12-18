// Administration page: integration (API tokens), robots, users, and, for
// Colmeia RPA admins, clients and the Colmeia RPA team.

let me = null;

// ---- small DOM helper (text is always set as text, never as HTML) ----

function h(tag, props = {}, ...children) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(props || {})) {
    if (v === undefined || v === null || v === false) continue;
    if (k === "class") el.className = v;
    else if (k === "text") el.textContent = v;
    else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (k in el && typeof v !== "string") el[k] = v;
    else el.setAttribute(k, v === true ? "" : v);
  }
  for (const c of children.flat()) {
    if (c === null || c === undefined || c === false) continue;
    el.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  return el;
}

function toast(msg, erro = false) {
  const el = document.getElementById("toast");
  el.textContent = msg;
  el.className = `toast${erro ? " erro" : ""}`;
  clearTimeout(toast.t);
  toast.t = setTimeout(() => el.classList.add("hidden"), 3500);
}

async function acao(fn, sucesso) {
  try {
    const r = await fn();
    if (sucesso) toast(sucesso);
    return r;
  } catch (e) {
    toast(e.message, true);
    throw e;
  }
}

function dataHora(iso) {
  if (!iso) return "—";
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? "—" : d.toLocaleString("pt-BR", { dateStyle: "short", timeStyle: "short" });
}

function campo(label, input, dica) {
  return h("label", { class: "campo" }, h("span", { text: label }), input, dica && h("small", { text: dica }));
}

// Strength meter under a new password field (/senha-forca.js, rules in
// senhas.py), for a person of the current client or of the Colmeia RPA
// team. Call once the input is inside its label/box.
function medidorDeSenha(input, { equipe = false, email = () => "", depois } = {}) {
  if (!window.medidorSenha) return { limpar() {}, reavaliar() {} };
  return window.medidorSenha(input, {
    minimo: equipe ? 12 : 8,
    equipe,
    depois,
    contexto: () => ({ email: email(), palavras: equipe ? [] : [me.cliente?.nome, me.cliente?.slug] }),
  });
}

// "Senha alterada." plus the server's warning when the password is weak
function comAvisoDeSenha(texto, resposta) {
  if (resposta?.aviso_senha) toast(`${texto} Atenção: a senha é fraca e fácil de adivinhar; recomende trocar por uma mais forte.`);
}

function botaoCopiar(texto, rotulo = "Copiar") {
  return h("button", { class: "mini-btn", type: "button", text: rotulo, onclick: (e) => copiarTexto(texto, e.currentTarget) });
}

function cabecalho(titulo, subtitulo, acao) {
  return h(
    "div",
    { class: "secao-head" },
    h("div", {}, h("h1", { text: titulo }), subtitulo && h("p", { class: "muted", text: subtitulo })),
    acao && h("div", { class: "secao-head-acao" }, acao),
  );
}

// ---- dialogs (replace the browser's confirm/prompt) ----

// Opens a modal <dialog>. `montar(fechar)` returns the body; the dialog
// closes with Esc, a click outside it, or fechar(valor). Resolves with that
// valor (undefined when dismissed).
function abrirModal(titulo, montar, { largura } = {}) {
  return new Promise((resolve) => {
    let resultado;
    const dlg = h("dialog", { class: "modal", "aria-label": titulo });
    if (largura) dlg.style.width = `min(${largura}px, calc(100vw - 32px))`;
    const fechar = (valor) => {
      resultado = valor;
      dlg.close();
    };
    dlg.append(
      h(
        "div",
        { class: "modal-head" },
        h("h2", { text: titulo }),
        h("button", { class: "modal-x", type: "button", "aria-label": "Fechar", text: "×", onclick: () => fechar() }),
      ),
      montar(fechar),
    );
    dlg.addEventListener("click", (e) => {
      if (e.target === dlg) fechar(); // click on the backdrop
    });
    dlg.addEventListener("close", () => {
      dlg.remove();
      resolve(resultado);
    });
    document.body.append(dlg);
    dlg.showModal();
    const foco = dlg.querySelector("[autofocus], input:not(:disabled), select");
    if (foco) foco.focus();
  });
}

function rodapeModal(...botoes) {
  return h("div", { class: "modal-acoes" }, botoes);
}

// Yes/no question. Resolves true only on the confirm button.
function confirmar(titulo, texto, { botao = "Excluir", perigo = true } = {}) {
  return abrirModal(titulo, (fechar) =>
    h(
      "div",
      {},
      h("p", { class: "modal-texto", text: texto }),
      rodapeModal(
        // destructive questions start on "Cancelar", so Enter never deletes by accident
        h("button", { class: "btn-sec", type: "button", text: "Cancelar", autofocus: perigo, onclick: () => fechar(false) }),
        h("button", { class: perigo ? "btn-perigo-cheio" : "btn-primary", type: "button", text: botao, autofocus: !perigo, onclick: () => fechar(true) }),
      ),
    ),
  ).then((r) => r === true);
}

// Asks for a new password (hidden, with a show toggle). Resolves the
// password or null.
function pedirNovaSenha(nome, email = "") {
  return abrirModal("Redefinir senha", (fechar) => {
    const senha = h("input", { type: "password", minlength: 8, required: true, autocomplete: "new-password" });
    const mostrar = h("button", {
      class: "mini-btn",
      type: "button",
      text: "Mostrar",
      onclick: () => {
        const oculto = senha.type === "password";
        senha.type = oculto ? "text" : "password";
        mostrar.textContent = oculto ? "Ocultar" : "Mostrar";
      },
    });
    return h(
      "form",
      {
        onsubmit: (e) => {
          e.preventDefault();
          fechar(senha.value);
        },
      },
      h("p", { class: "modal-texto", text: `Nova senha para ${nome}. Passe a senha para a pessoa por um canal seguro.` }),
      (() => {
        const caixa = h("div", { class: "campo-com-botao" }, senha, mostrar);
        const rotulo = h("label", { class: "campo" }, h("span", { text: "Nova senha" }), caixa);
        medidorDeSenha(senha, { email: () => email, depois: caixa });
        return rotulo;
      })(),
      rodapeModal(
        h("button", { class: "btn-sec", type: "button", text: "Cancelar", onclick: () => fechar(null) }),
        h("button", { class: "btn-primary", type: "submit", text: "Salvar senha" }),
      ),
    );
  }).then((r) => r || null);
}

// "⋯" button that opens a small menu of actions. itens: {texto, acao,
// perigo?, href?, download?} or null (skipped) or "sep".
function menuAcoes(rotulo, itens) {
  const btn = h("button", { class: "menu-acoes-btn", type: "button", "aria-label": rotulo, "aria-haspopup": "menu", text: "⋯" });
  btn.addEventListener("click", (e) => {
    e.stopPropagation();
    const aberto = document.querySelector(".menu-acoes");
    if (aberto) {
      const eraEste = aberto.dono === btn;
      aberto.fechar();
      if (eraEste) return;
    }
    const menu = h("div", { class: "menu-acoes", role: "menu" });
    const fechar = () => {
      menu.remove();
      btn.setAttribute("aria-expanded", "false");
      document.removeEventListener("pointerdown", fora);
      document.removeEventListener("keydown", tecla);
      window.removeEventListener("scroll", fechar, true);
      window.removeEventListener("resize", fechar);
    };
    const fora = (ev) => {
      if (!menu.contains(ev.target) && ev.target !== btn) fechar();
    };
    const tecla = (ev) => {
      if (ev.key === "Escape") {
        fechar();
        btn.focus();
      }
    };
    menu.dono = btn;
    menu.fechar = fechar;
    for (const it of itens) {
      if (!it) continue;
      if (it === "sep") {
        menu.append(h("div", { class: "menu-acoes-sep", role: "separator" }));
        continue;
      }
      const props = { class: `menu-acoes-item${it.perigo ? " perigo" : ""}`, role: "menuitem", text: it.texto };
      const el = it.href
        ? h("a", { ...props, href: it.href, download: it.download, onclick: fechar })
        : h("button", { ...props, type: "button", onclick: () => (fechar(), it.acao()) });
      menu.append(el);
    }
    document.body.append(menu);
    // fixed position next to the button, flipped up/left when near the edges
    const r = btn.getBoundingClientRect();
    const m = menu.getBoundingClientRect();
    const top = r.bottom + 4 + m.height > innerHeight ? r.top - 4 - m.height : r.bottom + 4;
    menu.style.top = `${Math.max(8, top)}px`;
    menu.style.left = `${Math.max(8, Math.min(r.right - m.width, innerWidth - m.width - 8))}px`;
    btn.setAttribute("aria-expanded", "true");
    document.addEventListener("pointerdown", fora);
    document.addEventListener("keydown", tecla);
    window.addEventListener("scroll", fechar, true);
    window.addEventListener("resize", fechar);
    menu.querySelector(".menu-acoes-item")?.focus();
  });
  return btn;
}

const milhar = (n) => Number(n).toLocaleString("pt-BR");

// "há 3 min", "há 2 h", "ontem 14:05", "12/10 09:30"
function tempoRelativo(isoTexto) {
  if (!isoTexto) return "—";
  const d = new Date(isoTexto);
  if (Number.isNaN(d.getTime())) return "—";
  const s = (Date.now() - d.getTime()) / 1000;
  if (s < 45) return "agora";
  if (s < 3600) return `há ${Math.round(s / 60)} min`;
  const hora = d.toLocaleTimeString("pt-BR", { hour: "2-digit", minute: "2-digit" });
  const hoje = new Date();
  if (d.toDateString() === hoje.toDateString()) return `há ${Math.floor(s / 3600)} h`;
  const ontem = new Date(hoje);
  ontem.setDate(hoje.getDate() - 1);
  if (d.toDateString() === ontem.toDateString()) return `ontem ${hora}`;
  return `${d.toLocaleDateString("pt-BR", { day: "2-digit", month: "2-digit" })} ${hora}`;
}

function doCliente() {
  return me.cliente ? `Cliente: ${me.cliente.nome}` : "";
}

const PERFIS_CLIENTE = { admin: "Administrador", visualizador: "Visualizador" };

// ---- sections ----

const SECOES = [
  // a self sign-up account before its first real event (primeiros_passos.py);
  // first in the list, so the admin opens here
  { key: "primeiro-robo", icone: "foguete", label: "Primeiro robô", visivel: () => me.pode_editar && me.cliente && me.primeiros_passos, render: renderPrimeiroRobo },
  { key: "robos", icone: "robo", label: "Robôs", visivel: () => me.pode_editar && me.cliente, render: renderRobos },
  { key: "setores", icone: "setores", label: "Setores", visivel: () => me.pode_editar && me.cliente, render: renderSetores },
  { key: "usuarios", icone: "usuarios", label: "Usuários", visivel: () => me.pode_editar && me.cliente, render: renderUsuarios },
  { key: "telas", icone: "tv", label: "TVs", visivel: () => me.pode_editar && me.cliente, render: renderTelas },
  // savings: results for everyone in the client (viewers see hours; R$ only
  // if their admin allows), the settings behind them for admins only
  { key: "resultados", icone: "grafico", label: "Resultados", grupo: "Economia", visivel: () => !!me.cliente, render: renderResultados },
  { key: "custos", icone: "moeda", label: "Custos por função", grupo: "Economia", visivel: () => me.pode_editar && me.cliente, render: renderCustos },
  { key: "tempos", icone: "relogio", label: "Tempo por robô", grupo: "Economia", visivel: () => me.pode_editar && me.cliente, render: renderTempos },
  // "integracao" stays the tokens page so older links keep working
  { key: "integracao", icone: "chave", label: "Tokens de API", grupo: "Integração", visivel: () => me.pode_editar && me.cliente, render: renderTokens },
  { key: "integracao-ia", icone: "ia", label: "Claude e ChatGPT", grupo: "Integração", visivel: () => me.pode_editar && me.cliente && me.conector_ia, render: renderConectorIA },
  { key: "integracao-python", icone: "codigo", label: "Python", grupo: "Integração", visivel: () => me.pode_editar && me.cliente, render: renderDocPython },
  { key: "integracao-ferramentas", icone: "fluxo", label: "Power Automate e UiPath", grupo: "Integração", visivel: () => me.pode_editar && me.cliente, render: renderDocFerramentas },
  { key: "integracao-api", icone: "api", label: "API (HTTP)", grupo: "Integração", visivel: () => me.pode_editar && me.cliente, render: renderDocApi },
  { key: "clientes", icone: "predio", label: "Clientes", grupo: "Colmeia RPA", visivel: () => me.usuario.perfil === "colmeia", render: renderClientes },
  { key: "planos", icone: "plano", label: "Planos", grupo: "Colmeia RPA", visivel: () => me.usuario.perfil === "colmeia", render: renderPlanos },
  { key: "equipe", icone: "colmeia", label: "Equipe Colmeia RPA", grupo: "Colmeia RPA", visivel: () => me.usuario.perfil === "colmeia", render: renderEquipe },
  { key: "conta", icone: "conta", label: "Minha conta", grupo: "Conta", visivel: () => true, render: renderConta },
];

function secaoAtual() {
  const visiveis = SECOES.filter((s) => s.visivel());
  const pedida = location.hash.slice(1);
  return visiveis.find((s) => s.key === pedida) || visiveis[0];
}

// Line icons for the side menu (24x24, drawn with the text color).
const ICONES = {
  robo: "M12 4v3M7 7h10a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V9a2 2 0 0 1 2-2zM9.5 12v1.5M14.5 12v1.5M2.5 12v3M21.5 12v3",
  usuarios: "M9 11a3.5 3.5 0 1 0 0-7 3.5 3.5 0 0 0 0 7zM3 20c0-3.3 2.7-5.5 6-5.5s6 2.2 6 5.5M16 4.5a3.5 3.5 0 0 1 0 6.5M18 14.8c1.8.6 3 2.4 3 5.2",
  grafico: "M4 20h16M7 16v-5M12 16V7M17 16v-8",
  moeda: "M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18zM14.8 9.2c-.5-.9-1.6-1.4-2.8-1.4-1.6 0-2.8.8-2.8 2.1 0 3 5.8 1.4 5.8 4.3 0 1.3-1.2 2.1-2.9 2.1-1.3 0-2.4-.6-2.9-1.5M12 6.3v1.5M12 16.3v1.5",
  relogio: "M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18zM12 7v5l3 2",
  chave: "M15 14a5 5 0 1 0-4.6-3L3 18.4V21h3v-2h2v-2h2l1-1a5 5 0 0 0 4 0zM16.5 7.5h.01",
  codigo: "M8 8l-4 4 4 4M16 8l4 4-4 4M13.5 5l-3 14",
  api: "M3 12h4l2.5-6 5 12 2.5-6h4",
  predio: "M4 21V5a1 1 0 0 1 1-1h9a1 1 0 0 1 1 1v16M15 9h4a1 1 0 0 1 1 1v11M3 21h18M8 8h3M8 12h3M8 16h3",
  colmeia: "M12 3l7.8 4.5v9L12 21l-7.8-4.5v-9zM12 9.5a2.5 2.5 0 1 0 0 5 2.5 2.5 0 0 0 0-5z",
  conta: "M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8zM4.5 20.5c1.2-3.3 4-5 7.5-5s6.3 1.7 7.5 5",
  setores: "M4 4h7v7H4zM13 4h7v7h-7zM4 13h7v7H4zM13 13h7v7h-7z",
  tv: "M3 5h18v12H3zM8 21h8M12 17v4",
  foguete: "M12 3c3 2 5 5.5 5 9.5L15 16H9l-2-3.5C7 8.5 9 5 12 3zM12 9.5a1.5 1.5 0 1 0 0 .01M9 16l-2.5 3.5L9 19M15 16l2.5 3.5L15 19M12 18v3",
  plano: "M12 3l9 4.5-9 4.5-9-4.5zM3 12l9 4.5 9-4.5M3 16.5l9 4.5 9-4.5",
  fluxo: "M4 3h7v5H4zM13 16h7v5h-7zM7.5 8v4.5h9V16",
  suporte: "M4 14v-2a8 8 0 0 1 16 0v2M4 14h2.5a1 1 0 0 1 1 1v3a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1zM20 14h-2.5a1 1 0 0 0-1 1v3a1 1 0 0 0 1 1H19a1 1 0 0 0 1-1zM20 18.5a2.5 2.5 0 0 1-2.5 2.5H14",
  ia: "M12 3l1.8 4.7L18.5 9.5l-4.7 1.8L12 16l-1.8-4.7L5.5 9.5l4.7-1.8zM18.5 15l.9 2.1 2.1.9-2.1.9-.9 2.1-.9-2.1-2.1-.9 2.1-.9z",
};

function icone(nome) {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("aria-hidden", "true");
  svg.setAttribute("class", "nav-icone");
  const path = document.createElementNS(ns, "path");
  path.setAttribute("d", ICONES[nome] || "");
  svg.append(path);
  return svg;
}

function montarNav() {
  const nav = document.getElementById("admin-nav");
  nav.replaceChildren();
  let grupoAtual = null;
  const atual = secaoAtual();
  for (const s of SECOES.filter((x) => x.visivel())) {
    if (s.grupo && s.grupo !== grupoAtual) {
      grupoAtual = s.grupo;
      nav.append(h("div", { class: "nav-grupo", text: s.grupo }));
    }
    nav.append(
      h(
        "a",
        { href: `#${s.key}`, class: s === atual ? "ativo" : "", "aria-current": s === atual ? "page" : null },
        icone(s.icone),
        h("span", { text: s.label }),
      ),
    );
  }
}

// On narrow screens the side menu is a drawer opened by the header button.
function abrirMenu(aberto) {
  document.body.classList.toggle("nav-aberta", aberto);
  document.getElementById("nav-fundo").hidden = !aberto;
  document.getElementById("nav-toggle").setAttribute("aria-expanded", String(aberto));
}

function configurarMenuLateral() {
  document.getElementById("nav-toggle").onclick = () => abrirMenu(!document.body.classList.contains("nav-aberta"));
  document.getElementById("nav-fundo").onclick = () => abrirMenu(false);
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") abrirMenu(false);
  });
}

async function render() {
  abrirMenu(false);
  montarNav();
  window.scrollTo(0, 0);
  const main = document.getElementById("admin-main");
  main.replaceChildren(h("p", { class: "muted", text: "Carregando..." }));
  try {
    const conteudo = await secaoAtual().render();
    main.replaceChildren(...[avisoSenhaFraca(), conteudo].filter(Boolean));
  } catch (e) {
    main.replaceChildren(h("p", { class: "form-error", text: e.message }));
  }
}

window.addEventListener("hashchange", render);

// The password is weak (senhas.py: leaked, or built on the e-mail/company;
// checked when set and at login): recommend a new one.
function avisoSenhaFraca() {
  if (!me.senha_fraca) return null;
  const naConta = secaoAtual().key === "conta";
  return h(
    "div",
    { class: "aviso-senha", role: "alert" },
    h("strong", { text: "Sua senha é fraca. " }),
    naConta
      ? "Ela é fácil de adivinhar ou já apareceu em vazamentos. Recomendamos escolher uma mais forte abaixo."
      : "Ela é fácil de adivinhar ou já apareceu em vazamentos. Recomendamos trocar. ",
    !naConta && h("a", { href: "#conta", text: "Trocar agora" }),
  );
}

// ---- Integração ----

// Three pages under the "Integração" menu group: the API tokens, the Python
// helper, and the plain HTTP API for any other language or tool.

async function renderTokens() {
  const tokens = await api("/tokens");
  const wrap = h("div");
  wrap.append(cabecalho("Tokens de API", `${doCliente()} · a chave que identifica os robôs deste cliente`));

  wrap.append(
    h(
      "div",
      { class: "card" },
      h("h2", { text: "Como os robôs avisam o painel" }),
      h(
        "p",
        { class: "doc-texto" },
        "Cada robô avisa quando começa e quando termina uma execução, e o escritório anima de acordo. ",
        "Para isso ele precisa de um token, criado abaixo. Depois siga o guia da sua tecnologia: ",
        h("a", { href: "#integracao-python", text: "Python" }),
        " (helper pronto) ou ",
        h("a", { href: "#integracao-api", text: "API (HTTP)" }),
        " (qualquer linguagem, UiPath, n8n, PowerShell…).",
      ),
    ),
  );

  // tokens
  const nomeInput = h("input", { type: "text", placeholder: "ex: Robôs Colmeia RPA", maxlength: 80 });
  const novoBox = h("div");
  const form = h(
    "form",
    {
      class: "linha-form",
      onsubmit: async (e) => {
        e.preventDefault();
        const nome = nomeInput.value.trim();
        if (!nome) return toast("Dê um nome ao token.", true);
        const t = await acao(() => api("/tokens", { method: "POST", body: { nome } }));
        nomeInput.value = "";
        novoBox.replaceChildren(
          h(
            "div",
            { class: "token-novo" },
            h("strong", { text: `Token "${t.nome}" criado.` }),
            " Copie agora: ele não será mostrado de novo.",
            h("div", { class: "token-valor" }, h("code", { text: t.token }), botaoCopiar(t.token)),
          ),
        );
        tabela.replaceWith((tabela = tabelaTokens(await api("/tokens"))));
      },
    },
    campo("Nome do token", nomeInput),
    h("button", { class: "btn-primary", type: "submit", text: "Criar token" }),
  );

  let tabela = tabelaTokens(tokens);
  wrap.append(
    h(
      "div",
      { class: "card" },
      h("h2", { text: "Tokens de API" }),
      h("p", {
        class: "muted",
        text: "Use um token por origem (ex.: robôs da equipe Colmeia RPA, processos internos). Revogar um token não afeta os outros.",
      }),
      form,
      novoBox,
      tabela,
    ),
  );
  return wrap;
}

// ---- TVs (paired through /tv; backend/api_telas.py) ----

// a TV's browser, in words: "TV Samsung", "TV LG", or the usual description
function descreverTela(ua) {
  if (!ua) return "Navegador desconhecido";
  if (/Tizen/i.test(ua)) return "TV Samsung";
  if (/Web0S|webOS/i.test(ua)) return "TV LG";
  if (/AFT[A-Z]/.test(ua)) return "Fire TV";
  if (/CrKey|GoogleTV|Android TV|BRAVIA/i.test(ua)) return "Google TV / Android TV";
  if (/SMART-TV|SmartTV|HbbTV|NetCast|VIDAA|Roku/i.test(ua)) return "Smart TV";
  return descreverNavegador(ua);
}

async function renderTelas() {
  const telas = await api("/telas");
  const wrap = h("div");
  const enderecoTv = `${location.host}/tv`;
  wrap.append(
    cabecalho("TVs", `${doCliente()} · telas que mostram o escritório ou o painel, sem precisar de login`),
    h(
      "div",
      { class: "card" },
      h("h2", { text: "Como conectar uma TV" }),
      h(
        "ol",
        { class: "doc-texto passos-tv" },
        h("li", {}, "No navegador da TV, abra ", h("strong", { text: enderecoTv }), "."),
        h("li", {}, "Aponte a câmera do celular para o QR code que aparece (ou abra ", h("a", { href: "/ativar/", text: "Conectar TV" }), " e digite o código)."),
        h("li", {}, "Escolha o que a TV vai mostrar e confirme. Ela abre sozinha em alguns segundos."),
      ),
      h("p", {
        class: "muted",
        text: "A TV só exibe: não altera nada e não vê outras áreas da administração. Ela continua conectada enquanto estiver em uso (a conexão cai depois de 90 dias desligada).",
      }),
    ),
  );

  if (!telas.length) {
    wrap.append(h("div", { class: "card" }, h("p", { class: "vazio", text: "Nenhuma TV conectada ainda." })));
    return wrap;
  }
  const nomeVista = (v) => VISOES_TELA.find((x) => x.valor === v)?.nome || v;
  wrap.append(
    h(
      "div",
      { class: "card" },
      h("h2", { text: "TVs conectadas" }),
      h(
        "div",
        { class: "tabela-rolagem" },
        h(
          "table",
          { class: "tabela" },
          h("thead", {}, h("tr", {}, ["TV", "Mostra", "Situação", "Conectada", ""].map((t) => h("th", { text: t })))),
          h(
            "tbody",
            {},
            telas.map((t) =>
              h(
                "tr",
                {},
                h("td", {}, h("div", { class: "robo-nome", text: t.nome }), h("small", { class: "muted", text: descreverTela(t.navegador) })),
                h("td", { text: nomeVista(t.visualizacao) }),
                h(
                  "td",
                  {},
                  t.ligada
                    ? h("span", { class: "tag tag-ok", text: "ligada agora" })
                    : h("span", { class: "muted", text: t.usado_em ? `vista ${tempoRelativo(t.usado_em)}` : "ainda não abriu", title: dataHora(t.usado_em) }),
                ),
                h("td", {}, h("div", { text: dataHora(t.criada_em) }), t.criada_por && h("small", { class: "muted", text: `por ${t.criada_por}` })),
                h(
                  "td",
                  { class: "acoes" },
                  menuAcoes(`Ações da TV ${t.nome}`, [
                    { texto: "Trocar o que mostra", acao: () => trocarVistaTela(t) },
                    { texto: "Renomear", acao: () => renomearTela(t) },
                    "sep",
                    { texto: "Desconectar", perigo: true, acao: () => desconectarTela(t) },
                  ]),
                ),
              ),
            ),
          ),
        ),
      ),
    ),
  );
  return wrap;
}

async function trocarVistaTela(t) {
  const visualizacao = await abrirModal(`O que "${t.nome}" mostra`, (fechar) => {
    const vista = seletorVistaTela(t.visualizacao, "vista-tela");
    return h(
      "form",
      {
        onsubmit: (e) => {
          e.preventDefault();
          fechar(vista.valor());
        },
      },
      h("p", { class: "modal-texto", text: "A TV muda em alguns segundos, sem ninguém precisar tocar nela. Se estiver desligada, abre assim da próxima vez." }),
      vista.el,
      rodapeModal(
        h("button", { class: "btn-sec", type: "button", text: "Cancelar", onclick: () => fechar(null) }),
        h("button", { class: "btn-primary", type: "submit", text: "Trocar" }),
      ),
    );
  }, { largura: 560 });
  if (!visualizacao || visualizacao === t.visualizacao) return;
  await acao(() => api(`/telas/${t.id}`, { method: "PUT", body: { visualizacao } }), "Visualização trocada.");
  render();
}

async function renomearTela(t) {
  const nome = await abrirModal("Renomear TV", (fechar) => {
    const campoNome = h("input", { type: "text", maxlength: 60, required: true, value: t.nome });
    return h(
      "form",
      {
        onsubmit: (e) => {
          e.preventDefault();
          fechar(campoNome.value.trim());
        },
      },
      campo("Nome da TV", campoNome),
      rodapeModal(
        h("button", { class: "btn-sec", type: "button", text: "Cancelar", onclick: () => fechar(null) }),
        h("button", { class: "btn-primary", type: "submit", text: "Salvar" }),
      ),
    );
  });
  if (!nome || nome === t.nome) return;
  await acao(() => api(`/telas/${t.id}`, { method: "PUT", body: { nome } }), "TV renomeada.");
  render();
}

async function desconectarTela(t) {
  const ok = await confirmar(
    "Desconectar TV",
    `Desconectar "${t.nome}"? Ela para de mostrar o escritório e volta para a tela do código. Para usá-la de novo, conecte outra vez.`,
    { botao: "Desconectar" },
  );
  if (!ok) return;
  await acao(() => api(`/telas/${t.id}`, { method: "DELETE" }), "TV desconectada.");
  render();
}

// ---- integration docs: shared pieces ----

const ROBO_EXEMPLO = "rpa_conciliacao";

// simple reference table; a cell can be text or a node
function tabelaDoc(colunas, linhas) {
  return h(
    "div",
    { class: "tabela-rolagem" },
    h(
      "table",
      { class: "tabela tabela-doc" },
      h("thead", {}, h("tr", {}, colunas.map((t) => h("th", { text: t })))),
      h("tbody", {}, linhas.map((l) => h("tr", {}, l.map((c) => h("td", {}, c))))),
    ),
  );
}

const STATUS_DOC = [
  [h("code", { text: "working" }), "início da execução", "o robô vai até a mesa e começa a digitar"],
  [h("code", { text: "success" }), "terminou bem", "confete e tela verde; depois volta a passear"],
  [h("code", { text: "error" }), "terminou com falha", "fumaça e tela vermelha; depois volta a passear"],
  [h("code", { text: "idle" }), "opcional", "volta a passear (já acontece sozinho após sucesso ou erro)"],
];

// Picks which of the client's robots the examples and the test use.
// `aoTrocar(id)` re-renders whatever depends on it.
function seletorRobo(robos, aoTrocar) {
  if (!robos.length) {
    return h("p", {
      class: "muted",
      text: `Nenhum robô cadastrado ainda: os exemplos usam o ID fictício "${ROBO_EXEMPLO}". Cadastre robôs em Robôs.`,
    });
  }
  const select = h(
    "select",
    { id: "doc-robo" },
    robos.map((r) => h("option", { value: r.id, text: `${r.nome} · ${r.id}` })),
  );
  select.addEventListener("change", () => aoTrocar(select.value));
  return h("div", { class: "doc-robo" }, campo("Robô usado nos exemplos e no teste", select));
}

// "Send a test event" card: walks the chosen robot through a whole run in
// the office (working, then success or error) without touching the robot.
function cartaoTeste(robos, roboAtual) {
  const card = h(
    "div",
    { class: "card" },
    h("h2", { text: "Testar sem mexer no robô" }),
    h("p", {
      class: "muted",
      text: "Simula uma execução do robô escolhido: ele vai até a mesa, trabalha por alguns segundos e termina com sucesso ou erro. Abra o escritório em outra aba para ver. Os eventos ficam no histórico do robô marcados como teste.",
    }),
  );
  if (!robos.length) {
    card.append(h("p", { class: "vazio", text: "Cadastre um robô para poder testar." }));
    return card;
  }
  const situacao = h("p", { class: "doc-teste-situacao", role: "status" });
  const botoes = [];
  const simular = async (fim) => {
    const id = roboAtual();
    botoes.forEach((b) => (b.disabled = true));
    try {
      await api(`/robos/${encodeURIComponent(id)}/teste`, { method: "POST", body: { status: "working" } });
      situacao.textContent = `Enviado "working": ${id} está indo para a mesa…`;
      await new Promise((r) => setTimeout(r, 4000));
      await api(`/robos/${encodeURIComponent(id)}/teste`, { method: "POST", body: { status: fim } });
      situacao.textContent = `Enviado "${fim}": execução de teste concluída.`;
    } catch (e) {
      situacao.textContent = "";
      toast(e.message, true);
    } finally {
      botoes.forEach((b) => (b.disabled = false));
    }
  };
  botoes.push(
    h("button", { class: "btn-primary", type: "button", text: "Simular sucesso", onclick: () => simular("success") }),
    h("button", { class: "btn-sec", type: "button", text: "Simular erro", onclick: () => simular("error") }),
  );
  const abrir = h("a", { class: "doc-link", target: "_blank", rel: "noopener", text: "Abrir o robô no escritório ↗" });
  const atualizarLink = () => (abrir.href = `/?robo=${encodeURIComponent(roboAtual())}`);
  atualizarLink();
  card.atualizar = atualizarLink;
  card.append(h("div", { class: "doc-teste-acoes" }, ...botoes, abrir), situacao);
  return card;
}

// Builds a docs page whose examples follow the robot picker.
async function paginaDoc(titulo, subtitulo, montarConteudo) {
  const robos = await api("/robos");
  // the example robot of a new account (primeiros_passos.py) isn't the one to integrate
  let roboId = (robos.find((r) => r.origem !== "exemplo") || robos[0])?.id || ROBO_EXEMPLO;
  const wrap = h("div", { class: "doc" });
  wrap.append(cabecalho(titulo, subtitulo));
  const conteudo = h("div");
  const teste = cartaoTeste(robos, () => roboId);
  const desenhar = () => conteudo.replaceChildren(...montarConteudo(roboId, robos));
  wrap.append(
    seletorRobo(robos, (id) => {
      roboId = id;
      desenhar();
      teste.atualizar?.();
    }),
    conteudo,
    teste,
  );
  desenhar();
  return wrap;
}

// ---- Primeiro robô (self sign-up accounts, primeiros_passos.py) ----

// A wizard, one question per screen: how the automation is made, then either
// robot name -> token -> snippet (code tools) or connect the AI -> what to ask
// it (Claude, ChatGPT: no robot, no token). The last screen waits for the
// first event (polling /auth/me) and the page celebrates when it arrives.
// Progress is kept per browser; the token never is (it shows only once).
const PRIMEIRO_ROBO_CHAVE = "colmeia:primeiro-robo";

async function renderPrimeiroRobo() {
  const origem = location.origin;
  const robos = await api("/robos");
  const exemplo = robos.find((r) => r.origem === "exemplo");
  const reais = robos.filter((r) => r.origem !== "exemplo");
  let robo = reais[0] || null;
  let token = null;
  let enderecoIA = null;

  let estado = { ferramenta: null, etapa: 0 };
  try {
    estado = { ...estado, ...JSON.parse(localStorage.getItem(PRIMEIRO_ROBO_CHAVE) || "{}") };
  } catch {}
  const salvar = () => {
    try {
      localStorage.setItem(PRIMEIRO_ROBO_CHAVE, JSON.stringify(estado));
    } catch {}
  };

  // the AI first (no code, the quickest start), then Python, then the rest
  const FERRAMENTAS = [
    ...(me.conector_ia
      ? [
          { chave: "claude", nome: "Claude", dica: "Automações feitas com IA", ia: true },
          { chave: "chatgpt", nome: "ChatGPT", dica: "Automações feitas com IA", ia: true, beta: true },
        ]
      : []),
    { chave: "python", nome: "Python", dica: "Robôs em Python" },
    { chave: "windows", nome: "Power Automate ou UiPath", dica: "Robôs no Windows" },
    { chave: "http", nome: "Outra ferramenta", dica: "Qualquer linguagem, pela API HTTP" },
  ];
  const ferramenta = () => FERRAMENTAS.find((f) => f.chave === estado.ferramenta) || null;
  if (!ferramenta()) estado = { ferramenta: null, etapa: 0 };
  const etapas = () => (ferramenta()?.ia ? ["ferramenta", "ia", "pedir"] : ["ferramenta", "nome", "token", "conectar"]);

  const idRobo = () => robo?.id || "<id do robô>";
  const valorToken = () => token || "<seu token>";
  const cartao = h("div", { class: "card assistente" });

  function ir(etapa) {
    estado.etapa = Math.max(0, Math.min(etapa, etapas().length - 1));
    salvar();
    desenhar();
    cartao.scrollIntoView({ block: "nearest" });
  }

  function rodape(...botoes) {
    return h(
      "div",
      { class: "assistente-rodape" },
      estado.etapa > 0 ? h("button", { class: "btn-sec", type: "button", text: "Voltar", onclick: () => ir(estado.etapa - 1) }) : h("span"),
      h("div", { class: "assistente-acoes" }, ...botoes.filter(Boolean)),
    );
  }

  const continuar = (texto = "Continuar", desabilitado = false) =>
    h("button", { class: "btn-primary", type: "button", text: texto, disabled: desabilitado, onclick: () => ir(estado.etapa + 1) });

  const aguardando = (titulo = "Aguardando o primeiro aviso do seu robô...", texto = "Assim que ele chegar, esta página avisa e o Robô de exemplo sai do escritório.") =>
    h(
      "div",
      { class: "primeiro-espera" },
      h("p", { class: "primeiro-aguardando" }, h("span", { class: "primeiro-pulso", "aria-hidden": "true" }), titulo),
      h("p", { class: "muted", text: texto }),
    );

  // ---- the screens ----

  function telaFerramenta() {
    return [
      h("h2", { text: "Como sua automação é feita?" }),
      h(
        "div",
        { class: "assistente-opcoes" },
        FERRAMENTAS.map((f) =>
          h(
            "button",
            {
              type: "button",
              class: "assistente-opcao" + (f.chave === estado.ferramenta ? " ativa" : ""),
              onclick: () => {
                estado.ferramenta = f.chave;
                ir(1);
              },
            },
            h("strong", {}, f.nome, f.beta && h("span", { class: "selo-beta", text: "Beta" })),
            h("span", { text: f.dica }),
          ),
        ),
      ),
    ];
  }

  function telaNome() {
    if (robo) {
      return [
        h("h2", { text: "Seu robô" }),
        h("p", { class: "doc-texto" }, "Nome: ", h("strong", { text: robo.nome }), " · ID: ", h("code", { text: robo.id })),
        reais.length > 1
          ? h(
              "select",
              {
                onchange: (e) => {
                  robo = reais.find((r) => r.id === e.target.value);
                  desenhar();
                },
              },
              reais.map((r) => h("option", { value: r.id, text: `${r.nome} (${r.id})`, selected: r.id === robo.id })),
            )
          : "",
        rodape(continuar()),
      ];
    }
    const nome = h("input", { type: "text", maxlength: 120, placeholder: "Ex.: Conciliação bancária", "aria-label": "Nome do robô" });
    const criar = async (e) => {
      e.preventDefault();
      if (!nome.value.trim()) return toast("Dê um nome ao robô.", true);
      const novo = await acao(() =>
        api("/robos", { method: "POST", body: { nome: nome.value.trim(), setor: exemplo?.setor || "Geral", criar_setor: true } }),
      );
      if (!novo) return;
      robo = novo;
      reais.push(novo);
      ir(estado.etapa + 1);
    };
    setTimeout(() => nome.focus(), 0);
    return [
      h("h2", { text: "Qual o nome do robô?" }),
      h("p", { class: "doc-texto", text: "O nome da automação que você quer acompanhar. É assim que ela aparece no escritório." }),
      h("form", { class: "primeiro-form", onsubmit: criar }, nome),
      rodape(h("button", { class: "btn-primary", type: "button", text: "Continuar", onclick: criar })),
    ];
  }

  function telaToken() {
    if (token) {
      return [
        h("h2", { text: "Sua chave de acesso" }),
        h(
          "div",
          { class: "token-novo" },
          h("p", { text: "Copie e guarde: por segurança, ela só aparece agora. O próximo passo já vem com ela." }),
          h("div", { class: "token-valor" }, h("code", { text: token }), botaoCopiar(token)),
        ),
        rodape(continuar()),
      ];
    }
    return [
      h("h2", { text: "Gere a chave de acesso" }),
      h("p", { class: "doc-texto", text: "É a chave (token) que o robô usa para mandar os avisos para a sua colmeia." }),
      rodape(
        h("button", { class: "btn-sec", type: "button", text: "Já tenho um token", onclick: () => ir(estado.etapa + 1) }),
        h("button", {
          class: "btn-primary",
          type: "button",
          text: "Gerar token",
          onclick: async () => {
            const t = await acao(() => api("/tokens", { method: "POST", body: { nome: `Robô ${robo?.nome || "novo"}`.slice(0, 80) } }));
            if (!t) return;
            token = t.token;
            desenhar();
          },
        }),
      ),
    ];
  }

  const TRECHOS = {
    python: () => [
      h("ol", { class: "passos" }, h("li", {}, "Baixe o ", h("a", { href: "/api/publico/sdk/painel_robos.py", text: "painel_robos.py" }), " e coloque na pasta do robô (Python 3.8+, sem instalar nada)."), h("li", {}, "Envolva a execução do robô e rode:")),
      blocoCodigo(`from painel_robos import execucao\n\nwith execucao("${idRobo()}", url="${origem}", token="${valorToken()}"):\n    roda_robo()   # se der exceção, aparece "erro"`),
      h("p", { class: "doc-texto primeiro-dica" }, "Para guardar o token fora do código, veja o guia completo em ", h("a", { href: "#integracao-python", text: "Integração > Python" }), "."),
    ],
    windows: () => [
      h("ol", { class: "passos" }, h("li", {}, "Baixe o ", h("a", { href: "/api/publico/sdk/painel_robos.ps1", text: "painel_robos.ps1" }), " e salve em ", h("code", { text: PASTA_PS1 }), "."), h("li", {}, "Grave as variáveis no usuário que roda o robô (Prompt de Comando):")),
      blocoCodigo(`setx PAINEL_ROBOS_URL "${origem}"\nsetx PAINEL_ROBOS_TOKEN "${valorToken()}"`),
      h("ol", { class: "passos", start: 3 }, h("li", {}, "Abra um novo Prompt de Comando e teste:")),
      blocoCodigo(`powershell -NoProfile -ExecutionPolicy Bypass -File ${PASTA_PS1} -Testar -Robo ${idRobo()}`),
      h("p", { class: "doc-texto primeiro-dica" }, "Os trechos para colar no fluxo estão em ", h("a", { href: "#integracao-ferramentas", text: "Integração > Power Automate e UiPath" }), "."),
    ],
    http: () => [
      h("p", { class: "doc-texto", text: "Uma chamada no início e outra no fim de cada execução. Teste agora num terminal:" }),
      blocoCodigo(`curl -X POST "${origem}/api/eventos" \\\n  -H "Content-Type: application/json" \\\n  -H "X-Token: ${valorToken()}" \\\n  -d '{"robo_id": "${idRobo()}", "status": "success"}'`),
      h("p", { class: "doc-texto primeiro-dica" }, "Formato completo, status e limites em ", h("a", { href: "#integracao-api", text: "Integração > API (HTTP)" }), "."),
    ],
  };

  function telaConectar() {
    return [
      h("h2", { text: "Cole no seu robô e rode" }),
      ...TRECHOS[estado.ferramenta](),
      !token &&
        h("p", { class: "muted", text: "Troque <seu token> pela chave que você gerou. Perdeu a chave? Volte uma etapa e gere outra." }),
      aguardando(),
      rodape(),
    ];
  }

  function telaIA() {
    const ia = IAS_CONECTOR.find((i) => i.chave === estado.ferramenta);
    const endereco = h("div", { class: "conector-endereco" }, h("code", { text: enderecoIA || "carregando..." }), enderecoIA && botaoCopiar(enderecoIA, "Copiar endereço"));
    if (!enderecoIA) {
      api("/conector/conexoes")
        .then((d) => {
          enderecoIA = d.endereco;
          desenhar();
        })
        .catch(() => {});
    }
    return [
      h("h2", { text: `Conecte o ${ia.nome} à sua colmeia` }),
      h("p", { class: "doc-texto", text: "Sem código e sem token: a IA entra com a sua conta da Colmeia RPA. Este é o endereço da conexão:" }),
      endereco,
      h("ol", { class: "doc-texto" }, ...ia.passos()),
      ia.aviso ? h("p", { class: "conector-aviso-beta", text: ia.aviso }) : "",
      reais.length
        ? h("p", { class: "muted", text: "A IA cadastra o robô pela conversa. Se você criou um robô antes, pode excluí-lo em Robôs para liberar a vaga." })
        : "",
      rodape(continuar("Já conectei")),
    ];
  }

  // the AI path's last screen: one ready request for each case, with or
  // without a skill (Claude) or saved instructions (ChatGPT)
  function telaPedir() {
    const nome = estado.ferramenta === "chatgpt" ? "ChatGPT" : "Claude";
    const trabalho = estado.ferramenta === "chatgpt" ? "Agora faça a tarefa uma vez de verdade no ChatGPT." : "Agora use a skill uma vez de verdade.";
    return [
      h("h2", { text: `Peça ao ${nome}` }),
      h("p", { class: "doc-texto", text: `Numa conversa nova no ${nome}, escolha a sua situação e cole o pedido.` }),
      pedidosIA(estado.ferramenta),
      dicaConfirmacaoIA(estado.ferramenta),
      aguardando(
        trabalho,
        "Quando ela avisar a Colmeia, esta tela muda sozinha. O teste não conta. Pode fechar esta tela se quiser: o registro acontece do mesmo jeito.",
      ),
      h("p", { class: "doc-texto primeiro-dica" }, "Mais pedidos e as conexões ativas em ", h("a", { href: "#integracao-ia", text: "Integração > Claude e ChatGPT" }), "."),
      rodape(),
    ];
  }

  const TELAS = { ferramenta: telaFerramenta, nome: telaNome, token: telaToken, conectar: telaConectar, ia: telaIA, pedir: telaPedir };

  function desenhar() {
    const lista = etapas();
    if (estado.etapa >= lista.length) estado.etapa = lista.length - 1;
    // a code path can't skip creating the robot
    if (!ferramenta()?.ia && estado.etapa > 1 && !robo) estado.etapa = 1;
    const total = ferramenta() ? lista.length : null;
    cartao.replaceChildren(
      h(
        "div",
        { class: "assistente-progresso" },
        h("span", { text: total ? `Etapa ${estado.etapa + 1} de ${total}` : "Etapa 1" }),
        total &&
          h(
            "span",
            { class: "assistente-pontos", "aria-hidden": "true" },
            lista.map((_, i) => h("i", { class: i <= estado.etapa ? "feito" : "" })),
          ),
      ),
      ...TELAS[lista[estado.etapa]]().filter((x) => x !== false && x !== null && x !== undefined),
    );
  }
  desenhar();

  const wrap = h(
    "div",
    {},
    cabecalho("Coloque seu primeiro robô na colmeia", `${doCliente()} · leva uns 5 minutos`),
    exemplo &&
      h(
        "div",
        { class: "card primeiro-exemplo" },
        h("p", { class: "doc-texto", text: "Para você ver como fica, um Robô de exemplo já está trabalhando no seu escritório. Ele sai sozinho quando o seu primeiro robô mandar um aviso." }),
        h("a", { class: "btn-sec", href: "/", text: "Ver o escritório" }),
      ),
    cartao,
  );

  // waits for the first real event while this page is on screen
  const conferir = setInterval(async () => {
    if (!wrap.isConnected) return clearInterval(conferir);
    if (document.hidden) return;
    try {
      const atual = await api("/auth/me");
      if (atual.primeiros_passos) return;
      clearInterval(conferir);
      me.primeiros_passos = false;
      try {
        localStorage.removeItem(PRIMEIRO_ROBO_CHAVE);
      } catch {}
      wrap.replaceChildren(
        cabecalho("Seu primeiro robô está na colmeia!", doCliente()),
        h(
          "div",
          { class: "card primeiro-pronto" },
          h("p", { class: "doc-texto", text: "Recebemos o primeiro aviso. A partir de agora, cada execução aparece ao vivo no escritório e no painel." }),
          h("p", { class: "doc-texto" }, "Próximo passo: diga quanto tempo uma pessoa levaria para fazer o trabalho do robô em ", h("a", { href: "#tempos", text: "Tempo por robô" }), ", e a economia em horas e reais começa a contar."),
          h("a", { class: "btn-primary", href: "/", text: "Ver no escritório" }),
        ),
      );
      montarNav();
    } catch {}
  }, 4000);
  return wrap;
}

// ---- Claude e ChatGPT (AI connector, docs/conector-mcp.md) ----

// Ready requests to connect work done with an AI (the connector's INSTRUCOES
// make any wording work; these spell it out). Claude keeps it in a skill;
// ChatGPT's custom GPTs only reach connectors on some plans, so there the
// AI hands over the text to paste wherever the person keeps instructions.
const PEDIDOS_IA = {
  claude: [
    {
      titulo: "Já tenho uma skill",
      instrucao: "Troque o ____ pelo nome da sua skill.",
      texto:
        "Quero conectar minha skill ____ na Colmeia RPA. Pergunte em qual robô conectar (ou se crio um novo) e altere a skill para avisar a Colmeia no início e no fim de cada execução. Se não puder editar a skill, crie uma versão com os avisos para eu salvar. No fim, rode um teste.",
    },
    {
      titulo: "Ainda não tenho uma skill",
      instrucao: "Troque o ____ pelo trabalho que a skill vai fazer.",
      texto:
        "Quero criar uma skill para ____ e conectar ela na Colmeia RPA. Me ajude a montar a skill, cadastre o robô dela na Colmeia comigo e coloque na skill os avisos de início e fim de cada execução. Depois me mostre a skill para eu salvar e rode um teste.",
      exemplo: "Ex.: “Quero criar uma skill para gerar o relatório semanal de vendas a partir da planilha…”",
    },
  ],
  chatgpt: [
    {
      titulo: "Já tenho instruções que uso",
      instrucao: "Troque o ____ pelo trabalho que elas fazem.",
      texto:
        "Quero conectar na Colmeia RPA as instruções que uso para ____. Pergunte em qual robô conectar (ou se crio um novo) e me entregue o texto com os avisos de início e fim de cada execução, para eu colar onde guardo essas instruções. No fim, rode um teste.",
    },
    {
      titulo: "Ainda não tenho instruções",
      instrucao: "Troque o ____ pelo trabalho que você quer automatizar.",
      texto:
        "Quero montar instruções para ____ e conectar na Colmeia RPA. Me ajude a escrever as instruções, cadastre o robô na Colmeia comigo e inclua os avisos de início e fim de cada execução. Depois me entregue o texto pronto para eu guardar e rode um teste.",
      exemplo: "Ex.: “Quero montar instruções para gerar o relatório semanal de vendas a partir da planilha…”",
    },
  ],
};

function pedidosIA(chave) {
  return h(
    "div",
    { class: "pedidos-ia" },
    (PEDIDOS_IA[chave] || PEDIDOS_IA.claude).map((p) =>
      h(
        "div",
        { class: "pedido-ia" },
        h("h3", { text: p.titulo }),
        h("p", { class: "muted", text: p.instrucao }),
        h("p", { class: "pedido-ia-texto", text: p.texto }),
        p.exemplo && h("p", { class: "muted pedido-ia-exemplo", text: p.exemplo }),
        botaoCopiar(p.texto, "Copiar pedido"),
      ),
    ),
  );
}

// the app's own confirmation before a tool looks like the Colmeia refusing
function dicaConfirmacaoIA(chave) {
  if (chave === "chatgpt") {
    return h(
      "p",
      { class: "doc-texto primeiro-dica" },
      "💡 Quando o ChatGPT pedir confirmação para usar a Colmeia, aprove e, se ele oferecer, peça para lembrar a decisão. Essa confirmação é do ChatGPT, não da Colmeia.",
    );
  }
  return h(
    "p",
    { class: "doc-texto primeiro-dica" },
    "💡 Quando o Claude pedir confirmação para avisar a Colmeia, escolha ",
    h("strong", { text: "Sempre permitir" }),
    ". Essa confirmação é do Claude, não da Colmeia.",
  );
}

const FRASES_CONECTOR = [
  "Quais robôs eu tenho na Colmeia RPA?",
  "Quanto meus robôs economizaram este mês na Colmeia RPA?",
  "Quero criar um robô novo para a Colmeia RPA que ____.",
];

function tabelaConexoes(conexoes, mostrarPessoa) {
  return h(
    "div",
    { class: "tabela-rolagem" },
    h(
      "table",
      { class: "tabela" },
      h("thead", {}, h("tr", {}, [...["Aplicativo"], ...(mostrarPessoa ? ["Pessoa"] : []), "Conectado em", "Último uso", ""].map((t) => h("th", { text: t })))),
      h(
        "tbody",
        {},
        conexoes.map((c) =>
          h(
            "tr",
            {},
            h("td", {}, h("div", { class: "robo-nome", text: c.app }), h("small", { class: "muted", text: c.ip ? `IP ${c.ip}` : "" })),
            mostrarPessoa && h("td", {}, c.usuario || "—", c.minha && h("span", { class: "tag", text: "você" })),
            h("td", { text: dataHora(c.criada_em) }),
            h("td", { text: quandoRecente(c.usado_em), title: dataHora(c.usado_em) }),
            h(
              "td",
              { class: "acoes" },
              h("button", {
                class: "btn-sec",
                type: "button",
                text: "Desconectar",
                onclick: async () => {
                  const quem = c.minha ? "sua conexão" : `a conexão de ${c.usuario}`;
                  if (!(await confirmar("Desconectar IA", `Desconectar ${quem} com ${c.app}? Para voltar a usar, é preciso conectar de novo no aplicativo.`, { botao: "Desconectar" })))
                    return;
                  await acao(() => api(`/conector/conexoes/${c.id}`, { method: "DELETE" }), "Conexão encerrada.");
                  render();
                },
              }),
            ),
          ),
        ),
      ),
    ),
  );
}

// The connector works with any AI app that speaks MCP; each one is added in its own way. Claude is the
// tested one; ChatGPT is offered as beta (docs/conector-mcp.md, section 12).
const IAS_CONECTOR = [
  {
    chave: "claude",
    nome: "Claude",
    passos: () => [
      h("li", {}, "No Claude, abra ", h("strong", { text: "Configurações > Conectores" }), " e clique em ", h("strong", { text: "Adicionar conector personalizado" }), "."),
      h("li", {}, "Dê o nome ", h("strong", { text: "Colmeia RPA" }), ", cole o endereço acima e clique em ", h("strong", { text: "Conectar" }), "."),
      h("li", {}, "Na tela da Colmeia RPA, entre com sua conta e clique em ", h("strong", { text: "Permitir" }), "."),
      h("li", {}, "Se o Claude perguntar antes de usar as ferramentas da Colmeia, escolha ", h("strong", { text: "Sempre permitir" }), ": assim as tarefas agendadas avisam sozinhas."),
    ],
  },
  {
    chave: "chatgpt",
    nome: "ChatGPT",
    beta: true,
    passos: () => [
      h("li", {}, "No ChatGPT (no navegador), ative o ", h("strong", { text: "modo de desenvolvedor" }), " nas configurações de Apps/Conectores. Em contas Business e Enterprise, quem ativa é o administrador do workspace."),
      h("li", {}, "Crie um app ou conector novo com o nome ", h("strong", { text: "Colmeia RPA" }), ", cole o endereço acima e escolha a autenticação ", h("strong", { text: "OAuth" }), "."),
      h("li", {}, "Na tela da Colmeia RPA, entre com sua conta e clique em ", h("strong", { text: "Permitir" }), "."),
      h("li", {}, "Numa conversa, escolha o app Colmeia RPA e peça uma das frases abaixo."),
    ],
    aviso:
      "Em beta: o ChatGPT usa o mesmo padrão (MCP) e o mesmo login, mas ainda não testamos a fundo com ele. Segundo a OpenAI, conectores que gravam (avisar execuções, cadastrar robôs) ficam nos planos Business, Enterprise e Edu; em outros planos pode funcionar só a consulta, ou nem aparecer. Se algo não funcionar, fale com a gente pelo WhatsApp.",
  },
];

function cartaoConectarIA(endereco) {
  let escolhida = "claude";
  try {
    escolhida = localStorage.getItem("colmeia:conector-ia") || "claude";
  } catch {}
  if (!IAS_CONECTOR.some((ia) => ia.chave === escolhida)) escolhida = "claude";
  const abas = h("div", { class: "conector-abas", role: "tablist", "aria-label": "Aplicativo de IA" });
  const corpo = h("div", { role: "tabpanel" });
  const desenhar = () => {
    abas.replaceChildren(
      ...IAS_CONECTOR.map((ia) =>
        h(
          "button",
          {
            type: "button",
            role: "tab",
            class: "conector-aba" + (ia.chave === escolhida ? " ativa" : ""),
            "aria-selected": String(ia.chave === escolhida),
            onclick: () => {
              escolhida = ia.chave;
              try {
                localStorage.setItem("colmeia:conector-ia", escolhida);
              } catch {}
              desenhar();
            },
          },
          ia.nome,
          ia.beta && h("span", { class: "selo-beta", text: "Beta" }),
        ),
      ),
    );
    const ia = IAS_CONECTOR.find((i) => i.chave === escolhida);
    corpo.replaceChildren(h("ol", { class: "doc-texto" }, ...ia.passos()), ia.aviso ? h("p", { class: "conector-aviso-beta", text: ia.aviso }) : "");
  };
  desenhar();
  return h(
    "div",
    { class: "card" },
    h("h2", { text: "Conectar uma IA" }),
    h("p", {
      class: "doc-texto",
      text: "O mesmo endereço serve para o Claude e o ChatGPT. Quem conectar entra com a própria conta da Colmeia RPA; administradores também podem cadastrar e mudar robôs pela conversa.",
    }),
    h("div", { class: "conector-endereco" }, h("code", { text: endereco }), botaoCopiar(endereco, "Copiar endereço")),
    abas,
    corpo,
  );
}

async function renderConectorIA() {
  let dados = await api("/conector/conexoes");
  const wrap = h("div", { class: "doc" });
  wrap.append(
    cabecalho("Claude e ChatGPT", `${doCliente()} · automações feitas com IA aparecem no escritório como robôs`),
    cartaoConectarIA(dados.endereco),
  );

  const status = h("div");
  const lista = h("div");
  const desenhar = () => {
    const conexoes = dados.conexoes;
    status.replaceChildren(
      conexoes.length
        ? h("div", { class: "conector-status ok", role: "status" }, h("span", { text: "✅" }), `Conectado: ${conexoes.length === 1 ? "1 conexão ativa" : `${conexoes.length} conexões ativas`}.`)
        : h("div", { class: "conector-status", role: "status" }, h("span", { class: "status-ponto" }), "Aguardando a primeira conexão... Esta tela atualiza sozinha."),
    );
    lista.replaceChildren(...(conexoes.length ? [tabelaConexoes(conexoes, true)] : []));
  };
  desenhar();
  wrap.append(h("div", { class: "card" }, h("h2", { text: "Conexões" }), status, lista));

  wrap.append(
    h(
      "div",
      { class: "card" },
      h("h2", { text: "O que pedir à IA" }),
      h("h3", { text: "Conectar no Claude" }),
      pedidosIA("claude"),
      dicaConfirmacaoIA("claude"),
      h("h3", { text: "Conectar no ChatGPT" }),
      pedidosIA("chatgpt"),
      dicaConfirmacaoIA("chatgpt"),
      h("h3", { text: "Outros pedidos" }),
      h(
        "ul",
        { class: "conector-frases" },
        FRASES_CONECTOR.map((f) => h("li", {}, h("q", { text: f }), botaoCopiar(f))),
      ),
      h("p", {
        class: "muted",
        text: "Ao cadastrar, a IA pergunta o setor, o que a automação faz, se ela roda sozinha ou é acompanhada, o tempo que uma pessoa levaria e o custo médio por hora da função. Antes de gravar, ela mostra um resumo e espera o seu “sim”; depois escreve na tarefa (ou na skill) quando avisar a Colmeia. Para mudar um robô ou o custo de uma função, é só pedir: ela também mostra o resumo antes. O que você digita no chat passa pela empresa da IA: informe a média da função, nunca o salário de alguém.",
      }),
    ),
    h(
      "div",
      { class: "card" },
      h("h2", { text: "Como cada execução aparece" }),
      tabelaDoc(
        ["No escritório", "Quando"],
        [
          [seloStatus("working"), "a IA começou a tarefa (ou voltou a trabalhar depois de um ajuste pedido)"],
          [seloStatus("waiting"), "tarefa acompanhada: a IA entregou e espera você aprovar"],
          [seloStatus("success"), "terminou bem (numa tarefa acompanhada, só depois da sua aprovação); soma a economia"],
          [seloStatus("error"), "deu erro, ou uma tarefa que roda sozinha não avisou o fim dentro do tempo limite"],
          [seloStatus("abandoned"), "tarefa acompanhada sem aprovação dentro do tempo limite, ou trocada por uma nova; sem fumaça e sem economia"],
        ],
      ),
    ),
  );

  // live: shows a new connection without reloading
  const timer = setInterval(async () => {
    if (!wrap.isConnected) return clearInterval(timer);
    if (document.hidden || document.querySelector("dialog[open]")) return;
    try {
      const novos = await api("/conector/conexoes");
      if (JSON.stringify(novos.conexoes.map((c) => [c.id, c.usado_em])) !== JSON.stringify(dados.conexoes.map((c) => [c.id, c.usado_em]))) {
        dados = novos;
        desenhar();
      }
    } catch {}
  }, 5000);
  return wrap;
}

// ---- Python docs ----

// A Claude skill, filled for the chosen robot, that walks a developer
// through integrating it (asks the counting mode, wraps the run, counts
// items, sets the environment variables). The .zip never carries a token.
function cartaoSkillClaude(id, robos) {
  const robo = robos.find((r) => r.id === id);
  const card = h(
    "div",
    { class: "card card-skill" },
    h("h2", { text: "Integrar com ajuda do Claude" }),
    h("p", {
      class: "doc-texto",
      text: "Baixe uma skill do Claude já preenchida com os dados deste robô. No projeto do robô, o Claude confirma como a economia é contada (por execução ou por item), encontra onde a execução começa e termina, faz a integração sem mexer na lógica do robô e explica como configurar e testar.",
    }),
  );
  if (!robo) {
    card.append(h("p", { class: "vazio", text: "Cadastre o robô em Robôs para baixar a skill dele." }));
    return card;
  }
  card.append(
    h(
      "div",
      { class: "doc-teste-acoes" },
      h("a", {
        class: "btn-primary btn-link",
        href: `/api/robos/${encodeURIComponent(id)}/skill-claude.zip`,
        download: `skill-colmeia-rpa-${id}.zip`,
        text: `Baixar skill para ${robo.nome}`,
      }),
      h("span", { class: "muted", text: "O arquivo não contém o token: ele continua só na variável de ambiente." }),
    ),
    h("h3", { text: "No Claude Code" }),
    h(
      "ol",
      { class: "passos" },
      h("li", {}, "Descompacte o arquivo dentro da pasta ", h("code", { text: ".claude/skills/" }), " do projeto do robô."),
      h("li", {}, "Abra o Claude Code na pasta do robô e peça: ", h("code", { text: "integre este robô com a Colmeia RPA" }), "."),
    ),
    h("h3", { text: "No Claude (navegador ou app)" }),
    h("p", {
      class: "doc-texto",
      text: "Envie o .zip em Configurações > Capacidades > Skills e anexe o código do robô na conversa.",
    }),
    h("p", {
      class: "muted",
      text: 'Se o modo do robô mudar em "Tempo por robô", baixe a skill de novo. Ela sempre confirma os dados com você antes de mexer no código.',
    }),
  );
  return card;
}

function renderDocPython() {
  const origem = location.origin;
  return paginaDoc("Python", `${doCliente()} · helper pronto, sem dependências`, (id, robos) => [
    cartaoSkillClaude(id, robos),
    h(
      "div",
      { class: "card" },
      h("h2", { text: "Passo a passo" }),
      h(
        "ol",
        { class: "passos" },
        h(
          "li",
          {},
          "Baixe o ",
          h("a", { href: "/api/publico/sdk/painel_robos.py", text: "painel_robos.py" }),
          " e coloque na pasta do robô. Funciona com Python 3.8+ e não precisa instalar nada.",
        ),
        h(
          "li",
          {},
          "Crie um token em ",
          h("a", { href: "#integracao", text: "Tokens de API" }),
          " e configure as variáveis de ambiente na máquina do robô:",
        ),
      ),
      blocoCodigo(`PAINEL_ROBOS_URL=${origem}\nPAINEL_ROBOS_TOKEN=<seu token>`),
      h("ol", { class: "passos", start: 3 }, h("li", {}, "Envolva a execução do robô com o ID dele:")),
      blocoCodigo(
        `from painel_robos import execucao\n\nwith execucao("${id}"):\n    roda_robo()   # se der exceção, o painel mostra "erro"`,
      ),
      h("ol", { class: "passos", start: 4 }, h("li", {}, "Confira a configuração rodando na máquina do robô:")),
      blocoCodigo(`python painel_robos.py ${id}`),
      h("p", {
        class: "muted",
        text: "O teste confere as variáveis, o acesso ao painel (rede, certificado), o token e o ID do robô. Se todas as linhas começarem com [ok], o robô já aparece trabalhando e depois com sucesso no escritório; se não, a linha [ERRO] diz a causa e o que fazer. Use sempre a versão mais recente do painel_robos.py, sem alterá-la.",
      }),
    ),
    h(
      "div",
      { class: "card" },
      h("h2", { text: "Outras formas de usar" }),
      h("h3", { text: "Como decorator" }),
      blocoCodigo(`from painel_robos import execucao\n\n@execucao("${id}")\ndef main():\n    ...`),
      h("h3", { text: "Envio manual, com mensagem própria" }),
      h("p", {
        class: "doc-texto",
        text: "Útil quando o robô quer contar o que fez. A mensagem aparece no histórico do robô (até 500 caracteres).",
      }),
      blocoCodigo(
        `from painel_robos import enviar_evento\n\nenviar_evento("${id}", "working", "Iniciando conciliação")\ntotal = concilia_lancamentos()\nenviar_evento("${id}", "success", f"{total} lançamentos conciliados")`,
      ),
      h("h3", { text: "Sem variáveis de ambiente" }),
      blocoCodigo(
        `with execucao("${id}", url="${origem}", token="<seu token>"):\n    roda_robo()`,
      ),
    ),
    h(
      "div",
      { class: "card" },
      h("h2", { text: "Economia: robôs que processam itens" }),
      h(
        "p",
        { class: "doc-texto" },
        "Se o robô está configurado para contar economia \"por item\" (em ",
        h("a", { href: "#tempos", text: "Tempo por robô" }),
        "), ele precisa dizer quantos itens processou em cada execução:",
      ),
      blocoCodigo(
        `with execucao("${id}") as ex:\n    notas = processar_notas()\n    ex.quantidade = len(notas)   # vai junto com o "success"`,
      ),
      h("p", { class: "doc-texto", text: "No envio manual, use o parâmetro quantidade:" }),
      blocoCodigo(`enviar_evento("${id}", "success", "Notas faturadas", quantidade=len(notas))`),
      h("p", {
        class: "muted",
        text: "Quantidade 0 significa que não havia nada para processar: a execução não conta economia. Robôs \"por execução\" não precisam informar a quantidade.",
      }),
      h("h3", { text: "Robôs que verificam a cada poucos segundos" }),
      h("p", {
        class: "doc-texto",
        text: "Se o robô roda em intervalos curtos para ver se há trabalho, avise o painel só quando houver o que processar. Assim o escritório não anima a cada verificação vazia e o histórico não enche de execuções sem nada.",
      }),
      blocoCodigo(
        `while True:\n    notas = buscar_notas_pendentes()\n    if notas:                          # só avisa quando há trabalho\n        with execucao("${id}") as ex:\n            faturar(notas)\n            ex.quantidade = len(notas)\n    time.sleep(15)`,
      ),
    ),
    h(
      "div",
      { class: "card" },
      h("h2", { text: "Como o helper se comporta" }),
      h(
        "ul",
        { class: "doc-lista" },
        h("li", {}, "Ao entrar no bloco envia ", h("code", { text: "working" }), "; ao sair, ", h("code", { text: "success" }), "."),
        h(
          "li",
          {},
          "Se houver exceção, envia ",
          h("code", { text: "error" }),
          " com o tipo e a mensagem dela, e a exceção continua normalmente: o robô falha do mesmo jeito que falharia sem o painel.",
        ),
        h("li", {}, "Nunca derruba o robô: se o painel estiver fora do ar ou o token estiver errado, o envio é ignorado."),
        h("li", {}, "O ", h("code", { text: "working" }), " do início vai em segundo plano: o robô começa a trabalhar sem esperar o painel."),
        h(
          "li",
          {},
          "O resultado do fim espera no máximo 3 segundos (normalmente alguns milissegundos). Se não chegar, é reenviado em segundo plano por até 2 minutos, para não perder a economia daquela execução; o painel nunca conta o mesmo evento duas vezes.",
        ),
        h(
          "li",
          {},
          "Problemas de envio vão para o logger ",
          h("code", { text: "painel_robos" }),
          ". Se nada aparece no escritório, rode o teste do passo 4 e veja a mensagem.",
        ),
        h(
          "li",
          {},
          "Evite agendar todos os robôs exatamente na hora cheia (8:00, 9:00): espalhe os horários por alguns minutos para o painel responder sempre rápido.",
        ),
      ),
    ),
  ]);
}

// ---- Power Automate Desktop and UiPath docs ----

// Both call sdk/painel_robos.ps1 (timeout, resend, 429, never breaks the
// robot), so the tool side is a single PowerShell line.
const PASTA_PS1 = "C:\\ColmeiaRPA\\painel_robos.ps1";

function renderDocFerramentas() {
  const origem = location.origin;
  // PowerShell single quotes: ' is written ''
  const aspas = (texto) => texto.replace(/'/g, "''");
  const chamada = (id, resto, caminho = PASTA_PS1) => `& '${caminho}' -Robo '${aspas(id)}' ${resto}`;
  const politica = "Set-ExecutionPolicy -Scope Process Bypass -Force";
  // UiPath expressions (VB or C#): forward slashes, so C# needs no escapes
  const caminhoUi = PASTA_PS1.replace(/\\/g, "/");
  const exprUi = (id, resto) => `"${politica}; ${chamada(id, resto, caminhoUi).replace(/"/g, '""')}`;

  return paginaDoc("Power Automate e UiPath", `${doCliente()} · script pronto para robôs no Windows`, (id) => [
    h(
      "div",
      { class: "card" },
      h("h2", { text: "Preparar a máquina do robô (uma vez)" }),
      h(
        "ol",
        { class: "passos" },
        h(
          "li",
          {},
          "Baixe o ",
          h("a", { href: "/api/publico/sdk/painel_robos.ps1", text: "painel_robos.ps1" }),
          " e salve em ",
          h("code", { text: PASTA_PS1 }),
          ". Ele faz o envio com as boas práticas: espera no máximo 3 segundos, reenvia o resultado em segundo plano se o painel não responder, respeita o limite de eventos e nunca para o robô.",
        ),
        h(
          "li",
          {},
          "Crie um token em ",
          h("a", { href: "#integracao", text: "Tokens de API" }),
          " e grave as variáveis de ambiente no usuário que roda o robô (no Prompt de Comando ou no PowerShell):",
        ),
      ),
      blocoCodigo(`setx PAINEL_ROBOS_URL "${origem}"\nsetx PAINEL_ROBOS_TOKEN "<seu token>"`),
      h("p", {
        class: "muted",
        text: "Depois, feche e abra de novo o Power Automate Desktop ou o UiPath Assistant, para eles enxergarem as variáveis. Robôs não assistidos que rodam com outro usuário precisam das variáveis nesse usuário (ou da máquina toda: setx /M, num terminal de administrador).",
      }),
      h("ol", { class: "passos", start: 3 }, h("li", {}, "Confira a configuração (o robô aparece trabalhando e depois com sucesso no escritório):")),
      blocoCodigo(`powershell -NoProfile -ExecutionPolicy Bypass -File ${PASTA_PS1} -Testar -Robo ${id}`),
      h("p", {
        class: "muted",
        text: "Se todas as linhas começarem com [ok], está pronto. Se aparecer [ERRO], a linha de baixo diz a causa e o que fazer.",
      }),
    ),
    h(
      "div",
      { class: "card" },
      h("h2", { text: "Power Automate Desktop" }),
      h(
        "p",
        { class: "doc-texto" },
        "Use a ação ",
        h("strong", { text: "Executar script do PowerShell" }),
        " (Run PowerShell script) em três lugares do fluxo, colando o código de cada um:",
      ),
      h("h3", { text: "1. No início do fluxo" }),
      blocoCodigo(`${politica}\n${chamada(id, "-Status 'working'")}`),
      h("h3", { text: "2. Depois das ações do robô (sucesso)" }),
      blocoCodigo(`${politica}\n${chamada(id, "-Status 'success' -Quantidade '%NotasEmitidas%'")}`),
      h("p", {
        class: "muted",
        text: "Troque %NotasEmitidas% pela variável com o número de itens processados. Se o robô conta economia por execução (não por item), apague o trecho -Quantidade '%NotasEmitidas%'.",
      }),
      h("h3", { text: "3. No tratamento de erro" }),
      h("p", {
        class: "doc-texto",
        text: "Coloque as ações do robô dentro de um Erro no bloco, configurado para Continuar a execução do fluxo > Ir para o rótulo \"Falha\". No rótulo Falha, use Obter último erro e, em seguida:",
      }),
      blocoCodigo(`${politica}\n${chamada(id, "-Status 'error' -Mensagem @'")}\n%LastError.Message%\n'@`),
      h("p", {
        class: "muted",
        text: "Deixe o '@ da última linha sozinho, no começo da linha: é ele que permite mandar a mensagem de erro inteira, com aspas e quebras de linha. Depois, termine com Parar fluxo com mensagem de erro, para a execução aparecer como falha também no Power Automate.",
      }),
    ),
    h(
      "div",
      { class: "card" },
      h("h2", { text: "UiPath" }),
      h(
        "p",
        { class: "doc-texto" },
        "Use a atividade ",
        h("strong", { text: "Invoke Power Shell" }),
        " com estas propriedades: ",
        h("code", { text: "IsScript" }),
        " marcado, ",
        h("code", { text: "TypeArgument" }),
        " Object e ",
        h("code", { text: "ContinueOnError" }),
        " True (assim o painel nunca para o robô). No ",
        h("code", { text: "CommandText" }),
        ", cole a expressão de cada etapa:",
      ),
      h("h3", { text: "1. No início do processo" }),
      blocoCodigo(`${exprUi(id, "-Status 'working'")}"`),
      h("h3", { text: "2. No fim do Try (sucesso)" }),
      blocoCodigo(`${exprUi(id, "-Status 'success' -Quantidade '")}" + notas.Count.ToString() + "'"`),
      h("p", {
        class: "muted",
        text: "Troque notas.Count pela quantidade de itens processados. Se o robô conta economia por execução, use a expressão do início trocando 'working' por 'success'.",
      }),
      h("h3", { text: "3. No Catch (System.Exception)" }),
      blocoCodigo(`${exprUi(id, "-Status 'error' -Mensagem '")}" + exception.Message.Replace("'", "''") + "'"`),
      h("p", {
        class: "muted",
        text: "Depois do aviso de erro, use Rethrow para o job também aparecer como falha no Orchestrator. As expressões funcionam em projetos VB e C#.",
      }),
    ),
    h(
      "div",
      { class: "card" },
      h("h2", { text: "Outras ferramentas" }),
      h("p", {
        class: "doc-texto",
        text: "Qualquer ferramenta que rode um comando no Windows (Automation Anywhere, Blue Prism, um .bat no Agendador de Tarefas) pode usar o mesmo script:",
      }),
      blocoCodigo(
        `powershell -NoProfile -ExecutionPolicy Bypass -File ${PASTA_PS1} -Robo ${id} -Status working\npowershell -NoProfile -ExecutionPolicy Bypass -File ${PASTA_PS1} -Robo ${id} -Status success -Quantidade 42\npowershell -NoProfile -ExecutionPolicy Bypass -File ${PASTA_PS1} -Robo ${id} -Status error -Mensagem "Portal fora do ar"`,
      ),
      h("p", {
        class: "muted",
        text: "Se preferir montar a chamada HTTP na própria ferramenta, veja API (HTTP).",
      }),
    ),
  ]);
}

// ---- HTTP API docs ----

function renderDocApi() {
  const origem = location.origin;
  const url = `${origem}/api/eventos`;
  return paginaDoc("API (HTTP)", `${doCliente()} · para qualquer linguagem ou ferramenta`, (id) => [
    h(
      "div",
      { class: "card" },
      h("h2", { text: "Como funciona" }),
      h(
        "p",
        { class: "doc-texto" },
        "O robô faz uma chamada ",
        h("code", { text: "POST" }),
        " quando começa e outra quando termina. São só duas chamadas por execução, e o escritório anima com base nelas:",
      ),
      h(
        "div",
        { class: "doc-fluxo", "aria-label": "Fluxo de uma execução" },
        h("span", { class: "doc-etapa" }, "Robô começa", h("code", { text: "working" })),
        h("span", { class: "doc-seta", "aria-hidden": "true", text: "→" }),
        h("span", { class: "doc-etapa" }, "Robô trabalha", h("small", { text: "nenhuma chamada" })),
        h("span", { class: "doc-seta", "aria-hidden": "true", text: "→" }),
        h("span", { class: "doc-etapa" }, "Robô termina", h("code", { text: "success ou error" })),
      ),
      h("p", {
        class: "muted",
        text: "O token identifica o cliente, então o robô só aparece no escritório deste cliente. O setor e o horário são preenchidos pelo servidor.",
      }),
    ),
    h(
      "div",
      { class: "card" },
      h("h2", { text: "Requisição" }),
      blocoCodigo(`POST ${url}`),
      h("h3", { text: "Cabeçalhos" }),
      tabelaDoc(
        ["Cabeçalho", "Valor"],
        [
          [h("code", { text: "Content-Type" }), h("code", { text: "application/json" })],
          [h("code", { text: "X-Token" }), "o token criado em Tokens de API (começa com crpa_)"],
        ],
      ),
      h("h3", { text: "Corpo (JSON)" }),
      tabelaDoc(
        ["Campo", "Obrigatório", "Descrição"],
        [
          [h("code", { text: "robo_id" }), "sim", `ID do robô cadastrado no painel, ex.: ${id}`],
          [h("code", { text: "status" }), "sim", "working, success, error ou idle (veja abaixo)"],
          [h("code", { text: "mensagem" }), "não", "texto livre que aparece no histórico do robô (até 500 caracteres)"],
          [
            h("code", { text: "quantidade" }),
            "não",
            "itens processados na execução (número inteiro ≥ 0), enviado no success. Usado na economia dos robôs \"por item\"; 0 = não havia nada para processar",
          ],
          [
            h("code", { text: "id_envio" }),
            "não",
            "identificador único deste evento (até 64 caracteres, ex.: um GUID). Se o robô reenviar o evento com o mesmo id_envio (por exemplo, porque a resposta não chegou), o painel grava só uma vez",
          ],
        ],
      ),
      blocoCodigo(JSON.stringify({ robo_id: id, status: "success", mensagem: "120 lançamentos conciliados", quantidade: 120 }, null, 2)),
      h("h3", { text: "Status" }),
      tabelaDoc(["Status", "Quando enviar", "O que acontece no escritório"], STATUS_DOC),
      h("h3", { text: "Respostas" }),
      tabelaDoc(
        ["Código", "Significado", "O que fazer"],
        [
          [h("code", { text: "204" }), "evento aceito", "nada; não há corpo na resposta"],
          [h("code", { text: "401" }), "token ausente, inválido ou revogado", "confira o cabeçalho X-Token ou crie um token novo"],
          [
            h("code", { text: "403" }),
            "bloqueado antes de chegar ao painel (error code: 1010 = User-Agent barrado pelo Cloudflare)",
            "envie um User-Agent próprio, como \"nome-da-ferramenta/1.0\"; não é problema de token",
          ],
          [h("code", { text: "404" }), "robo_id não cadastrado para este cliente", "confira o ID em Robôs"],
          [h("code", { text: "422" }), "status inválido ou JSON malformado", "confira os campos do corpo"],
          [
            h("code", { text: "429" }),
            "limite de eventos excedido (o robô enviou eventos demais em pouco tempo)",
            "espere os segundos do cabeçalho Retry-After antes de enviar de novo e confira se o robô não envia eventos em loop",
          ],
        ],
      ),
    ),
    h(
      "div",
      { class: "card" },
      h("h2", { text: "Exemplos" }),
      h("h3", { text: "curl" }),
      blocoCodigo(
        `# início da execução\ncurl -X POST "${url}" \\\n  -H "Content-Type: application/json" \\\n  -H "X-Token: $PAINEL_ROBOS_TOKEN" \\\n  -d '{"robo_id": "${id}", "status": "working"}'\n\n# fim com sucesso\ncurl -X POST "${url}" \\\n  -H "Content-Type: application/json" \\\n  -H "X-Token: $PAINEL_ROBOS_TOKEN" \\\n  -d '{"robo_id": "${id}", "status": "success", "mensagem": "Execução concluída", "quantidade": 120}'`,
      ),
      h("h3", { text: "PowerShell" }),
      blocoCodigo(
        `$painel = "${url}"\n$cabecalhos = @{ "X-Token" = $env:PAINEL_ROBOS_TOKEN }\n\nfunction Enviar-Evento($status, $mensagem, $quantidade) {\n  $dados = @{ robo_id = "${id}"; status = $status; mensagem = $mensagem }\n  if ($null -ne $quantidade) { $dados.quantidade = $quantidade }\n  $corpo = $dados | ConvertTo-Json\n  try {\n    Invoke-RestMethod -Method Post -Uri $painel -Headers $cabecalhos \`\n      -ContentType "application/json; charset=utf-8" \`\n      -Body ([Text.Encoding]::UTF8.GetBytes($corpo)) -TimeoutSec 3 | Out-Null\n  } catch {\n    Write-Warning "Painel indisponível: $_"   # nunca derruba o robô\n  }\n}\n\nEnviar-Evento "working"\ntry {\n  $itens = Processar-Notas   # ... execução do robô ...\n  Enviar-Evento "success" "Execução concluída" $itens.Count\n} catch {\n  Enviar-Evento "error" $_.Exception.Message\n  throw\n}`,
      ),
      h("h3", { text: "JavaScript (Node.js 18+)" }),
      blocoCodigo(
        `const PAINEL = "${url}";\n\nasync function enviarEvento(status, mensagem, quantidade) {\n  try {\n    const resp = await fetch(PAINEL, {\n      method: "POST",\n      headers: { "Content-Type": "application/json", "X-Token": process.env.PAINEL_ROBOS_TOKEN },\n      body: JSON.stringify({ robo_id: "${id}", status, mensagem, quantidade }),\n      signal: AbortSignal.timeout(3000),\n    });\n    if (!resp.ok) console.warn("Painel recusou o evento:", resp.status);\n  } catch (e) {\n    console.warn("Painel indisponível:", e.message); // nunca derruba o robô\n  }\n}\n\nawait enviarEvento("working");\ntry {\n  const itens = await rodarRobo();\n  await enviarEvento("success", "Execução concluída", itens.length);\n} catch (e) {\n  await enviarEvento("error", e.message);\n  throw e;\n}`,
      ),
      h("h3", { text: "Ferramentas visuais (UiPath, n8n, Power Automate…)" }),
      h("p", {
        class: "doc-texto",
        text: "Use a atividade ou o nó de requisição HTTP da ferramenta (HTTP Request no UiPath e no n8n, HTTP no Power Automate), uma vez no início e outra no fim do fluxo, com esta configuração:",
      }),
      tabelaDoc(
        ["Campo da ferramenta", "Valor"],
        [
          ["Método", h("code", { text: "POST" })],
          ["URL / Endpoint", h("code", { text: url })],
          ["Cabeçalhos", h("span", {}, h("code", { text: "X-Token" }), ": seu token; ", h("code", { text: "Content-Type" }), ": application/json")],
          ["Corpo (JSON)", h("code", { text: `{"robo_id": "${id}", "status": "working"}` })],
          ["Timeout", "3 a 5 segundos"],
        ],
      ),
      h("p", {
        class: "muted",
        text: 'No fim do fluxo, mande "success" (com "quantidade", se o robô conta economia por item). No tratamento de erro (Try Catch no UiPath, Error Trigger no n8n), mande "error" com a mensagem do erro.',
      }),
    ),
    h(
      "div",
      { class: "card" },
      h("h2", { text: "Boas práticas" }),
      h(
        "ul",
        { class: "doc-lista" },
        h("li", {}, "Nunca deixe uma falha do painel derrubar o robô: capture o erro da chamada e siga a execução."),
        h(
          "li",
          {},
          "Robôs que verificam a cada poucos segundos se há trabalho devem chamar a API só quando houver o que processar: verificação vazia não é execução. Assim o escritório não anima à toa e a economia não conta execuções vazias.",
        ),
        h("li", {}, "Use um tempo limite curto (3 segundos) para não atrasar o robô se a rede estiver lenta."),
        h(
          "li",
          {},
          "Envie um cabeçalho User-Agent próprio (por exemplo, \"meu-robo/1.0\"): alguns padrões de bibliotecas, como o do urllib do Python, são bloqueados antes de chegar ao painel (403, error code: 1010).",
        ),
        h(
          "li",
          {},
          "Envie eventos só no início e no fim de cada execução, nunca a cada item: o painel limita os eventos por robô e por cliente (por padrão, 600 por minuto por cliente) e recusa o excesso com ",
          h("code", { text: "429" }),
          ". A quantidade de itens vai no ",
          h("code", { text: "success" }),
          ".",
        ),
        h(
          "li",
          {},
          "Evite agendar todos os robôs exatamente na hora cheia (8:00, 9:00): espalhe os horários por alguns minutos. Muitos robôs começando no mesmo segundo fazem o painel responder mais devagar naquele instante.",
        ),
        h(
          "li",
          {},
          "Se quiser reenviar um success ou error que falhou, mande o mesmo ",
          h("code", { text: "id_envio" }),
          " nas tentativas: assim a execução não é contada duas vezes.",
        ),
        h("li", {}, "Mande ", h("code", { text: "error" }), " com uma mensagem útil, como o motivo da falha, e não só \"erro\"."),
        h("li", {}, "Guarde o token em variável de ambiente ou no cofre de credenciais da ferramenta, nunca no código."),
        h("li", {}, "Use um token por origem (uma equipe, um servidor) para poder revogar um sem afetar os outros."),
      ),
    ),
  ]);
}

function blocoCodigo(texto) {
  return h("div", { class: "codigo" }, h("pre", {}, h("code", { text: texto })), botaoCopiar(texto));
}

function tabelaTokens(tokens) {
  if (!tokens.length) return h("p", { class: "vazio", text: "Nenhum token ativo." });
  return h(
    "table",
    { class: "tabela" },
    h("thead", {}, h("tr", {}, ["Nome", "Início", "Criado em", "Último uso", ""].map((t) => h("th", { text: t })))),
    h(
      "tbody",
      {},
      tokens.map((t) =>
        h(
          "tr",
          {},
          h("td", { text: t.nome }),
          h("td", {}, h("code", { text: `${t.prefixo}…` })),
          h("td", { text: dataHora(t.criado_em) }),
          h("td", { text: t.ultimo_uso_em ? dataHora(t.ultimo_uso_em) : "nunca" }),
          h(
            "td",
            { class: "acoes" },
            h("button", {
              class: "btn-perigo",
              text: "Revogar",
              onclick: async () => {
                if (!(await confirmar("Revogar token", `Revogar o token "${t.nome}"? Os robôs que usam ele deixam de aparecer no painel.`, { botao: "Revogar" }))) return;
                await acao(() => api(`/tokens/${t.id}`, { method: "DELETE" }), "Token revogado.");
                render();
              },
            }),
          ),
        ),
      ),
    ),
  );
}

// ---- Robôs ----

const STATUS_ROBO = {
  idle: "Ocioso",
  working: "Trabalhando",
  waiting: "Aguardando validação",
  success: "Sucesso",
  error: "Erro",
  abandoned: "Não concluída",
};

// AI runs (Claude...): what an unfinished run becomes and its default limit
const TIPOS_IA = [
  { valor: "", nome: "Roda sozinha (padrão)" },
  { valor: "autonoma", nome: "Roda sozinha" },
  { valor: "assistida", nome: "Acompanhada pela pessoa" },
];
const LIMITE_PADRAO_IA = { autonoma: 120, assistida: 480 };

// Robots that sent more events than the limit allows (limites.py) in the last
// day: usually a robot sending events in a loop.
function seloLimite(limite) {
  const texto = `${milhar(limite.recusados)} ${limite.recusados === 1 ? "evento recusado" : "eventos recusados"} por excesso nas últimas 24 h (o último em ${dataHora(limite.ultimo)}). Confira se o robô não está enviando eventos em loop.`;
  return h("span", { class: "selo-limite", title: texto, "aria-label": texto, text: "⚠ Limite" });
}

function avisoLimite(robos) {
  const nomes = robos.map((r) => r.nome).join(", ");
  const um = robos.length === 1;
  return h(
    "div",
    { class: "aviso-limite", role: "status" },
    h("strong", { text: um ? `${nomes} passou do limite de eventos.` : `${robos.length} robôs passaram do limite de eventos: ${nomes}.` }),
    " ",
    um ? "Parte dos eventos dele foi recusada nas últimas 24 h. " : "Parte dos eventos deles foi recusada nas últimas 24 h. ",
    "Isso costuma indicar um envio em loop, como um evento a cada item processado ou uma nova tentativa sem pausa. Envie um evento no início e outro no fim de cada execução (com a quantidade de itens no fim).",
  );
}

function seloStatus(status) {
  const st = STATUS_ROBO[status] ? status : "idle";
  return h("span", { class: `status-selo status-${st}` }, h("span", { class: "status-ponto" }), STATUS_ROBO[st]);
}

// Create (robo undefined) or edit a robot in a modal. Resolves true when saved.
// The looks a robot can have in the office (same keys as the API).
const APARENCIAS = [
  { valor: "abelha", nome: "Abelha" },
  { valor: "classico", nome: "Robô clássico" },
  { valor: "cobra", nome: "Robô-cobra" },
];

// The robot's first sprite frame, drawn pixel-sharp.
function avatarRobo(aparencia, grande = false) {
  const look = APARENCIAS.some((a) => a.valor === aparencia) ? aparencia : "abelha";
  return h("span", { class: `avatar-robo ${look} ${grande ? "grande" : ""}`, "aria-hidden": "true" });
}

// Two cards to pick from (radio buttons underneath, so arrows and Tab work).
function seletorAparencia(atual) {
  let valor = atual || "abelha";
  const grupo = h(
    "div",
    { class: "seletor-aparencia", role: "radiogroup", "aria-label": "Aparência" },
    APARENCIAS.map((a) =>
      h(
        "label",
        { class: "opcao-aparencia" },
        h("input", { type: "radio", name: "aparencia", value: a.valor, checked: a.valor === valor, onchange: () => (valor = a.valor) }),
        avatarRobo(a.valor, true),
        h("span", { text: a.nome }),
      ),
    ),
  );
  return { el: grupo, valor: () => valor };
}

function modalRobo(setores, robo) {
  const novo = !robo;
  return abrirModal(novo ? "Novo robô" : "Editar robô", (fechar) => {
    const nome = h("input", { type: "text", placeholder: "ex: Robô Contratos", maxlength: 120, required: true, value: robo?.nome || "" });
    const NOVO_SETOR = "\u0000novo";
    const setor = h(
      "select",
      {},
      setores.map((s) => h("option", { value: s, text: s, selected: s === robo?.setor })),
      novo && h("option", { value: NOVO_SETOR, text: "+ Criar novo setor…", selected: !setores.length }),
    );
    const nomeSetor = h("input", { type: "text", maxlength: 80, placeholder: "Nome do novo setor, ex.: Financeiro", "aria-label": "Nome do novo setor" });
    const mostrarNovoSetor = () => {
      const criando = setor.value === NOVO_SETOR;
      nomeSetor.hidden = !criando;
      nomeSetor.required = criando;
    };
    setor.addEventListener("change", () => {
      mostrarNovoSetor();
      if (!nomeSetor.hidden) nomeSetor.focus();
    });
    mostrarNovoSetor();
    const id = h("input", {
      type: "text",
      placeholder: "gerado a partir do nome",
      maxlength: 60,
      spellcheck: "false",
      class: "mono",
      value: robo?.id || "",
      disabled: !novo,
    });
    if (novo) {
      let timer;
      nome.addEventListener("input", () => {
        clearTimeout(timer);
        const v = nome.value.trim();
        if (!v) return (id.placeholder = "gerado a partir do nome");
        timer = setTimeout(async () => {
          try {
            id.placeholder = (await api(`/robos/sugerir-id?nome=${encodeURIComponent(v)}`)).id;
          } catch {}
        }, 250);
      });
    }
    const aparencia = seletorAparencia(robo?.aparencia);
    const descricao = h("textarea", {
      rows: 2,
      maxlength: 300,
      placeholder: "ex.: Confere as notas fiscais do dia no portal da prefeitura",
    });
    descricao.value = robo?.descricao || ""; // a textarea's text isn't an attribute
    const tipoIa = h(
      "select",
      { "aria-label": "Tipo de execução por IA" },
      TIPOS_IA.map((t) => h("option", { value: t.valor, text: t.nome, selected: (robo?.tipo_ia || "") === t.valor })),
    );
    const limite = h("input", {
      type: "number",
      min: 0,
      max: 10080,
      step: 1,
      inputmode: "numeric",
      value: robo?.tempo_limite_min ?? "",
    });
    const dicaLimite = () => {
      const padrao = LIMITE_PADRAO_IA[tipoIa.value || "autonoma"];
      limite.placeholder = `padrão: ${padrao} min`;
    };
    tipoIa.addEventListener("change", dicaLimite);
    dicaLimite();
    const camposIa = () => ({
      descricao: descricao.value.trim() || null,
      tipo_ia: tipoIa.value || null,
      tempo_limite_min: limite.value === "" ? null : Number(limite.value),
    });
    const salvar = h("button", { class: "btn-primary", type: "submit", text: novo ? "Adicionar robô" : "Salvar" });
    return h(
      "form",
      {
        class: "coluna-form",
        onsubmit: async (e) => {
          e.preventDefault();
          salvar.disabled = true;
          try {
            if (novo) {
              const criando = setor.value === NOVO_SETOR;
              const corpo = {
                nome: nome.value.trim(),
                setor: criando ? nomeSetor.value.trim() : setor.value,
                aparencia: aparencia.valor(),
                criar_setor: criando,
                ...camposIa(),
              };
              if (id.value.trim()) corpo.id = id.value.trim();
              const r = await acao(() => api("/robos", { method: "POST", body: corpo }));
              toast(`Robô cadastrado com o ID ${r.id}.`);
            } else {
              await acao(
                () => api(`/robos/${encodeURIComponent(robo.id)}`, {
                    method: "PUT",
                    body: { nome: nome.value.trim(), setor: setor.value, aparencia: aparencia.valor(), ...camposIa() },
                  }),
                "Robô atualizado.",
              );
            }
            fechar(true);
          } catch {
            salvar.disabled = false;
          }
        },
      },
      campo("Nome", nome),
      campo(
        "Setor",
        h("div", { class: "campo-setor" }, setor, nomeSetor),
        novo ? "Escolha um setor ou crie um novo. Cada setor é uma sala no escritório." : "Os setores ficam no menu Setores.",
      ),
      campo("O que o robô faz", descricao, "Uma frase. Uma IA conectada (Claude...) usa esta descrição para reconhecer as tarefas deste robô."),
      campo("Aparência no escritório", aparencia.el),
      campo("ID na API", id, novo ? "Opcional. Depois de criado, o ID não muda." : "O ID não muda: é o que o robô usa para se identificar."),
      me.conector_ia &&
        h(
          "fieldset",
          { class: "campo-ia" },
          h("legend", { text: "Quando uma IA (Claude...) executa" }),
          campo("Como a tarefa roda", tipoIa, "Acompanhada: a pessoa valida o resultado; se ela sair sem concluir, a execução fica \"não concluída\" (sem fumaça)."),
          campo("Tempo limite (minutos)", limite, "Execução sem aviso de fim depois disso é encerrada. Em branco usa o padrão; 0 nunca encerra."),
        ),
      rodapeModal(h("button", { class: "btn-sec", type: "button", text: "Cancelar", onclick: () => fechar(false) }), salvar),
    );
  }, { largura: 460 }).then((r) => r === true);
}

async function simularExecucao(r) {
  const url = `/robos/${encodeURIComponent(r.id)}/teste`;
  try {
    await api(url, { method: "POST", body: { status: "working" } });
    toast(`${r.nome} está indo para a mesa (teste)…`);
    await new Promise((ok) => setTimeout(ok, 4000));
    await api(url, { method: "POST", body: { status: "success" } });
    toast(`Execução de teste de ${r.nome} concluída.`);
  } catch (e) {
    toast(e.message, true);
  }
}

// ---- Setores ----

// Asks for a sector name (new or renamed). Resolves the name or null.
function pedirNomeSetor(titulo, atual = "") {
  return abrirModal(titulo, (fechar) => {
    const nome = h("input", { type: "text", maxlength: 80, required: true, value: atual, placeholder: "ex.: Financeiro" });
    return h(
      "form",
      {
        onsubmit: (e) => {
          e.preventDefault();
          fechar(nome.value.trim());
        },
      },
      campo("Nome do setor", nome, atual ? "A sala continua no mesmo lugar do escritório, com o nome novo." : "Vira uma sala no escritório."),
      rodapeModal(
        h("button", { class: "btn-sec", type: "button", text: "Cancelar", onclick: () => fechar(null) }),
        h("button", { class: "btn-primary", type: "submit", text: atual ? "Renomear" : "Criar setor" }),
      ),
    );
  }).then((r) => r || null);
}

async function renderSetores() {
  const setores = await api("/setores/resumo");
  const novoSetor = async () => {
    const nome = await pedirNomeSetor("Novo setor");
    if (!nome) return;
    await acao(() => api("/setores", { method: "POST", body: { nome } }), `Setor ${nome} criado.`);
    render();
  };
  const wrap = h("div");
  wrap.append(
    cabecalho(
      "Setores",
      `${doCliente()} · cada setor é uma sala no escritório`,
      setores.length > 0 && h("button", { class: "btn-primary btn-icone", type: "button", onclick: novoSetor }, h("span", { text: "+", "aria-hidden": "true" }), "Novo setor"),
    ),
  );
  if (!setores.length) {
    wrap.append(
      h(
        "div",
        { class: "card estado-vazio" },
        h("div", { class: "estado-vazio-icone" }, icone("setores")),
        h("h2", { text: "Nenhum setor ainda" }),
        h("p", { class: "estado-vazio-texto", text: "Crie os setores da empresa (Financeiro, RH, Comercial...). Cada um vira uma sala no escritório, onde os robôs dele trabalham." }),
        h("button", { class: "btn-primary", type: "button", text: "Criar primeiro setor", onclick: novoSetor }),
      ),
    );
    return wrap;
  }
  const linhas = setores.map((s) =>
    h(
      "tr",
      {},
      h("td", { text: s.nome }),
      h("td", { class: "num", text: String(s.robos) }),
      h(
        "td",
        { class: "acoes" },
        menuAcoes(`Ações de ${s.nome}`, [
          {
            texto: "Renomear",
            acao: async () => {
              const nome = await pedirNomeSetor("Renomear setor", s.nome);
              if (!nome || nome === s.nome) return;
              await acao(() => api(`/setores/${encodeURIComponent(s.nome)}`, { method: "PUT", body: { nome } }), "Setor renomeado.");
              render();
            },
          },
          "sep",
          {
            texto: "Excluir",
            perigo: true,
            acao: async () => {
              const texto = s.robos
                ? `Excluir ${s.nome} também apaga ${s.robos === 1 ? "1 robô" : `${s.robos} robôs`} e o histórico ${s.robos === 1 ? "dele" : "deles"}. Isso não pode ser desfeito.`
                : `Excluir o setor ${s.nome}? A sala sai do escritório.`;
              if (!(await confirmar("Excluir setor", texto))) return;
              await acao(() => api(`/setores/${encodeURIComponent(s.nome)}`, { method: "DELETE" }), "Setor excluído.");
              render();
            },
          },
        ]),
      ),
    ),
  );
  wrap.append(
    h(
      "div",
      { class: "card" },
      h("h2", { text: `Setores (${setores.length})` }),
      h(
        "div",
        { class: "tabela-rolagem" },
        h(
          "table",
          { class: "tabela" },
          h("thead", {}, h("tr", {}, h("th", { text: "Nome" }), h("th", { class: "num", text: "Robôs" }), h("th", {}))),
          h("tbody", {}, linhas),
        ),
      ),
    ),
  );
  return wrap;
}

async function renderRobos() {
  let [robos, setores, uso] = await Promise.all([api("/robos"), api("/setores"), api("/plano")]);
  const wrap = h("div");
  const semVaga = !uso.pode_cadastrar;
  const motivoSemVaga = `Sua conta permite até ${textoRobos(uso.limite_robos ?? 0)} (limite de uso justo). Exclua um robô que não usa mais ou fale com a Colmeia RPA para ampliar o limite.`;

  const novoRobo = async () => {
    if (semVaga) return toast(motivoSemVaga, true);
    if (await modalRobo(setores)) render();
  };
  wrap.append(
    cabecalho(
      "Robôs",
      `${doCliente()} · o ID é o que o robô usa na API`,
      robos.length > 0 &&
        h(
          "button",
          { class: "btn-primary btn-icone", type: "button", onclick: novoRobo, disabled: semVaga, title: semVaga ? motivoSemVaga : "" },
          h("span", { text: "+", "aria-hidden": "true" }),
          "Novo robô",
        ),
    ),
  );
  if (uso.plano) {
    wrap.append(
      h(
        "div",
        { class: semVaga ? "plano-uso plano-uso-cheio" : "plano-uso" },
        h("span", { text: `Uso justo · ${milhar(uso.robos)} de ${textoRobos(uso.limite_robos)}` }),
        h("span", { class: "plano-uso-barra", "aria-hidden": "true" }, h("b", { style: `width:${Math.min(100, (uso.robos / uso.limite_robos) * 100)}%` })),
        semVaga && h("small", { text: motivoSemVaga }),
      ),
    );
  }

  if (!robos.length) {
    wrap.append(
      h(
        "div",
        { class: "card estado-vazio" },
        h("div", { class: "estado-vazio-icone" }, icone("robo")),
        h("h2", { text: "Cadastre seu primeiro robô" }),
        h("p", {
          class: "estado-vazio-texto",
          text: "Cada robô trabalha em um setor da empresa (Financeiro, RH...), que vira uma sala no escritório. Você escolhe ou cria o setor no próprio cadastro.",
        }),
        h("button", { class: "btn-primary", type: "button", text: "Cadastrar primeiro robô", onclick: novoRobo }),
      ),
    );
    return wrap;
  }

  const acimaDoLimite = robos.filter((r) => r.limite);
  if (acimaDoLimite.length) wrap.append(avisoLimite(acimaDoLimite));

  // filters
  const busca = h("input", { type: "search", placeholder: "Buscar por nome ou ID", "aria-label": "Buscar robô" });
  const filtroSetor = h(
    "select",
    { "aria-label": "Filtrar por setor" },
    h("option", { value: "", text: "Todos os setores" }),
    setores.map((s) => h("option", { value: s, text: s })),
  );
  const resumo = h("div", { class: "robos-resumo", role: "status" });
  const corpo = h("tbody");
  const titulo = h("h2");

  const linha = (r) =>
    h(
      "tr",
      {},
      h(
        "td",
        {},
        h(
          "div",
          { class: "robo-celula" },
          avatarRobo(r.aparencia),
          h(
            "div",
            {},
            h(
              "div",
              { class: "robo-nome" },
              r.nome,
              r.origem === "ia" && h("span", { class: "tag tag-ia", title: "Cadastrado por uma IA (Claude...) pelo conector", text: "IA" }),
              r.origem === "exemplo" && h("span", { class: "tag", title: "Robô simulado para mostrar o escritório. Sai sozinho quando o seu primeiro robô mandar um aviso e não conta no plano.", text: "exemplo" }),
            ),
            h("div", { class: "robo-sub" }, h("code", { text: r.id }), botaoCopiar(r.id)),
          ),
        ),
      ),
      h("td", { class: "col-setor", text: r.setor }),
      h("td", {}, h("div", { class: "status-celula" }, seloStatus(r.status), r.limite && seloLimite(r.limite))),
      h("td", { class: "muted col-quando", title: dataHora(r.status_em), text: tempoRelativo(r.status_em) }),
      h(
        "td",
        { class: "num col-hoje" },
        r.hoje.sucessos || r.hoje.erros
          ? h(
              "span",
              { class: "hoje", title: `${milhar(r.hoje.sucessos)} com sucesso e ${milhar(r.hoje.erros)} com erro hoje` },
              h("span", { class: "hoje-ok", text: `✓ ${milhar(r.hoje.sucessos)}` }),
              r.hoje.erros > 0 && h("span", { class: "hoje-erro", text: `✕ ${milhar(r.hoje.erros)}` }),
            )
          : h("span", { class: "muted", text: "—" }),
      ),
      h(
        "td",
        { class: "acoes" },
        menuAcoes(`Ações de ${r.nome}`, [
          { texto: "Ver no escritório", href: `/?robo=${encodeURIComponent(r.id)}` },
          { texto: "Editar", acao: async () => (await modalRobo(setores, r)) && render() },
          { texto: "Simular execução", acao: () => simularExecucao(r) },
          { texto: "Baixar skill do Claude", href: `/api/robos/${encodeURIComponent(r.id)}/skill-claude.zip`, download: "" },
          { texto: "Copiar ID", acao: () => copiarTexto(r.id).then(() => toast(`ID ${r.id} copiado.`)) },
          "sep",
          {
            texto: "Excluir robô",
            perigo: true,
            acao: async () => {
              if (!(await confirmar("Excluir robô", `Excluir "${r.nome}" e todo o histórico dele? Os números de economia dele também somem.`))) return;
              await acao(() => api(`/robos/${encodeURIComponent(r.id)}`, { method: "DELETE" }), "Robô excluído.");
              render();
            },
          },
        ]),
      ),
    );

  const desenhar = () => {
    const termo = busca.value.trim().toLowerCase();
    const visiveis = robos.filter(
      (r) => (!filtroSetor.value || r.setor === filtroSetor.value) && (!termo || r.nome.toLowerCase().includes(termo) || r.id.includes(termo)),
    );
    titulo.textContent = visiveis.length === robos.length ? `Robôs cadastrados (${robos.length})` : `Robôs (${visiveis.length} de ${robos.length})`;
    corpo.replaceChildren(
      ...(visiveis.length
        ? visiveis.map(linha)
        : [h("tr", {}, h("td", { colspan: 6, class: "vazio", text: "Nenhum robô com esse filtro." }))]),
    );
    const conta = (st) => robos.filter((r) => r.status === st).length;
    const sucessos = robos.reduce((t, r) => t + r.hoje.sucessos, 0);
    const erros = robos.reduce((t, r) => t + r.hoje.erros, 0);
    resumo.replaceChildren(
      h("span", { class: "resumo-item" }, seloStatus("working"), h("strong", { text: conta("working") })),
      h("span", { class: "resumo-item" }, seloStatus("error"), h("strong", { text: conta("error") })),
      h("span", { class: "resumo-item muted", text: `Hoje: ${milhar(sucessos)} execuções com sucesso, ${milhar(erros)} com erro` }),
    );
  };
  busca.addEventListener("input", desenhar);
  filtroSetor.addEventListener("change", desenhar);
  desenhar();

  wrap.append(
    h(
      "div",
      { class: "card" },
      h("div", { class: "card-topo" }, titulo, resumo),
      h("div", { class: "filtros" }, busca, filtroSetor),
      h(
        "div",
        { class: "tabela-rolagem" },
        h(
          "table",
          { class: "tabela tabela-robos" },
          h(
            "thead",
            {},
            h(
              "tr",
              {},
              h("th", { text: "Robô" }),
              h("th", { class: "col-setor", text: "Setor" }),
              h("th", { text: "Status" }),
              h("th", { class: "col-quando", text: "Última atividade" }),
              h("th", { class: "num col-hoje", text: "Hoje" }),
              h("th", { "aria-label": "Ações" }),
            ),
          ),
          corpo,
        ),
      ),
    ),
  );

  // keep status and counts fresh while this page is open
  const timer = setInterval(async () => {
    if (!wrap.isConnected) return clearInterval(timer);
    if (document.hidden || document.querySelector(".menu-acoes, dialog[open]")) return;
    try {
      robos = await api("/robos");
      desenhar();
    } catch {}
  }, 15000);
  return wrap;
}

// ---- Usuários ----

async function renderUsuarios() {
  const usuarios = await api("/usuarios");
  const wrap = h("div");
  wrap.append(cabecalho("Usuários", `${doCliente()} · quem pode acessar o escritório deste cliente`));

  const nome = h("input", { type: "text", maxlength: 120 });
  const email = h("input", { type: "email", maxlength: 200 });
  const perfil = h("select", {}, Object.entries(PERFIS_CLIENTE).map(([k, v]) => h("option", { value: k, text: v })));
  perfil.value = "visualizador";
  const senha = h("input", { type: "text", minlength: 8, autocomplete: "off" });

  const form = h(
    "form",
    {
      class: "linha-form",
      onsubmit: async (e) => {
        e.preventDefault();
        const r = await acao(
          () => api("/usuarios", { method: "POST", body: { nome: nome.value, email: email.value, perfil: perfil.value, senha: senha.value } }),
          "Usuário criado. Envie o e-mail e a senha inicial para a pessoa.",
        );
        comAvisoDeSenha("Usuário criado.", r);
        render();
      },
    },
    campo("Nome", nome),
    campo("E-mail", email),
    campo("Perfil", perfil),
    campo("Senha inicial", senha),
    h("button", { class: "btn-primary", type: "submit", text: "Criar usuário" }),
  );

  const tabela = usuarios.length
    ? h(
        "table",
        { class: "tabela" },
        h("thead", {}, h("tr", {}, ["Nome", "E-mail", "Perfil", ""].map((t) => h("th", { text: t })))),
        h(
          "tbody",
          {},
          usuarios.map((u) => {
            const eu = u.id === me.usuario.id;
            const sel = h(
              "select",
              {
                disabled: eu,
                onchange: async () => {
                  await acao(() => api(`/usuarios/${u.id}`, { method: "PUT", body: { perfil: sel.value } }), "Perfil alterado.");
                },
              },
              Object.entries(PERFIS_CLIENTE).map(([k, v]) => h("option", { value: k, text: v, selected: k === u.perfil })),
            );
            return h(
              "tr",
              {},
              h("td", {}, u.nome, eu && h("span", { class: "tag", text: "você" })),
              h("td", {}, u.email, tagEmailPendente(u)),
              h("td", {}, sel),
              h(
                "td",
                { class: "acoes" },
                h("button", {
                  class: "btn-sec",
                  text: "Redefinir senha",
                  onclick: async () => {
                    const nova = await pedirNovaSenha(u.nome, u.email);
                    if (!nova) return;
                    const r = await acao(() => api(`/usuarios/${u.id}`, { method: "PUT", body: { senha: nova } }), "Senha redefinida.");
                    comAvisoDeSenha("Senha redefinida.", r);
                  },
                }),
                !eu &&
                  h("button", {
                    class: "btn-perigo",
                    text: "Excluir",
                    onclick: async () => {
                      if (!(await confirmar("Excluir usuário", `Excluir o usuário ${u.nome}? Ele perde o acesso na hora.`))) return;
                      await acao(() => api(`/usuarios/${u.id}`, { method: "DELETE" }), "Usuário excluído.");
                      render();
                    },
                  }),
              ),
            );
          }),
        ),
      )
    : h("p", { class: "vazio", text: "Nenhum usuário deste cliente ainda." });

  wrap.append(
    h(
      "div",
      { class: "card" },
      h("h2", { text: "Novo usuário" }),
      h("p", { class: "muted", text: "Administrador: cadastra setores, robôs, tokens e usuários. Visualizador: só assiste." }),
      form,
    ),
    h("div", { class: "card" }, h("h2", { text: `Usuários (${usuarios.length})` }), tabela),
  );
  // under the whole row, so the fields stay aligned
  medidorDeSenha(senha, { email: () => email.value.trim(), depois: form });
  return wrap;
}

// ---- Clientes (Colmeia RPA) ----

function enderecoCompleto(c) {
  const porta = location.port ? `:${location.port}` : "";
  return `${location.protocol}//${c.endereco}${porta}`;
}

function lerArquivo(file) {
  return new Promise((resolve, reject) => {
    const r = new FileReader();
    r.onload = () => resolve(r.result);
    r.onerror = () => reject(new Error("Não foi possível ler o arquivo."));
    r.readAsDataURL(file);
  });
}

async function renderClientes() {
  const [clientes, planos] = await Promise.all([api("/admin/clientes"), api("/admin/planos")]);
  const wrap = h("div");
  wrap.append(cabecalho("Clientes", "Cada cliente tem seu endereço, sua marca e só vê os próprios robôs"));

  const nome = h("input", { type: "text", maxlength: 120, placeholder: "ex: Empresa Demo" });
  const slug = h("input", { type: "text", maxlength: 40, placeholder: "ex: demo", class: "mono", spellcheck: "false" });
  const cor = h("input", { type: "color", value: "#e5a82e" });
  let slugEditado = false;
  slug.addEventListener("input", () => (slugEditado = true));
  nome.addEventListener("input", () => {
    if (slugEditado) return;
    slug.value = nome.value
      .normalize("NFD")
      .replace(/[̀-ͯ]/g, "")
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, "-")
      .replace(/^-+|-+$/g, "")
      .slice(0, 40);
  });

  const form = h(
    "form",
    {
      class: "form-novo-cliente",
      onsubmit: async (e) => {
        e.preventDefault();
        const c = await acao(
          () => api("/admin/clientes", { method: "POST", body: { nome: nome.value, slug: slug.value, cor: cor.value } }),
          "Cliente criado.",
        );
        // start looking at the new client right away
        if (me.pode_trocar_cliente) await api("/auth/cliente-ativo", { method: "POST", body: { cliente_id: c.id } });
        await recarregarSessao();
        render();
      },
    },
    campo("Nome", nome),
    campo("Endereço", slug, "vira <endereço>.seu-dominio"),
    campo("Cor", cor),
    // an empty label row keeps the button on the same line as the fields
    h("div", { class: "campo" }, h("span", { "aria-hidden": "true", text: "\u00a0" }), h("button", { class: "btn-primary", type: "submit", text: "Criar cliente" })),
  );

  wrap.append(h("div", { class: "card" }, h("h2", { text: "Novo cliente" }), form));
  wrap.append(filtroNiveis(clientes, planos));
  return wrap;
}

// Clientes: self sign-ups by priority (cadastro.py). The server already
// sends level 1 first; the buttons only narrow the list.
const FILTROS_NIVEL = [
  { chave: "todos", nome: "Todos", passa: () => true },
  { chave: "1", nome: "🔥 Quer conversar", passa: (n) => n === 1 },
  { chave: "2", nome: "Empresa", passa: (n) => n === 2 },
  { chave: "3", nome: "Dev/consultor", passa: (n) => n === 3 },
  { chave: "4", nome: "Pessoal/estudo", passa: (n) => n === 4 },
  { chave: "sem", nome: "Sem nível", passa: (n) => n == null },
];
let filtroNivel = "todos";

function filtroNiveis(clientes, planos) {
  const nivelDe = (c) => c.cadastro?.nivel ?? null;
  const lista = h("div", { "aria-live": "polite" });
  const mostrar = () => {
    const filtro = FILTROS_NIVEL.find((f) => f.chave === filtroNivel) || FILTROS_NIVEL[0];
    const visiveis = clientes.filter((c) => filtro.passa(nivelDe(c)));
    lista.replaceChildren(
      ...(visiveis.length ? visiveis.map((c) => cartaoCliente(c, planos)) : [h("p", { class: "muted", text: "Nenhum cliente neste nível." })]),
    );
  };
  const botoes = FILTROS_NIVEL.map((f) =>
    h("button", {
      type: "button",
      class: "periodo-btn",
      "aria-pressed": String(f.chave === filtroNivel),
      text: `${f.nome} (${clientes.filter((c) => f.passa(nivelDe(c))).length})`,
      onclick: () => {
        filtroNivel = f.chave;
        botoes.forEach((b, i) => b.setAttribute("aria-pressed", String(FILTROS_NIVEL[i].chave === filtroNivel)));
        mostrar();
      },
    }),
  );
  mostrar();
  return h("div", {}, h("div", { class: "periodos", role: "group", "aria-label": "Filtrar por nível" }, botoes), lista);
}

// The sign-up's level, tag and, for level 1, who to talk to
function infoCadastro(cad) {
  if (!cad) return null;
  const selos = h(
    "div",
    { class: "cadastro-selos" },
    cad.nivel != null && h("span", { class: `selo-nivel nivel-${cad.nivel}`, text: cad.nivel === 1 ? `🔥 ${cad.nivel_nome}` : cad.nivel_nome }),
    cad.email_corporativo && h("span", { class: "tag", text: "e-mail corporativo" }),
    cad.cadastrado_em && h("span", { class: "muted", text: `cadastro ${tempoRelativo(cad.cadastrado_em)}` }),
  );
  const contato = cad.contato;
  if (!contato) return selos;
  const zap = contato.whatsapp && contato.whatsapp.replace(/\D/g, "");
  return h(
    "div",
    {},
    selos,
    h(
      "div",
      { class: "cadastro-contato" },
      h("strong", { text: contato.nome }),
      " · ",
      h("a", { href: `mailto:${contato.email}`, text: contato.email }),
      " ",
      botaoCopiar(contato.email),
      zap && [" · ", h("a", { href: `https://wa.me/${zap}`, target: "_blank", rel: "noopener", text: `WhatsApp ${formatarWhatsapp(contato.whatsapp)}` })],
      h("span", { class: "muted", text: ` · aceitou o contato em ${dataHora(contato.aceito_em)}` }),
    ),
  );
}

// Logos are raster only: SVG can carry scripts.
const TIPOS_LOGO = ["image/png", "image/jpeg", "image/webp"];
const TEXTO_ZONA_LOGO = "Arraste o logo aqui ou clique para escolher";

// Deletes a company for good (api_admin.excluir_cliente): the button only
// works once its address is typed, and the server checks it again.
async function excluirEmpresa(c) {
  let resumo;
  try {
    resumo = await api(`/admin/clientes/${c.id}/exclusao`);
  } catch (e) {
    return toast(e.message, true);
  }
  const ok = await abrirModal("Excluir empresa", (fechar) => {
    const confirmacao = h("input", { type: "text", autocomplete: "off", autocapitalize: "none", spellcheck: "false", placeholder: resumo.slug });
    const botao = h("button", { class: "btn-perigo-cheio", type: "submit", text: "Excluir empresa", disabled: true });
    const confere = () => confirmacao.value.trim().toLowerCase() === resumo.slug;
    confirmacao.addEventListener("input", () => (botao.disabled = !confere()));
    const qtd = (n, um, varios) => `${milhar(n)} ${n === 1 ? um : varios}`;
    return h(
      "form",
      {
        onsubmit: async (e) => {
          e.preventDefault();
          if (!confere()) return;
          botao.disabled = true;
          try {
            await api(`/admin/clientes/${c.id}`, { method: "DELETE", body: { confirmacao: confirmacao.value } });
            fechar(true);
          } catch (err) {
            toast(err.message, true);
            botao.disabled = false;
          }
        },
      },
      h("p", { class: "modal-texto" }, "Isso apaga para sempre a empresa ", h("strong", { text: c.nome }), " e tudo o que é dela:"),
      h(
        "ul",
        { class: "modal-lista" },
        h("li", { text: qtd(resumo.usuarios, "usuário", "usuários") + (resumo.usuarios === 1 ? " (perde o acesso na hora)" : " (perdem o acesso na hora)") }),
        h("li", { text: qtd(resumo.robos, "robô", "robôs") + " (os tokens dos robôs param de ser aceitos na hora)" }),
        h("li", { text: qtd(resumo.eventos, "evento", "eventos") + " e todo o histórico de economia" }),
        h("li", { text: "setores, TVs conectadas e conexões com IA" }),
      ),
      h("p", { class: "modal-texto", text: "Não dá para desfazer." }),
      // a sentence, not the uppercase field label: the address must be typed as shown
      h("p", { class: "modal-texto" }, "Para confirmar, digite o endereço da empresa: ", h("code", { text: resumo.slug })),
      h("label", { class: "campo" }, confirmacao),
      rodapeModal(h("button", { class: "btn-sec", type: "button", text: "Cancelar", autofocus: true, onclick: () => fechar(false) }), botao),
    );
  });
  if (ok !== true) return;
  toast(`Empresa ${c.nome} excluída.`);
  if (me.cliente && me.cliente.id === c.id) await recarregarSessao();
  render();
}

function cartaoCliente(c, planos) {
  const nome = h("input", { type: "text", value: c.nome, maxlength: 120 });
  const cor = h("input", { type: "color", value: c.cor });
  const retencao = h("input", { type: "number", min: 1, max: 3650, value: c.retencao_dias });
  const limite = h("input", {
    type: "number",
    min: 60,
    max: 60000,
    step: 60,
    value: c.limite_eventos_min ?? "",
    placeholder: `${milhar(c.limite_padrao_min)} (padrão)`,
  });
  const arquivo = h("input", { type: "file", accept: TIPOS_LOGO.join(",") });
  // inactive plans only show up for the client already on one
  const plano = h(
    "select",
    {},
    h("option", { value: "", text: "Sem plano (sem limite)" }),
    planos
      .filter((p) => p.ativo || p.id === c.plano_id)
      .map((p) =>
        h("option", { value: p.id, selected: p.id === c.plano_id, text: `${p.nome} · até ${textoRobos(p.limite_robos)}${p.ativo ? "" : " (desativado)"}` }),
      ),
  );
  const adicionais = h("input", { type: "number", min: 0, max: 10000, value: c.uso_plano.robos_adicionais || "", placeholder: "0" });

  const logo = c.logo_url
    ? h("img", { class: "cliente-logo", src: c.logo_url, alt: c.nome })
    : h("span", { class: "brand-badge", style: `background:${c.cor};color:${textColorOn(c.cor)}`, text: c.nome.charAt(0).toUpperCase() });

  const salvar = async () => {
    await acao(
      () =>
        api(`/admin/clientes/${c.id}`, {
          method: "PUT",
          body: {
            nome: nome.value,
            cor: cor.value,
            retencao_dias: Number(retencao.value),
            limite_eventos_min: limite.value === "" ? null : Number(limite.value),
            plano_id: plano.value === "" ? null : Number(plano.value),
            robos_adicionais: adicionais.value === "" ? 0 : Number(adicionais.value),
          },
        }),
      "Cliente atualizado.",
    );
    await recarregarSessao();
    render();
  };

  const enviarLogo = async (f) => {
    if (!f) return;
    if (!TIPOS_LOGO.includes(f.type)) return toast("Use uma imagem PNG, JPG ou WEBP.", true);
    if (f.size > 512 * 1024) return toast("A imagem deve ter no máximo 512 KB.", true);
    zona.classList.add("enviando");
    textoZona.textContent = "Enviando…";
    try {
      const dataUrl = await lerArquivo(f);
      await acao(() => api(`/admin/clientes/${c.id}/logo`, { method: "PUT", body: { data_url: dataUrl } }), "Logo atualizado.");
    } catch {
      zona.classList.remove("enviando");
      textoZona.textContent = TEXTO_ZONA_LOGO;
      return;
    }
    await recarregarSessao();
    render();
  };
  arquivo.addEventListener("change", () => enviarLogo(arquivo.files[0]));

  // dashed drop area: drag an image onto it, or click to pick one
  const textoZona = h("strong", { text: TEXTO_ZONA_LOGO });
  const zona = h(
    "label",
    {
      class: "zona-upload",
      ondragenter: (e) => {
        e.preventDefault();
        zona.classList.add("arrastando");
      },
      ondragover: (e) => {
        e.preventDefault();
        e.dataTransfer.dropEffect = "copy";
      },
      ondragleave: (e) => {
        if (!zona.contains(e.relatedTarget)) zona.classList.remove("arrastando");
      },
      ondrop: (e) => {
        e.preventDefault();
        zona.classList.remove("arrastando");
        enviarLogo(e.dataTransfer.files[0]);
      },
    },
    arquivo,
    c.logo_url ? h("img", { class: "zona-upload-previa", src: c.logo_url, alt: "" }) : h("span", { class: "zona-upload-icone", "aria-hidden": "true", text: "⇪" }),
    h(
      "span",
      { class: "zona-upload-texto" },
      textoZona,
      h("small", { text: c.logo_url ? "Para trocar o logo atual · PNG, JPG ou WEBP, até 512 KB" : "PNG, JPG ou WEBP, até 512 KB" }),
    ),
  );

  const url = enderecoCompleto(c);
  return h(
    "div",
    { class: "card cliente-card" },
    h(
      "div",
      { class: "cliente-topo" },
      logo,
      h(
        "div",
        { class: "cliente-info" },
        h("h2", { text: c.nome }),
        infoCadastro(c.cadastro),
        h("div", { class: "muted" }, h("a", { href: url, target: "_blank", rel: "noopener", text: url }), " ", botaoCopiar(url)),
        h("div", {
          class: "muted",
          text: `${c.robos} robôs · ${c.usuarios} usuários · histórico de ${c.retencao_dias} dias · até ${milhar(c.limite_eventos_min ?? c.limite_padrao_min)} eventos por minuto`,
        }),
        h("div", { class: "muted", text: descreverUsoPlano(c.uso_plano) }),
        c.uso_plano.limite_robos != null &&
          c.uso_plano.robos > c.uso_plano.limite_robos &&
          h("div", {
            class: "aviso",
            text: `⚠ ${textoRobos(c.uso_plano.robos)} cadastrados, acima do limite de ${milhar(c.uso_plano.limite_robos)}. Os robôs continuam funcionando, mas o cliente não cadastra novos.`,
          }),
        c.eventos_recusados_24h > 0 &&
          h("div", {
            class: "aviso",
            text: `⚠ ${milhar(c.eventos_recusados_24h)} ${c.eventos_recusados_24h === 1 ? "evento recusado" : "eventos recusados"} por excesso nas últimas 24 h. Veja os robôs marcados na página Robôs deste cliente.`,
          }),
      ),
      me.pode_trocar_cliente &&
        h("button", {
          class: "btn-sec",
          text: me.cliente && me.cliente.id === c.id ? "Selecionado" : "Gerenciar",
          disabled: me.cliente && me.cliente.id === c.id,
          onclick: async () => {
            await api("/auth/cliente-ativo", { method: "POST", body: { cliente_id: c.id } });
            await recarregarSessao();
            location.hash = "#robos";
            render();
          },
        }),
      menuAcoes(`Ações de ${c.nome}`, [{ texto: "Excluir empresa", perigo: true, acao: () => excluirEmpresa(c) }]),
    ),
    h(
      "div",
      { class: "linha-form" },
      campo("Nome", nome),
      campo("Cor", cor),
      campo("Histórico (dias)", retencao),
      campo("Eventos por minuto", limite),
      campo("Plano", plano),
      campo("Robôs adicionais", adicionais),
      h("button", { class: "btn-primary", type: "button", text: "Salvar", onclick: salvar }),
    ),
    h(
      "div",
      { class: "campo-logo" },
      h("div", { class: "campo" }, h("span", { text: "Logo" }), zona),
      c.logo_url &&
        h("button", {
          class: "btn-sec btn-pequeno",
          type: "button",
          text: "Remover logo",
          onclick: async () => {
            await acao(() => api(`/admin/clientes/${c.id}/logo`, { method: "DELETE" }), "Logo removido.");
            await recarregarSessao();
            render();
          },
        }),
    ),
  );
}

// ---- Equipe Colmeia RPA ----

async function renderEquipe() {
  const equipe = await api("/admin/equipe");
  const wrap = h("div");
  wrap.append(cabecalho("Equipe Colmeia RPA", "Administradores com acesso a todos os clientes"));

  const nome = h("input", { type: "text", maxlength: 120 });
  const email = h("input", { type: "email", maxlength: 200 });
  const senha = h("input", { type: "text", minlength: 12, autocomplete: "off" });
  const form = h(
    "form",
    {
      class: "linha-form",
      onsubmit: async (e) => {
        e.preventDefault();
        await acao(() => api("/admin/equipe", { method: "POST", body: { nome: nome.value, email: email.value, senha: senha.value } }), "Administrador criado.");
        render();
      },
    },
    campo("Nome", nome),
    campo("E-mail", email),
    campo("Senha inicial", senha),
    h("button", { class: "btn-primary", type: "submit", text: "Adicionar" }),
  );

  const tabela = h(
    "table",
    { class: "tabela" },
    h("thead", {}, h("tr", {}, ["Nome", "E-mail", "Duas etapas", ""].map((t) => h("th", { text: t })))),
    h(
      "tbody",
      {},
      equipe.map((u) =>
        h(
          "tr",
          {},
          h("td", {}, u.nome, u.id === me.usuario.id && h("span", { class: "tag", text: "você" })),
          h("td", {}, u.email, tagEmailPendente(u)),
          h("td", {}, u.dois_fatores ? h("span", { class: "tag tag-ok", text: "ativa" }) : h("span", { class: "muted", text: "configura no próximo login" })),
          h(
            "td",
            { class: "acoes" },
            u.id !== me.usuario.id &&
              u.dois_fatores &&
              h("button", {
                class: "btn-sec",
                text: "Redefinir duas etapas",
                onclick: async () => {
                  const ok = await confirmar(
                    "Redefinir verificação em duas etapas",
                    `Para quando ${u.nome} perdeu o celular e os códigos de recuperação. A pessoa sai do sistema e configura o app de novo no próximo login.`,
                    { botao: "Redefinir" },
                  );
                  if (!ok) return;
                  await acao(() => api(`/admin/equipe/${u.id}/2fa/redefinir`, { method: "POST" }), "Verificação redefinida.");
                  render();
                },
              }),
            u.id !== me.usuario.id &&
              h("button", {
                class: "btn-perigo",
                text: "Excluir",
                onclick: async () => {
                  if (!(await confirmar("Excluir administrador", `Excluir ${u.nome} da equipe Colmeia RPA?`))) return;
                  await acao(() => api(`/admin/equipe/${u.id}`, { method: "DELETE" }), "Administrador excluído.");
                  render();
                },
              }),
          ),
        ),
      ),
    ),
  );

  wrap.append(h("div", { class: "card" }, h("h2", { text: "Novo administrador" }), form), h("div", { class: "card" }, tabela));
  medidorDeSenha(senha, { equipe: true, email: () => email.value.trim(), depois: form });
  return wrap;
}

// ---- Planos (Colmeia RPA) ----

// "Plano Equipe · 7 de 10 robôs (2 adicionais)" or "Sem plano · sem limite de robôs"
function descreverUsoPlano(uso) {
  if (!uso.plano) return `Sem plano · ${textoRobos(uso.robos)}, sem limite`;
  const extras = uso.robos_adicionais ? ` (${uso.robos_adicionais} ${uso.robos_adicionais === 1 ? "adicional" : "adicionais"})` : "";
  const prioridade = uso.atendimento_prioritario ? " · atendimento prioritário" : "";
  return `Plano ${uso.plano} · ${milhar(uso.robos)} de ${textoRobos(uso.limite_robos)}${extras}${prioridade}`;
}

// Every feature is in every plan: a plan only caps how many robots a client
// registers. The price here is informative (nothing is billed from it yet).
function textoRobos(n) {
  return `${milhar(n)} ${n === 1 ? "robô" : "robôs"}`;
}

function modalPlano(plano) {
  const novo = !plano;
  return abrirModal(novo ? "Novo plano" : "Editar plano", (fechar) => {
    const nome = h("input", { type: "text", maxlength: 60, required: true, value: plano?.nome ?? "", placeholder: "ex.: Equipe" });
    const limite = h("input", { type: "number", min: 1, max: 100000, required: true, value: plano?.limite_robos ?? "" });
    const preco = h("input", {
      type: "text",
      inputmode: "decimal",
      value: plano ? (plano.preco_centavos / 100).toFixed(2).replace(".", ",") : "",
      placeholder: "ex.: 109,90",
    });
    const prioritario = h("input", { type: "checkbox", checked: !!plano?.atendimento_prioritario });
    const ativo = h("input", { type: "checkbox", checked: plano ? plano.ativo : true });
    return h(
      "form",
      {
        class: "coluna-form",
        onsubmit: async (e) => {
          e.preventDefault();
          const centavos = preco.value.trim() === "" ? 0 : centavosDe(preco.value);
          if (centavos == null && preco.value.trim() !== "0") return toast("Preço inválido. Use o formato 109,90.", true);
          const body = {
            nome: nome.value,
            limite_robos: Number(limite.value),
            preco_centavos: centavos || 0,
            atendimento_prioritario: prioritario.checked,
            ativo: ativo.checked,
          };
          try {
            await acao(
              () => api(novo ? "/admin/planos" : `/admin/planos/${plano.id}`, { method: novo ? "POST" : "PUT", body }),
              novo ? "Plano criado." : "Plano atualizado.",
            );
          } catch {
            return; // the toast already says why; the form stays open
          }
          fechar(true);
        },
      },
      campo("Nome", nome),
      campo("Limite de robôs", limite, "Robôs adicionais contratados por um cliente somam a este limite."),
      campo("Preço mensal (R$)", preco, "Só para referência da equipe: nada é cobrado automaticamente."),
      h("label", { class: "campo-check" }, prioritario, h("span", { text: "Atendimento prioritário" })),
      h("label", { class: "campo-check" }, ativo, h("span", { text: "Ativo (pode ser escolhido para clientes)" })),
      rodapeModal(
        h("button", { class: "btn-sec", type: "button", text: "Cancelar", onclick: () => fechar(false) }),
        h("button", { class: "btn-primary", type: "submit", text: novo ? "Criar plano" : "Salvar" }),
      ),
    );
  }).then((r) => r === true);
}

async function renderPlanos() {
  const planos = await api("/admin/planos");
  const wrap = h("div");
  const novo = async () => (await modalPlano()) && render();
  wrap.append(
    cabecalho(
      "Planos",
      "Todas as funcionalidades em todos os planos: o plano só limita quantos robôs o cliente cadastra",
      h("button", { class: "btn-primary btn-icone", type: "button", onclick: novo }, h("span", { text: "+", "aria-hidden": "true" }), "Novo plano"),
    ),
  );

  const tabela = h(
    "table",
    { class: "tabela tabela-numeros" },
    h(
      "thead",
      {},
      h(
        "tr",
        {},
        h("th", { text: "Plano" }),
        ["Robôs", "Preço mensal", "Por robô", "Clientes"].map((t) => h("th", { class: "num", text: t })),
        h("th"),
      ),
    ),
    h(
      "tbody",
      {},
      planos.map((p) =>
        h(
          "tr",
          { class: p.ativo ? "" : "linha-inativa" },
          h(
            "td",
            {},
            h("strong", { text: p.nome }),
            p.atendimento_prioritario && h("span", { class: "tag", text: "atendimento prioritário" }),
            !p.ativo && h("span", { class: "tag", text: "desativado" }),
          ),
          h("td", { class: "num", text: `até ${milhar(p.limite_robos)}` }),
          h("td", { class: "num", text: reais(p.preco_centavos) }),
          h("td", { class: "num", text: p.preco_centavos ? reais(Math.round(p.preco_centavos / p.limite_robos)) : "—" }),
          h("td", { class: "num", text: milhar(p.clientes) }),
          h(
            "td",
            { class: "acoes" },
            menuAcoes(`Ações do plano ${p.nome}`, [
              { texto: "Editar", acao: async () => (await modalPlano(p)) && render() },
              {
                texto: p.ativo ? "Desativar" : "Ativar",
                acao: async () => {
                  await acao(
                    () => api(`/admin/planos/${p.id}`, { method: "PUT", body: { ...p, ativo: !p.ativo } }),
                    p.ativo ? "Plano desativado." : "Plano ativado.",
                  );
                  render();
                },
              },
              "sep",
              {
                texto: "Excluir",
                perigo: true,
                acao: async () => {
                  if (p.clientes) return toast("Há clientes neste plano. Troque o plano deles antes, ou desative o plano.", true);
                  if (!(await confirmar("Excluir plano", `Excluir o plano ${p.nome}?`))) return;
                  await acao(() => api(`/admin/planos/${p.id}`, { method: "DELETE" }), "Plano excluído.");
                  render();
                },
              },
            ]),
          ),
        ),
      ),
    ),
  );

  wrap.append(
    h("div", { class: "card" }, planos.length ? h("div", { class: "tabela-rolagem" }, tabela) : h("p", { class: "muted", text: "Nenhum plano cadastrado." })),
    h("p", {
      class: "muted",
      text: "O plano de cada cliente é escolhido na página Clientes. Cliente sem plano não tem limite de robôs. Mudar para um plano menor não apaga robôs nem barra eventos: só impede cadastrar robôs novos.",
    }),
  );
  return wrap;
}

// ---- Minha conta ----

async function renderConta() {
  const atual = h("input", { type: "password", autocomplete: "current-password" });
  const minimo = me.senha_minimo || 8;
  const nova = h("input", { type: "password", autocomplete: "new-password", minlength: minimo });
  const confirma = h("input", { type: "password", autocomplete: "new-password", minlength: minimo });
  const form = h(
    "form",
    {
      class: "coluna-form",
      onsubmit: async (e) => {
        e.preventDefault();
        if (nova.value !== confirma.value) return toast("A confirmação não confere com a nova senha.", true);
        const r = await acao(
          () => api("/auth/senha", { method: "POST", body: { senha_atual: atual.value, senha_nova: nova.value } }),
          "Senha alterada. Suas outras sessões e as conexões com IAs (Claude, ChatGPT) foram encerradas.",
        );
        form.reset();
        medidor.limpar();
        if (me.senha_fraca || r?.aviso_senha) {
          await recarregarSessao();
          render();
        }
      },
    },
    campo("Senha atual", atual),
    campo("Nova senha", nova),
    campo("Confirmar nova senha", confirma),
    h("button", { class: "btn-primary", type: "submit", text: "Alterar senha" }),
  );
  const medidor = medidorDeSenha(nova, { equipe: me.usuario.perfil === "colmeia", email: () => me.usuario.email });
  const [doisFatores, sessoes, acessos, conector] = await Promise.all([
    api("/auth/2fa"),
    api("/auth/sessoes"),
    api("/auth/acessos"),
    me.conector_ia && me.cliente ? api("/conector/conexoes").catch(() => null) : null,
  ]);
  const minhasConexoes = (conector?.conexoes || []).filter((c) => c.minha);
  return h(
    "div",
    {},
    cabecalho("Minha conta", `${me.usuario.nome} · ${me.usuario.email} · ${PERFIL_LABELS[me.usuario.perfil] || me.usuario.perfil}`),
    cardConfirmarEmail(),
    cardResumoSemanal(),
    cardAlertaErro(),
    cardAvisoCadastro(),
    cardContatoComercial(),
    // short cards side by side; the wide tables below them
    h(
      "div",
      { class: `conta-topo${doisFatores.ativo ? "" : " sozinho"}` },
      h("div", { class: "card" }, h("h2", { text: "Trocar senha" }), form),
      doisFatores.ativo && cardDoisFatores(doisFatores),
    ),
    cardSessoes(sessoes),
    minhasConexoes.length > 0 &&
      h(
        "div",
        { class: "card" },
        h("h2", { text: "Conexões com IA" }),
        h("p", { class: "muted", text: "Aplicativos de IA que você conectou à Colmeia RPA. Desconectar corta o acesso na hora." }),
        tabelaConexoes(minhasConexoes, false),
      ),
    cardHistorico(acessos),
  );
}

// Someone whose e-mail isn't confirmed yet (verificar_email.py), shown in
// the user lists only while e-mail is on.
function tagEmailPendente(u) {
  if (u.email_verificado || !me.emails) return null;
  return h("span", { class: "tag tag-pendente", text: "e-mail não confirmado", title: "A pessoa ainda não abriu o link de confirmação enviado por e-mail." });
}

// Minha conta: the weekly savings e-mail (resumo_semanal.py), for client
// admins while e-mail is on.
function cardResumoSemanal() {
  if (!me.emails || !me.cliente || me.usuario.perfil !== "admin") return null;
  const caixa = h("input", {
    type: "checkbox",
    checked: me.usuario.resumo_semanal,
    onchange: async () => {
      const ligado = caixa.checked;
      try {
        await api("/auth/preferencias", { method: "PUT", body: { resumo_semanal: ligado } });
        me.usuario.resumo_semanal = ligado;
        toast(ligado ? "Você vai receber o resumo toda segunda-feira." : "Resumo semanal desativado.");
      } catch (e) {
        caixa.checked = !ligado;
        toast(e.message, true);
      }
    },
  });
  return h(
    "div",
    { class: "card" },
    h("h2", { text: "Resumo semanal por e-mail" }),
    h("label", { class: "check-linha" }, caixa, h("span", { text: "Receber toda segunda-feira as horas e os reais economizados pelos robôs na semana anterior." })),
  );
}

// Minha conta: the robot error e-mail (alertas_erro.py), for client admins
// while e-mail is on.
function cardAlertaErro() {
  if (!me.emails || !me.cliente || me.usuario.perfil !== "admin") return null;
  const caixa = h("input", {
    type: "checkbox",
    checked: me.usuario.alerta_erro,
    onchange: async () => {
      const ligado = caixa.checked;
      try {
        await api("/auth/preferencias", { method: "PUT", body: { alerta_erro: ligado } });
        me.usuario.alerta_erro = ligado;
        toast(ligado ? "Você vai receber um e-mail quando um robô falhar." : "Alerta de robô com erro desativado.");
      } catch (e) {
        caixa.checked = !ligado;
        toast(e.message, true);
      }
    },
  });
  return h(
    "div",
    { class: "card" },
    h("h2", { text: "Alerta de robô com erro" }),
    h("label", { class: "check-linha" }, caixa, h("span", { text: "Receber um e-mail quando um robô terminar com erro. Se ele continuar falhando, chega no máximo um resumo por hora." })),
  );
}

// Minha conta: the new sign-up notice (aviso_cadastro.py), for the Colmeia
// RPA team while e-mail is on.
function cardAvisoCadastro() {
  if (!me.emails || me.usuario.perfil !== "colmeia") return null;
  const caixa = h("input", {
    type: "checkbox",
    checked: me.usuario.aviso_cadastro,
    onchange: async () => {
      const ligado = caixa.checked;
      try {
        await api("/auth/preferencias", { method: "PUT", body: { aviso_cadastro: ligado } });
        me.usuario.aviso_cadastro = ligado;
        toast(ligado ? "Você vai receber um e-mail a cada novo cadastro." : "Aviso de novos cadastros desativado.");
      } catch (e) {
        caixa.checked = !ligado;
        toast(e.message, true);
      }
    },
  });
  return h(
    "div",
    { class: "card" },
    h("h2", { text: "Aviso de novos cadastros" }),
    h("label", { class: "check-linha" }, caixa, h("span", { text: "Receber um e-mail quando uma empresa criar uma conta pelo site e confirmar o e-mail." })),
    !me.usuario.email_verificado && h("p", { class: "muted", text: "Confirme seu e-mail acima para começar a receber." }),
  );
}

// Minha conta: consent to commercial contact (cadastro.py), only for people
// of self sign-up accounts. The text comes from the server (it is the proof
// of what the person agreed to), so it is never written here.
// "+5511912345678" as "(11) 91234-5678"
function formatarWhatsapp(numero) {
  const d = (numero || "").replace(/^\+55/, "");
  if (!d) return "";
  return `(${d.slice(0, 2)}) ${d.slice(2, d.length - 4)}-${d.slice(-4)}`;
}

function cardContatoComercial() {
  const contato = me.usuario.contato_comercial;
  if (!contato) return null;
  const numero = h("input", { type: "tel", inputmode: "tel", autocomplete: "tel-national", maxlength: 20, placeholder: "(11) 91234-5678", value: formatarWhatsapp(contato.whatsapp) });
  // the number only exists with the consent: hidden (and cleared on the server) without it
  const formWhatsapp = h(
    "form",
    {
      class: "form-whatsapp",
      hidden: !contato.aceito,
      onsubmit: async (e) => {
        e.preventDefault();
        try {
          const r = await api("/auth/preferencias", { method: "PUT", body: { whatsapp: numero.value.trim() } });
          contato.whatsapp = r.whatsapp;
          numero.value = formatarWhatsapp(r.whatsapp);
          toast(r.whatsapp ? "WhatsApp salvo." : "WhatsApp removido: falamos com você por e-mail.");
        } catch (err) {
          toast(err.message, true);
        }
      },
    },
    campo("WhatsApp (opcional)", numero),
    h("button", { class: "btn-sec", type: "submit", text: "Salvar" }),
    h("small", { text: "Para combinarmos a conversa. Deixe em branco para falarmos só por e-mail." }),
  );
  const caixa = h("input", {
    type: "checkbox",
    checked: contato.aceito,
    onchange: async () => {
      const ligado = caixa.checked;
      try {
        await api("/auth/preferencias", { method: "PUT", body: { contato_comercial: ligado } });
        contato.aceito = ligado;
        if (!ligado) {
          contato.whatsapp = null;
          numero.value = "";
        }
        formWhatsapp.hidden = !ligado;
        toast(ligado ? "Combinado: podemos entrar em contato com você." : "Pronto: não vamos entrar em contato com ofertas.");
      } catch (e) {
        caixa.checked = !ligado;
        toast(e.message, true);
      }
    },
  });
  return h(
    "div",
    { class: "card" },
    h("h2", { text: "Contato comercial" }),
    h("label", { class: "check-linha" }, caixa, h("span", { text: contato.texto })),
    formWhatsapp,
    h("p", { class: "muted", text: "Os e-mails do sistema (confirmação, resumo semanal, alertas) não dependem desta opção." }),
  );
}

// Minha conta: the confirmation link, sent again on request.
function cardConfirmarEmail() {
  if (me.usuario.email_verificado || !me.emails) return null;
  const botao = h("button", {
    class: "btn-sec",
    type: "button",
    text: "Reenviar e-mail",
    onclick: async () => {
      botao.disabled = true;
      try {
        await api("/auth/email/reenviar", { method: "POST" });
        toast(`Enviamos um novo link para ${me.usuario.email}.`);
      } catch (e) {
        toast(e.message, true);
      } finally {
        setTimeout(() => (botao.disabled = false), 3000);
      }
    },
  });
  return h(
    "div",
    { class: "card" },
    h("h2", { text: "Confirme seu e-mail" }),
    h("p", { class: "muted", text: `Enviamos um link para ${me.usuario.email}. Abra o e-mail e clique em "Confirmar e-mail". Não chegou? Veja o spam ou peça outro.` }),
    botao,
  );
}

// "agora" / "há 5 min" within the last hour, the full date after that.
function quandoRecente(iso) {
  const ms = Date.now() - new Date(iso).getTime();
  if (!iso || Number.isNaN(ms)) return "—";
  if (ms < 60_000) return "agora";
  if (ms < 3_600_000) return `há ${Math.floor(ms / 60_000)} min`;
  return dataHora(iso);
}

// "Chrome no Windows" from a User-Agent; good enough to tell devices apart.
function descreverNavegador(ua) {
  if (!ua) return "Dispositivo desconhecido";
  const navegador =
    /Edg\//.test(ua) ? "Edge" :
    /OPR\/|Opera/.test(ua) ? "Opera" :
    /Firefox\//.test(ua) ? "Firefox" :
    /Chrome\/|CriOS/.test(ua) ? "Chrome" :
    /Safari\//.test(ua) ? "Safari" :
    null;
  const sistema =
    /iPhone|iPad|iPod/.test(ua) ? "iPhone/iPad" :
    /Android/.test(ua) ? "Android" :
    /Windows/.test(ua) ? "Windows" :
    /Mac OS X|Macintosh/.test(ua) ? "macOS" :
    /CrOS/.test(ua) ? "ChromeOS" :
    /Linux/.test(ua) ? "Linux" :
    null;
  if (navegador && sistema) return `${navegador} no ${sistema}`;
  return navegador || sistema || ua.slice(0, 60);
}

function cardSessoes(sessoes) {
  const outras = sessoes.filter((s) => !s.atual).length;
  const linhas = sessoes.map((s) =>
    h(
      "tr",
      {},
      h("td", {}, descreverNavegador(s.navegador), s.atual && h("span", { class: "tag tag-ok", text: "esta sessão" })),
      h("td", { text: s.ip || "—" }),
      h("td", { text: dataHora(s.criada_em) }),
      h("td", { text: quandoRecente(s.usado_em), title: dataHora(s.usado_em) }),
      h(
        "td",
        { class: "acoes" },
        !s.atual &&
          h("button", {
            class: "btn-sec",
            text: "Encerrar",
            onclick: async () => {
              await acao(() => api(`/auth/sessoes/${s.id}`, { method: "DELETE" }), "Sessão encerrada.");
              render();
            },
          }),
      ),
    ),
  );
  return h(
    "div",
    { class: "card" },
    h(
      "div",
      { class: "card-head" },
      h("h2", { text: "Sessões ativas" }),
      outras > 0 &&
        h("button", {
          class: "btn-sec",
          type: "button",
          text: "Encerrar todas as outras",
          onclick: async () => {
            const ok = await confirmar(
              "Encerrar outras sessões",
              `Sair de ${outras === 1 ? "1 outro dispositivo" : `${outras} outros dispositivos`}? Esta sessão continua aberta.`,
              { botao: "Encerrar" },
            );
            if (!ok) return;
            await acao(() => api("/auth/sessoes/encerrar-outras", { method: "POST" }), "Outras sessões encerradas.");
            render();
          },
        }),
    ),
    h("p", { class: "muted", text: "Onde você está conectado. Não reconhece algum? Encerre e troque a senha." }),
    h(
      "div",
      { class: "tabela-rolagem" },
      h(
        "table",
        { class: "tabela" },
        h("thead", {}, h("tr", {}, ["Dispositivo", "IP", "Entrou em", "Último uso", ""].map((t) => h("th", { text: t })))),
        h("tbody", {}, linhas),
      ),
    ),
  );
}

const RESULTADOS_ACESSO = {
  sucesso: ["Login", "ok"],
  sucesso_recuperacao: ["Login com código de recuperação", "aviso"],
  senha_incorreta: ["Senha incorreta", "falha"],
  codigo_incorreto: ["Código de verificação incorreto", "falha"],
  senha_alterada: ["Senha alterada", ""],
  redefinicao_pedida: ["Pedido de nova senha por e-mail", "aviso"],
  senha_redefinida: ["Senha criada pelo link do e-mail", "aviso"],
  email_confirmado: ["E-mail confirmado", "ok"],
  conta_criada: ["Conta criada pelo cadastro", "ok"],
  email_nao_confirmado: ["Login recusado: e-mail não confirmado", "aviso"],
  "2fa_ativada": ["Verificação em duas etapas ativada", ""],
  "2fa_redefinida": ["Verificação em duas etapas redefinida", "aviso"],
  codigos_gerados: ["Novos códigos de recuperação", ""],
  conector_ia: ["Conexão de IA permitida (Claude...)", "aviso"],
};

const HISTORICO_VISIVEL = 10;

function cardHistorico(acessos) {
  const falhas = acessos.filter((a) => RESULTADOS_ACESSO[a.resultado]?.[1] === "falha").length;
  const escondidos = Math.max(0, acessos.length - HISTORICO_VISIVEL);
  const corpo = acessos.length
    ? h(
        "div",
        { class: "tabela-rolagem" },
        h(
          "table",
          { class: "tabela" },
          h("thead", {}, h("tr", {}, ["Quando", "O que aconteceu", "IP", "Dispositivo"].map((t) => h("th", { text: t })))),
          h(
            "tbody",
            {},
            acessos.map((a, i) => {
              const [texto, tipo] = RESULTADOS_ACESSO[a.resultado] || [a.resultado, ""];
              return h(
                "tr",
                { class: i >= HISTORICO_VISIVEL ? "historico-extra" : null, hidden: i >= HISTORICO_VISIVEL },
                h("td", { text: dataHora(a.quando) }),
                h("td", {}, h("span", { class: `tag ${tipo ? `tag-${tipo}` : ""}`, text: texto })),
                h("td", { text: a.ip || "—" }),
                h("td", { text: descreverNavegador(a.navegador) }),
              );
            }),
          ),
        ),
      )
    : h("p", { class: "vazio", text: "Nenhum acesso registrado ainda." });
  return h(
    "div",
    { class: "card" },
    h("h2", { text: "Histórico de acessos" }),
    h("p", {
      class: falhas ? "aviso" : "muted",
      text: falhas
        ? `${falhas} tentativa${falhas > 1 ? "s" : ""} com erro entre os últimos acessos. Se não foi você, troque a senha.`
        : "Seus últimos logins e mudanças de segurança (guardados por 90 dias).",
    }),
    corpo,
    escondidos > 0 &&
      h("button", {
        class: "btn-sec ver-mais",
        type: "button",
        text: `Ver mais (${escondidos})`,
        onclick: (e) => {
          const card = e.currentTarget.closest(".card");
          for (const tr of card.querySelectorAll(".historico-extra")) tr.hidden = false;
          e.currentTarget.remove();
        },
      }),
  );
}

// Asks for the user's current password before a sensitive action.
// Resolves the password or null.
function pedirSenhaAtual(titulo, texto, botao, { perigo = false } = {}) {
  return abrirModal(titulo, (fechar) => {
    const senha = h("input", { type: "password", required: true, autocomplete: "current-password" });
    return h(
      "form",
      {
        onsubmit: (e) => {
          e.preventDefault();
          fechar(senha.value);
        },
      },
      h("p", { class: "modal-texto", text: texto }),
      campo("Sua senha", senha),
      rodapeModal(
        h("button", { class: "btn-sec", type: "button", text: "Cancelar", onclick: () => fechar(null) }),
        h("button", { class: perigo ? "btn-perigo-cheio" : "btn-primary", type: "submit", text: botao }),
      ),
    );
  }).then((r) => r || null);
}

function mostrarCodigosRecuperacao(codigos) {
  const texto = `Colmeia RPA - códigos de recuperação\n${me.usuario.email}\n\n${codigos.join("\n")}\n`;
  return abrirModal("Novos códigos de recuperação", (fechar) =>
    h(
      "div",
      {},
      h("p", {
        class: "modal-texto",
        text: "Os códigos antigos pararam de valer. Cada um destes substitui o app autenticador uma vez. Guarde num gerenciador de senhas: eles não aparecem de novo.",
      }),
      h("ul", { class: "codigos-recuperacao" }, codigos.map((c) => h("li", { text: c }))),
      rodapeModal(
        botaoCopiar(codigos.join("\n")),
        h("button", {
          class: "btn-sec",
          type: "button",
          text: "Baixar .txt",
          onclick: () => {
            const link = h("a", { href: URL.createObjectURL(new Blob([texto], { type: "text/plain" })), download: "colmeia-rpa-codigos-recuperacao.txt" });
            link.click();
            URL.revokeObjectURL(link.href);
          },
        }),
        h("button", { class: "btn-primary", type: "button", text: "Guardei", onclick: () => fechar() }),
      ),
    ),
  );
}

function cardDoisFatores(situacao) {
  const restantes = situacao.codigos_restantes;
  return h(
    "div",
    { class: "card" },
    h("h2", {}, "Verificação em duas etapas ", h("span", { class: "tag tag-ok", text: "ativa" })),
    h("p", {
      class: "muted",
      text: "Além da senha, o login pede o código de 6 dígitos do seu app autenticador.",
    }),
    h("p", {
      class: restantes <= 3 ? "aviso" : "muted",
      text:
        restantes <= 3
          ? `Restam só ${restantes} códigos de recuperação. Gere novos.`
          : `${restantes} códigos de recuperação disponíveis.`,
    }),
    h(
      "div",
      { class: "linha-botoes" },
      h("button", {
        class: "btn-sec",
        type: "button",
        text: "Gerar novos códigos de recuperação",
        onclick: async () => {
          const senha = await pedirSenhaAtual(
            "Novos códigos de recuperação",
            "Os códigos atuais param de valer. Confirme com a sua senha.",
            "Gerar códigos",
          );
          if (!senha) return;
          const r = await acao(() => api("/auth/2fa/codigos", { method: "POST", body: { senha } }));
          await mostrarCodigosRecuperacao(r.codigos_recuperacao);
          render();
        },
      }),
      h("button", {
        class: "btn-sec",
        type: "button",
        text: "Trocar de celular",
        onclick: async () => {
          const senha = await pedirSenhaAtual(
            "Trocar de celular",
            "A verificação atual e os códigos de recuperação são apagados e você sai do sistema. No próximo login, configure o app no celular novo.",
            "Trocar e sair",
            { perigo: true },
          );
          if (!senha) return;
          await acao(() => api("/auth/2fa/trocar-celular", { method: "POST", body: { senha } }));
          location.href = "login.html";
        },
      }),
    ),
  );
}

// ---- boot ----

async function recarregarSessao() {
  me = await api("/auth/me");
  // The master admin (who can switch clients) sees the Colmeia RPA brand,
  // plus a chip naming the client being edited. A client's own admin sees
  // that client's brand.
  const master = me.pode_trocar_cliente;
  const marca = master ? null : me.cliente;
  aplicarMarca(marca);
  if (marca) preencherMarca(document.getElementById("brand"), marca, "Administração");
  else preencherMarcaColmeia(document.getElementById("brand"), master ? "Administração geral" : "Administração");
  document.title = `Administração · ${marca ? marca.nome : "Colmeia RPA"}`;
  mostrarClienteAtivo(master ? me.cliente : null);
  // the office needs a client to show
  document.getElementById("ver-escritorio").hidden = !me.cliente;
}

// "Visualizando: <client>" chip in the header; clicking it opens the user
// menu, where the client selector is.
function mostrarClienteAtivo(cliente) {
  const chip = document.getElementById("cliente-ativo");
  if (!chip) return;
  chip.hidden = !cliente;
  if (!cliente) return;
  const ponto = h("span", { class: "cliente-ativo-ponto" });
  ponto.style.background = /^#[0-9a-f]{6}$/i.test(cliente.cor || "") ? cliente.cor : "#e5a82e";
  chip.replaceChildren(
    h("span", { class: "muted", text: "Visualizando:" }),
    ponto,
    h("strong", { text: cliente.nome }),
  );
  chip.onclick = (e) => {
    e.stopPropagation();
    document.getElementById("user-btn").click();
  };
}

// ---- support button (bottom right) ----
// For the clients' people only: the Colmeia RPA team is the support. WhatsApp
// with a ready message naming the company, plus the guides for admins.
// Only on this page: the office, dashboard and TVs must stay clean.

// WhatsApp's glyph (Simple Icons, CC0), drawn filled in WhatsApp green
const ICONE_WHATSAPP =
  "M17.472 14.382c-.297-.149-1.758-.867-2.03-.967-.273-.099-.471-.148-.67.15-.197.297-.767.966-.94 1.164-.173.199-.347.223-.644.075-.297-.15-1.255-.463-2.39-1.475-.883-.788-1.48-1.761-1.653-2.059-.173-.297-.018-.458.13-.606.134-.133.298-.347.446-.52.149-.174.198-.298.298-.497.099-.198.05-.371-.025-.52-.075-.149-.669-1.612-.916-2.207-.242-.579-.487-.5-.669-.51-.173-.008-.371-.01-.57-.01-.198 0-.52.074-.792.372-.272.297-1.04 1.016-1.04 2.479 0 1.462 1.065 2.875 1.213 3.074.149.198 2.096 3.2 5.077 4.487.709.306 1.262.489 1.694.625.712.227 1.36.195 1.871.118.571-.085 1.758-.719 2.006-1.413.248-.694.248-1.289.173-1.413-.074-.124-.272-.198-.57-.347m-5.421 7.403h-.004a9.87 9.87 0 0 1-5.031-1.378l-.361-.214-3.741.982.998-3.648-.235-.374a9.86 9.86 0 0 1-1.51-5.26c.001-5.45 4.436-9.884 9.888-9.884 2.64 0 5.122 1.03 6.988 2.898a9.825 9.825 0 0 1 2.893 6.994c-.003 5.45-4.437 9.884-9.885 9.884m8.413-18.297A11.815 11.815 0 0 0 12.05 0C5.495 0 .16 5.335.157 11.892c0 2.096.547 4.142 1.588 5.945L.057 24l6.305-1.654a11.882 11.882 0 0 0 5.683 1.448h.005c6.554 0 11.89-5.335 11.893-11.893a11.821 11.821 0 0 0-3.48-8.413Z";

function iconeWhatsapp() {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("aria-hidden", "true");
  svg.setAttribute("class", "suporte-icone suporte-icone-whatsapp");
  const path = document.createElementNS(ns, "path");
  path.setAttribute("d", ICONE_WHATSAPP);
  svg.append(path);
  return svg;
}

function montarSuporte() {
  document.getElementById("suporte")?.remove();
  // the number comes from the server (SUPORTE_WHATSAPP); without it, no button
  if (!me.cliente || me.usuario.perfil === "colmeia" || !me.suporte_whatsapp) return;
  const texto = `Olá! Sou da empresa ${me.cliente.nome} (${me.cliente.slug}) e preciso de ajuda com `;
  // each guide with the side menu's own icon
  const guias = [
    me.pode_editar && me.conector_ia && ["#integracao-ia", "Claude e ChatGPT", "ia"],
    me.pode_editar && ["#integracao-python", "Python", "codigo"],
    me.pode_editar && ["#integracao-ferramentas", "Power Automate e UiPath", "fluxo"],
  ].filter(Boolean);

  const botao = h("button", {
    class: "suporte-botao",
    type: "button",
    "aria-label": "Precisa de ajuda?",
    title: "Precisa de ajuda?",
    "aria-expanded": "false",
    "aria-controls": "suporte-cartao",
  });
  const fone = icone("suporte");
  fone.setAttribute("class", "nav-icone suporte-botao-icone");
  botao.append(fone);
  const cartao = h(
    "div",
    { class: "suporte-cartao", id: "suporte-cartao", role: "dialog", "aria-label": "Precisa de ajuda?", hidden: true },
    h("p", { class: "suporte-titulo", text: "Precisa de ajuda?" }),
    h(
      "a",
      {
        class: "suporte-opcao",
        href: `https://wa.me/${me.suporte_whatsapp}?text=${encodeURIComponent(texto)}`,
        target: "_blank",
        rel: "noopener",
      },
      iconeWhatsapp(),
      h("span", {}, h("strong", { text: "Falar no WhatsApp" }), h("small", { text: "A mensagem já vai com o nome da sua empresa." })),
    ),
    guias.length
      ? [
          h("p", { class: "suporte-sub", text: "Guias" }),
          ...guias.map(([href, nome, ic]) => {
            const svg = icone(ic);
            svg.setAttribute("class", "nav-icone suporte-icone");
            return h("a", { class: "suporte-opcao suporte-guia", href }, svg, h("span", { text: nome }));
          }),
        ]
      : null,
  );
  const caixa = h("div", { class: "suporte", id: "suporte" }, cartao, botao);

  function abrir(sim) {
    cartao.hidden = !sim;
    botao.setAttribute("aria-expanded", String(sim));
    if (sim) cartao.querySelector("a")?.focus();
  }
  botao.addEventListener("click", () => abrir(cartao.hidden));
  cartao.addEventListener("click", (e) => {
    if (e.target.closest("a")) abrir(false);
  });
  document.addEventListener("click", (e) => {
    if (!cartao.hidden && !caixa.contains(e.target)) abrir(false);
  });
  caixa.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && !cartao.hidden) {
      abrir(false);
      botao.focus();
    }
  });
  document.body.append(caixa);
}

(async () => {
  await recarregarSessao();
  montarMenuUsuario(me, { paginaAtual: "admin" });
  configurarMenuLateral();
  render();
  montarSuporte();
})();

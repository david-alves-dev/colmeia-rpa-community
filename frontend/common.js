// Shared by the office (index.html), login.html and admin.html.

const API = "/api";

// fetch wrapper: JSON in/out, readable errors, and a redirect to the login
// page when the session is missing or expired.
async function api(path, { method = "GET", body, redirectOn401 = true } = {}) {
  const res = await fetch(API + path, {
    method,
    credentials: "same-origin",
    headers: body !== undefined ? { "Content-Type": "application/json" } : {},
    body: body !== undefined ? JSON.stringify(body) : undefined,
  });
  if (res.status === 401 && redirectOn401) {
    irParaLogin();
    throw Object.assign(new Error("Sessão expirada."), { status: 401 });
  }
  const text = await res.text();
  let data = null;
  if (text) {
    try {
      data = JSON.parse(text);
    } catch {
      data = text;
    }
  }
  if (!res.ok) {
    let msg = `Erro ${res.status}`;
    if (data && typeof data.detail === "string") msg = data.detail;
    else if (data && Array.isArray(data.detail)) msg = "Verifique os campos preenchidos.";
    throw Object.assign(new Error(msg), { status: res.status });
  }
  return data;
}

function irParaLogin() {
  // a paired TV that lost its access shows a new pairing code instead
  if (ehTela()) {
    location.href = "/tv/";
    return;
  }
  const volta = location.pathname + location.search;
  location.href = `/login.html?volta=${encodeURIComponent(volta)}`;
}

// only same-site paths, never "//evil.com", "/\evil.com" or "https://...":
// browsers read a backslash (and skip tabs/newlines) like "/", so the path
// is resolved here and must stay on this address
function destinoSeguro(valor) {
  if (!valor || !valor.startsWith("/") || /[\\\x00-\x1f]/.test(valor)) return "/";
  try {
    const url = new URL(valor, location.origin);
    return url.origin === location.origin ? url.pathname + url.search + url.hash : "/";
  } catch {
    return "/";
  }
}

// ---- branding ----

// ---- color contrast (WCAG 2) ----

const DARK_TEXT = "#1a2e49";
// lightest of the dark page backgrounds, so text readable on it is readable on all
const DARK_SURFACE = "#142339";

function relativeLuminance(hex) {
  const n = parseInt(hex.slice(1), 16);
  const channel = (v) => {
    const s = v / 255;
    return s <= 0.03928 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4;
  };
  return 0.2126 * channel(n >> 16) + 0.7152 * channel((n >> 8) & 255) + 0.0722 * channel(n & 255);
}

function contrastRatio(a, b) {
  const [hi, lo] = [relativeLuminance(a), relativeLuminance(b)].sort((x, y) => y - x);
  return (hi + 0.05) / (lo + 0.05);
}

// White or dark text, whichever reads better on the given background.
function textColorOn(background) {
  return contrastRatio(background, "#ffffff") >= contrastRatio(background, DARK_TEXT) ? "#ffffff" : DARK_TEXT;
}

// The color itself, lightened just enough to reach `minimum` contrast on
// `background` (for links and text in the client's color on dark screens).
function readableOn(color, background = DARK_SURFACE, minimum = 4.5) {
  const n = parseInt(color.slice(1), 16);
  const rgb = [n >> 16, (n >> 8) & 255, n & 255];
  for (let mix = 0; mix <= 1; mix += 0.1) {
    const hex = "#" + rgb.map((v) => Math.round(v + (255 - v) * mix).toString(16).padStart(2, "0")).join("");
    if (contrastRatio(hex, background) >= minimum) return hex;
  }
  return "#ffffff";
}

function aplicarMarca(marca) {
  if (marca && "paginas_legais" in marca) paginasLegais(marca.paginas_legais);
  const cor = /^#[0-9a-f]{6}$/i.test(marca?.cor || "") ? marca.cor : "#e5a82e";
  const root = document.documentElement.style;
  root.setProperty("--brand", cor);
  root.setProperty("--brand-soft", `${cor}33`);
  root.setProperty("--brand-text", textColorOn(cor)); // text on a brand-colored fill
  root.setProperty("--brand-link", readableOn(cor)); // brand-colored text on dark screens
}

// The legal links under the login-like pages (.login-legal) and the cookie
// notice (pages marked data-aviso-cookies) come from the site (landing/),
// which is optional: without it (the Community copy) they stay out.
function paginasLegais(existem) {
  const bloco = document.querySelector(".login-legal");
  if (!bloco) return;
  bloco.hidden = !existem;
  if (existem && bloco.hasAttribute("data-aviso-cookies") && !document.getElementById("aviso-cookies-js")) {
    const script = document.createElement("script");
    script.id = "aviso-cookies-js";
    script.src = "/aviso-cookies.js?v=6";
    script.defer = true;
    document.head.appendChild(script);
  }
}

// Fills a .brand block: logo image if there is one, else a colored badge
// with the client's initial.
function preencherMarca(container, marca, subtitulo) {
  if (!container) return;
  container.replaceChildren();
  if (marca?.logo_url) {
    const img = document.createElement("img");
    img.className = "brand-logo";
    img.src = marca.logo_url;
    img.alt = marca.nome;
    container.append(img);
  } else {
    const badge = document.createElement("span");
    badge.className = "brand-badge";
    badge.textContent = (marca?.nome || "?").trim().charAt(0).toUpperCase();
    container.append(badge);
  }
  const textos = document.createElement("div");
  textos.className = "brand-text";
  const nome = document.createElement("div");
  nome.className = "brand-name";
  nome.textContent = marca?.nome || "";
  textos.append(nome);
  if (subtitulo) {
    const sub = document.createElement("div");
    sub.className = "brand-sub";
    sub.textContent = subtitulo;
    textos.append(sub);
  }
  container.append(textos);
}

// Colmeia RPA's own logo (used where no client brand applies), with an
// optional subtitle to its right.
function preencherMarcaColmeia(container, subtitulo, classe = "colmeia-logo") {
  if (!container) return;
  const logo = document.createElement("img");
  logo.className = classe;
  logo.src = "assets/brand/logo-colmeia.png?v=2";
  logo.alt = "Colmeia RPA";
  container.replaceChildren(logo);
  if (subtitulo) {
    const sub = document.createElement("div");
    sub.className = "brand-sub colmeia-logo-sub";
    sub.textContent = subtitulo;
    container.append(sub);
  }
}

const PERFIL_LABELS = {
  colmeia: "Admin Colmeia RPA",
  admin: "Administrador",
  visualizador: "Visualizador",
};

// ---- paired TVs (/tv) ----

// what each view a TV can be set to opens (api_telas.Visualizacao)
const DESTINOS_TELA = {
  escritorio: "/?tv=1",
  carrossel: "/?tv=carrossel",
  painel: "/painel.html?tv=1",
  mix: "/painel.html?vista=mix&tv=1",
};
const CHAVE_TELA = "colmeia:tv";
// how each view is offered when connecting a TV and in Administração > TVs
const VISOES_TELA = [
  { valor: "escritorio", nome: "Escritório", descricao: "Todos os setores do escritório virtual, ao vivo." },
  { valor: "carrossel", nome: "Escritório, setor por setor", descricao: "Um setor de cada vez, trocando a cada 15 segundos." },
  { valor: "painel", nome: "Painel", descricao: "Economia em horas e R$, ranking dos robôs e execuções ao vivo." },
  { valor: "mix", nome: "Mix", descricao: "O painel, com o escritório ao vivo no lugar da lista de execuções." },
];

// a form's radio cards to pick a TV's view (ativar page and the admin)
function seletorVistaTela(atual, nomeGrupo = "visualizacao") {
  const grupo = document.createElement("div");
  grupo.className = "seletor-vista";
  grupo.setAttribute("role", "radiogroup");
  grupo.setAttribute("aria-label", "O que a TV mostra");
  for (const v of VISOES_TELA) {
    const rotulo = document.createElement("label");
    rotulo.className = "opcao-vista";
    const radio = document.createElement("input");
    radio.type = "radio";
    radio.name = nomeGrupo;
    radio.value = v.valor;
    radio.checked = v.valor === atual;
    const nome = document.createElement("strong");
    nome.textContent = v.nome;
    const descricao = document.createElement("span");
    descricao.textContent = v.descricao;
    rotulo.append(radio, nome, descricao);
    grupo.append(rotulo);
  }
  return { el: grupo, valor: () => grupo.querySelector("input:checked")?.value };
}

function ehTela() {
  try {
    return localStorage.getItem(CHAVE_TELA) === "1";
  } catch {
    return false;
  }
}

// the page already is `destino` (extra parameters, like ?intervalo=, allowed)
function estaEm(destino) {
  const alvo = new URL(destino, location.origin);
  if (alvo.pathname !== location.pathname) return false;
  const aqui = new URLSearchParams(location.search);
  return [...alvo.searchParams].every(([k, v]) => aqui.get(k) === v);
}

// Called by the office and the dashboard once /auth/me answers. On a paired
// TV, opens the view its admin chose. Returns true when leaving the page.
function seguirTela(me) {
  if (window.top !== window) return false; // the Mix's office frame follows its page
  if (!me.tela) {
    // a person signed in on this browser: it's no longer a TV
    try {
      localStorage.removeItem(CHAVE_TELA);
    } catch {}
    return false;
  }
  try {
    localStorage.setItem(CHAVE_TELA, "1");
  } catch {}
  document.body.classList.add("tela-pareada");
  const destino = DESTINOS_TELA[me.tela.visualizacao] || DESTINOS_TELA.escritorio;
  if (!estaEm(destino)) {
    location.replace(destino);
    return true;
  }
  // a screen left on for weeks: start fresh once a day (also renews its access)
  setTimeout(() => location.reload(), 24 * 3600 * 1000);
  return false;
}

// WebSocket {tipo: "tela"}: the admin changed this TV's view or disconnected it
function mensagemDaTela(me, msg) {
  if (!me?.tela || window.top !== window || msg.id !== me.tela.id) return;
  if (msg.acao === "desconectar") {
    location.replace("/tv/");
    return;
  }
  if (msg.visualizacao) {
    me.tela.visualizacao = msg.visualizacao;
    seguirTela(me);
  }
}

// ---- user menu (avatar button + dropdown) ----

function montarMenuUsuario(me, { paginaAtual }) {
  const btn = document.getElementById("user-btn");
  const menu = document.getElementById("user-dropdown");
  if (!btn || !menu) return;
  if (me.tela) {
    // a TV has no account to show
    btn.hidden = true;
    return;
  }

  document.getElementById("user-avatar").textContent = me.usuario.nome.trim().charAt(0).toUpperCase();
  document.getElementById("user-name").textContent = me.usuario.nome.split(" ")[0];
  document.getElementById("user-full").textContent = me.usuario.nome;
  document.getElementById("user-role").textContent = PERFIL_LABELS[me.usuario.perfil] || me.usuario.perfil;

  const adminLink = document.getElementById("admin-link");
  const officeLink = document.getElementById("office-link");
  if (adminLink) {
    // viewers only get the savings results and their account on that page
    adminLink.textContent = me.pode_editar ? "Administração" : "Resultados e conta";
    adminLink.hidden = paginaAtual === "admin";
  }
  if (officeLink) officeLink.hidden = paginaAtual === "office";

  const secao = document.getElementById("cliente-section");
  const select = document.getElementById("cliente-select");
  if (secao && select && me.pode_trocar_cliente && me.clientes.length) {
    secao.hidden = false;
    select.replaceChildren(
      ...me.clientes.map((c) => {
        const opt = document.createElement("option");
        opt.value = c.id;
        opt.textContent = c.nome;
        opt.selected = me.cliente && c.id === me.cliente.id;
        return opt;
      }),
    );
    select.onchange = async () => {
      await api("/auth/cliente-ativo", { method: "POST", body: { cliente_id: Number(select.value) } });
      location.reload();
    };
  }

  btn.onclick = (e) => {
    e.stopPropagation();
    menu.classList.toggle("hidden");
  };
  document.addEventListener("pointerdown", (e) => {
    if (!menu.contains(e.target) && !btn.contains(e.target)) menu.classList.add("hidden");
  });
  document.getElementById("logout-btn").onclick = async () => {
    try {
      await api("/auth/logout", { method: "POST", redirectOn401: false });
    } finally {
      location.href = "/login.html";
    }
  };
}

async function copiarTexto(texto, botao) {
  try {
    await navigator.clipboard.writeText(texto);
  } catch {
    // clipboard API needs HTTPS or localhost; fall back to a hidden textarea
    const area = document.createElement("textarea");
    area.value = texto;
    area.style.position = "fixed";
    area.style.opacity = "0";
    document.body.append(area);
    area.select();
    document.execCommand("copy");
    area.remove();
  }
  if (botao) {
    const original = botao.textContent;
    botao.textContent = "Copiado!";
    setTimeout(() => (botao.textContent = original), 1200);
  }
}

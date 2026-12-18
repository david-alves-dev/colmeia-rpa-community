// Dashboard view of the client's robots: hours and R$ saved, per robot and
// in total, updated live from the same WebSocket the office uses. Money
// only shows when the API sends it (viewers get it only if their admin
// allows), so nothing here decides who sees what.

const VISTA_KEY = "colmeia:visualizacao"; // "escritorio" | "painel", last choice
const PERIODO_KEY = "colmeia:painel-periodo";
const WS_URL = `${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/api/ws`;
const FEED_MAX = 30;
// Mix: the dashboard with the live office (a sector carousel) in place of
// the live feed
const MIX = new URLSearchParams(location.search).get("vista") === "mix";

const PERIODOS = [
  { valor: "hoje", nome: "Hoje", vs: "ontem" },
  { valor: "7d", nome: "7 dias", vs: "7 dias anteriores" },
  { valor: "mes_atual", nome: "Mês", vs: "mês anterior" },
  { valor: "ano", nome: "Ano", vs: "ano passado" },
];

const STATUS = {
  idle: { nome: "ocioso", cor: "#a3abb6" },
  working: { nome: "trabalhando", cor: "#e5a82e" },
  success: { nome: "sucesso", cor: "#2ecc71" },
  error: { nome: "erro", cor: "#e74c3c" },
  // AI runs (conector_mcp): waiting for the person, and given up
  waiting: { nome: "aguardando validação", cor: "#5dade2" },
  abandoned: { nome: "não concluída", cor: "#6f7888" },
};

const MESES = ["jan", "fev", "mar", "abr", "mai", "jun", "jul", "ago", "set", "out", "nov", "dez"];
const reduzirMovimento = matchMedia("(prefers-reduced-motion: reduce)").matches;

let me = null;
let periodo = lerPeriodo();
let resultado = null;
let robos = new Map(); // id -> robot from /robos (live status)
let feed = []; // latest events, newest first
let eventosHora = []; // events of the last hour, for the live status chips
let partes = null; // the page's blocks, replaced one by one on each update
const mostrados = {}; // tile key -> number on screen, for the count-up

// ---- small helpers ----

function h(tag, props = {}, ...children) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(props || {})) {
    if (v === undefined || v === null || v === false) continue;
    if (k === "class") el.className = v;
    else if (k === "text") el.textContent = v;
    else if (k === "style") el.style.cssText = v;
    else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else el.setAttribute(k, v === true ? "" : v);
  }
  for (const c of children.flat()) {
    if (c === null || c === undefined || c === false) continue;
    el.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  return el;
}

function lerPeriodo() {
  try {
    const p = localStorage.getItem(PERIODO_KEY);
    if (PERIODOS.some((x) => x.valor === p)) return p;
  } catch {}
  return "mes_atual";
}

function salvarPreferencia(chave, valor) {
  try {
    localStorage.setItem(chave, valor);
  } catch {}
}

const fmtMilhar = new Intl.NumberFormat("pt-BR");

function milhar(n) {
  return fmtMilhar.format(Math.round(n));
}

function reais(centavos) {
  const v = (centavos || 0) / 100;
  return v.toLocaleString("pt-BR", {
    style: "currency",
    currency: "BRL",
    minimumFractionDigits: v >= 1000 ? 0 : 2,
    maximumFractionDigits: v >= 1000 ? 0 : 2,
  });
}

function horas(h) {
  if (!h) return "0 h";
  if (h < 10) return `${h.toLocaleString("pt-BR", { maximumFractionDigits: 1 })} h`;
  return `${milhar(h)} h`;
}

function porcentagem(x) {
  return `${Math.round(x * 100)}%`;
}

function dataCurta(iso) {
  const [, m, d] = iso.split("-").map(Number);
  return `${d} ${MESES[m - 1]}`;
}

function textoPeriodo(p) {
  if (!p) return "";
  if (p.de === p.ate) return dataCurta(p.de);
  const [a1] = p.de.split("-");
  const [a2] = p.ate.split("-");
  return `${dataCurta(p.de)}${a1 !== a2 ? ` ${a1}` : ""} a ${dataCurta(p.ate)}${a1 !== a2 ? ` ${a2}` : ""}`;
}

function tempoRelativo(iso) {
  if (!iso) return "";
  const s = (Date.now() - new Date(iso).getTime()) / 1000;
  if (s < 45) return "agora";
  if (s < 3600) return `há ${Math.round(s / 60)} min`;
  if (s < 6 * 3600) return `há ${Math.round(s / 3600)} h`;
  const d = new Date(iso);
  return `${String(d.getDate()).padStart(2, "0")}/${String(d.getMonth() + 1).padStart(2, "0")} ${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
}

// The robot's first sprite frame, pixel-sharp.
function avatarRobo(aparencia) {
  const look = ["classico", "cobra"].includes(aparencia) ? aparencia : "";
  return h("span", { class: `avatar-robo ${look}`, "aria-hidden": "true" });
}

function taxaSucesso(t) {
  const total = (t?.execucoes || 0) + (t?.erros || 0);
  return total ? t.execucoes / total : null;
}

// "▲ 12%" against the previous period; null when there's nothing to compare
function variacao(atual, anterior) {
  if (!anterior) return null;
  const d = (atual - anterior) / anterior;
  if (!isFinite(d)) return null;
  const pct = Math.round(Math.abs(d) * 100);
  if (pct === 0) return { texto: "= 0%", classe: "igual" };
  return d > 0 ? { texto: `▲ ${pct}%`, classe: "sobe" } : { texto: `▼ ${pct}%`, classe: "desce" };
}

// Counts a number on screen up (or down) to its new value.
function animarNumero(el, de, para, formatar) {
  if (reduzirMovimento || de === para || de === undefined) {
    el.textContent = formatar(para);
    return;
  }
  const inicio = performance.now();
  const dur = 900;
  const passo = (t) => {
    const k = Math.min(1, (t - inicio) / dur);
    const e = 1 - Math.pow(1 - k, 3);
    el.textContent = formatar(de + (para - de) * e);
    if (k < 1) requestAnimationFrame(passo);
  };
  requestAnimationFrame(passo);
  el.closest(".tile")?.classList.remove("subiu");
  if (para > de) {
    void el.offsetWidth;
    el.closest(".tile")?.classList.add("subiu");
  }
}

// ---- data ----

async function carregarResultados() {
  resultado = await api(`/metricas/resultados?periodo=${periodo}`);
}

async function carregarRobos() {
  const lista = await api("/robos");
  robos = new Map(lista.map((r) => [r.id, r]));
}

async function carregarFeed() {
  try {
    // enough to count the last hour, like the office's header does
    const eventos = await api("/eventos?limite=2000");
    feed = eventos.slice(-FEED_MAX).reverse();
    eventosHora = eventos;
    podarHora();
  } catch {
    feed = [];
  }
}

function podarHora() {
  const limite = Date.now() - 3600 * 1000;
  eventosHora = eventosHora.filter((e) => new Date(e.timestamp).getTime() >= limite);
}

// The office's header chips: robots working/idle now, runs in the last hour.
function montarChips() {
  const lista = [...robos.values()];
  const trabalhando = lista.filter((r) => r.status === "working").length;
  const chip = (cor, chave, n, texto) =>
    h("span", { class: "summary-chip", "data-chip": chave }, h("i", { class: "status-dot", style: `background:${cor}` }), h("b", { text: n }), ` ${texto}`);
  return h(
    "div",
    { class: "status-chips", id: "status-chips", title: "Escritório todo · sucessos e erros na última hora" },
    chip(STATUS.working.cor, "working", trabalhando, "trabalhando"),
    chip(STATUS.idle.cor, "idle", lista.length - trabalhando, "ociosos"),
    chip(STATUS.success.cor, "success", eventosHora.filter((e) => e.status === "success").length, "sucessos"),
    chip(STATUS.error.cor, "error", eventosHora.filter((e) => e.status === "error").length, "erros"),
  );
}

// redraws the chips; the one that changed gets a short highlight
function atualizarChips(status) {
  const atual = document.getElementById("status-chips");
  if (!atual) return;
  const novo = montarChips();
  atual.replaceWith(novo);
  const alvo = status === "idle" ? "working" : status;
  const el = novo.querySelector(`[data-chip="${alvo}"]`);
  if (el && !reduzirMovimento) el.classList.add("bump");
}

// ---- rendering ----

function render() {
  const main = document.getElementById("painel");
  if (!me.cliente) {
    main.replaceChildren(
      h("div", { class: "card painel-vazio" }, h("h2", { text: "Nenhum cliente cadastrado" }), h("p", {}, "Crie o primeiro cliente em ", h("a", { href: "/admin.html", text: "Administração" }), ".")),
    );
    return;
  }
  const info = PERIODOS.find((p) => p.valor === periodo);
  document.getElementById("tv-periodo").textContent = `${info.nome} · ${textoPeriodo(resultado.periodo)}`;

  // the period picker lives in the fixed header; phones get a copy above
  // the numbers (the header has no room there)
  document.getElementById("periodos-topo").replaceChildren(...montarPeriodos());

  // Built once; later updates fill the cards in place, so the embedded
  // office (an iframe, which would reload if moved) stays where it is.
  if (!partes) {
    partes = {
      topo: h("div", { class: "painel-topo" }),
      edicao: montarBarraEdicao(),
      grade: h("div", { class: "painel-cards" }),
      avisos: h("div", { hidden: true }),
      cards: {}, // card id -> { item, conteudo }
    };
    main.replaceChildren(partes.topo, partes.edicao, partes.grade, partes.avisos);
  }
  const { tiles, comparar } = tilesDoPeriodo();
  garantirCards([...tiles.map((t) => t.chave), "ranking", "grafico", "lado"]);

  partes.topo.replaceChildren(...montarPeriodos());
  for (const t of tiles) preencher(t.chave, montarTile(t, comparar, info));
  preencher("ranking", montarRanking());
  preencher("grafico", montarGrafico());
  if (MIX) {
    if (!partes.cards.lado.conteudo.firstChild) preencher("lado", montarEscritorio());
  } else {
    preencher("lado", montarAoVivo());
  }
  trocar("avisos", montarAvisos() || h("div", { hidden: true }));
  ajustarAltura();
}

function trocar(chave, novo) {
  partes[chave].replaceWith(novo);
  partes[chave] = novo;
}

function preencher(id, conteudo) {
  partes.cards[id].conteudo.replaceChildren(conteudo);
  if (id === "grafico") observarGrafico();
}

// ---- Mix: the live office, one sector at a time ----

function montarEscritorio() {
  const comandar = (acao) => document.getElementById("escritorio-quadro")?.contentWindow?.postMessage({ tipo: "colmeia:carrossel", acao }, location.origin);
  const quadro = h("iframe", {
    id: "escritorio-quadro",
    src: "/?embutido=carrossel",
    title: "Escritório ao vivo, um setor por vez",
    tabindex: "-1",
  });
  quadro.addEventListener("load", () => {
    try {
      quadro.contentWindow.addEventListener("pointermove", acordarTv);
    } catch {}
  });
  return h(
    "section",
    { class: "card escritorio-vivo" },
    h(
      "div",
      { class: "card-titulo" },
      h(
        "h2",
        {},
        h("i", { class: "pulso-vivo", "aria-hidden": "true" }),
        h("span", { class: "escritorio-setor", id: "escritorio-setor", text: "Ao vivo" }),
      ),
      montarChips(),
      h(
        "div",
        { class: "escritorio-controles" },
        h("span", { class: "escritorio-pontos", id: "escritorio-pontos", "aria-hidden": "true" }),
        h("button", { class: "header-pill", type: "button", "aria-label": "Setor anterior", text: "◀", onclick: () => comandar("anterior") }),
        h("button", { class: "header-pill", type: "button", "aria-label": "Próximo setor", text: "▶", onclick: () => comandar("proximo") }),
      ),
    ),
    // the carousel holds still while the mouse is over the office
    h(
      "div",
      { class: "escritorio-moldura", onmouseenter: () => comandar("pausar"), onmouseleave: () => comandar("retomar") },
      quadro,
    ),
  );
}

// The office tells which sector is on screen (see game.js, EMBUTIDO).
function receberSetor(dados) {
  const titulo = document.getElementById("escritorio-setor");
  if (titulo) titulo.textContent = dados.setor ? `Ao vivo: ${dados.setor}` : "Ao vivo";
  const pontos = document.getElementById("escritorio-pontos");
  if (pontos) {
    pontos.replaceChildren(...Array.from({ length: dados.total || 0 }, (_, i) => h("i", { class: i === dados.indice ? "atual" : "" })));
  }
}

function montarPeriodos() {
  return [
    h(
      "div",
      { class: "periodos", role: "group", "aria-label": "Período" },
      PERIODOS.map((p) =>
        h("button", {
          type: "button",
          text: p.nome,
          "aria-pressed": String(p.valor === periodo),
          onclick: () => trocarPeriodo(p.valor),
        }),
      ),
    ),
    h("span", { class: "painel-datas", text: textoPeriodo(resultado.periodo) }),
  ];
}

// The big numbers of the period, one card each.
function tilesDoPeriodo() {
  const t = resultado.total;
  const a = resultado.anterior?.total;
  const comparar = !!(a && a.execucoes + a.erros > 0);
  const comValor = resultado.mostra_valor && resultado.robos.some((r) => r.valor_centavos);
  const taxa = taxaSucesso(t);
  const taxaAnt = comparar ? taxaSucesso(a) : null;

  const tiles = [];
  if (comValor) tiles.push({ chave: "valor", numero: t.valor_centavos, ant: a?.valor_centavos, fmt: reais, rotulo: "economizados", heroi: true });
  tiles.push({ chave: "horas", numero: t.horas, ant: a?.horas, fmt: horas, rotulo: "de trabalho manual economizadas", heroi: !comValor });
  tiles.push({ chave: "execucoes", numero: t.execucoes, ant: a?.execucoes, fmt: milhar, rotulo: "execuções com sucesso" });
  tiles.push({
    chave: "taxa",
    numero: taxa ?? 0,
    fmt: (x) => (taxa === null ? "—" : porcentagem(x)),
    rotulo: "de sucesso",
    variacaoPontos: taxa !== null && taxaAnt !== null ? Math.round((taxa - taxaAnt) * 100) : null,
  });
  return { tiles, comparar };
}

// The coin (sons.js) when the main number goes up after an execution: never
// on the first load or a period change (nothing shown yet), at most once
// every few seconds when several robots finish together, and not from a tab
// in the background. Browsers only allow sound after a first tap or key on
// the page, which unlocks it below; until then it stays silent.
let ultimaMoeda = 0;

function tocarMoeda() {
  const agora = Date.now();
  if (document.hidden || agora - ultimaMoeda < 2500) return;
  if (typeof tocarSom !== "function" || typeof somCtx === "undefined" || somCtx?.state !== "running") return;
  ultimaMoeda = agora;
  tocarSom("moeda");
}

function liberarSom() {
  if (typeof somAudio === "function" && somLigado) somAudio();
}
addEventListener("pointerdown", liberarSom, { capture: true });
addEventListener("keydown", liberarSom, { capture: true });

function montarTile(tile, comparar, info) {
  const numero = h("div", { class: "tile-numero" });
  if (tile.heroi && mostrados[tile.chave] !== undefined && tile.numero > mostrados[tile.chave]) tocarMoeda();
  animarNumero(numero, mostrados[tile.chave], tile.numero, tile.fmt);
  mostrados[tile.chave] = tile.numero;
  let v = null;
  if (tile.variacaoPontos != null) {
    const p = tile.variacaoPontos;
    v = p === 0 ? { texto: "= 0 p.p.", classe: "igual" } : { texto: `${p > 0 ? "▲" : "▼"} ${Math.abs(p)} p.p.`, classe: p > 0 ? "sobe" : "desce" };
  } else if (comparar && tile.ant !== undefined) {
    v = variacao(tile.numero, tile.ant);
  }
  return h(
    "div",
    { class: `tile${tile.heroi ? " heroi" : ""}` },
    h(
      "div",
      { class: "tile-corpo" },
      numero,
      h("div", { class: "tile-rotulo", text: tile.rotulo }),
      v && h("div", { class: `tile-variacao ${v.classe}` }, v.texto, h("span", { class: "tile-vs", text: ` vs. ${info.vs}` })),
    ),
  );
}

function linhasRanking() {
  const comValor = resultado.mostra_valor && resultado.robos.some((r) => r.valor_centavos);
  const medida = (r) => (comValor ? r.valor_centavos || 0 : r.horas || 0);
  const linhas = resultado.robos.map((r) => ({ ...r, medida: medida(r), vivo: robos.get(r.id) }));
  linhas.sort((x, y) => y.medida - x.medida || y.execucoes - x.execucoes || x.nome.localeCompare(y.nome));
  return { linhas, comValor, max: Math.max(1, ...linhas.map((l) => l.medida)) };
}

function montarRanking() {
  const { linhas, comValor, max } = linhasRanking();
  return h(
    "section",
    { class: "card ranking" },
    h("div", { class: "card-titulo" }, h("h2", { text: "Economia por robô" }), h("span", { class: "muted", text: comValor ? "em R$ e horas" : "em horas" })),
    linhas.length
      ? h(
          "ol",
          { class: "ranking-lista" },
          linhas.map((l) => {
            const status = STATUS[l.vivo?.status] || STATUS.idle;
            const total = l.execucoes + l.erros;
            return h(
              "li",
              {
                class: `ranking-item${l.configurado ? "" : " sem-config"}`,
                "data-robo": l.id,
              },
              h("span", { class: "ranking-avatar" }, avatarRobo(l.vivo?.aparencia), h("i", { class: "status-ponto", style: `background:${status.cor}`, title: status.nome })),
              h(
                "div",
                { class: "ranking-nome" },
                h("strong", { text: l.nome }),
                h("span", { class: "muted", text: `${l.setor} · ${milhar(l.execucoes)} com sucesso${total ? ` · ${porcentagem(l.execucoes / total)}` : ""}` }),
                l.configurado && h("span", { class: "ranking-barra" }, h("i", { style: `width:${Math.max(2, (l.medida / max) * 100)}%` })),
              ),
              h(
                "div",
                { class: "ranking-valor" },
                l.configurado
                  ? [comValor && h("strong", { text: reais(l.valor_centavos || 0) }), h(comValor ? "span" : "strong", { text: horas(l.horas) })]
                  : h("span", { class: "muted", text: "economia não configurada" }),
              ),
            );
          }),
        )
      : h("p", { class: "muted", text: "Nenhum robô cadastrado ainda." }),
  );
}

// Bars of the savings over the period (one series, in the brand color).
function montarGrafico() {
  const serie = resultado.serie?.pontos || [];
  if (serie.length < 2) {
    return h(
      "section",
      { class: "card grafico" },
      h("div", { class: "card-titulo" }, h("h2", { text: "Economia ao longo do período" })),
      h("p", { class: "muted grafico-vazio", text: "O gráfico mostra a economia dia a dia: escolha 7 dias, Mês ou Ano." }),
    );
  }
  const gran = resultado.serie.granularidade; // "dia" | "semana" | "mes"
  const rotuloX = (iso) => {
    if (gran === "mes") {
      const [a, m] = iso.split("-");
      return `${MESES[Number(m) - 1]} ${a.slice(2)}`;
    }
    return dataCurta(iso);
  };
  const quando = (iso) => (gran === "semana" ? `semana de ${dataCurta(iso)}` : gran === "mes" ? rotuloX(iso) : dataCurta(iso));
  const comValor = resultado.mostra_valor && serie.some((p) => p.valor_centavos);
  const valor = (p) => (comValor ? p.valor_centavos || 0 : p.horas || 0);
  const fmt = comValor ? reais : horas;
  const max = Math.max(...serie.map(valor));
  const topo = max > 0 ? max : 1;
  const hoje = resultado.periodo.ate;

  const barras = h(
    "div",
    { class: "grafico-barras" },
    serie.map((p, i) => {
      const parcial = i === serie.length - 1 && hoje >= p.inicio;
      const rotulo = `${quando(p.inicio)}: ${fmt(valor(p))}${parcial ? " (até agora)" : ""}`;
      return h(
        "div",
        { class: "grafico-coluna", tabindex: "0", "aria-label": rotulo, "data-dica": rotulo, "data-x": rotuloX(p.inicio) },
        h("i", { class: parcial ? "parcial" : "", style: `height:${Math.max(valor(p) > 0 ? 2 : 0, (valor(p) / topo) * 100)}%` }),
        h("span", { class: "grafico-x" }),
      );
    }),
  );
  return h(
    "section",
    { class: "card grafico" },
    h("div", { class: "card-titulo" }, h("h2", { text: "Economia ao longo do período" }), h("span", { class: "muted", text: `pico de ${fmt(max)}` })),
    h("div", { class: "grafico-area", role: "img", "aria-label": `Economia por ${gran === "mes" ? "mês" : gran}, máximo de ${fmt(max)}` }, barras),
  );
}

// x labels: as many as fit the card's width (it can be resized)
const observadorGrafico = typeof ResizeObserver === "undefined" ? null : new ResizeObserver(ajustarRotulosGrafico);

function observarGrafico() {
  const area = document.querySelector(".grafico-area");
  if (!observadorGrafico) return ajustarRotulosGrafico();
  observadorGrafico.disconnect();
  if (area) observadorGrafico.observe(area);
}

function ajustarRotulosGrafico() {
  const area = document.querySelector(".grafico-area");
  if (!area) return;
  const colunas = area.querySelectorAll(".grafico-coluna");
  const larguraRotulo = 56 * layout.escala;
  const cabem = Math.max(1, Math.floor(area.clientWidth / larguraRotulo));
  const passo = Math.ceil(colunas.length / cabem);
  colunas.forEach((c, i) => {
    c.querySelector(".grafico-x").textContent = i % passo === 0 ? c.dataset.x : "";
  });
}

function montarAoVivo() {
  const lista = [...robos.values()];
  const trabalhando = lista.filter((r) => r.status === "working").length;
  const comErro = lista.filter((r) => r.status === "error").length;
  return h(
    "section",
    { class: "card ao-vivo" },
    h("div", { class: "card-titulo" }, h("h2", {}, h("i", { class: "pulso-vivo", "aria-hidden": "true" }), "Ao vivo")),
    h(
      "div",
      { class: "ao-vivo-resumo" },
      h("span", {}, h("b", { text: trabalhando }), " trabalhando"),
      h("span", {}, h("b", { text: lista.length - trabalhando - comErro }), " ociosos"),
      comErro > 0 && h("span", { class: "com-erro" }, h("b", { text: comErro }), " com erro"),
    ),
    // the list scrolls inside the card, which takes the height of its row
    h(
      "div",
      { class: "feed-caixa" },
      feed.length ? h("ol", { class: "feed", id: "feed" }, feed.map((e) => itemFeed(e))) : h("p", { class: "muted", id: "feed", text: "Nenhuma execução ainda." }),
    ),
  );
}

function itemFeed(e, novo = false) {
  const status = STATUS[e.status] || STATUS.idle;
  const robo = robos.get(e.robo_id);
  return h(
    "li",
    { class: `feed-item${novo ? " novo" : ""}` },
    h("i", { class: "status-ponto", style: `background:${status.cor}` }),
    h(
      "div",
      { class: "feed-texto" },
      h("strong", { text: robo?.nome || e.robo_id }),
      h("span", { class: `feed-status s-${e.status}`, text: status.nome }),
      e.status === "error" && e.mensagem && h("small", { class: "feed-msg", text: e.mensagem }),
    ),
    h("time", { datetime: e.timestamp, text: tempoRelativo(e.timestamp) }),
  );
}

function montarAvisos() {
  const av = resultado.avisos || {};
  if (!me.pode_editar || !av.nao_configurados) return null;
  const n = av.nao_configurados;
  return h(
    "p",
    { class: "painel-aviso" },
    `${n} ${n === 1 ? "robô ainda não conta" : "robôs ainda não contam"} economia. `,
    h("a", { href: "/admin.html#tempos", text: "Configurar o tempo por robô" }),
  );
}

// ---- free layout: move and resize the cards (GridStack) ----
//
// The screen is a grid of LAYOUT_COLUNAS columns and at least LAYOUT_LINHAS
// rows whose height follows the window, so a layout fills any screen (Full
// HD or 4K TV) with no scrolling. A card dropped lower pushes the others
// down; the rows then shrink so everything still fits. Each browser keeps its own layout (localStorage), per client,
// view (Painel/Mix) and set of cards. Narrow screens stack the cards.

const LAYOUT_COLUNAS = 12;
const LAYOUT_LINHAS = 24;
const LAYOUT_MARGEM = 9; // half the gap between cards
const MIN_CELULA = 22; // below this the page scrolls instead
const ALTURA_MIN_NUMERO = 70; // a number card shorter than this can't show its text: the page scrolls instead
const LARGURA_PILHA = 900; // narrower than this: cards stacked, no editing
const CARDS_NUMERO = ["valor", "horas", "execucoes", "taxa"];
const ESCALAS = [0.8, 0.9, 1, 1.1, 1.25, 1.4, 1.6, 1.8];
const ESCALA_KEY = "colmeia:painel-texto";

const layout = { grade: null, editando: false, ids: [], escala: lerEscala() };

function lerEscala() {
  try {
    const v = Number(localStorage.getItem(ESCALA_KEY));
    if (ESCALAS.includes(v)) return v;
  } catch {}
  return 1;
}

function chaveLayout() {
  const conjunto = layout.ids.includes("valor") ? "com-valor" : "sem-valor";
  return `colmeia:painel-layout:${me.cliente.slug}:${MIX ? "mix" : "painel"}:${conjunto}`;
}

function minimos(id) {
  if (CARDS_NUMERO.includes(id)) return { minW: 2, minH: 3 };
  if (id === "lado") return MIX ? { minW: 4, minH: 8 } : { minW: 2, minH: 6 };
  return { minW: 3, minH: 5 };
}

function layoutPadrao(ids) {
  const numeros = ids.filter((id) => CARDS_NUMERO.includes(id));
  const w = LAYOUT_COLUNAS / numeros.length;
  const itens = numeros.map((id, i) => ({ id, x: i * w, y: 0, w, h: 4 }));
  if (MIX) {
    // the office gets most of the room
    itens.push({ id: "ranking", x: 0, y: 4, w: 5, h: 11 }, { id: "grafico", x: 0, y: 15, w: 5, h: 9 }, { id: "lado", x: 5, y: 4, w: 7, h: 20 });
  } else {
    itens.push({ id: "ranking", x: 0, y: 4, w: 5, h: 20 }, { id: "grafico", x: 5, y: 4, w: 4, h: 20 }, { id: "lado", x: 9, y: 4, w: 3, h: 20 });
  }
  return itens;
}

// the saved layout, if it still fits these cards and this grid
function layoutSalvo(ids) {
  let itens;
  try {
    itens = JSON.parse(localStorage.getItem(chaveLayout()) || "null");
  } catch {
    return null;
  }
  if (!Array.isArray(itens) || itens.length !== ids.length) return null;
  const ocupado = new Set();
  for (const id of ids) {
    const it = itens.find((x) => x && x.id === id);
    if (!it || ![it.x, it.y, it.w, it.h].every(Number.isInteger)) return null;
    const m = minimos(id);
    if (it.x < 0 || it.y < 0 || it.w < m.minW || it.h < m.minH) return null;
    if (it.x + it.w > LAYOUT_COLUNAS || it.y + it.h > LAYOUT_LINHAS * 8) return null;
    for (let x = it.x; x < it.x + it.w; x++) {
      for (let y = it.y; y < it.y + it.h; y++) {
        if (ocupado.has(`${x},${y}`)) return null;
        ocupado.add(`${x},${y}`);
      }
    }
  }
  return itens;
}

function salvarLayout() {
  if (!layout.grade) return;
  const itens = layout.grade.save(false).map(({ id, x, y, w, h }) => ({ id, x: x || 0, y: y || 0, w: w || 1, h: h || 1 }));
  salvarPreferencia(chaveLayout(), JSON.stringify(itens));
}

// Creates the cards these ids need and drops the others (the R$ card comes
// and goes with the client's settings). New cards keep the default order,
// which the stacked layout follows; the office's card is never moved.
function garantirCards(ids) {
  const atuais = Object.keys(partes.cards);
  if (ids.length === atuais.length && ids.every((id) => partes.cards[id])) return;
  desmontarGrade();
  for (const id of atuais) {
    if (!ids.includes(id)) {
      partes.cards[id].item.remove();
      delete partes.cards[id];
    }
  }
  ids.forEach((id, i) => {
    if (partes.cards[id]) return;
    const conteudo = h("div", { class: "grid-stack-item-content" });
    partes.cards[id] = { item: h("div", { class: "grid-stack-item", "gs-id": id, "data-card": id }, conteudo), conteudo };
    const proximo = ids.slice(i + 1).map((x) => partes.cards[x]?.item).find((el) => el?.parentNode);
    partes.grade.insertBefore(partes.cards[id].item, proximo || null);
  });
  layout.ids = ids;
  montarGrade();
}

function usarGrade() {
  return typeof GridStack !== "undefined" && innerWidth >= LARGURA_PILHA;
}

function montarGrade() {
  if (!usarGrade()) {
    partes.grade.classList.add("pilha");
    partes.grade.classList.remove("grid-stack");
    for (const { item } of Object.values(partes.cards)) {
      for (const prop of ["top", "left", "width", "height"]) item.style.removeProperty(prop);
    }
    if (layout.editando) alternarEdicao(false);
    return;
  }
  partes.grade.classList.remove("pilha");
  const itens = layoutSalvo(layout.ids) || layoutPadrao(layout.ids);
  for (const it of itens) {
    const el = partes.cards[it.id].item;
    const m = minimos(it.id);
    for (const [k, v] of Object.entries({ x: it.x, y: it.y, w: it.w, h: it.h, "min-w": m.minW, "min-h": m.minH })) el.setAttribute(`gs-${k}`, v);
  }
  layout.grade = GridStack.init(
    {
      column: LAYOUT_COLUNAS,
      cellHeight: alturaCelula(),
      margin: LAYOUT_MARGEM,
      float: false, // cards rise to fill the gaps, like Grafana's dashboards
      minRow: LAYOUT_LINHAS,
      staticGrid: !layout.editando,
      animate: true,
      resizable: { handles: "n,ne,e,se,s,sw,w,nw" },
    },
    partes.grade,
  );
  layout.grade.on("change", () => {
    salvarLayout();
    ajustarAltura();
  });
}

function desmontarGrade() {
  if (!layout.grade) return;
  layout.grade.destroy(false); // keeps the cards (and the office) in the page
  layout.grade = null;
}

// the cells' height that makes the grid fill the window below the header
function alturaCelula() {
  const main = document.getElementById("painel");
  const topo = partes.grade.getBoundingClientRect().top + scrollY;
  const avisos = partes.avisos.hidden ? 0 : partes.avisos.offsetHeight + 12;
  const livre = innerHeight - topo - parseFloat(getComputedStyle(main).paddingBottom) - avisos;
  const linhas = Math.max(LAYOUT_LINHAS, layout.grade?.getRow() || linhasDoLayout());
  return Math.max(MIN_CELULA, celulaMinimaNumeros(), Math.floor(livre / linhas));
}

// the cell height that keeps the shortest number card at ALTURA_MIN_NUMERO
function celulaMinimaNumeros() {
  const alturas = layout.ids
    .filter((id) => CARDS_NUMERO.includes(id) && partes.cards[id])
    .map((id) => Number(partes.cards[id].item.getAttribute("gs-h")))
    .filter((n) => n > 0);
  if (!alturas.length) return 0;
  return Math.ceil((ALTURA_MIN_NUMERO + 2 * LAYOUT_MARGEM) / Math.min(...alturas));
}

// rows the layout about to be loaded uses (before the grid exists)
function linhasDoLayout() {
  return Math.max(0, ...[...partes.grade.children].map((el) => Number(el.getAttribute("gs-y")) + Number(el.getAttribute("gs-h")) || 0));
}

// after anything that changes the room left for the grid
function ajustarAltura() {
  if (!partes) return;
  if (usarGrade() !== !!layout.grade) {
    desmontarGrade();
    montarGrade();
    return;
  }
  if (layout.grade) layout.grade.cellHeight(alturaCelula());
}

function alternarEdicao(ligar = !layout.editando) {
  if (ligar && !layout.grade) return;
  layout.editando = ligar;
  document.body.classList.toggle("editando-painel", ligar);
  for (const id of ["personalizar", "tv-personalizar"]) document.getElementById(id)?.setAttribute("aria-pressed", String(ligar));
  if (partes) partes.edicao.hidden = !ligar;
  layout.grade?.setStatic(!ligar);
  if (ligar) {
    document.body.classList.remove("tv-parado");
    clearTimeout(timerCursor);
    document.getElementById("painel-dica").hidden = true;
  }
  ajustarAltura();
}

function voltarAoPadrao() {
  try {
    localStorage.removeItem(chaveLayout());
  } catch {}
  desmontarGrade();
  montarGrade();
  mudarEscala(1, true);
}

function mudarEscala(valor, absoluto = false) {
  const i = ESCALAS.indexOf(layout.escala);
  layout.escala = absoluto ? valor : ESCALAS[Math.max(0, Math.min(ESCALAS.length - 1, i + valor))];
  salvarPreferencia(ESCALA_KEY, String(layout.escala));
  aplicarEscala();
}

function aplicarEscala() {
  document.body.style.setProperty("--escala", layout.escala);
  const saida = document.getElementById("escala-valor");
  if (saida) saida.textContent = `${Math.round(layout.escala * 100)}%`;
  ajustarRotulosGrafico();
}

function montarBarraEdicao() {
  const barra = h(
    "div",
    { class: "painel-edicao", hidden: true, role: "region", "aria-label": "Personalizar o painel" },
    h("span", { class: "painel-edicao-dica" }, h("b", { text: "Personalizando: " }), "arraste um card para mover e puxe as bordas para redimensionar. Fica salvo nesta tela."),
    h(
      "div",
      { class: "painel-edicao-acoes" },
      h(
        "span",
        { class: "painel-edicao-texto", role: "group", "aria-label": "Tamanho do texto" },
        "Texto",
        h("button", { class: "header-pill", type: "button", "aria-label": "Diminuir o texto", text: "A−", onclick: () => mudarEscala(-1) }),
        h("output", { id: "escala-valor" }),
        h("button", { class: "header-pill", type: "button", "aria-label": "Aumentar o texto", text: "A+", onclick: () => mudarEscala(1) }),
      ),
      h("button", { class: "header-pill", type: "button", text: "Voltar ao padrão", onclick: voltarAoPadrao }),
      h("button", { class: "header-pill concluir", type: "button", text: "Concluir", onclick: () => alternarEdicao(false) }),
    ),
  );
  barra.querySelector("#escala-valor").textContent = `${Math.round(layout.escala * 100)}%`;
  return barra;
}

function configurarLayout() {
  aplicarEscala();
  for (const id of ["personalizar", "tv-personalizar"]) document.getElementById(id).onclick = () => alternarEdicao();
  let quadro = 0;
  addEventListener("resize", () => {
    cancelAnimationFrame(quadro);
    quadro = requestAnimationFrame(ajustarAltura);
  });
}

// ---- live updates ----

let timerAtualizar = null;

// a burst of runs finishing becomes one refresh
function agendarAtualizacao() {
  clearTimeout(timerAtualizar);
  timerAtualizar = setTimeout(async () => {
    const antes = new Map((resultado?.robos || []).map((r) => [r.id, `${r.execucoes}|${r.horas}`]));
    try {
      await carregarResultados();
    } catch {
      return;
    }
    render();
    for (const r of resultado.robos) {
      if (antes.has(r.id) && antes.get(r.id) !== `${r.execucoes}|${r.horas}`) {
        document.querySelector(`.ranking-item[data-robo="${CSS.escape(r.id)}"]`)?.classList.add("atualizou");
      }
    }
  }, 1500);
}

function receberEvento(e) {
  const robo = robos.get(e.robo_id);
  if (robo) {
    robo.status = e.status;
    robo.status_em = e.timestamp;
  }
  feed.unshift(e);
  feed = feed.slice(0, FEED_MAX);

  // update only the live bits now; the numbers refresh after the burst
  const ponto = document.querySelector(`.ranking-item[data-robo="${CSS.escape(e.robo_id)}"] .status-ponto`);
  if (ponto) {
    const s = STATUS[e.status] || STATUS.idle;
    ponto.style.background = s.cor;
    ponto.title = s.nome;
  }
  if (!MIX && partes?.cards.lado) {
    const novo = montarAoVivo();
    novo.querySelector(".feed-item")?.classList.add("novo");
    preencher("lado", novo);
  }
  eventosHora.push(e);
  atualizarChips(e.status);
  if (e.status === "success" || e.status === "error") agendarAtualizacao();
}

function conectar() {
  const conn = document.getElementById("conn-status");
  const ws = new WebSocket(WS_URL);
  ws.onopen = async () => {
    conn.textContent = "ao vivo";
    conn.title = "Ao vivo: o painel atualiza a cada execução";
    conn.className = "connected";
  };
  ws.onclose = (e) => {
    if (e.code === 4401) return irParaLogin();
    conn.textContent = "reconectando...";
    conn.title = "Sem conexão: tentando reconectar";
    conn.className = "disconnected";
    setTimeout(async () => {
      // events may have been missed while offline
      try {
        await Promise.all([carregarRobos(), carregarResultados(), carregarFeed()]);
        render();
      } catch {}
      conectar();
    }, 3000);
  };
  ws.onmessage = async (msg) => {
    const e = JSON.parse(msg.data);
    if (e.tipo === "tela") return mensagemDaTela(me, e);
    if (e.tipo === "decoracao") return; // the embedded office handles its own
    if (e.tipo === "cadastro" || e.tipo === "metricas") {
      try {
        if (e.tipo === "cadastro") {
          me = await api("/auth/me");
          aplicarMarcaDoCliente();
          await carregarRobos();
        }
        await carregarResultados();
        render();
      } catch {}
      return;
    }
    if (e.robo_id) receberEvento(e);
  };
}

async function trocarPeriodo(p) {
  if (p === periodo) return;
  periodo = p;
  salvarPreferencia(PERIODO_KEY, p);
  for (const k in mostrados) delete mostrados[k]; // a new period doesn't count up
  try {
    await carregarResultados();
  } catch (err) {
    return;
  }
  render();
}

// ---- tooltip on the chart bars ----

function configurarDica() {
  const dica = document.getElementById("painel-dica");
  const mostrar = (alvo) => {
    const texto = alvo?.dataset?.dica;
    if (!texto || layout.editando) return (dica.hidden = true);
    dica.textContent = texto;
    dica.hidden = false;
    const r = alvo.querySelector("i").getBoundingClientRect();
    const d = dica.getBoundingClientRect();
    dica.style.left = `${Math.max(8, Math.min(innerWidth - d.width - 8, r.left + r.width / 2 - d.width / 2))}px`;
    dica.style.top = `${Math.max(8, r.top - d.height - 8)}px`;
  };
  document.addEventListener("pointerover", (e) => mostrar(e.target.closest?.(".grafico-coluna")));
  document.addEventListener("focusin", (e) => mostrar(e.target.closest?.(".grafico-coluna")));
  document.addEventListener("focusout", () => (dica.hidden = true));
  addEventListener("scroll", () => (dica.hidden = true), { passive: true });
}

// ---- TV mode ----

let timerCursor = null;

function entrarTv() {
  document.body.classList.add("tv");
  document.documentElement.requestFullscreen?.().catch(() => {});
  atualizarRelogio();
  atualizarClima();
  requestAnimationFrame(ajustarAltura);
}

function sairTv() {
  // a paired TV stays in TV mode
  if (document.body.classList.contains("tela-pareada")) return;
  document.body.classList.remove("tv", "tv-parado");
  if (document.fullscreenElement) document.exitFullscreen?.().catch(() => {});
  requestAnimationFrame(ajustarAltura);
}

function atualizarRelogio() {
  const agora = new Date();
  document.getElementById("tv-relogio").textContent = agora.toLocaleTimeString("pt-BR", { hour: "2-digit", minute: "2-digit" });
}

// the weather where the screen is (the server finds the place from the
// connection; null without it), shown next to the clock only in TV mode
const CLIMA_A_CADA_MS = 30 * 60 * 1000;
let climaEm = 0;

async function atualizarClima() {
  if (!document.body.classList.contains("tv") || Date.now() - climaEm < CLIMA_A_CADA_MS) return;
  climaEm = Date.now();
  const el = document.getElementById("tv-clima");
  let clima = null;
  try {
    clima = (await api("/clima", { redirectOn401: false })).clima;
  } catch {}
  if (!clima) {
    el.hidden = true;
    return;
  }
  el.replaceChildren(
    clima.icone && h("span", { text: clima.icone }),
    h("span", { class: "tv-clima-temp", text: `${clima.temperatura}°` }),
    clima.condicao && h("span", { class: "tv-clima-condicao", text: clima.condicao }),
    clima.cidade && h("span", { text: `· ${clima.cidade}` }),
  );
  el.hidden = false;
}

// the cursor and the buttons but 🔊 hide while the mouse rests; in the Mix
// the office's iframe tells too (it is same-origin), or a mouse over it
// would never bring them back
function acordarTv() {
  if (!document.body.classList.contains("tv")) return;
  document.body.classList.remove("tv-parado");
  clearTimeout(timerCursor);
  if (layout.editando) return;
  timerCursor = setTimeout(() => document.body.classList.add("tv-parado"), 3000);
}

function configurarTv() {
  document.getElementById("tv-mode").onclick = entrarTv;
  document.getElementById("tv-sair").onclick = sairTv;
  document.addEventListener("keydown", (e) => {
    if (e.key !== "Escape") return;
    if (layout.editando) alternarEdicao(false);
    else if (document.body.classList.contains("tv")) sairTv();
  });
  document.addEventListener("fullscreenchange", () => {
    if (!document.fullscreenElement && document.body.classList.contains("tv")) sairTv();
  });
  document.addEventListener("pointermove", acordarTv);
  setInterval(atualizarRelogio, 15000);
  setInterval(atualizarClima, 60000);
}

// ---- start ----

function aplicarMarcaDoCliente() {
  aplicarMarca(me.cliente);
  const marca = me.cliente || { nome: "Colmeia RPA" };
  preencherMarca(document.getElementById("brand"), marca, "Painel de robôs");
  preencherMarca(document.getElementById("tv-marca"), marca, null);
  document.title = `${me.cliente ? me.cliente.nome : "Colmeia RPA"} · Painel de Robôs`;
}

async function iniciar() {
  me = await api("/auth/me");
  if (seguirTela(me)) return;
  aplicarMarcaDoCliente();
  montarMenuUsuario(me, { paginaAtual: "painel" });
  for (const a of document.querySelectorAll(".vista-switch a")) {
    a.toggleAttribute("aria-current", a.dataset.vista === (MIX ? "mix" : "painel"));
    if (a.hasAttribute("aria-current")) a.setAttribute("aria-current", "page");
    a.addEventListener("click", () => salvarPreferencia(VISTA_KEY, a.dataset.vista));
  }
  if (MIX) {
    window.addEventListener("message", (e) => {
      if (e.origin === location.origin && e.data?.tipo === "colmeia:setor") receberSetor(e.data);
    });
  }
  configurarTv();
  // ?tv=1 opens straight in TV mode (paired TVs); fullscreen needs a click
  if (new URLSearchParams(location.search).has("tv")) entrarTv();
  configurarDica();
  configurarLayout();
  if (!me.cliente) return render();
  await Promise.all([carregarRobos(), carregarResultados(), carregarFeed()]);
  render();
  conectar();
  // relative times move on; the period's numbers also follow the clock
  setInterval(() => {
    for (const t of document.querySelectorAll(".feed time")) t.textContent = tempoRelativo(t.getAttribute("datetime"));
  }, 30000);
  setInterval(agendarAtualizacao, 5 * 60 * 1000);
  // runs older than an hour leave the chips
  setInterval(() => {
    podarHora();
    atualizarChips();
  }, 30000);
}

iniciar();

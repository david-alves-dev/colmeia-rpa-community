// Administration > Economia: savings results (everyone in the client) and
// the settings behind them (admins): reference costs per role and the
// minutes of manual work each robot replaces.
//
// Loaded before admin.js, which lists these pages in its menu; the helpers
// used here (h, api, cabecalho, campo, toast, acao, doCliente...) live there.

const PERIODOS_RESULTADO = [
  { key: "mes_atual", label: "Mês atual" },
  { key: "mes_anterior", label: "Mês anterior" },
  { key: "3m", label: "Últimos 3 meses" },
  { key: "6m", label: "Últimos 6 meses" },
  { key: "12m", label: "Últimos 12 meses" },
  { key: "personalizado", label: "Personalizado" },
];
const HORAS_DIA_UTIL = 8;

const formatoReais = new Intl.NumberFormat("pt-BR", { style: "currency", currency: "BRL" });
const formatoNumero = new Intl.NumberFormat("pt-BR", { maximumFractionDigits: 1 });

function reais(centavos) {
  return centavos == null ? "—" : formatoReais.format(centavos / 100);
}

function horasTexto(horas) {
  if (!horas) return "0 h";
  if (horas < 1) return `${Math.round(horas * 60)} min`;
  return `${formatoNumero.format(horas)} h`;
}

function dataBr(iso) {
  const [a, m, d] = iso.split("-");
  return `${d}/${m}/${a}`;
}

// "45,50" or "45.50" or "R$ 1.234,56" -> centavos; null when not a number
function centavosDe(texto) {
  let t = String(texto).replace(/[^\d,.-]/g, "");
  if (t.includes(",")) t = t.replace(/\./g, "").replace(",", ".");
  const v = Number(t);
  return Number.isFinite(v) && v > 0 ? Math.round(v * 100) : null;
}

function lembrar(chave, valor) {
  try {
    if (valor === undefined) return localStorage.getItem(chave);
    localStorage.setItem(chave, valor);
  } catch {}
  return null;
}

// ---- Resultados -----------------------------------------------------------------

async function renderResultados() {
  const wrap = h("div", { class: "economia" });
  let ultimo = null; // last result shown, for the export buttons
  const btnCsv = h("button", { class: "btn-sec", type: "button", text: "Exportar CSV", disabled: true, onclick: () => ultimo && exportarCsv(ultimo) });
  const btnPdf = h("button", { class: "btn-sec", type: "button", text: "Imprimir / PDF", disabled: true, onclick: () => imprimirRelatorio(ultimo) });
  wrap.append(
    cabecalho(
      "Resultados",
      `${doCliente()} · tempo de trabalho manual que os robôs economizaram`,
      h("div", { class: "acoes-cabecalho" }, btnCsv, btnPdf),
    ),
  );

  let periodo = lembrar("resultadosPeriodo") || "mes_atual";
  if (!PERIODOS_RESULTADO.some((p) => p.key === periodo)) periodo = "mes_atual";
  const hojeIso = new Date().toLocaleDateString("sv-SE", { timeZone: "America/Sao_Paulo" });
  const inicioMes = `${hojeIso.slice(0, 8)}01`;
  const deInput = h("input", { type: "date", id: "resultados-de", value: lembrar("resultadosDe") || inicioMes, max: hojeIso });
  const ateInput = h("input", { type: "date", id: "resultados-ate", value: lembrar("resultadosAte") || hojeIso, max: hojeIso });

  const conteudo = h("div", { "aria-live": "polite" });
  const botoes = PERIODOS_RESULTADO.map((p) =>
    h("button", {
      type: "button",
      class: "periodo-btn",
      "aria-pressed": String(p.key === periodo),
      text: p.label,
      onclick: () => {
        periodo = p.key;
        lembrar("resultadosPeriodo", periodo);
        botoes.forEach((b, i) => b.setAttribute("aria-pressed", String(PERIODOS_RESULTADO[i].key === periodo)));
        personalizado.hidden = periodo !== "personalizado";
        if (periodo !== "personalizado") carregar();
      },
    }),
  );
  const personalizado = h(
    "form",
    {
      class: "periodo-personalizado",
      hidden: periodo !== "personalizado",
      onsubmit: (e) => {
        e.preventDefault();
        lembrar("resultadosDe", deInput.value);
        lembrar("resultadosAte", ateInput.value);
        carregar();
      },
    },
    campo("De", deInput),
    campo("Até", ateInput),
    h("button", { class: "btn-primary", type: "submit", text: "Ver período" }),
  );

  async function carregar() {
    const params = new URLSearchParams({ periodo });
    if (periodo === "personalizado") {
      if (!deInput.value || !ateInput.value) return toast("Escolha o início e o fim do período.", true);
      params.set("de", deInput.value);
      params.set("ate", ateInput.value);
    }
    conteudo.replaceChildren(h("p", { class: "muted", text: "Calculando..." }));
    btnCsv.disabled = btnPdf.disabled = true;
    try {
      ultimo = await api(`/metricas/resultados?${params}`);
      conteudo.replaceChildren(...montarResultados(ultimo));
      btnCsv.disabled = btnPdf.disabled = false;
    } catch (e) {
      ultimo = null;
      conteudo.replaceChildren(h("p", { class: "form-error", text: e.message }));
    }
  }

  wrap.append(
    h("div", { class: "periodos", role: "group", "aria-label": "Período" }, ...botoes),
    personalizado,
    conteudo,
  );
  if (periodo !== "personalizado" || (deInput.value && ateInput.value)) carregar();
  return wrap;
}

// The browser names the PDF after the page title: use the report's name
// while printing, e.g. "Relatório de economia - Empresa - 01-11-2026 a 05-11-2026".
function imprimirRelatorio(r) {
  const titulo = document.title;
  if (r) {
    const nome = me.cliente ? me.cliente.nome : "Colmeia RPA";
    const data = (iso) => dataBr(iso).replaceAll("/", "-");
    document.title = `Relatório de economia - ${nome} - ${data(r.periodo.de)} a ${data(r.periodo.ate)}`;
  }
  window.addEventListener("afterprint", () => (document.title = titulo), { once: true });
  window.print();
}

function montarResultados(r) {
  const valor = r.mostra_valor;
  const admin = me.pode_editar;
  const partes = [];

  // compare only when the previous period has any runs at all
  const antTotal = r.anterior?.total;
  const comparar = !!antTotal && antTotal.execucoes + antTotal.erros > 0;
  const semBase = r.anterior && !comparar ? ` · sem dados de ${dataCurta(r.anterior.periodo.de)} a ${dataCurta(r.anterior.periodo.ate)} para comparar` : "";
  partes.push(
    relatorioTopo(r),
    h("p", { class: "relatorio-resumo", text: resumoDoPeriodo(r, valor, comparar ? r.anterior : null) }),
    h("p", { class: "periodo-datas muted", text: `${dataBr(r.periodo.de)} a ${dataBr(r.periodo.ate)} · horário de Brasília${semBase}` }),
  );

  // headline numbers: the point of the page. Money leads when it's shown.
  const ant = comparar ? r.anterior : null;
  const vs = !ant ? "" : ant.periodo.de === ant.periodo.ate ? `vs. ${dataCurta(ant.periodo.de)}` : `vs. ${dataCurta(ant.periodo.de)} a ${dataCurta(ant.periodo.ate)}`;
  const dias = r.total.horas / HORAS_DIA_UTIL;
  const tileHoras = h(
    "div",
    { class: `tile destaque${valor ? "" : " heroi"}` },
    h("span", { class: "tile-rotulo", text: "Horas economizadas" }),
    h("strong", { class: "tile-valor", text: horasTexto(r.total.horas) }),
    h("span", {
      class: "tile-nota",
      text: dias >= 1 ? `≈ ${formatoNumero.format(dias)} dias úteis de ${HORAS_DIA_UTIL} h` : "de trabalho manual",
    }),
    ant && variacao(r.total.horas, ant.total.horas, vs),
  );
  const tiles = [];
  if (valor) {
    tiles.push(
      h(
        "div",
        { class: "tile destaque heroi" },
        h("span", { class: "tile-rotulo", text: "Economia estimada" }),
        h("strong", { class: "tile-valor", text: reais(r.total.valor_centavos) }),
        h("span", { class: "tile-nota", text: "pelo custo-hora de referência" }),
        ant && variacao(r.total.valor_centavos, ant.total.valor_centavos, vs),
      ),
    );
  }
  tiles.push(tileHoras);
  tiles.push(
    h(
      "div",
      { class: "tile" },
      h("span", { class: "tile-rotulo", text: "Execuções com sucesso" }),
      h("strong", { class: "tile-valor", text: r.total.execucoes.toLocaleString("pt-BR") }),
      h("span", { class: "tile-nota", text: `${r.total.erros.toLocaleString("pt-BR")} com erro (não contam)` }),
      ant && variacao(r.total.execucoes, ant.total.execucoes, vs),
    ),
  );
  const taxa = taxaSucesso(r.total);
  const taxaAnt = ant ? taxaSucesso(ant.total) : null;
  tiles.push(
    h(
      "div",
      { class: "tile" },
      h("span", { class: "tile-rotulo", text: "Taxa de sucesso" }),
      h("strong", { class: "tile-valor", text: taxa == null ? "—" : `${formatoNumero.format(taxa)}%` }),
      h("span", { class: "tile-nota", text: "das execuções terminadas" }),
      taxa != null && taxaAnt != null && diferencaPontos(taxa, taxaAnt, vs),
    ),
  );
  partes.push(h("div", { class: `tiles tiles-${tiles.length}` }, ...tiles));

  if (r.serie) partes.push(graficoEvolucao(r.serie, valor, r.periodo));

  // what's missing for the numbers to be complete
  const avisos = [];
  if (r.avisos.nao_configurados) {
    avisos.push(
      h(
        "li",
        {},
        `${r.avisos.nao_configurados} robô(s) sem tempo configurado não entram na conta. `,
        admin ? h("a", { href: "#tempos", text: "Configurar em Tempo por robô" }) : "Peça a um administrador para configurar.",
      ),
    );
  }
  if (r.avisos.sem_quantidade) {
    avisos.push(
      h(
        "li",
        {},
        `${r.avisos.sem_quantidade} execução(ões) de robôs "por item" não informaram a quantidade e não entram na conta. `,
        admin ? h("a", { href: "#integracao-api", text: "Ver como enviar a quantidade" }) : "",
      ),
    );
  }
  if (valor && r.avisos.sem_custo) {
    avisos.push(
      h(
        "li",
        {},
        `${r.avisos.sem_custo} robô(s) sem função de referência: as horas contam, o valor em R$ não. `,
        admin ? h("a", { href: "#tempos", text: "Escolher a função" }) : "",
      ),
    );
  }
  if (avisos.length) {
    // one collapsed line; the details open on click
    partes.push(
      h(
        "details",
        { class: "avisos-economia" },
        h(
          "summary",
          {},
          h("span", { class: "avisos-icone", "aria-hidden": "true", text: "!" }),
          h("span", {
            text: avisos.length === 1 ? "1 pendência deixa os números incompletos" : `${avisos.length} pendências deixam os números incompletos`,
          }),
          h("span", { class: "avisos-ver", text: "Ver detalhes" }),
        ),
        h("ul", {}, ...avisos),
      ),
    );
  }

  // per robot, biggest savings first
  const tabelas = [];
  const robos = [...r.robos].sort((a, b) => b.horas - a.horas || b.execucoes - a.execucoes);
  const temItem = robos.some((l) => l.modo === "item");
  const horasTotal = robos.reduce((soma, l) => soma + (l.configurado ? l.horas : 0), 0);
  const colunas = ["Robô", "Setor", "Execuções", ...(temItem ? ["Itens"] : []), "Horas", ...(valor ? ["Economia"] : [])];
  tabelas.push(
    h(
      "div",
      { class: "card" },
      h("h2", { text: "Por robô" }),
      robos.length
        ? h(
            "div",
            { class: "tabela-rolagem" },
            h(
              "table",
              { class: "tabela tabela-numeros" },
              h("thead", {}, h("tr", {}, colunas.map((c) => h("th", { text: c, class: ["Robô", "Setor"].includes(c) ? "" : "num" })))),
              h(
                "tbody",
                {},
                robos.map((l) =>
                  h(
                    "tr",
                    { class: l.configurado ? "" : "nao-configurado" },
                    h(
                      "td",
                      {},
                      h("div", { class: "robo-nome", text: l.nome }),
                      l.configurado
                        ? h("small", { class: "muted", text: l.modo === "item" ? "por item" : "por execução" })
                        : h("small", { class: "tag-pendente", text: "não configurado" }),
                      l.configurado && horasTotal > 0 && barraParticipacao(l.horas / horasTotal),
                    ),
                    h("td", { text: l.setor }),
                    h("td", { class: "num", text: l.execucoes.toLocaleString("pt-BR") }),
                    temItem ? h("td", { class: "num", text: l.modo === "item" ? l.itens.toLocaleString("pt-BR") : "—" }) : null,
                    h("td", { class: "num forte", text: l.configurado ? horasTexto(l.horas) : "—" }),
                    valor ? h("td", { class: "num", text: l.configurado ? reais(l.valor_centavos) : "—" }) : null,
                  ),
                ),
              ),
            ),
          )
        : h("p", { class: "vazio", text: "Nenhum robô cadastrado." }),
    ),
  );

  // per sector
  if (r.setores.length > 1) {
    tabelas.push(
      h(
        "div",
        { class: "card" },
        h("h2", { text: "Por setor" }),
        h(
          "div",
          { class: "tabela-rolagem" },
          h(
            "table",
            { class: "tabela tabela-numeros" },
            h("thead", {}, h("tr", {}, ["Setor", "Execuções", "Horas", ...(valor ? ["Economia"] : [])].map((c) => h("th", { text: c, class: c === "Setor" ? "" : "num" })))),
            h(
              "tbody",
              {},
              [...r.setores]
                .sort((a, b) => b.horas - a.horas)
                .map((s) =>
                  h(
                    "tr",
                    {},
                    h("td", { text: s.nome }),
                    h("td", { class: "num", text: s.execucoes.toLocaleString("pt-BR") }),
                    h("td", { class: "num forte", text: horasTexto(s.horas) }),
                    valor ? h("td", { class: "num", text: reais(s.valor_centavos) }) : null,
                  ),
                ),
            ),
          ),
        ),
      ),
    );
  }

  partes.push(h("div", { class: `resultados-tabelas tabelas-${tabelas.length}` }, ...tabelas));

  partes.push(
    h("p", {
      class: "muted nota-economia",
      text: "Só execuções com sucesso contam. Os valores usam os tempos e custos configurados hoje, inclusive para meses anteriores: ao mudar um custo, o passado é recalculado.",
    }),
  );
  return partes;
}

// Share of the period's hours: a thin bar under the robot's name, so the
// ranking reads at a glance (on screen and in the PDF).
function barraParticipacao(fracao) {
  const pct = Math.round(fracao * 100);
  return h(
    "div",
    { class: "participacao", title: `${pct}% das horas economizadas no período` },
    h("span", { class: "participacao-trilho" }, h("span", { class: "participacao-barra", style: `width:${fracao > 0 ? Math.max(fracao * 100, 1.5) : 0}%` })),
    h("span", { class: "participacao-pct", text: `${pct}%` }),
  );
}

// successful runs / finished runs, in percent; null with no runs
function taxaSucesso(total) {
  const feitas = total.execucoes + total.erros;
  return feitas ? (total.execucoes / feitas) * 100 : null;
}

// "▲ 3 p.p. vs. ...": a rate's change is in percentage points
function diferencaPontos(atual, anterior, rotulo) {
  const dif = Math.round(atual - anterior);
  if (dif === 0) return h("span", { class: "variacao neutra" }, h("span", { text: "= igual" }), ` ${rotulo}`);
  const sobe = dif > 0;
  return h(
    "span",
    { class: `variacao ${sobe ? "sobe" : "desce"}` },
    h("span", { class: "variacao-pct", text: `${sobe ? "▲" : "▼"} ${Math.abs(dif)} p.p.` }),
    ` ${rotulo}`,
  );
}

// One sentence a manager can read and pass on, e.g. "Em novembro de 2026,
// os robôs economizaram 2,9 h de trabalho manual (R$ 144,17) em 22
// execuções com sucesso, 12% a mais que no período anterior."
function resumoDoPeriodo(r, valor, anterior) {
  const { de, ate } = r.periodo;
  const [a, m] = de.split("-");
  const fimMes = new Date(Date.UTC(Number(a), Number(m), 0)).getUTCDate();
  const hojeIso = new Date().toLocaleDateString("sv-SE", { timeZone: "America/Sao_Paulo" });
  const mesInteiro = de.endsWith("-01") && ate.slice(0, 7) === de.slice(0, 7) && (Number(ate.slice(8)) === fimMes || ate === hojeIso);
  const quando = mesInteiro ? `Em ${MESES_LONGOS[Number(m) - 1]} de ${a}${ate === hojeIso && Number(ate.slice(8)) !== fimMes ? ` (até ${dataCurta(ate)})` : ""}` : `De ${dataBr(de)} a ${dataBr(ate)}`;
  const t = r.total;
  if (!t.execucoes) return `${quando}, nenhuma execução com sucesso foi registrada.`;
  const dinheiro = valor && t.valor_centavos ? ` (${reais(t.valor_centavos)})` : "";
  const execucoes = `${t.execucoes.toLocaleString("pt-BR")} ${t.execucoes === 1 ? "execução" : "execuções"} com sucesso`;
  let frase = `${quando}, os robôs economizaram ${horasTexto(t.horas)} de trabalho manual${dinheiro} em ${execucoes}`;
  if (anterior && anterior.total.horas > 0) {
    const pct = Math.round(((t.horas - anterior.total.horas) / anterior.total.horas) * 100);
    if (pct > 0) frase += `, ${pct}% a mais que no período anterior`;
    else if (pct < 0) frase += `, ${Math.abs(pct)}% a menos que no período anterior`;
    else frase += `, o mesmo que no período anterior`;
  }
  return `${frase}.`;
}

// Report header shown only when printing / saving as PDF: the client's logo
// and name, the period and when it was issued (the screen header is hidden).
function relatorioTopo(r) {
  const cliente = me.cliente;
  const nome = cliente ? cliente.nome : "Colmeia RPA";
  const marca = cliente?.logo_url
    ? h("img", { class: "relatorio-logo", src: cliente.logo_url, alt: nome })
    : h("span", { class: "relatorio-inicial", "aria-hidden": "true", text: nome.trim().charAt(0).toUpperCase() });
  const emitido = new Date().toLocaleString("pt-BR", { timeZone: "America/Sao_Paulo", dateStyle: "short", timeStyle: "short" });
  return h(
    "div",
    { class: "relatorio-topo" },
    marca,
    h(
      "div",
      { class: "relatorio-titulo" },
      h("span", { class: "relatorio-rotulo", text: "Relatório de economia com robôs" }),
      h("strong", { text: nome }),
    ),
    h(
      "div",
      { class: "relatorio-meta" },
      h("strong", { text: `${dataBr(r.periodo.de)} a ${dataBr(r.periodo.ate)}` }),
      h("span", { text: `Emitido em ${emitido} · horário de Brasília` }),
    ),
  );
}

// "01/10" (dd/mm) from an ISO date
function dataCurta(iso) {
  const [, m, d] = iso.split("-");
  return `${d}/${m}`;
}

const MESES_CURTOS = ["jan", "fev", "mar", "abr", "mai", "jun", "jul", "ago", "set", "out", "nov", "dez"];
const MESES_LONGOS = ["janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho", "agosto", "setembro", "outubro", "novembro", "dezembro"];

// "▲ 12% vs. 01/09 a 28/09", green when up (more savings is good)
function variacao(atual, anterior, rotulo) {
  if (!anterior) {
    return h("span", { class: "variacao neutra", text: atual ? `sem dados para comparar ${rotulo}` : "" });
  }
  const pct = ((atual - anterior) / anterior) * 100;
  const arred = Math.round(Math.abs(pct));
  if (arred === 0) return h("span", { class: "variacao neutra" }, h("span", { text: "= igual" }), ` ${rotulo}`);
  const sobe = pct > 0;
  return h(
    "span",
    { class: `variacao ${sobe ? "sobe" : "desce"}`, title: `Período anterior: ${formatoNumero.format(anterior)}` },
    h("span", { class: "variacao-pct", text: `${sobe ? "▲" : "▼"} ${arred.toLocaleString("pt-BR")}%` }),
    ` ${rotulo}`,
  );
}

// Round the chart's top up to 1, 2, 2.5 or 5 x 10^n, so the grid lines land
// on readable numbers.
function topoRedondo(max) {
  if (max <= 0) return 1;
  const base = 10 ** Math.floor(Math.log10(max));
  for (const m of [1, 2, 2.5, 5, 10]) if (max <= m * base) return m * base;
  return 10 * base;
}

// Bar chart of hours saved per day, week or month. Plain HTML so it follows
// the page width; the tables below are its table view.
function graficoEvolucao(serie, valor, periodo) {
  const pontos = serie.pontos;
  const gran = serie.granularidade;
  const hojeIso = new Date().toLocaleDateString("sv-SE", { timeZone: "America/Sao_Paulo" });
  const parcial = periodo.ate === hojeIso; // the last bar is still filling up
  const max = Math.max(...pontos.map((p) => p.horas));
  const topo = topoRedondo(max);

  const rotuloX = (iso) => {
    const [a, m] = iso.split("-");
    return gran === "mes" ? `${MESES_CURTOS[Number(m) - 1]}/${a.slice(2)}` : dataCurta(iso);
  };
  const rotuloLongo = (iso) => {
    const [a, m] = iso.split("-");
    if (gran === "mes") return `${MESES_LONGOS[Number(m) - 1]} de ${a}`;
    if (gran === "semana") return `Semana de ${dataCurta(iso)}`;
    return dataBr(iso);
  };
  // show at most ~8 x labels so they never collide
  const passo = Math.max(1, Math.ceil(pontos.length / 8));

  const dica = h("div", { class: "grafico-dica", hidden: true, role: "status" });
  const area = h("div", { class: "grafico-area" });
  for (const frac of [0, 0.25, 0.5, 0.75, 1]) {
    area.append(
      h(
        "div",
        { class: "grafico-grade", style: `bottom:${frac * 100}%` },
        h("span", { class: "grafico-y", text: frac ? horasTexto(topo * frac) : "0" }),
      ),
    );
  }
  const barras = h("div", { class: "grafico-barras" });
  pontos.forEach((p, i) => {
    const ultimo = i === pontos.length - 1;
    const col = h(
      "div",
      { class: `grafico-col${parcial && ultimo ? " parcial" : ""}` },
      h("div", { class: "grafico-barra", style: `height:${(p.horas / topo) * 100}%` }),
      h("span", { class: "grafico-x", text: i % passo === 0 ? rotuloX(p.inicio) : "" }),
    );
    const mostrar = () => {
      dica.replaceChildren(
        h("strong", { text: rotuloLongo(p.inicio) + (parcial && ultimo ? " (parcial)" : "") }),
        h("span", { text: `${horasTexto(p.horas)} economizadas` }),
        valor && p.valor_centavos != null ? h("span", { text: reais(p.valor_centavos) }) : null,
      );
      dica.hidden = false;
      const c = col.getBoundingClientRect();
      const g = barras.getBoundingClientRect();
      const x = c.left - g.left + c.width / 2;
      dica.style.left = `${Math.min(Math.max(x, 70), g.width - 70)}px`;
      // just above the bar, but never above the plot area
      const topoBarra = col.firstChild.getBoundingClientRect().top - g.top;
      dica.style.top = `${Math.max(topoBarra - 8, dica.offsetHeight + 4)}px`;
      col.classList.add("ativa");
    };
    const esconder = () => {
      dica.hidden = true;
      col.classList.remove("ativa");
    };
    col.addEventListener("pointerenter", mostrar);
    col.addEventListener("pointerleave", esconder);
    barras.append(col);
  });
  area.append(barras, dica);

  const total = pontos.reduce((t, p) => t + p.horas, 0);
  const porUnidade = { dia: "por dia", semana: "por semana", mes: "por mês" }[gran];
  return h(
    "div",
    { class: "card grafico-card" },
    h(
      "div",
      { class: "card-topo" },
      h("h2", { text: "Evolução" }),
      h("span", { class: "muted", text: `Horas economizadas ${porUnidade}${parcial ? " · a última barra ainda está em andamento" : ""}` }),
    ),
    max > 0
      ? h(
          "div",
          {
            class: "grafico",
            role: "img",
            "aria-label": `Gráfico de barras: horas economizadas ${porUnidade}, de ${dataBr(periodo.de)} a ${dataBr(periodo.ate)}. Total ${horasTexto(total)}, maior valor ${horasTexto(max)}.`,
          },
          area,
        )
      : h("p", { class: "vazio", text: "Nenhuma hora economizada neste período ainda." }),
  );
}

// Per-robot table as a CSV that opens straight in Excel (pt-BR: ";" and
// decimal comma, with a BOM so accents survive).
function exportarCsv(r) {
  const num = (n, casas = 2) => (n == null ? "" : Number(n).toFixed(casas).replace(".", ","));
  const cab = ["Robô", "ID", "Setor", "Modo", "Execuções com sucesso", "Erros", "Itens", "Horas economizadas"];
  if (r.mostra_valor) cab.push("Economia (R$)");
  const linhas = [cab];
  for (const l of r.robos) {
    const linha = [l.nome, l.id, l.setor, l.modo === "item" ? "por item" : l.modo ? "por execução" : "não configurado", l.execucoes, l.erros, l.modo === "item" ? l.itens : "", num(l.horas)];
    if (r.mostra_valor) linha.push(l.valor_centavos == null ? "" : num(l.valor_centavos / 100));
    linhas.push(linha);
  }
  const total = ["Total", "", "", "", r.total.execucoes, r.total.erros, "", num(r.total.horas)];
  if (r.mostra_valor) total.push(num(r.total.valor_centavos / 100));
  linhas.push(total);
  const celula = (v) => {
    let t = String(v);
    // a name starting with = + - @ would run as a formula in Excel
    if (typeof v === "string" && /^[=+\-@]/.test(t)) t = `'${t}`;
    return /[";\n]/.test(t) ? `"${t.replace(/"/g, '""')}"` : t;
  };
  const texto = "\ufeff" + linhas.map((l) => l.map(celula).join(";")).join("\r\n");
  const url = URL.createObjectURL(new Blob([texto], { type: "text/csv;charset=utf-8" }));
  const a = h("a", { href: url, download: `resultados-${r.periodo.de}-a-${r.periodo.ate}.csv` });
  document.body.append(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

// ---- Custos por função ---------------------------------------------------------

async function renderCustos() {
  const [funcoes, config] = await Promise.all([api("/metricas/funcoes"), api("/metricas/config")]);
  const wrap = h("div", { class: "economia" });
  wrap.append(cabecalho("Custos por função", `${doCliente()} · custo-hora de referência usado no cálculo da economia`));

  wrap.append(
    h(
      "div",
      { class: "card" },
      h("h2", { text: "Como funciona" }),
      h(
        "p",
        { class: "doc-texto" },
        "Cadastre as funções que fariam o trabalho dos robôs (ex.: Analista financeiro, Assistente de RH) com o custo médio de uma hora dessa função. ",
        "Depois, em ",
        h("a", { href: "#tempos", text: "Tempo por robô" }),
        ", cada robô aponta para uma função. Mudar um custo aqui atualiza todos os robôs ligados a ela, inclusive nos meses anteriores.",
      ),
      h(
        "p",
        { class: "aviso-lgpd" },
        h("strong", { text: "Use um custo médio de referência, nunca o salário de uma pessoa. " }),
        "Se uma função tem uma pessoa só, o custo dela identifica o salário dessa pessoa, que é dado pessoal protegido pela LGPD. Nesses casos, prefira um valor arredondado ou de mercado. Os custos só aparecem para administradores.",
      ),
    ),
  );

  // list + add
  const nomeInput = h("input", { type: "text", id: "funcao-nome", placeholder: "ex: Analista financeiro", maxlength: 80 });
  const custoInput = h("input", { type: "text", id: "funcao-custo", placeholder: "ex: 45,00", inputmode: "decimal" });
  const lista = h("div");

  const desenharLista = (itens) => lista.replaceChildren(tabelaFuncoes(itens, recarregar));
  async function recarregar() {
    desenharLista(await api("/metricas/funcoes"));
  }

  wrap.append(
    h(
      "div",
      { class: "card" },
      h("h2", { text: "Funções" }),
      h(
        "form",
        {
          class: "linha-form",
          onsubmit: async (e) => {
            e.preventDefault();
            const nome = nomeInput.value.trim();
            const centavos = centavosDe(custoInput.value);
            if (!nome) return toast("Informe o nome da função.", true);
            if (!centavos) return toast("Informe o custo por hora em reais, ex.: 45,00.", true);
            await acao(
              () => api("/metricas/funcoes", { method: "POST", body: { nome, custo_hora_centavos: centavos } }),
              "Função cadastrada.",
            );
            nomeInput.value = "";
            custoInput.value = "";
            recarregar();
          },
        },
        campo("Nome da função", nomeInput),
        campo("Custo por hora (R$)", custoInput),
        h("button", { class: "btn-primary", type: "submit", text: "Adicionar" }),
      ),
      lista,
    ),
  );
  desenharLista(funcoes);

  // who sees the money
  const caixa = h("input", { type: "checkbox", id: "mostrar-valor", checked: config.mostrar_valor_visualizador });
  caixa.addEventListener("change", async () => {
    try {
      await acao(
        () => api("/metricas/config", { method: "PUT", body: { mostrar_valor_visualizador: caixa.checked } }),
        caixa.checked ? "Visualizadores passam a ver a economia em R$." : "Economia em R$ visível só para administradores.",
      );
    } catch {
      caixa.checked = !caixa.checked;
    }
  });
  wrap.append(
    h(
      "div",
      { class: "card" },
      h("h2", { text: "Quem vê a economia em R$" }),
      h(
        "label",
        { class: "opcao-check" },
        caixa,
        h(
          "span",
          {},
          h("strong", { text: "Mostrar economia em R$ para visualizadores" }),
          h("small", {
            text: "Desligado: visualizadores veem só as horas economizadas. Ligado: veem também o valor em R$. Atenção: com as horas e o valor de um robô, dá para deduzir o custo-hora de referência (valor ÷ horas). O modo TV mostra só horas, sempre.",
          }),
        ),
      ),
    ),
  );
  return wrap;
}

function tabelaFuncoes(funcoes, recarregar) {
  if (!funcoes.length) return h("p", { class: "vazio", text: "Nenhuma função cadastrada ainda." });
  const tbody = h("tbody");
  const linhaNormal = (f) =>
    h(
      "tr",
      {},
      h("td", { text: f.nome }),
      h("td", { class: "num", text: `${reais(f.custo_hora_centavos)}/h` }),
      h("td", { class: "num", text: f.robos === 1 ? "1 robô" : `${f.robos} robôs` }),
      h(
        "td",
        { class: "acoes" },
        h("button", { class: "mini-btn", type: "button", text: "Editar", onclick: (e) => e.currentTarget.closest("tr").replaceWith(linhaEdicao(f)) }),
        h("button", {
          class: "btn-perigo",
          type: "button",
          text: "Excluir",
          onclick: async () => {
            const aviso = f.robos
              ? `Excluir "${f.nome}"? ${f.robos} robô(s) continuam contando horas, mas ficam sem valor em R$ até você escolher outra função.`
              : `Excluir a função "${f.nome}"?`;
            if (!(await confirmar("Excluir função", aviso))) return;
            await acao(() => api(`/metricas/funcoes/${f.id}`, { method: "DELETE" }), "Função excluída.");
            recarregar();
          },
        }),
      ),
    );
  const linhaEdicao = (f) => {
    const nome = h("input", { type: "text", value: f.nome, maxlength: 80, "aria-label": "Nome da função" });
    const custo = h("input", {
      type: "text",
      value: (f.custo_hora_centavos / 100).toFixed(2).replace(".", ","),
      inputmode: "decimal",
      "aria-label": "Custo por hora em reais",
    });
    return h(
      "tr",
      { class: "editando" },
      h("td", {}, nome),
      h("td", {}, custo),
      h("td", { class: "num", text: f.robos === 1 ? "1 robô" : `${f.robos} robôs` }),
      h(
        "td",
        { class: "acoes" },
        h("button", {
          class: "btn-primary",
          type: "button",
          text: "Salvar",
          onclick: async () => {
            const centavos = centavosDe(custo.value);
            if (!nome.value.trim()) return toast("Informe o nome da função.", true);
            if (!centavos) return toast("Informe o custo por hora em reais, ex.: 45,00.", true);
            await acao(
              () => api(`/metricas/funcoes/${f.id}`, { method: "PUT", body: { nome: nome.value.trim(), custo_hora_centavos: centavos } }),
              "Função atualizada.",
            );
            recarregar();
          },
        }),
        h("button", { class: "btn-sec", type: "button", text: "Cancelar", onclick: (e) => e.currentTarget.closest("tr").replaceWith(linhaNormal(f)) }),
      ),
    );
  };
  funcoes.forEach((f) => tbody.append(linhaNormal(f)));
  return h(
    "div",
    { class: "tabela-rolagem" },
    h(
      "table",
      { class: "tabela tabela-numeros" },
      h("thead", {}, h("tr", {}, ["Função", "Custo/hora", "Usada por", ""].map((t) => h("th", { text: t, class: ["Custo/hora", "Usada por"].includes(t) ? "num" : "" })))),
      tbody,
    ),
  );
}

// ---- Tempo por robô --------------------------------------------------------------

async function renderTempos() {
  const [robos, funcoes] = await Promise.all([api("/metricas/robos"), api("/metricas/funcoes")]);
  const wrap = h("div", { class: "economia" });
  wrap.append(cabecalho("Tempo por robô", `${doCliente()} · quanto trabalho manual cada robô substitui`));

  wrap.append(
    h(
      "div",
      { class: "card" },
      h("h2", { text: "Dois jeitos de contar" }),
      h(
        "div",
        { class: "modos" },
        h(
          "div",
          { class: "modo" },
          h("strong", { text: "Por execução" }),
          h("p", { text: "Cada execução com sucesso vale os mesmos minutos. Para robôs que fazem sempre a mesma tarefa: relatório diário, backup, envio fixo." }),
          h("small", { class: "muted", text: "Ex.: 45 min × 22 execuções no mês = 16,5 h" }),
        ),
        h(
          "div",
          { class: "modo" },
          h("strong", { text: "Por item" }),
          h(
            "p",
            {},
            "Cada item processado vale os minutos, e o robô informa a quantidade ao terminar. Para listas de tamanho variável: notas, lançamentos, boletos. ",
            h("a", { href: "#integracao-api", text: "Como enviar a quantidade" }),
          ),
          h("small", { class: "muted", text: "Ex.: 2 min × 300 notas = 10 h" }),
        ),
      ),
      h("p", {
        class: "muted",
        text: "Execuções com erro e execuções que informam quantidade 0 (não havia nada para processar) nunca contam.",
      }),
    ),
  );

  if (!robos.length) {
    wrap.append(h("div", { class: "card" }, h("p", { class: "vazio", text: "Cadastre robôs em Robôs para configurar os tempos." })));
    return wrap;
  }

  const tbody = h("tbody");
  for (const r of robos) tbody.append(linhaTempo(r, funcoes));
  wrap.append(
    h(
      "div",
      { class: "card" },
      h("h2", { text: "Robôs" }),
      funcoes.length
        ? null
        : h(
            "p",
            { class: "muted" },
            "Sem funções cadastradas os robôs contam horas, mas não valor em R$. ",
            h("a", { href: "#custos", text: "Cadastrar funções" }),
          ),
      h(
        "div",
        { class: "tabela-rolagem" },
        h(
          "table",
          { class: "tabela tabela-tempos" },
          h("thead", {}, h("tr", {}, ["Robô", "Como contar", "Minutos de uma pessoa", "Função de referência", ""].map((t) => h("th", { text: t })))),
          tbody,
        ),
      ),
    ),
  );
  return wrap;
}

function linhaTempo(r, funcoes) {
  const modo = h(
    "select",
    { "aria-label": `Como contar a economia de ${r.nome}` },
    h("option", { value: "", text: "Não contar" }),
    h("option", { value: "execucao", text: "Por execução" }),
    h("option", { value: "item", text: "Por item" }),
  );
  modo.value = r.modo || "";
  const minutos = h("input", {
    type: "number",
    min: "0.1",
    step: "0.5",
    value: r.minutos ?? "",
    placeholder: "ex: 45",
    "aria-label": `Minutos de ${r.nome}`,
  });
  const sufixo = h("span", { class: "muted sufixo" });
  const funcao = h(
    "select",
    { "aria-label": `Função de referência de ${r.nome}` },
    h("option", { value: "", text: "Sem função (só horas)" }),
    funcoes.map((f) => h("option", { value: String(f.id), text: `${f.nome} · ${reais(f.custo_hora_centavos)}/h` })),
  );
  funcao.value = r.funcao_id ? String(r.funcao_id) : "";
  const salvar = h("button", { class: "btn-primary", type: "button", text: "Salvar", disabled: true });

  const atualizar = () => {
    const ativo = !!modo.value;
    minutos.disabled = !ativo;
    funcao.disabled = !ativo;
    sufixo.textContent = modo.value === "item" ? "por item" : modo.value === "execucao" ? "por execução" : "";
  };
  const mudou = () => {
    salvar.disabled = false;
    atualizar();
  };
  modo.addEventListener("change", mudou);
  minutos.addEventListener("input", mudou);
  funcao.addEventListener("change", mudou);
  atualizar();

  salvar.addEventListener("click", async () => {
    let corpo = { modo: null };
    if (modo.value) {
      const min = Number(String(minutos.value).replace(",", "."));
      if (!(min > 0)) return toast(`Informe os minutos de ${r.nome}.`, true);
      corpo = { modo: modo.value, minutos: min, funcao_id: funcao.value ? Number(funcao.value) : null };
    }
    await acao(() => api(`/metricas/robos/${encodeURIComponent(r.id)}`, { method: "PUT", body: corpo }), `${r.nome}: salvo.`);
    salvar.disabled = true;
  });

  return h(
    "tr",
    {},
    h("td", {}, h("div", { class: "robo-nome", text: r.nome }), h("small", { class: "muted", text: `${r.setor} · ${r.id}` })),
    h("td", {}, modo),
    h("td", {}, h("div", { class: "minutos" }, minutos, sufixo)),
    h("td", {}, funcao),
    h("td", { class: "acoes" }, salvar),
  );
}

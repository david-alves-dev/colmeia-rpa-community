// Live password strength under a password field: sign-up, Minha conta,
// Usuários, Equipe and the new password link. Served on every address
// (main.LANDING_EM_TODO_ENDERECO). The rules live on the server
// (backend/senhas.py, asked at POST /api/publico/senha/avaliar while the
// person types): this only shows them, plus a strength meter that rewards
// length and mixing character kinds without requiring them.
//
//   const m = medidorSenha(input, {
//     minimo: 8,                               // 12 for the Colmeia RPA team
//     equipe: false,                           // team: weak = refused
//     contexto: () => ({ email, palavras }),   // words it shouldn't be built on
//     depois: elemento,                        // insert after it (default: input)
//   });
//   m.reavaliar(); // the e-mail or company name changed
//   m.limpar();    // after a form reset
//
// Meant for dark pages (sign-up, admin); styles are injected once.
(function () {
  const NIVEIS = ["Muito fraca", "Fraca", "Média", "Boa", "Forte"];
  const SEQUENCIAS = ["01234567890", "abcdefghijklmnopqrstuvwxyz", "qwertyuiop", "asdfghjkl", "zxcvbnm"];
  const EXEMPLO = "“cafe com leite na padaria”";
  const CSS = `
.forca-senha { margin: 8px 0 0; font-size: 13px; line-height: 1.45; text-align: left; }
.forca-senha ul { list-style: none; margin: 0; padding: 0; display: grid; gap: 2px; }
.forca-senha li { color: #8a97aa; padding-left: 20px; position: relative; }
.forca-senha li::before { content: "○"; position: absolute; left: 2px; }
.forca-senha li.ok { color: #6fcf97; }
.forca-senha li.ok::before { content: "✓"; }
.forca-senha li.ruim { color: #ff8a80; }
.forca-senha li.ruim::before { content: "✕"; }
.forca-senha .forca-linha { display: flex; align-items: center; gap: 10px; margin-top: 8px; }
.forca-senha .forca-barras { display: grid; grid-template-columns: repeat(4, 1fr); gap: 4px; flex: 1; max-width: 220px; }
.forca-senha .forca-barras span { height: 5px; border-radius: 3px; background: rgba(138, 151, 170, 0.28); }
.forca-senha[data-nivel="0"] .forca-barras span:nth-child(-n+1) { background: #ff8a80; }
.forca-senha[data-nivel="1"] .forca-barras span:nth-child(-n+1) { background: #f0a35e; }
.forca-senha[data-nivel="2"] .forca-barras span:nth-child(-n+2) { background: #e5c02e; }
.forca-senha[data-nivel="3"] .forca-barras span:nth-child(-n+3) { background: #6fcf97; }
.forca-senha[data-nivel="4"] .forca-barras span:nth-child(-n+4) { background: #3fbf7f; }
.forca-senha .forca-rotulo { font-weight: 600; white-space: nowrap; }
.forca-senha .forca-dica { margin: 4px 0 0; color: #8a97aa; }
.forca-senha .forca-dica.aviso { color: #e5a82e; }
.forca-senha .forca-dica.ruim { color: #ff8a80; }
.forca-senha [hidden] { display: none; }
`;

  function estilo() {
    if (document.getElementById("forca-senha-css")) return;
    const s = document.createElement("style");
    s.id = "forca-senha-css";
    s.textContent = CSS;
    document.head.append(s);
  }

  function el(tag, classe, texto) {
    const e = document.createElement(tag);
    if (classe) e.className = classe;
    if (texto) e.textContent = texto;
    return e;
  }

  // the server's quick checks, so the list reacts before it answers
  function obvia(senha) {
    if (new Set(senha).size < 4) return true;
    const t = senha.toLowerCase();
    return SEQUENCIAS.some((s) => s.includes(t) || [...s].reverse().join("").includes(t));
  }

  function tipos(senha) {
    return [/[a-z]/, /[A-Z]/, /[0-9]/, /[^a-zA-Z0-9]/].filter((r) => r.test(senha)).length;
  }

  // 1..4 for an accepted password: length first, kinds of character help
  function pontos(senha) {
    const n = senha.length;
    const k = tipos(senha);
    if (n >= 20 || (n >= 14 && k >= 3)) return 4;
    if (n >= 16 || (n >= 12 && k >= 3)) return 3;
    if (n >= 10 && k >= 2) return 2;
    return 1;
  }

  window.medidorSenha = function (input, opcoes = {}) {
    estilo();
    const minimo = opcoes.minimo || 8;
    const caixa = el("div", "forca-senha");
    if (opcoes.id) caixa.id = opcoes.id;
    const itemTamanho = el("li", "", `Pelo menos ${minimo} caracteres`);
    const itemComum = el("li", "", "Não é uma senha comum ou óbvia");
    const lista = el("ul");
    lista.append(itemTamanho, itemComum);
    const barras = el("div", "forca-barras");
    for (let i = 0; i < 4; i++) barras.append(el("span"));
    const rotulo = el("span", "forca-rotulo");
    const linha = el("div", "forca-linha");
    linha.append(barras, rotulo);
    const dica = el("p", "forca-dica");
    dica.setAttribute("aria-live", "polite");
    caixa.append(lista, linha, dica);
    (opcoes.depois || input).after(caixa);

    let servidor = { senha: null, bloqueio: null, aviso: null };
    let espera = null;
    let pedido = null;

    async function perguntar(senha) {
      if (pedido) pedido.abort();
      pedido = new AbortController();
      const ctx = (opcoes.contexto && opcoes.contexto()) || {};
      try {
        const r = await fetch("/api/publico/senha/avaliar", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            senha,
            email: ctx.email || "",
            palavras: (ctx.palavras || []).filter(Boolean).slice(0, 4),
            equipe: !!opcoes.equipe,
          }),
          signal: pedido.signal,
        });
        if (!r.ok) return; // rate limited or down: the meter keeps its own view
        const d = await r.json();
        servidor = { senha, bloqueio: d.bloqueio, aviso: d.aviso };
        if (input.value === senha) desenhar();
      } catch {
        // aborted by a newer keystroke, or offline
      }
    }

    function desenhar() {
      const senha = input.value;
      const tamanhoOk = senha.length >= minimo;
      const atual = servidor.senha === senha ? servidor : null;
      const facil = tamanhoOk && (obvia(senha) || !!atual?.bloqueio);
      itemTamanho.className = tamanhoOk ? "ok" : senha ? "ruim" : "";
      itemComum.className = !tamanhoOk ? "" : facil ? "ruim" : atual || !obvia(senha) ? "ok" : "";
      linha.hidden = !senha;
      dica.className = "forca-dica";
      if (!senha) {
        caixa.removeAttribute("data-nivel");
        dica.textContent = "";
        return;
      }
      let nivel;
      if (!tamanhoOk) {
        nivel = 0;
        const faltam = minimo - senha.length;
        dica.textContent = `Faltam ${faltam} ${faltam === 1 ? "caractere" : "caracteres"}.`;
      } else if (facil) {
        nivel = 0;
        dica.className = "forca-dica ruim";
        dica.textContent = atual?.bloqueio || `Essa senha é fácil de adivinhar. Tente outra, como uma frase curta: ${EXEMPLO}.`;
      } else if (atual?.aviso) {
        nivel = 1;
        dica.className = "forca-dica aviso";
        dica.textContent = atual.aviso;
      } else {
        nivel = pontos(senha);
        if (nivel === 4) {
          dica.textContent = "";
        } else {
          const falta = [];
          if (tipos(senha) < 3) falta.push("misture maiúsculas, números e símbolos");
          if (senha.length < 12) falta.push("use 12 caracteres ou mais");
          dica.textContent = `Dica: ${falta.length ? falta.join(" e ") + ", ou" : "para ficar forte,"} use uma frase longa, como ${EXEMPLO}.`;
        }
      }
      caixa.dataset.nivel = String(nivel);
      rotulo.textContent = `Força: ${NIVEIS[nivel]}`;
    }

    input.addEventListener("input", () => {
      desenhar();
      clearTimeout(espera);
      const senha = input.value;
      if (senha.length >= minimo && servidor.senha !== senha) espera = setTimeout(() => perguntar(senha), 350);
    });
    desenhar();

    return {
      // the e-mail or company changed: ask again with the new words
      reavaliar() {
        servidor = { senha: null, bloqueio: null, aviso: null };
        desenhar();
        if (input.value.length >= minimo) perguntar(input.value);
      },
      limpar() {
        clearTimeout(espera);
        servidor = { senha: null, bloqueio: null, aviso: null };
        desenhar();
      },
    };
  };
})();

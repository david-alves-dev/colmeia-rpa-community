// Sounds of the office and the dashboard, synthesized on the fly with the Web
// Audio API (no audio files), in an 8-bit style: the robot's poke reactions
// (pokeRobot in game.js) and the dashboard's coin when the savings go up
// (painel.js). Kept quiet, and muted from the header button (any element
// with id sound-toggle or data-som-alternar); the choice is remembered per
// browser and shared by both pages.

const SOM_VOLUME = 0.55;

let somLigado = true;
try {
  somLigado = localStorage.getItem("som") !== "off";
} catch {}

let somCtx = null;
let somSaida = null;
let somRuido = null;

function somAudio() {
  if (!somCtx) {
    const Ctx = window.AudioContext || window.webkitAudioContext;
    if (!Ctx) return null;
    somCtx = new Ctx();
    somSaida = somCtx.createGain();
    somSaida.gain.value = SOM_VOLUME;
    somSaida.connect(somCtx.destination);
  }
  if (somCtx.state === "suspended") somCtx.resume();
  return somCtx;
}

function somEnvelope(gain, t, attack, peak, dur) {
  gain.gain.setValueAtTime(0.0001, t);
  gain.gain.exponentialRampToValueAtTime(peak, t + attack);
  gain.gain.exponentialRampToValueAtTime(0.0001, t + dur);
}

function somFiltro(c, source, filter) {
  if (!filter) return source;
  const f = c.createBiquadFilter();
  f.type = filter.type;
  f.frequency.value = filter.freq;
  f.Q.value = filter.q || 0.8;
  source.connect(f);
  return f;
}

// One oscillator note: frequency glide f0 -> f1, optional vibrato and filter.
function somTom(c, { type, f0, f1, at = 0, dur, peak = 0.25, attack = 0.01, linear = false, vib, filter }) {
  const t = c.currentTime + at;
  const osc = c.createOscillator();
  osc.type = type;
  osc.frequency.setValueAtTime(f0, t);
  if (f1) {
    if (linear) osc.frequency.linearRampToValueAtTime(f1, t + dur);
    else osc.frequency.exponentialRampToValueAtTime(f1, t + dur);
  }
  if (vib) {
    const lfo = c.createOscillator();
    const depth = c.createGain();
    lfo.frequency.value = vib.rate;
    depth.gain.value = vib.depth;
    lfo.connect(depth).connect(osc.frequency);
    lfo.start(t);
    lfo.stop(t + dur + 0.05);
  }
  const gain = c.createGain();
  somEnvelope(gain, t, attack, peak, dur);
  somFiltro(c, osc, filter).connect(gain).connect(somSaida);
  osc.start(t);
  osc.stop(t + dur + 0.05);
}

// A burst of filtered white noise (air, steam).
function somRuidoBranco(c, { at = 0, dur, peak = 0.15, attack = 0.01, filter }) {
  if (!somRuido) {
    somRuido = c.createBuffer(1, c.sampleRate, c.sampleRate);
    const data = somRuido.getChannelData(0);
    for (let i = 0; i < data.length; i++) data[i] = Math.random() * 2 - 1;
  }
  const t = c.currentTime + at;
  const src = c.createBufferSource();
  src.buffer = somRuido;
  const gain = c.createGain();
  somEnvelope(gain, t, attack, peak, dur);
  somFiltro(c, src, filter).connect(gain).connect(somSaida);
  src.start(t);
  src.stop(t + dur + 0.05);
}

const SONS = {
  // dashboard: the savings went up, "pling-PLING", two short notes going up
  moeda(c) {
    somTom(c, { type: "square", f0: 988, dur: 0.08, peak: 0.12, attack: 0.005 });
    somTom(c, { type: "square", f0: 1319, at: 0.075, dur: 0.38, peak: 0.12, attack: 0.005 });
  },
  // 1st poke, startled: "bip-bip?", two blips going up like a question
  susto(c) {
    somTom(c, { type: "square", f0: 600, f1: 1150, dur: 0.11, peak: 0.16 });
    somTom(c, { type: "square", f0: 1250, f1: 1450, at: 0.13, dur: 0.07, peak: 0.13 });
  },
  // 2nd-3rd, annoyed: short low bee buzz (two detuned sawtooths, fast wobble)
  bzzt(c) {
    const vib = { rate: 28, depth: 16 };
    const filter = { type: "lowpass", freq: 1500 };
    somTom(c, { type: "sawtooth", f0: 185, f1: 200, linear: true, dur: 0.2, peak: 0.2, vib, filter });
    somTom(c, { type: "sawtooth", f0: 191, f1: 206, linear: true, dur: 0.2, peak: 0.14, vib, filter });
  },
  // 4th-5th, angry: stronger, shakier buzz plus the hiss of steam
  brava(c) {
    const vib = { rate: 38, depth: 34 };
    const filter = { type: "lowpass", freq: 2200, q: 3 };
    somTom(c, { type: "sawtooth", f0: 140, f1: 178, linear: true, dur: 0.34, peak: 0.24, vib, filter });
    somTom(c, { type: "sawtooth", f0: 147, f1: 186, linear: true, dur: 0.34, peak: 0.16, vib, filter });
    somRuidoBranco(c, { at: 0.12, dur: 0.38, peak: 0.1, attack: 0.08, filter: { type: "highpass", freq: 2600 } });
  },
  // 6th, sulks and runs off: "bwomp" going down, then the buzz fading away
  foge(c) {
    somTom(c, { type: "square", f0: 460, f1: 150, dur: 0.26, peak: 0.17, filter: { type: "lowpass", freq: 1800 } });
    somTom(c, {
      type: "sawtooth",
      f0: 250,
      f1: 165,
      at: 0.27,
      dur: 0.6,
      peak: 0.17,
      attack: 0.03,
      vib: { rate: 32, depth: 20 },
      filter: { type: "lowpass", freq: 1400 },
    });
  },
  // poked while sulking: "hmpf", a puff of air and a short low grunt
  hmpf(c) {
    somRuidoBranco(c, { dur: 0.11, peak: 0.16, filter: { type: "lowpass", freq: 700 } });
    somTom(c, { type: "square", f0: 120, f1: 84, dur: 0.13, peak: 0.08, filter: { type: "lowpass", freq: 900 } });
  },
};

function tocarSom(nome) {
  if (!somLigado || !SONS[nome]) return;
  try {
    const c = somAudio();
    if (c) SONS[nome](c);
  } catch {
    // sound is a nicety: never let it break the office
  }
}

const botoesSom = document.querySelectorAll("#sound-toggle, [data-som-alternar]");

function atualizarBotaoSom() {
  for (const btn of botoesSom) {
    btn.textContent = somLigado ? "🔊" : "🔇";
    btn.title = somLigado ? "Sons ligados (clique para silenciar)" : "Sons desligados (clique para ligar)";
    btn.setAttribute("aria-pressed", String(!somLigado));
    btn.setAttribute("aria-label", somLigado ? "Silenciar sons" : "Ligar sons");
  }
}

for (const btn of botoesSom) {
  btn.addEventListener("click", () => {
    somLigado = !somLigado;
    try {
      localStorage.setItem("som", somLigado ? "on" : "off");
    } catch {}
    atualizarBotaoSom();
  });
}
atualizarBotaoSom();

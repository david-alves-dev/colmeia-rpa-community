// The neighborhood around the office: a futuristic, mixed robot city
// (homes with solar roofs, shops with neon signs, towers with drone pads,
// small parks and charging lots) laid out in blocks around the office's
// lot, so the office never floats in an empty void on big screens or in
// TV mode. Self-driving cars cruise the streets.
//
// Everything is generated here, from a seed (the client's slug), so each
// client always gets the same neighborhood. Loaded before game.js, whose
// constants (SORT_BASE, LIGHTING_DEPTH...) are only read at run time.

const CITY_MARGIN = 2600; // world px drawn past the lot: covers the widest screen at the lowest zoom
const CITY_PAN = 320; // how far past the lot the camera may be dragged
const CITY_ROAD = 56; // two lanes
const CITY_WALK = 14; // sidewalk on each side of a road
const CITY_BLOCK = 360; // a city block's inside, between sidewalks
const CITY_NEAR = 2; // blocks around the lot that get street lamps and most of the traffic
const CITY_CARS = 14;
const CAR_COLORS = { branco: "#e9edf2", prata: "#aab4c0", grafite: "#3b4452", vermelho: "#c8423b", azul: "#3a6fd1" };

function hashTexto(texto) {
  let h = 2166136261;
  for (const c of String(texto)) h = Math.imul(h ^ c.charCodeAt(0), 16777619);
  return h >>> 0;
}

// A canvas texture drawn with fillRect calls, once per key.
function texturaCanvas(scene, key, w, h, draw) {
  if (scene.textures.exists(key)) return key;
  const tex = scene.textures.createCanvas(key, w, h);
  const ctx = tex.getContext();
  const px = (x, y, ww, hh, color) => {
    ctx.fillStyle = color;
    ctx.fillRect(x, y, ww, hh);
  };
  draw(px, ctx);
  tex.refresh();
  return key;
}

// ---- ground textures ----

function texturasDoChao(scene) {
  texturaCanvas(scene, "city_asfalto", 32, 32, (px) => {
    const r = seededRandom(11);
    px(0, 0, 32, 32, "#2b3038");
    for (let i = 0; i < 40; i++) px(Math.floor(r() * 32), Math.floor(r() * 32), 1, 1, i % 2 ? "#323842" : "#262a31");
  });
  texturaCanvas(scene, "city_calcada", 32, 32, (px) => {
    px(0, 0, 32, 32, "#8d97a5");
    px(0, 0, 32, 1, "#7c8694");
    px(0, 16, 32, 1, "#7c8694");
    px(0, 0, 1, 32, "#7c8694");
    px(16, 0, 1, 32, "#7c8694");
    px(1, 1, 2, 1, "#9ba5b2");
    px(17, 17, 2, 1, "#9ba5b2");
  });
  texturaCanvas(scene, "city_praca", 32, 32, (px) => {
    px(0, 0, 32, 32, "#6f7a8a");
    for (const o of [0, 8, 16, 24]) {
      px(o, 0, 1, 32, "#646e7d");
      px(0, o, 32, 1, "#646e7d");
    }
  });
  // roads: asphalt, edge lines and a dashed light-cyan center line
  const rua = (px, horizontal) => {
    const L = (a, b, w, h, c) => (horizontal ? px(a, b, w, h, c) : px(b, a, h, w, c));
    const r = seededRandom(5);
    L(0, 0, 32, CITY_ROAD, "#2b3038");
    for (let i = 0; i < 50; i++) L(Math.floor(r() * 32), Math.floor(r() * CITY_ROAD), 1, 1, "#323842");
    L(0, 3, 32, 1, "#9aa3ae");
    L(0, CITY_ROAD - 4, 32, 1, "#9aa3ae");
    L(0, CITY_ROAD / 2 - 1, 14, 2, "#8fd8e6");
  };
  texturaCanvas(scene, "city_rua_h", 32, CITY_ROAD, (px) => rua(px, true));
  texturaCanvas(scene, "city_rua_v", CITY_ROAD, 32, (px) => rua(px, false));
  // zebra crossings
  texturaCanvas(scene, "city_faixa_h", CITY_ROAD, 12, (px) => {
    for (let x = 4; x < CITY_ROAD - 4; x += 8) px(x, 1, 5, 10, "#d9dee5");
  });
  texturaCanvas(scene, "city_faixa_v", 12, CITY_ROAD, (px) => {
    for (let y = 4; y < CITY_ROAD - 4; y += 8) px(1, y, 10, 5, "#d9dee5");
  });
  // street lamp: slim pole, curved arm, a light-cyan lamp head
  texturaCanvas(scene, "city_poste", 10, 30, (px) => {
    px(4, 6, 2, 24, "#55606f");
    px(4, 28, 3, 2, "#3d4653");
    px(4, 4, 5, 2, "#55606f");
    px(6, 6, 4, 2, "#c9f4ff");
  });
  // soft round glow, drawn with the ADD blend for lamps and headlights
  texturaCanvas(scene, "city_brilho", 48, 48, (px, ctx) => {
    const g = ctx.createRadialGradient(24, 24, 0, 24, 24, 24);
    g.addColorStop(0, "rgba(255,255,255,0.9)");
    g.addColorStop(0.4, "rgba(255,255,255,0.35)");
    g.addColorStop(1, "rgba(255,255,255,0)");
    ctx.fillStyle = g;
    ctx.fillRect(0, 0, 48, 48);
  });
  // EV charger: a slim post with a light-cyan screen
  texturaCanvas(scene, "city_carregador", 8, 18, (px) => {
    px(1, 2, 6, 15, "#d9e0e8");
    px(1, 2, 6, 1, "#f2f5f8");
    px(2, 4, 4, 4, "#4fe0f0");
    px(1, 16, 6, 2, "#55606f");
  });
}

// ---- self-driving cars (one strip per color: right, down) ----

function texturasDosCarros(scene) {
  for (const [nome, cor] of Object.entries(CAR_COLORS)) {
    const escuro = Phaser.Display.Color.HexStringToColor(cor).darken(28).rgba;
    // facing right: long, low, a glass roof and full-width light bars
    texturaCanvas(scene, `carro_h_${nome}`, 30, 16, (px) => {
      px(2, 3, 26, 11, "#11151b"); // outline
      px(3, 4, 24, 9, cor);
      px(1, 5, 1, 7, "#11151b");
      px(28, 5, 1, 7, "#11151b");
      px(9, 5, 12, 7, "#1d2733"); // glass roof
      px(10, 6, 5, 1, "#3e5266");
      px(14, 8, 2, 2, "#4fe0f0"); // roof sensor
      px(27, 5, 1, 7, "#f4fbff"); // front light bar
      px(3, 5, 1, 7, "#ff5a5a"); // rear light bar
      px(3, 12, 24, 1, escuro);
      px(6, 13, 4, 2, "#0b0e12"); // wheels
      px(20, 13, 4, 2, "#0b0e12");
    });
    // facing down (front at the bottom); flipped on Y it faces up
    texturaCanvas(scene, `carro_v_${nome}`, 16, 28, (px) => {
      px(2, 1, 12, 26, "#11151b");
      px(3, 2, 10, 24, cor);
      px(4, 8, 8, 11, "#1d2733");
      px(5, 9, 1, 4, "#3e5266");
      px(7, 13, 2, 2, "#4fe0f0");
      px(3, 25, 10, 1, "#f4fbff");
      px(3, 2, 10, 1, "#ff5a5a");
      px(1, 5, 1, 4, "#0b0e12");
      px(14, 5, 1, 4, "#0b0e12");
      px(1, 19, 1, 4, "#0b0e12");
      px(14, 19, 1, 4, "#0b0e12");
    });
  }
}

// ---- buildings: each kind draws its day look and its lit-at-night layer ----

const PAREDES_CLARAS = ["#dfe6ee", "#d3dde8", "#e8e4dc", "#cfe0e3"];
const TELHADOS = ["#3fb3a7", "#56708f", "#7a6a9e", "#4a5d78", "#b5656a"];
const NEONS = ["#4fe0f0", "#e05fd0", "#e5a82e", "#7cf0a0"];
const VIDRO = "#7fb5cf";
const LUZ_JANELA = "#ffd98a";

// home: a roof seen from above (solar panels) and a short front wall
function desenharCasa(px, luz, w, h, r) {
  const fh = 28;
  const parede = PAREDES_CLARAS[Math.floor(r() * PAREDES_CLARAS.length)];
  const telhado = TELHADOS[Math.floor(r() * TELHADOS.length)];
  px(0, 0, w, h, "#121c2b");
  px(1, 1, w - 2, h - fh - 1, telhado);
  px(1, 1, w - 2, 1, Phaser.Display.Color.HexStringToColor(telhado).lighten(15).rgba);
  // solar panels
  const pw = Math.floor((w - 16) * 0.7);
  px(8, 8, pw, h - fh - 18, "#1f3555");
  for (let x = 8; x < 8 + pw; x += 8) px(x, 8, 1, h - fh - 18, "#35507a");
  for (let y = 8; y < h - fh - 10; y += 6) px(8, y, pw, 1, "#35507a");
  // front wall: door with a light-cyan frame, two windows
  px(1, h - fh, w - 2, fh - 1, parede);
  px(1, h - fh, w - 2, 2, "#00000022");
  const porta = Math.floor(w / 2) - 5;
  px(porta - 1, h - 17, 12, 16, "#4fe0f0");
  px(porta, h - 16, 10, 15, "#22303f");
  for (const jx of [8, w - 22]) {
    px(jx, h - 20, 14, 9, "#2a3a4c");
    px(jx + 1, h - 19, 12, 7, VIDRO);
    if (r() < 0.6) luz(jx + 1, h - 19, 12, 7, LUZ_JANELA);
  }
}

// shop: flat roof with machines, a glass storefront and a neon sign
function desenharLoja(px, luz, w, h, r) {
  const fh = 32;
  const neon = NEONS[Math.floor(r() * NEONS.length)];
  px(0, 0, w, h, "#121c2b");
  px(1, 1, w - 2, h - fh - 1, "#5b6573");
  for (let i = 0; i < 3; i++) {
    const ax = 8 + Math.floor(r() * (w - 30));
    const ay = 8 + Math.floor(r() * Math.max(1, h - fh - 30));
    px(ax, ay, 16, 12, "#7d8794");
    px(ax + 2, ay + 2, 12, 8, "#6a7380");
    px(ax + 4, ay + 4, 8, 1, "#8e98a4");
  }
  px(1, h - fh, w - 2, fh - 1, "#3a4659");
  px(4, h - fh + 3, w - 8, 4, neon); // sign
  luz(4, h - fh + 3, w - 8, 4, neon);
  px(4, h - fh + 10, w - 8, fh - 12, "#26313f");
  px(5, h - fh + 11, w - 10, fh - 14, VIDRO);
  for (let x = 5; x < w - 6; x += 18) px(x, h - fh + 11, 1, fh - 14, "#26313f");
  luz(5, h - fh + 11, w - 10, fh - 14, LUZ_JANELA);
}

// tower: roof with a drone pad and an antenna, many lit floors, LED edges
function desenharTorre(px, luz, w, h, r) {
  const fh = Math.min(140, Math.floor(h * 0.6));
  const neon = NEONS[Math.floor(r() * NEONS.length)];
  px(0, 0, w, h, "#121c2b");
  px(1, 1, w - 2, h - fh - 1, "#4c5869");
  px(1, 1, w - 2, 1, "#5f6c7e");
  // drone pad: an octagon-ish ring with a cross
  const cx = Math.floor(w / 2);
  const cy = Math.floor((h - fh) / 2);
  const rr = Math.min(16, Math.floor((h - fh) / 2) - 6);
  if (rr > 6) {
    px(cx - rr, cy - rr + 4, rr * 2, rr * 2 - 8, "#e5a82e");
    px(cx - rr + 4, cy - rr, rr * 2 - 8, rr * 2, "#e5a82e");
    px(cx - rr + 2, cy - rr + 6, rr * 2 - 4, rr * 2 - 12, "#3d4757");
    px(cx - rr + 6, cy - rr + 2, rr * 2 - 12, rr * 2 - 4, "#3d4757");
    px(cx - 1, cy - 6, 2, 12, "#e5a82e");
    px(cx - 6, cy - 1, 12, 2, "#e5a82e");
  }
  px(6, 5, 2, 10, "#9aa3ae");
  px(5, 4, 4, 2, "#ff5a5a");
  luz(5, 4, 4, 2, "#ff5a5a");
  // facade: floors of glass between slabs
  px(1, h - fh, w - 2, fh - 1, "#2c3747");
  for (let y = h - fh + 4; y < h - 14; y += 12) {
    px(4, y, w - 8, 7, "#1f2935");
    for (let x = 5; x < w - 6; x += 9) {
      px(x, y + 1, 7, 5, VIDRO);
      if (r() < 0.45) luz(x, y + 1, 7, 5, r() < 0.25 ? "#bff4ff" : LUZ_JANELA);
    }
  }
  // entrance and the LED edges
  px(cx - 10, h - 13, 20, 12, "#22303f");
  px(cx - 9, h - 12, 18, 11, VIDRO);
  luz(cx - 9, h - 12, 18, 11, LUZ_JANELA);
  px(2, h - fh, 1, fh - 2, neon);
  px(w - 3, h - fh, 1, fh - 2, neon);
  luz(2, h - fh, 1, fh - 2, neon);
  luz(w - 3, h - fh, 1, fh - 2, neon);
}

// Builds the variants once (day texture + lit layer texture each).
function variantesDePredios(scene) {
  if (scene.textures.exists("predio_casa_0")) return VARIANTES_CACHE;
  const lista = [];
  const r = seededRandom(97);
  const fazer = (tipo, i, w, h, desenhar) => {
    const key = `predio_${tipo}_${i}`;
    const rects = [];
    const seed = Math.floor(r() * 1e9);
    texturaCanvas(scene, key, w, h, (px) => desenhar(px, (...a) => rects.push(a), w, h, seededRandom(seed)));
    texturaCanvas(scene, `${key}_luz`, w, h, (px) => rects.forEach((a) => px(...a)));
    lista.push({ key, tipo, w, h });
  };
  for (let i = 0; i < 6; i++) fazer("casa", i, 86 + Math.floor(r() * 4) * 10, 92 + Math.floor(r() * 3) * 8, desenharCasa);
  for (let i = 0; i < 5; i++) fazer("loja", i, 120 + Math.floor(r() * 6) * 10, 100 + Math.floor(r() * 3) * 6, desenharLoja);
  for (let i = 0; i < 5; i++) fazer("torre", i, 104 + Math.floor(r() * 5) * 10, 200 + Math.floor(r() * 5) * 30, desenharTorre);
  VARIANTES_CACHE = lista;
  return lista;
}
let VARIANTES_CACHE = [];

// ---- layout ----

// Road center lines from the lot outwards until past the city margin.
function linhasDeRua(inicio, fim) {
  const passo = CITY_ROAD + 2 * CITY_WALK + CITY_BLOCK;
  const linhas = [];
  for (let c = inicio - CITY_WALK - CITY_ROAD / 2; c > inicio - CITY_MARGIN - passo; c -= passo) linhas.unshift(c);
  for (let c = fim + CITY_WALK + CITY_ROAD / 2; c < fim + CITY_MARGIN + passo; c += passo) linhas.push(c);
  return linhas;
}

// Builds the neighborhood around the lot (0, 0, lotW, lotH) and returns
// what game.js needs: the objects (kept off the minimap), the lighting hook
// and the per-frame car update.
function construirCidade(scene, lotW, lotH, semente) {
  texturasDoChao(scene);
  texturasDosCarros(scene);
  const variantes = variantesDePredios(scene);
  const r = seededRandom(hashTexto(semente) || 1);
  const objetos = [];
  const luzes = []; // lit windows/neon layers, faded in at night
  const brilhos = []; // lamp glows, faded in at night
  const add = (o) => (objetos.push(o), o);

  const x0 = -CITY_MARGIN;
  const y0 = -CITY_MARGIN;
  const W = lotW + 2 * CITY_MARGIN;
  const H = lotH + 2 * CITY_MARGIN;
  const ruasV = linhasDeRua(0, lotW); // x of each vertical road
  const ruasH = linhasDeRua(0, lotH); // y of each horizontal road

  // sidewalk everywhere, roads over it, crossings on top
  add(scene.add.tileSprite(x0, y0, W, H, "city_calcada").setOrigin(0, 0).setDepth(-40));
  for (const x of ruasV) add(scene.add.tileSprite(x - CITY_ROAD / 2, y0, CITY_ROAD, H, "city_rua_v").setOrigin(0, 0).setDepth(-35));
  for (const y of ruasH) add(scene.add.tileSprite(x0, y - CITY_ROAD / 2, W, CITY_ROAD, "city_rua_h").setOrigin(0, 0).setDepth(-35));
  for (const x of ruasV) {
    for (const y of ruasH) {
      add(scene.add.tileSprite(x - CITY_ROAD / 2, y - CITY_ROAD / 2, CITY_ROAD, CITY_ROAD, "city_asfalto").setOrigin(0, 0).setDepth(-34));
    }
  }
  // zebra crossings at the lot's four corners
  const vizinhas = (linhas, a, b) => [linhas.filter((c) => c < a).pop(), linhas.find((c) => c > b)];
  const [vEsq, vDir] = vizinhas(ruasV, 0, lotW);
  const [hCima, hBaixo] = vizinhas(ruasH, 0, lotH);
  for (const x of [vEsq, vDir]) {
    for (const y of [hCima, hBaixo]) {
      for (const s of [-1, 1]) {
        add(scene.add.image(x, y + s * (CITY_ROAD / 2 + 8), "city_faixa_h").setDepth(-33));
        add(scene.add.image(x + s * (CITY_ROAD / 2 + 8), y, "city_faixa_v").setDepth(-33));
      }
    }
  }

  // blocks: the space between consecutive roads, except the lot itself
  const bordas = (linhas) => {
    const out = [];
    for (let i = 0; i < linhas.length - 1; i++) {
      out.push({ a: linhas[i] + CITY_ROAD / 2 + CITY_WALK, b: linhas[i + 1] - CITY_ROAD / 2 - CITY_WALK, ordem: i });
    }
    return out;
  };
  const colunas = bordas(ruasV);
  const linhas = bordas(ruasH);
  const iLote = colunas.findIndex((c) => c.a <= 0 && c.b >= lotW - 1);
  const jLote = linhas.findIndex((l) => l.a <= 0 && l.b >= lotH - 1);

  for (const [i, col] of colunas.entries()) {
    for (const [j, lin] of linhas.entries()) {
      if (i === iLote && j === jLote) continue;
      const perto = Math.abs(i - iLote) <= CITY_NEAR && Math.abs(j - jLote) <= CITY_NEAR;
      const q = { x: col.a, y: lin.a, w: col.b - col.a, h: lin.b - lin.a };
      for (const parte of dividirQuarteirao(scene, q, add)) {
        montarQuarteirao(scene, parte, r, variantes, add, luzes, perto);
      }
    }
  }

  // street lamps along the roads near the lot, both sides, staggered
  const perto = (c, linhasRua, a, b) => c > a - (CITY_NEAR + 0.5) * (CITY_BLOCK + 84) && c < b + (CITY_NEAR + 0.5) * (CITY_BLOCK + 84);
  // the texture's arm points right; `esquerda` mirrors it (and its light).
  // `luzY` moves the light on the ground, so it falls on the road
  const poste = (x, y, esquerda = false, luzY = 0) => {
    const img = add(scene.add.image(x, y, "city_poste").setOrigin(0.5, 1).setDepth(SORT_BASE + y).setFlipX(esquerda));
    const lado = esquerda ? -3 : 3;
    const b = add(scene.add.image(x + lado, y - 23, "city_brilho").setScale(0.6).setBlendMode(Phaser.BlendModes.ADD));
    b.setDepth(LIGHTING_DEPTH + 1).setTint(0xbff4ff).setAlpha(0);
    const chao = add(scene.add.image(x + lado, y - 2 + luzY, "city_brilho").setScale(1.5, 0.6).setBlendMode(Phaser.BlendModes.ADD));
    chao.setDepth(LIGHTING_DEPTH + 1).setTint(0xffe2a8).setAlpha(0);
    brilhos.push(b, chao);
    return img;
  };
  for (const x of ruasV.filter((c) => perto(c, ruasV, 0, lotW))) {
    for (let y = hCima - 2 * (CITY_BLOCK + 84); y < hBaixo + 2 * (CITY_BLOCK + 84); y += 150) {
      if (ruasH.some((c) => Math.abs(c - y) < CITY_ROAD)) continue;
      poste(x - CITY_ROAD / 2 - 6, y);
      poste(x + CITY_ROAD / 2 + 6, y + 75, true); // right sidewalk: arm over the road
    }
  }
  for (const y of ruasH.filter((c) => perto(c, ruasH, 0, lotH))) {
    // seen from the front here, so the arm stays sideways, alternating
    let i = 0;
    for (let x = vEsq - 2 * (CITY_BLOCK + 84); x < vDir + 2 * (CITY_BLOCK + 84); x += 150) {
      if (ruasV.some((c) => Math.abs(c - x) < CITY_ROAD)) continue;
      poste(x, y - CITY_ROAD / 2 - 3, i % 2 === 1, 20);
      poste(x + 75, y + CITY_ROAD / 2 + 12, i % 2 === 0, -22);
      i++;
    }
  }

  const transito = criarTransito(scene, ruasV, ruasH, { x0, y0, W, H }, { vEsq, vDir, hCima, hBaixo }, r, add);

  return {
    objetos,
    // dark rectangles over the city, matching the lot's darkness layer
    escuridao: [
      scene.add.rectangle(x0, y0, W, CITY_MARGIN, 0, 0),
      scene.add.rectangle(x0, lotH, W, CITY_MARGIN, 0, 0),
      scene.add.rectangle(x0, 0, CITY_MARGIN, lotH, 0, 0),
      scene.add.rectangle(lotW, 0, CITY_MARGIN, lotH, 0, 0),
    ].map((q) => add(q.setOrigin(0, 0).setDepth(LIGHTING_DEPTH))),
    aplicarLuz(light) {
      for (const q of this.escuridao) q.setFillStyle(light.color, light.alpha);
      for (const l of luzes) l.setAlpha(light.lights * 0.95);
      for (const b of brilhos) b.setAlpha(light.lights * 0.4);
      transito.luz = light.lights;
    },
    atualizar: (delta) => transito.atualizar(delta),
  };
}

// Blocks in the lot's row or column take the lot's size: when an admin
// makes the office big, they stretch. A stretched block is split into
// regular-sized ones by local streets, so the extra area becomes more city
// instead of a few buildings lost on a huge plaza.
function dividirQuarteirao(scene, q, add) {
  const vao = CITY_ROAD + 2 * CITY_WALK;
  const nx = Math.max(1, Math.round((q.w + vao) / (CITY_BLOCK + vao)));
  const ny = Math.max(1, Math.round((q.h + vao) / (CITY_BLOCK + vao)));
  if (nx === 1 && ny === 1) return [q];
  const pw = (q.w - (nx - 1) * vao) / nx;
  const ph = (q.h - (ny - 1) * vao) / ny;
  // local streets, crossing the block's sidewalk to meet the main roads
  for (let i = 1; i < nx; i++) {
    const x = Math.round(q.x + i * pw + (i - 1) * vao + CITY_WALK);
    add(scene.add.tileSprite(x, q.y - CITY_WALK, CITY_ROAD, q.h + 2 * CITY_WALK, "city_rua_v").setOrigin(0, 0).setDepth(-35));
  }
  for (let j = 1; j < ny; j++) {
    const y = Math.round(q.y + j * ph + (j - 1) * vao + CITY_WALK);
    add(scene.add.tileSprite(q.x - CITY_WALK, y, q.w + 2 * CITY_WALK, CITY_ROAD, "city_rua_h").setOrigin(0, 0).setDepth(-35));
  }
  for (let i = 1; i < nx; i++) {
    for (let j = 1; j < ny; j++) {
      const x = Math.round(q.x + i * pw + (i - 1) * vao + CITY_WALK);
      const y = Math.round(q.y + j * ph + (j - 1) * vao + CITY_WALK);
      add(scene.add.tileSprite(x, y, CITY_ROAD, CITY_ROAD, "city_asfalto").setOrigin(0, 0).setDepth(-34));
    }
  }
  const partes = [];
  for (let i = 0; i < nx; i++) {
    for (let j = 0; j < ny; j++) {
      partes.push({
        x: Math.round(q.x + i * (pw + vao)),
        y: Math.round(q.y + j * (ph + vao)),
        w: Math.floor(pw),
        h: Math.floor(ph),
      });
    }
  }
  return partes;
}

function montarQuarteirao(scene, q, r, variantes, add, luzes, perto) {
  const sorteio = r();
  const tipo = sorteio < 0.14 ? "praca" : sorteio < 0.24 ? "recarga" : sorteio < 0.5 ? "torres" : "bairro";

  if (tipo === "praca") {
    add(scene.add.tileSprite(q.x, q.y, q.w, q.h, "grass").setOrigin(0, 0).setDepth(-30));
    // paths crossing the park
    add(scene.add.tileSprite(q.x + q.w / 2 - 7, q.y, 14, q.h, "city_praca").setOrigin(0, 0).setDepth(-29));
    add(scene.add.tileSprite(q.x, q.y + q.h / 2 - 7, q.w, 14, "city_praca").setOrigin(0, 0).setDepth(-29));
    const arvores = Math.max(5, Math.round((9 * q.w * q.h) / (CITY_BLOCK * CITY_BLOCK)));
    for (let k = 0; k < arvores; k++) {
      const tx = q.x + 24 + r() * (q.w - 48);
      const ty = q.y + 30 + r() * (q.h - 40);
      if (Math.abs(tx - (q.x + q.w / 2)) < 24 || Math.abs(ty - (q.y + q.h / 2)) < 30) continue;
      add(scene.add.image(tx, ty, "tree").setOrigin(0.5, 1).setDepth(SORT_BASE + ty));
    }
    return;
  }

  if (tipo === "recarga") {
    add(scene.add.tileSprite(q.x, q.y, q.w, q.h, "city_asfalto").setOrigin(0, 0).setDepth(-30));
    const g = add(scene.add.graphics().setDepth(-29));
    g.fillStyle(0xd9dee5, 0.8);
    const cores = Object.keys(CAR_COLORS);
    for (let fileira = 0; fileira < 2; fileira++) {
      const y = q.y + 40 + fileira * (q.h / 2);
      for (let x = q.x + 20; x < q.x + q.w - 30; x += 34) {
        g.fillRect(x, y, 1, 40);
        add(scene.add.image(x + 17, y - 8, "city_carregador").setOrigin(0.5, 1).setDepth(SORT_BASE + y - 8));
        if (r() < 0.6) {
          const cor = cores[Math.floor(r() * cores.length)];
          const carro = add(scene.add.image(x + 17, y + 20, `carro_v_${cor}`).setFlipY(r() < 0.5));
          carro.setDepth(SORT_BASE + y + 34);
        }
      }
    }
    return;
  }

  // buildings in one row of towers, or two rows of homes and shops, on a
  // plaza; homes keep a small garden, and trees fill what's left of a row
  add(scene.add.tileSprite(q.x, q.y, q.w, q.h, "city_praca").setOrigin(0, 0).setDepth(-30));
  const fileiras = tipo === "torres" ? [{ y: q.y, h: q.h }] : [{ y: q.y, h: q.h / 2 }, { y: q.y + q.h / 2, h: q.h / 2 }];
  const arvore = (x, base) => add(scene.add.image(x, base, "tree").setOrigin(0.5, 1).setDepth(SORT_BASE + base));
  for (const f of fileiras) {
    // pick the row first, then center it, so leftovers split on both ends
    const itens = [];
    let usado = 0;
    for (;;) {
      const livre = q.w - 12 - usado;
      const opcoes = variantes.filter(
        (v) => v.w <= livre && v.h <= f.h - 10 && (tipo === "torres" ? v.tipo !== "casa" : v.tipo !== "torre"),
      );
      if (!opcoes.length) break;
      const preferidas = tipo === "torres" ? opcoes.filter((v) => v.tipo === "torre") : opcoes;
      const lista = preferidas.length ? preferidas : opcoes;
      const v = lista[Math.floor(r() * lista.length)];
      itens.push(v);
      usado += v.w + 6;
    }
    const sobra = q.w - (usado - 6);
    let x = q.x + Math.floor(sobra / 2);
    const base = f.y + f.h - 8;
    for (const v of itens) {
      const flip = r() < 0.5;
      if (v.tipo === "casa") {
        add(scene.add.tileSprite(x - 3, base - v.h - 3, v.w + 6, v.h + 6, "grass").setOrigin(0, 0).setDepth(-29));
      }
      // a soft shadow on the ground, then the building and its night layer
      add(scene.add.rectangle(x + 4, base - v.h + 6, v.w, v.h, 0x000000, 0.22).setOrigin(0, 0).setDepth(-28));
      add(scene.add.image(x, base, v.key).setOrigin(0, 1).setFlipX(flip).setDepth(SORT_BASE + base));
      const luz = add(scene.add.image(x, base, `${v.key}_luz`).setOrigin(0, 1).setFlipX(flip));
      luz.setDepth(LIGHTING_DEPTH + 2).setAlpha(0);
      luzes.push(luz);
      x += v.w + 6;
    }
    // trees in the gaps at both ends of the row
    const ponta = Math.floor(sobra / 2);
    if (ponta >= 26) {
      arvore(q.x + ponta / 2, base);
      arvore(q.x + q.w - ponta / 2, base);
    }
  }
}

// ---- traffic: robotaxis driving straight along the roads ----

function criarTransito(scene, ruasV, ruasH, area, lote, r, add) {
  const faixas = [];
  for (const x of ruasV) {
    for (const dir of [1, -1]) {
      // right-hand traffic: heading down keeps to the west side
      faixas.push({ eixo: "v", c: x + (dir > 0 ? -1 : 1) * (CITY_ROAD / 4), dir, perto: x >= lote.vEsq - 900 && x <= lote.vDir + 900 });
    }
  }
  for (const y of ruasH) {
    for (const dir of [1, -1]) {
      faixas.push({ eixo: "h", c: y + (dir > 0 ? 1 : -1) * (CITY_ROAD / 4), dir, perto: y >= lote.hCima - 900 && y <= lote.hBaixo + 900 });
    }
  }
  // each lane keeps one speed, so cars in it never catch up with each other
  for (const f of faixas) f.vel = 42 + Math.floor(r() * 30);

  const inicio = (f) => (f.eixo === "h" ? (f.dir > 0 ? area.x0 - 40 : area.x0 + area.W + 40) : f.dir > 0 ? area.y0 - 40 : area.y0 + area.H + 40);
  const fim = (f) => (f.eixo === "h" ? (f.dir > 0 ? area.x0 + area.W + 40 : area.x0 - 40) : f.dir > 0 ? area.y0 + area.H + 40 : area.y0 - 40);
  const cores = Object.keys(CAR_COLORS);
  const carros = [];

  const livre = (f, pos) => !carros.some((c) => c.faixa === f && Math.abs(c.pos - pos) < 110);
  const escolherFaixa = () => {
    const pool = r() < 0.75 ? faixas.filter((f) => f.perto) : faixas;
    return pool[Math.floor(r() * pool.length)];
  };
  const posicionar = (c) => {
    const f = c.faixa;
    const x = f.eixo === "h" ? c.pos : f.c;
    const y = f.eixo === "h" ? f.c : c.pos;
    c.img.setPosition(x, y).setDepth(SORT_BASE + y + c.img.height / 2);
    // headlights shine ahead of the car
    const ax = f.eixo === "h" ? f.dir * 20 : 0;
    const ay = f.eixo === "v" ? f.dir * 20 : 0;
    c.farol.setPosition(x + ax, y + ay);
  };
  const colocar = (c, f, pos) => {
    const cor = cores[Math.floor(r() * cores.length)];
    c.faixa = f;
    c.pos = pos;
    c.img.setTexture(f.eixo === "h" ? `carro_h_${cor}` : `carro_v_${cor}`);
    c.img.setFlipX(f.eixo === "h" && f.dir < 0).setFlipY(f.eixo === "v" && f.dir < 0);
    c.farol.setScale(f.eixo === "h" ? 0.9 : 0.6, f.eixo === "h" ? 0.6 : 0.9);
    posicionar(c);
  };

  for (let k = 0; k < CITY_CARS; k++) {
    const c = {
      img: add(scene.add.image(0, 0, "carro_h_branco")),
      farol: add(scene.add.image(0, 0, "city_brilho").setBlendMode(Phaser.BlendModes.ADD).setTint(0xf4fbff).setDepth(LIGHTING_DEPTH + 1).setAlpha(0)),
    };
    // start spread along their lanes, not all at the edge
    for (let t = 0; t < 10; t++) {
      const f = escolherFaixa();
      const a = inicio(f);
      const b = fim(f);
      const pos = a + (b - a) * r();
      if (livre(f, pos)) {
        colocar(c, f, pos);
        break;
      }
    }
    if (c.faixa) carros.push(c);
    else {
      c.img.destroy();
      c.farol.destroy();
    }
  }

  const transito = {
    luz: 0,
    atualizar(delta) {
      for (const c of carros) {
        const f = c.faixa;
        c.pos += f.dir * f.vel * (delta / 1000);
        if ((f.dir > 0 && c.pos > fim(f)) || (f.dir < 0 && c.pos < fim(f))) {
          // off the map: comes back on a lane whose start is clear (or
          // waits off screen and tries again on the next frame)
          for (let t = 0; t < 5; t++) {
            const nova = escolherFaixa();
            if (livre(nova, inicio(nova))) {
              colocar(c, nova, inicio(nova));
              break;
            }
          }
          continue;
        }
        posicionar(c);
        c.farol.setAlpha(transito.luz * 0.7);
      }
    },
  };
  return transito;
}

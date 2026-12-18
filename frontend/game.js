// Same origin as the page: the backend serves the frontend too, so this works
// at localhost, on a VM in the client's network, or in the cloud.
const API_URL = "/api";
const WS_URL = `${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/api/ws`;

// fetch() for the API that sends the user to the login page on 401
async function apiFetch(url, opts = {}) {
  const res = await fetch(url, { credentials: "same-origin", ...opts });
  if (res.status === 401) {
    irParaLogin();
    throw new Error("Sessão expirada.");
  }
  return res;
}

// ---- session and client branding ----

let me = null;

function aplicarSessao(dados) {
  me = dados;
  aplicarMarca(me.cliente);
  preencherMarca(document.getElementById("brand"), me.cliente || { nome: "Colmeia RPA" }, "Escritório virtual de robôs");
  document.title = `${me.cliente ? me.cliente.nome : "Colmeia RPA"} · Escritório de Robôs`;
}

const sessionReady = api("/auth/me").then((dados) => {
  aplicarSessao(dados);
  seguirTela(dados);
  montarMenuUsuario(me, { paginaAtual: "office" });
  // Escritório | Painel: the browser remembers the last choice
  for (const a of document.querySelectorAll(".vista-switch a")) {
    a.addEventListener("click", () => {
      try {
        localStorage.setItem("colmeia:visualizacao", a.dataset.vista);
      } catch {}
    });
  }
  // viewers only watch: no registration drawer
  if (!me.pode_editar) {
    const tab = document.getElementById("cadastro-toggle-tab");
    if (tab) tab.style.display = "none";
  }
  if (!me.cliente) {
    document.getElementById("empty-state")?.classList.remove("hidden");
  }
  return me;
});

// Each sector room is a square whose side grows with how many robots it
// holds, arranged in a grid (not a single row) so the map stays readable as
// more sectors are registered instead of turning into one long strip. The
// side is derived directly from the desk grid's own space needs, so it's
// never capped independently of how many desks actually have to fit.
const ROOM_BASE_SIDE = 200;
const DESK_SPACING = 110; // pitch between neighboring desks, wide enough for name tags
const DESK_MARGIN_TOP = 90;
const DESK_MARGIN_BOTTOM = 30;
const DESK_MARGIN_SIDE = 55;
const STREET_WIDTH = 80; // gap between rooms, doubles as the walkable street
const DOOR_WIDTH = 50;
// rooms arranged by hand snap to this grid and keep a corridor between
// them, the same width on every side
const ROOM_GRID = 20;
const ROOM_GAP = 40;
const ROOM_MAX_SIDE = 4000; // same limit as the server

// the grid sits inset inside a grass/tree exterior, like a lot around an office
const EXTERIOR_MARGIN = 70;

const COLOR_IDLE = 0xa3abb6;
const COLOR_WORKING = 0xe5a82e;
const COLOR_SUCCESS = 0x2ecc71;
const COLOR_ERROR = 0xe74c3c;
// an AI run waiting for the person to approve (conector_mcp): blue, so it
// never reads as "working" (honey)
const COLOR_WAITING = 0x5dade2;

// pastel floor tints per sector
const FLOOR_TINTS = [0xd8c9f0, 0xc9e8d0, 0xf5d9b8, 0xc9e0f5, 0xf0c9d8];
// their names in the floor menu (same order; the API saves the index)
const NOMES_CORES_PISO = ["Lilás", "Verde", "Pêssego", "Azul", "Rosa"];

// Each sector gets furniture that matches what that department actually has.
// Keys are normalized (lowercase, no accents) so "RH"/"Financeiro"/etc. match
// regardless of how the seed/cadastro capitalizes them; unknown sector names
// fall back to a generic set so this keeps working for real, unseeded data.
const SECTOR_DECOR = {
  rh: ["bookshelf", "coffee"],
  financeiro: ["cabinet", "coffee"],
  comercial: ["whiteboard", "watercooler"],
};
const DEFAULT_DECOR = ["bookshelf", "watercooler"];

// The furniture an admin can add to a room (right-click), with its label.
const NOMES_DECORACAO = {
  plant: "Planta",
  bookshelf: "Estante",
  cabinet: "Arquivo",
  coffee: "Máquina de café",
  whiteboard: "Quadro branco",
  watercooler: "Bebedouro",
};
const DECOR_GRID = 8; // px; pieces snap to it when placed or moved

// Automatic decoration of a room, as fractions of its width/height: two plants, and
// the sector's own furniture along the left wall unless the desks fill the room.
function autoDecor(sectorName, w, h, robotCount) {
  const fx = (v) => arredondarFracao(v / w);
  const fy = (v) => arredondarFracao(v / h);
  const itens = [
    { tipo: "plant", x: fx(26), y: fy(h - 26) },
    { tipo: "plant", x: fx(w - 26), y: fy(WALL_HEIGHT + 20) },
  ];
  if (robotCount <= 2) {
    const keys = SECTOR_DECOR[normalizeSectorName(sectorName)] || DEFAULT_DECOR;
    keys.forEach((tipo, idx) => {
      const y = 100 + idx * 170;
      if (y < h - 30) itens.push({ tipo, x: fx(26), y: fy(y) });
    });
  }
  return itens;
}

function arredondarFracao(v) {
  return Math.round(v * 10000) / 10000;
}

function copiarItens(itens) {
  return itens.map((i) => ({ tipo: i.tipo, x: i.x, y: i.y }));
}

// Floor material per sector (same normalized keys as SECTOR_DECOR); other
// sectors cycle through the three kinds.
const SECTOR_FLOOR = {
  rh: "carpet",
  financeiro: "tile",
  comercial: "wood",
};
const FLOOR_CYCLE = ["carpet", "wood", "tile"];
// The floors an admin can pick for a room (right-click), with their labels.
const NOMES_PISO = {
  carpet: "Carpete",
  wood: "Madeira",
  tile: "Cerâmica",
  concrete: "Cimento queimado",
};

// How a floor takes the room's color: carpet fully, tile softened, concrete
// only a touch; wood keeps its natural tone (null).
function corDoPiso(material, tint) {
  if (material === "carpet") return tint;
  if (material === "tile") return mixWithWhite(tint, 0.6);
  if (material === "concrete") return mixWithWhite(tint, 0.82);
  return null;
}

function mixWithWhite(color, amount) {
  const c = Phaser.Display.Color.IntegerToRGB(color);
  const mix = (v) => Math.round(v + (255 - v) * amount);
  return Phaser.Display.Color.GetColor(mix(c.r), mix(c.g), mix(c.b));
}

// Small seeded random so generated textures look the same on every load.
function seededRandom(seed) {
  let state = seed;
  return () => {
    state = (state * 1664525 + 1013904223) % 4294967296;
    return state / 4294967296;
  };
}

// Draws the 32x32 pixel-art floor textures on canvases, once.
function generateFloorTextures(scene) {
  const make = (key, draw) => {
    if (scene.textures.exists(key)) return;
    const tex = scene.textures.createCanvas(key, 32, 32);
    const ctx = tex.getContext();
    const px = (x, y, w, h, color) => {
      ctx.fillStyle = color;
      ctx.fillRect(x, y, w, h);
    };
    draw(px);
    tex.refresh();
  };

  // wood: horizontal planks with staggered joints and a little grain
  make("floor_wood", (px) => {
    const rand = seededRandom(7);
    for (let r = 0; r < 4; r++) {
      const y = r * 8;
      px(0, y, 32, 8, r % 2 ? "#b9844e" : "#c48f58");
      px(0, y, 32, 1, "#d29d65");
      px(0, y + 7, 32, 1, "#7a5230");
      px((r * 13 + 5) % 32, y, 1, 7, "#7a5230");
      for (let g = 0; g < 4; g++) {
        px(Math.floor(rand() * 30), y + 2 + Math.floor(rand() * 4), 2 + Math.floor(rand() * 3), 1, "#a8743f");
      }
    }
  });

  // tile: 16px ceramic squares, slight checker, grout lines and a highlight
  make("floor_tile", (px) => {
    px(0, 0, 32, 32, "#f1f3f5");
    px(16, 0, 16, 16, "#e4e8ec");
    px(0, 16, 16, 16, "#e4e8ec");
    for (const o of [0, 16]) {
      px(o + 15, 0, 1, 32, "#b8c0c9");
      px(0, o + 15, 32, 1, "#b8c0c9");
    }
    for (const [tx, ty] of [[0, 0], [16, 0], [0, 16], [16, 16]]) {
      px(tx + 1, ty + 1, 2, 1, "#fbfcfd");
      px(tx + 1, ty + 1, 1, 2, "#fbfcfd");
    }
  });

  // carpet: light neutral with speckles, tinted per sector at draw time
  make("floor_carpet", (px) => {
    const rand = seededRandom(42);
    px(0, 0, 32, 32, "#dedede");
    for (let i = 0; i < 70; i++) px(Math.floor(rand() * 32), Math.floor(rand() * 32), 1, 1, "#c6c6c6");
    for (let i = 0; i < 35; i++) px(Math.floor(rand() * 32), Math.floor(rand() * 32), 1, 1, "#efefef");
  });

  // polished concrete: mid gray with soft cloudy patches, a few pores and a
  // thin joint every 32px; it only takes a faint touch of the room's color
  make("floor_concrete", (px) => {
    const rand = seededRandom(19);
    px(0, 0, 32, 32, "#b9bdc1");
    for (let i = 0; i < 9; i++) {
      const cx = Math.floor(rand() * 28);
      const cy = Math.floor(rand() * 28);
      px(cx, cy, 3 + Math.floor(rand() * 4), 2 + Math.floor(rand() * 3), i % 2 ? "#b1b5b9" : "#c2c6c9");
    }
    for (let i = 0; i < 40; i++) px(Math.floor(rand() * 31), Math.floor(rand() * 31), 1, 1, "#aeb2b6");
    for (let i = 0; i < 18; i++) px(Math.floor(rand() * 31), Math.floor(rand() * 31), 1, 1, "#c9ccd0");
    for (let i = 0; i < 6; i++) px(Math.floor(rand() * 31), Math.floor(rand() * 31), 1, 1, "#979ca1");
    px(0, 31, 32, 1, "#a2a6ab");
    px(31, 0, 1, 32, "#a2a6ab");
  });
}

// ---- Day/night ----------------------------------------------------------

// Keyframes over the day (local hour). alpha = how dark it gets, lights =
// how much the office lights are on (0..1).
const LIGHT_KEYS = [
  { h: 0, color: 0x0a0f2e, alpha: 0.6, lights: 1 },
  { h: 5, color: 0x0a0f2e, alpha: 0.6, lights: 1 },
  { h: 6.5, color: 0x3a2a5a, alpha: 0.28, lights: 0.6 },
  { h: 7.5, color: 0x000000, alpha: 0, lights: 0 },
  { h: 17, color: 0x000000, alpha: 0, lights: 0 },
  { h: 18.5, color: 0x5a2a3a, alpha: 0.32, lights: 0.8 },
  { h: 19.5, color: 0x0a0f2e, alpha: 0.6, lights: 1 },
  { h: 24, color: 0x0a0f2e, alpha: 0.6, lights: 1 },
];

function lightingAt(hour) {
  let i = 0;
  while (i < LIGHT_KEYS.length - 2 && hour >= LIGHT_KEYS[i + 1].h) i++;
  const a = LIGHT_KEYS[i];
  const b = LIGHT_KEYS[i + 1];
  const t = Phaser.Math.Clamp((hour - a.h) / (b.h - a.h), 0, 1);
  // fade between colors only while visible, so day->dusk doesn't flash black
  const from = Phaser.Display.Color.ValueToColor(a.alpha === 0 ? b.color : a.color);
  const to = Phaser.Display.Color.ValueToColor(b.alpha === 0 ? a.color : b.color);
  const c = Phaser.Display.Color.Interpolate.ColorWithColor(from, to, 100, t * 100);
  return {
    color: Phaser.Display.Color.GetColor(c.r, c.g, c.b),
    alpha: Phaser.Math.Linear(a.alpha, b.alpha, t),
    lights: Phaser.Math.Linear(a.lights, b.lights, t),
  };
}

// The header button can force a time of day to preview the lighting.
const LIGHT_MODES = [
  { key: "auto", label: "Auto", icon: "🕒" },
  { key: "day", label: "Dia", icon: "☀️", hour: 12 },
  { key: "dusk", label: "Entardecer", icon: "🌇", hour: 18.5 },
  { key: "night", label: "Noite", icon: "🌙", hour: 22 },
];
let lightMode = "auto";
try {
  const saved = localStorage.getItem("lightMode");
  if (LIGHT_MODES.some((m) => m.key === saved)) lightMode = saved;
} catch {}
// ?luz=night (etc.) in the URL also forces a mode, handy for screenshots
const urlLight = new URLSearchParams(location.search).get("luz");
if (LIGHT_MODES.some((m) => m.key === urlLight)) lightMode = urlLight;

function lightingHour() {
  const mode = LIGHT_MODES.find((m) => m.key === lightMode);
  if (mode && mode.hour !== undefined) return mode.hour;
  const now = new Date();
  return now.getHours() + now.getMinutes() / 60;
}

function normalizeSectorName(name) {
  return name
    .normalize("NFD")
    .replace(/[\u0300-\u036f]/g, "")
    .toLowerCase();
}

// Draw order. Floors, walls and signs stay at depth 0-1. Shadows and status
// rings sit on the floor just above that. Furniture and robots are sorted by
// the Y of their base (SORT_BASE + y), so whatever stands lower on screen is
// drawn in front: a robot walking above a desk passes behind it. Labels,
// bubbles and particles always go on top.
const FLOOR_DECAL_DEPTH = 500;
const SORT_BASE = 1000;
const LABEL_DEPTH = 100000;
const LIGHTING_DEPTH = LABEL_DEPTH - 10; // darkness layer: over the world, under labels

const MINIMAP_MAX_W = 200;
const MINIMAP_MAX_H = 140;
const MINIMAP_MARGIN = 14;

const ROBOT_FEET_Y = 13; // sprite's lowest opaque row, relative to its center

// Monitor screen inside desk.png (cols 16-31, rows 4-11 of the 48x32
// image): its top-left corner relative to the desk image center, and size.
const DESK_SCREEN = { dx: -8, dy: -12, w: 16, h: 8 };
// desk center relative to the robot's home point; no chair, the robot works
// standing right in front of the desk
const DESK_OFFSET_Y = -18; // desk front edge meets the robot's chest

const WALL_HEIGHT = 26; // back wall band at the top of each room

// Every sprite is drawn at 1x in world space and the camera does the scaling.
// Integer zoom steps keep each art pixel the same size on screen (0.5 is a
// zoomed-out overview, where exact pixels matter less).
const ZOOM_STEPS = [0.5, 1, 2, 3, 4];
const PINCH_STEP = 1.35; // fingers this much farther apart (or closer): one zoom step
const DOUBLE_TAP_MS = 300;
const TAP_SLOP = 10; // px a tap may move and still count as a tap
const DEFAULT_ZOOM = 2;

// Text is rendered at this resolution so it stays sharp at the highest zoom.
const TEXT_RESOLUTION = 4;
// Jersey 10: a pixel font with open letters that stay readable at these
// small sizes (the previous one, bold, turned "C" into "O"). It has a
// single weight, so labels never ask for bold.
const PIXEL_FONT = '"Jersey 10", system-ui, sans-serif';

// Phaser bakes text into a texture on creation, so the web font must be
// loaded before any text is created or it falls back to the system font.
const fontsReady = document.fonts.load(`400 12px ${PIXEL_FONT}`).catch(() => {});

// Offsets (world px) of the things that follow a robot around.
const RING_OFFSET_Y = 13; // status ring on the floor, under the feet
const LED_OFFSET_Y = -11; // antenna ball (rows 4-5 of the 32px frame)
const NAME_OFFSET_Y = 17;
const STATUS_OFFSET_Y = 30;
const BUBBLE_OFFSET_X = 13; // beside the head, so it does not cover the monitor
const BUBBLE_OFFSET_Y = -6;

function pixelText(scene, x, y, str, style) {
  const text = scene.add.text(x, y, str, {
    fontFamily: PIXEL_FONT,
    resolution: TEXT_RESOLUTION,
    ...style,
  });
  // pixelArt:true forces nearest-neighbor on every texture; the text is
  // already rendered at high resolution, so smooth filtering keeps it crisp.
  text.texture.setFilter(Phaser.Textures.FilterMode.LINEAR);
  return text;
}

function hexString(color) {
  return `#${color.toString(16).padStart(6, "0")}`;
}

// Text that fits in maxW: tries 13px, then 10px, then cuts the end with "…".
function fitText(scene, str, maxW, style) {
  let text = null;
  for (const size of ["13px", "10px"]) {
    text?.destroy();
    text = pixelText(scene, 0, 0, str, { ...style, fontSize: size });
    if (text.width <= maxW) return text;
  }
  let cut = str;
  while (cut.length > 1 && text.width > maxW) {
    cut = cut.slice(0, -1).trimEnd();
    text.setText(`${cut}…`);
  }
  return text;
}

// Facade sign content limits (world px).
const FACADE_SIGN_MAX_W = 200;
const FACADE_LOGO_MAX_H = 20;

// Loads the client's uploaded logo into the scene. Resolves to the texture
// key, or null when there is no logo or it fails to load (the sign then
// shows the name). The URL carries the logo version, so a new upload gets a
// new key.
function loadClientLogo(scene) {
  const url = me?.cliente?.logo_url;
  if (!url) return Promise.resolve(null);
  const key = `logo:${url}`;
  if (scene.textures.exists(key)) return Promise.resolve(key);
  return new Promise((resolve) => {
    scene.load.once(`filecomplete-image-${key}`, () => resolve(key));
    scene.load.once("loaderror", () => resolve(null));
    scene.load.image(key, url);
    scene.load.start();
  });
}

// Pixel-art conversion of the logo for the facade sign.
const LOGO_ALPHA_CUTOFF = 110; // below this a pixel turns fully transparent
const LOGO_COLORS = 6; // palette size after color reduction

// Turns the logo into pixel art that fits maxW x maxH world px: shrunk to
// its final 1x size (halving in steps, so a large source doesn't alias),
// hard-edged transparency, and a small palette. Drawn at scale 1 with the
// game's nearest-neighbor filter, like every other sprite.
function buildLogoTexture(scene, srcKey, maxW, maxH) {
  const src = scene.textures.get(srcKey).getSourceImage();
  const scale = Math.min(maxW / src.width, maxH / src.height);
  const w = Math.max(1, Math.round(src.width * scale));
  const h = Math.max(1, Math.round(src.height * scale));
  const key = `${srcKey}@px${w}x${h}`;
  if (scene.textures.exists(key)) return { key, w, h };

  let current = src;
  let cw = src.width;
  let ch = src.height;
  while (cw / 2 > w && ch / 2 > h) {
    cw = Math.round(cw / 2);
    ch = Math.round(ch / 2);
    const step = document.createElement("canvas");
    step.width = cw;
    step.height = ch;
    const sctx = step.getContext("2d");
    sctx.imageSmoothingQuality = "high";
    sctx.drawImage(current, 0, 0, cw, ch);
    current = step;
  }

  const tex = scene.textures.createCanvas(key, w, h);
  const ctx = tex.getContext();
  ctx.imageSmoothingQuality = "high";
  ctx.drawImage(current, 0, 0, w, h);
  const image = ctx.getImageData(0, 0, w, h);
  pixelateImageData(image.data);
  ctx.putImageData(image, 0, 0);
  tex.refresh();
  return { key, w, h };
}

// In place on RGBA bytes: alpha becomes 0 or 255, and the opaque pixels are
// reduced to LOGO_COLORS colors (median cut: split the color box along its
// widest channel until there are enough boxes, then use each box's average).
function pixelateImageData(data) {
  const opaque = [];
  for (let i = 0; i < data.length; i += 4) {
    if (data[i + 3] < LOGO_ALPHA_CUTOFF) {
      data[i + 3] = 0;
    } else {
      data[i + 3] = 255;
      opaque.push(i);
    }
  }
  if (opaque.length === 0) return;

  const range = (box, c) => {
    let lo = 255;
    let hi = 0;
    for (const i of box) {
      lo = Math.min(lo, data[i + c]);
      hi = Math.max(hi, data[i + c]);
    }
    return hi - lo;
  };
  let boxes = [opaque];
  while (boxes.length < LOGO_COLORS) {
    // split the box with the widest color spread
    let best = null;
    for (const box of boxes) {
      if (box.length < 2) continue;
      for (let c = 0; c < 3; c++) {
        const r = range(box, c);
        if (r > 0 && (!best || r > best.r)) best = { box, c, r };
      }
    }
    if (!best) break; // fewer distinct colors than the palette size
    const sorted = [...best.box].sort((a, b) => data[a + best.c] - data[b + best.c]);
    const mid = sorted.length >> 1;
    boxes = boxes.filter((b) => b !== best.box).concat([sorted.slice(0, mid), sorted.slice(mid)]);
  }

  for (const box of boxes) {
    const avg = [0, 0, 0];
    for (const i of box) for (let c = 0; c < 3; c++) avg[c] += data[i + c];
    for (let c = 0; c < 3; c++) avg[c] = Math.round(avg[c] / box.length);
    for (const i of box) for (let c = 0; c < 3; c++) data[i + c] = avg[c];
  }
}

// Places a piece of furniture/scenery: depth-sorted by its base and with a
// soft contact shadow on the floor, so it reads as standing in the room.
function addProp(scene, key, x, y) {
  const img = scene.add.image(x, y, key);
  const baseY = y + img.height / 2;
  img.setDepth(SORT_BASE + baseY);
  // kept on the image so the decoration editor can move/remove both together
  img.propShadow = scene.add
    .ellipse(x, baseY - 2, Math.round(img.width * 0.85), 6, 0x000000, 0.22)
    .setDepth(FLOOR_DECAL_DEPTH);
  return img;
}

// Moves a prop (and its shadow), keeping the depth sort by its base.
function moveProp(img, x, y) {
  const baseY = y + img.height / 2;
  img.setPosition(x, y).setDepth(SORT_BASE + baseY);
  img.propShadow?.setPosition(x, baseY - 2);
}

function destroyProp(img) {
  img.propShadow?.destroy();
  img.destroy();
}

const WANDER_SPEED = 30; // px/s, casual roaming

// The looks a robot can have (robo.aparencia) and their sprite strips.
const ROBOT_TEXTURES = { abelha: "robot", classico: "robot_classico", cobra: "robot_cobra" };

function playAnim(s, name, ignoreIfPlaying = false) {
  s.sprite.play(`${s.tex}:${name}`, ignoreIfPlaying);
}

// "idle", "walk"... without the texture prefix
function currentAnim(s) {
  return s.sprite.anims.currentAnim?.key.split(":")[1];
}

// Idle robots sometimes walk up to a piece of furniture in their room and
// use it for a while (coffee, water, a book...): one wander leg in
// VISIT_CHANCE, never the same kind twice in a row, one robot per piece.
const VISIT_CHANCE = 1 / 6;
const VISIT_MS = [4500, 8000];
const VISIT_ACTIVITIES = {
  coffee: { emoji: "☕", texto: "tomando café", efeito: "vapor" },
  watercooler: { emoji: "💧", texto: "bebendo água", efeito: "bolhas" },
  bookshelf: { emoji: "📖", texto: "lendo" },
  whiteboard: { emoji: "✏️", texto: "anotando ideias" },
  cabinet: { emoji: "📁", texto: "organizando arquivos" },
  plant: { emoji: "💦", texto: "regando a planta", efeito: "gotas" },
};
// Two idle robots of the same room sometimes meet and chat: one wander leg
// in CHAT_CHANCE. Two bees are "fazendo cera" (golden hexagons float up);
// any other pair is "batendo papo". The 💬 bubble takes turns.
const CHAT_CHANCE = 1 / 8;
const CHAT_MS = [6000, 10000];
const CHAT_COOLDOWN_MS = 30000; // per robot, so chats stay occasional
const CHAT_WAIT_MS = 3000; // spare time for the other one, on top of its walk
const CHAT_GAP = 30; // px between the two, side by side
const CHAT_TURN_MS = 1300;
const RETURN_SPEED = 90; // px/s, hurries back to the desk to work

// robotId -> { sprite, nameTag, statusText, bubble, homeX, homeY, bounds, setor, room,
//              mode: 'wander'|'toDesk'|'atDesk',
//              path, replan, pausedUntil,
//              pendingStatus, currentStatus, pulseTween }
const sprites = {};

let selectedRoboId = null;
let buildAtual = 0; // the scene's latest build (see create)
// TV mode: only the office, fitted to the screen (see "TV mode" at the end)
let tvMode = false;
// "?embutido=carrossel": the office shown inside the dashboard's Mix view, a
// sector carousel with no controls of its own (the dashboard drives it)
const EMBUTIDO = new URLSearchParams(location.search).get("embutido") === "carrossel";
let tvView = "all"; // "all" (whole building) or "carousel" (one sector at a time)
let carouselIndex = 0;
let lastPanelRefresh = 0;
const PANEL_REFRESH_MS = 250;

class OfficeScene extends Phaser.Scene {
  constructor() {
    super("office");
  }

  preload() {
    // one sprite strip per look a robot can have (same 7-frame layout)
    this.load.spritesheet("robot", "assets/robot.png?v=4", { frameWidth: 32, frameHeight: 32 });
    this.load.spritesheet("robot_classico", "assets/robot_classico.png?v=1", { frameWidth: 32, frameHeight: 32 });
    this.load.spritesheet("robot_cobra", "assets/robot_cobra.png?v=1", { frameWidth: 32, frameHeight: 32 });
    this.load.image("floor", "assets/floor.png?v=3");
    this.load.image("desk", "assets/desk.png");
    this.load.image("plant", "assets/plant.png");
    this.load.image("bookshelf", "assets/bookshelf.png");
    this.load.image("cabinet", "assets/cabinet.png");
    this.load.image("coffee", "assets/coffee.png");
    this.load.image("whiteboard", "assets/whiteboard.png");
    this.load.image("watercooler", "assets/watercooler.png");
    this.load.image("grass", "assets/grass.png");
    this.load.image("tree", "assets/tree.png");
  }

  async create() {
    // Rebuilds can overlap (two "cadastro" messages in a row, more likely in
    // a background tab): an older build still waiting for the server would
    // then draw its robots too. Only the latest build goes on after a wait.
    const build = ++buildAtual;
    const obsoleto = () => build !== buildAtual;

    // the same animations for every look, keyed "<texture>:<name>"
    for (const tex of Object.values(ROBOT_TEXTURES)) {
      const frames = (list) => this.anims.generateFrameNumbers(tex, { frames: list });
      const anim = (name, list, frameRate, repeat = -1) =>
        this.anims.exists(`${tex}:${name}`) || this.anims.create({ key: `${tex}:${name}`, frames: frames(list), frameRate, repeat });
      anim("idle", [0, 1], 1.2);
      // same two frames as idle, played fast: reads as busy typing
      anim("typing", [0, 1], 7);
      // walking: one foot up, both down, the other foot up, both down
      anim("walk", [5, 0, 6, 0], 6);
      anim("run", [5, 0, 6, 0], 11);
      anim("bounce", [4, 3, 2, 3, 4], 8, 0);
    }

    // The scene is rebuilt from scratch on every cadastro change; drop the
    // previous build's robots so removed ones don't linger in the registry.
    for (const id in sprites) delete sprites[id];

    await sessionReady;
    if (obsoleto()) return;
    if (!me.cliente) return; // Colmeia RPA admin with no client registered yet

    const [setoresList, robots, decoracao, layoutSalvo, pisos] = await Promise.all([
      fetchSetores(),
      fetchRobots(),
      fetchDecoracao(),
      fetchLayout(),
      fetchPisos(),
      fontsReady,
    ]);
    if (obsoleto()) return;
    const sectors = buildSectorsMap(setoresList, robots);
    const layout = computeLayout(Object.keys(sectors), sectors, layoutSalvo);
    this.layoutCustom = layout.custom;

    generateFloorTextures(this);
    this.roomRects = [];
    this.facadeWindows = [];

    // first: the exterior and the shell skip what the entrance block covers
    const logo = await loadClientLogo(this);
    if (obsoleto()) return;
    this.drawFacadeSign(layout.worldWidth, logo);
    this.drawExterior(layout.worldWidth, layout.worldHeight);
    // the neighborhood around the lot (cidade.js)
    this.cidade = construirCidade(
      this,
      layout.worldWidth + EXTERIOR_MARGIN * 2,
      layout.worldHeight + EXTERIOR_MARGIN * 2,
      me.cliente.slug,
    );
    this.drawBuildingShell(layout.worldWidth, layout.worldHeight);
    this.layoutRooms(layout, sectors, decoracao, pisos);
    this.setupLighting(layout.worldWidth, layout.worldHeight);
    this.setupCamera(layout.worldWidth, layout.worldHeight);
    this.setupDecorEditor();
    if (avisoPendente) {
      const { texto, ...opcoes } = avisoPendente;
      avisoPendente = null;
      mostrarAviso(texto, opcoes);
    }

    // ?robo=<id> in the URL opens that robot's panel and centers on it
    const linked = new URLSearchParams(location.search).get("robo");
    if (linked && sprites[linked] && !savedCameraScroll) {
      selectedRoboId = linked;
      this.cameras.main.centerOn(sprites[linked].sprite.x, sprites[linked].sprite.y);
      refreshRobotPanel();
    }

    connectWebSocket(this);
  }

  // Day/night: a darkness layer over the whole world whose color and
  // strength follow the real clock (or the header override). At dusk and
  // night the office lights come on: rooms stay bright, light spills out of
  // the doors into the hallway, and the facade windows glow warm.
  setupLighting(worldWidth, worldHeight) {
    const totalW = worldWidth + EXTERIOR_MARGIN * 2;
    const totalH = worldHeight + EXTERIOR_MARGIN * 2;
    this.buildingSize = { w: worldWidth, h: worldHeight };
    this.darkness =this.add.renderTexture(0, 0, totalW, totalH).setOrigin(0, 0).setDepth(LIGHTING_DEPTH);
    this.warmLight = this.add
      .graphics()
      .setDepth(LIGHTING_DEPTH + 1)
      .setBlendMode(Phaser.BlendModes.ADD);
    this.updateLighting();
    this.time.addEvent({ delay: 60000, loop: true, callback: () => this.updateLighting() });
  }

  updateLighting() {
    if (!this.darkness) return;
    const light = lightingAt(lightingHour());
    this.cidade?.aplicarLuz(light);
    const rt = this.darkness;
    rt.clear();
    this.warmLight.clear();

    if (light.alpha > 0.001) {
      rt.fill(light.color, light.alpha);

      // erase holes where the office lights are on; partial alpha = partial light
      const holes = this.make.graphics({}, false);
      holes.fillStyle(0xffffff, 0.35 * light.lights);
      holes.fillRect(EXTERIOR_MARGIN, EXTERIOR_MARGIN, this.buildingSize.w, this.buildingSize.h);
      for (const r of this.roomRects) {
        holes.fillStyle(0xffffff, 0.85 * light.lights);
        holes.fillRect(r.x, r.y, r.w, r.h);
        // light spilling out of the door: stacked ellipses fake a soft edge
        for (let k = 0; k < 5; k++) {
          const f = 1 - k * 0.18;
          holes.fillStyle(0xffffff, 0.12 * light.lights);
          holes.fillEllipse(r.doorX, r.y + r.h + 10 * f, DOOR_WIDTH * 2.2 * f, 50 * f);
        }
      }
      rt.erase(holes);
      holes.destroy();

      for (const r of this.roomRects) {
        this.warmLight.fillStyle(0xffb860, 0.07 * light.lights);
        this.warmLight.fillRect(r.x, r.y, r.w, r.h);
      }
    }

    const dayWindow = Phaser.Display.Color.ValueToColor(0xbfe3f5);
    const nightWindow = Phaser.Display.Color.ValueToColor(0xffd98a);
    const mixed = Phaser.Display.Color.Interpolate.ColorWithColor(dayWindow, nightWindow, 100, light.lights * 100);
    const windowColor = Phaser.Display.Color.GetColor(mixed.r, mixed.g, mixed.b);
    for (const w of this.facadeWindows) w.setFillStyle(windowColor);
    if (this.signGlow) this.signGlow.setAlpha(light.lights);
  }

  // Grass + trees around the *outside* of the building only — this is what
  // reads as "the office sits in a place." Everything inside the building's
  // footprint (rooms and the hallways between them) is drawn over this by
  // drawBuildingShell/layoutRooms, so no grass ever shows up between rooms.
  drawExterior(worldWidth, worldHeight) {
    const totalW = worldWidth + EXTERIOR_MARGIN * 2;
    const totalH = worldHeight + EXTERIOR_MARGIN * 2;

    this.add.tileSprite(0, 0, totalW, totalH, "grass").setOrigin(0, 0);

    const treeSpotsLeft = Math.max(3, Math.round(totalH / 150));
    for (let i = 0; i < treeSpotsLeft; i++) {
      const ty = 30 + i * ((totalH - 60) / Math.max(1, treeSpotsLeft - 1));
      addProp(this, "tree", 24, ty);
    }
    const treeSpotsTop = Math.max(3, Math.round(totalW / 200));
    for (let i = 0; i < treeSpotsTop; i++) {
      const tx = EXTERIOR_MARGIN + 60 + i * (Math.max(1, worldWidth - 120) / Math.max(1, treeSpotsTop - 1));
      if (this.overlapsFacade(tx, 24)) continue;
      addProp(this, "tree", tx, 26);
    }
  }

  // Whether something centered at x (half-width + margin `pad`) would sit
  // behind the entrance block.
  overlapsFacade(x, pad) {
    const span = this.facadeSpan;
    return !!span && x + pad > span.left && x - pad < span.right;
  }

  // One building enclosing every room: a thick outer wall with a single
  // facade/window row along the top, and a carpeted hallway floor filling
  // the whole footprint (including the gaps between rooms) so those gaps
  // read as corridors, not as outdoor space.
  drawBuildingShell(worldWidth, worldHeight) {
    this.add
      .rectangle(EXTERIOR_MARGIN - 14, EXTERIOR_MARGIN - 14, worldWidth + 28, worldHeight + 28, 0x142339)
      .setOrigin(0, 0)
      .setStrokeStyle(3, 0x0d1726);

    const hallway = this.add
      .tileSprite(EXTERIOR_MARGIN, EXTERIOR_MARGIN, worldWidth, worldHeight, "floor")
      .setOrigin(0, 0);
    hallway.setTint(0x4a5d78);

    const windowCount = Math.max(3, Math.round(worldWidth / 110));
    for (let i = 0; i < windowCount; i++) {
      const wx = EXTERIOR_MARGIN + 30 + i * (Math.max(1, worldWidth - 60) / Math.max(1, windowCount - 1));
      if (this.overlapsFacade(wx, 12)) continue;
      const win = this.add
        .rectangle(wx, EXTERIOR_MARGIN - 9, 16, 11, 0xbfe3f5)
        .setOrigin(0.5, 0.5)
        .setStrokeStyle(1, 0x213450)
        // above the darkness layer, so lit windows glow at night
        .setDepth(LIGHTING_DEPTH + 2);
      this.facadeWindows.push(win);
    }
  }

  // The entrance block in the middle of the facade: a taller piece of wall
  // rising over the grass, with the client's sign (logo if there is one,
  // else the name) on a dark plate and the front door at its base. The
  // plate sits above the darkness layer and gets a glow at night, so it
  // reads as a lit sign. Call it before drawExterior/drawBuildingShell:
  // they leave out the trees and windows behind the block (this.facadeSpan).
  drawFacadeSign(worldWidth, logoKey) {
    this.facadeSpan = null;
    this.signGlow = null;
    if (!me || !me.cliente) return;

    const color = Phaser.Display.Color.HexStringToColor(me.cliente.cor || "#e5a82e").color;
    const cx = Math.round(EXTERIOR_MARGIN + worldWidth / 2);
    const wallTop = EXTERIOR_MARGIN - 14; // outer edge of the building shell
    const maxContentW = Math.min(FACADE_SIGN_MAX_W, worldWidth - 60);

    // sign content, created at (0,0) and positioned once the plate is sized
    let content;
    if (logoKey) {
      const logo = buildLogoTexture(this, logoKey, maxContentW, FACADE_LOGO_MAX_H);
      content = this.add.image(0, 0, logo.key);
    } else {
      // as registered, not in capitals: the pixel font squeezes the accents
      // of capital letters (Á, Ô...) into a barely readable tick
      content = fitText(this, me.cliente.nome, maxContentW, {
        color: readableOn(hexString(color), "#111d2f"),
      });
    }
    content.setOrigin(0.5, 0.5).setDepth(LIGHTING_DEPTH + 5);
    const contentW = Math.ceil(content.displayWidth);
    const contentH = Math.ceil(content.displayHeight);

    // vertical stack, bottom to top: door, gap, plate, cap
    const doorW = 16;
    const doorH = 22;
    const plateW = contentW + 16;
    const plateH = contentH + 8;
    const plateBottom = EXTERIOR_MARGIN - doorH - 5;
    const plateTop = plateBottom - plateH;
    const blockTop = plateTop - 7;
    const blockW = Math.max(plateW + 18, 64);
    const blockLeft = cx - blockW / 2;
    const blockH = EXTERIOR_MARGIN - blockTop;
    const plateLeft = cx - plateW / 2;
    this.facadeSpan = { left: blockLeft, right: blockLeft + blockW };

    // the block itself: darkens at night like the rest of the building
    const block = this.add.graphics().setDepth(1);
    block.fillStyle(0x000000, 0.22); // shadow on the grass
    block.fillRect(blockLeft + 3, blockTop + 3, blockW, wallTop - blockTop);
    block.fillStyle(0x213450, 1);
    block.fillRect(blockLeft, blockTop, blockW, blockH);
    block.fillStyle(0x374b67, 1); // lit top edge (the cap)
    block.fillRect(blockLeft, blockTop, blockW, 3);
    block.fillStyle(0x000000, 0.25); // faint horizontal seams
    for (let y = blockTop + 10; y < EXTERIOR_MARGIN - 2; y += 9) block.fillRect(blockLeft + 1, y, blockW - 2, 1);
    block.lineStyle(2, 0x0d1726, 1);
    block.strokeRect(blockLeft, blockTop, blockW, blockH);

    // two pillars framing the door, in the client's color
    const doorLeft = cx - doorW / 2;
    const doorTop = EXTERIOR_MARGIN - doorH;
    const pillar = Phaser.Display.Color.ValueToColor(color).darken(25).color;
    block.fillStyle(pillar, 1);
    block.fillRect(doorLeft - 5, doorTop - 2, 3, doorH + 2);
    block.fillRect(doorLeft + doorW + 2, doorTop - 2, 3, doorH + 2);
    block.fillRect(doorLeft - 5, doorTop - 4, doorW + 10, 2); // lintel

    // the door: wooden leaves, panels and handles
    block.fillStyle(0x0d1726, 1);
    block.fillRect(doorLeft - 1, doorTop - 1, doorW + 2, doorH + 1);
    block.fillStyle(0x7a5838, 1);
    block.fillRect(doorLeft, doorTop, doorW, doorH);
    block.fillStyle(0x5e432a, 1);
    block.fillRect(cx, doorTop, 1, doorH); // split between the two leaves
    block.fillRect(doorLeft + 2, doorTop + 12, 5, 7);
    block.fillRect(cx + 2, doorTop + 12, 5, 7);
    block.fillStyle(0xe8c46a, 1);
    block.fillRect(cx - 2, doorTop + 11, 1, 2);
    block.fillRect(cx + 2, doorTop + 11, 1, 2);
    // the door's glass lights up with the facade windows at night
    const glass = this.add
      .rectangle(cx, doorTop + 5, doorW - 4, 5, 0xbfe3f5)
      .setStrokeStyle(1, 0x5e432a)
      .setDepth(LIGHTING_DEPTH + 2);
    this.facadeWindows.push(glass);

    // the sign plate, hung from two brackets
    const plate = this.add.graphics().setDepth(LIGHTING_DEPTH + 4);
    plate.fillStyle(0x0a111d, 1);
    plate.fillRect(plateLeft + 6, plateTop - 3, 2, 3);
    plate.fillRect(plateLeft + plateW - 8, plateTop - 3, 2, 3);
    plate.fillStyle(0x000000, 0.4);
    plate.fillRoundedRect(plateLeft + 1, plateTop + 2, plateW, plateH, 3);
    plate.fillStyle(0x111d2f, 1);
    plate.fillRoundedRect(plateLeft, plateTop, plateW, plateH, 3);
    plate.lineStyle(1, color, 1);
    plate.strokeRoundedRect(plateLeft, plateTop, plateW, plateH, 3);
    plate.fillStyle(0xffffff, 0.08); // top highlight
    plate.fillRect(plateLeft + 3, plateTop + 1, plateW - 6, 1);
    // whole-pixel top-left, so the pixel-art logo doesn't land between pixels
    content
      .setOrigin(0, 0)
      .setPosition(Math.round(cx - content.displayWidth / 2), Math.round(plateTop + (plateH - content.displayHeight) / 2));

    // night glow in the client's color around the plate; updateLighting
    // fades it in with the office lights
    this.signGlow = this.add
      .graphics()
      .setDepth(LIGHTING_DEPTH + 3)
      .setBlendMode(Phaser.BlendModes.ADD);
    for (let k = 3; k >= 1; k--) {
      this.signGlow.fillStyle(color, 0.12);
      this.signGlow.fillRoundedRect(plateLeft - k * 3, plateTop - k * 3, plateW + k * 6, plateH + k * 6, 4 + k * 2);
    }
    this.signGlow.setAlpha(0);
  }

  // A small signage plaque for the sector name: drop shadow, rounded white
  // placard, and a dot in the room's own floor color so the sign visually
  // "belongs" to that room instead of being an identical label everywhere.
  drawSectorSign(name, centerX, topY, tint) {
    const padX = 6;
    const padY = 3;
    const dotRadius = 3;
    const dotGap = 4;
    const cornerRadius = 4;

    const label = pixelText(this, 0, 0, name, {
      fontSize: "13px",
      color: "#1a2e49",
    }).setOrigin(0, 0.5);
    // created before the plaque graphics below (needed its width first), so
    // give it a higher depth or the plaque would paint over it
    label.setDepth(1);

    const contentW = dotRadius * 2 + dotGap + label.width;
    const plaqueW = contentW + padX * 2;
    const plaqueH = Math.max(label.height, dotRadius * 2) + padY * 2;
    const plaqueX = centerX - plaqueW / 2;
    const plaqueY = topY;
    const centerLineY = plaqueY + plaqueH / 2;

    const sign = this.add.graphics();
    sign.fillStyle(0x000000, 0.22);
    sign.fillRoundedRect(plaqueX + 1, plaqueY + 2, plaqueW, plaqueH, cornerRadius);
    sign.fillStyle(0xf6f4ef, 1);
    sign.fillRoundedRect(plaqueX, plaqueY, plaqueW, plaqueH, cornerRadius);
    sign.lineStyle(1, 0xd8d4c8, 1);
    sign.strokeRoundedRect(plaqueX, plaqueY, plaqueW, plaqueH, cornerRadius);
    sign.fillStyle(tint, 1);
    sign.fillCircle(plaqueX + padX + dotRadius, centerLineY, dotRadius);
    sign.lineStyle(1, 0x00000022, 1);
    sign.strokeCircle(plaqueX + padX + dotRadius, centerLineY, dotRadius);

    label.setPosition(plaqueX + padX + dotRadius * 2 + dotGap, centerLineY);
  }

  layoutRooms(layout, sectors, decoracao = {}, pisos = {}) {
    layout.placed.forEach((room, i) => {
      const x = EXTERIOR_MARGIN + room.x;
      const y = EXTERIOR_MARGIN + room.y;
      const { w, h } = room;
      const doorCenterX = x + Math.round(w / 2);
      // the floor picked by an admin, else the automatic one (by sector
      // name or room order)
      const piso = pisos[room.name]?.material in NOMES_PISO ? pisos[room.name] : null;
      const corIndex = Number.isInteger(piso?.cor) && FLOOR_TINTS[piso.cor] !== undefined ? piso.cor : i % FLOOR_TINTS.length;
      const tint = FLOOR_TINTS[corIndex];

      const roomInfo = { x, y, w, h, doorX: doorCenterX, name: room.name, piso, corIndex };
      this.roomRects.push(roomInfo);

      // each sector gets its own kind of floor; carpet and tile carry the
      // room's pastel color, wood keeps its natural tone
      const floorType =
        piso?.material || SECTOR_FLOOR[normalizeSectorName(room.name)] || FLOOR_CYCLE[i % FLOOR_CYCLE.length];
      roomInfo.floorType = floorType;
      const floor = this.add.tileSprite(x, y, w, h, `floor_${floorType}`).setOrigin(0, 0);
      const floorTint = corDoPiso(floorType, tint);
      if (floorTint !== null) floor.setTint(floorTint);

      // Back wall with some height: a band in a darker shade
      // of the room's floor, a light top edge, and a baseboard where it meets
      // the floor. The sector sign hangs on it.
      const wallColor = Phaser.Display.Color.ValueToColor(tint).darken(38).color;
      const backWall = this.add.graphics();
      backWall.fillStyle(wallColor, 1);
      backWall.fillRect(x, y, w, WALL_HEIGHT);
      backWall.fillStyle(0xffffff, 0.18);
      backWall.fillRect(x, y, w, 2);
      backWall.fillStyle(0x000000, 0.35);
      backWall.fillRect(x, y + WALL_HEIGHT - 2, w, 2);
      // soft shadow the wall casts onto the floor
      backWall.fillStyle(0x000000, 0.12);
      backWall.fillRect(x, y + WALL_HEIGHT, w, 4);

      // wall outline with a doorway gap at the bottom, opening onto the hallway
      const doorLeft = doorCenterX - DOOR_WIDTH / 2;
      const doorRight = doorCenterX + DOOR_WIDTH / 2;
      const wall = this.add.graphics();
      wall.lineStyle(3, 0x213450, 1);
      wall.beginPath();
      wall.moveTo(x, y + h);
      wall.lineTo(x, y);
      wall.lineTo(x + w, y);
      wall.lineTo(x + w, y + h);
      wall.moveTo(doorLeft, y + h);
      wall.lineTo(x, y + h);
      wall.moveTo(x + w, y + h);
      wall.lineTo(doorRight, y + h);
      wall.strokePath();

      // doormat marking the threshold into the shared hallway
      this.add.rectangle(doorCenterX, y + h, DOOR_WIDTH - 6, 10, 0x8a7458).setOrigin(0.5, 0.5);

      this.drawSectorSign(room.name, x + w / 2, y + 4, tint);

      const robotsInSector = sectors[room.name];

      // decoration arranged by hand if there is one, else the automatic one
      roomInfo.robotCount = robotsInSector.length;
      roomInfo.custom = Array.isArray(decoracao[room.name]);
      roomInfo.itens = roomInfo.custom
        ? decoracao[room.name].filter((it) => it.tipo in NOMES_DECORACAO).map((it) => ({ ...it }))
        : autoDecor(room.name, w, h, robotsInSector.length);
      roomInfo.decorObjs = [];
      roomInfo.deskImgs = []; // filled by createRobotSprite; desks block robots too
      this.renderRoomDecor(roomInfo);

      // desks arranged in their own small grid so any robot count fits
      // inside the room instead of overflowing a single vertical stack
      const { cols: deskCols, rows: deskRows } = deskGrid(robotsInSector.length, w, h);
      const areaTop = y + DESK_MARGIN_TOP;
      const areaBottom = y + h - DESK_MARGIN_BOTTOM;
      const areaLeft = x + DESK_MARGIN_SIDE;
      const areaRight = x + w - DESK_MARGIN_SIDE;
      const gapX = deskCols > 1 ? (areaRight - areaLeft) / (deskCols - 1) : 0;
      const gapY = deskRows > 1 ? (areaBottom - areaTop) / (deskRows - 1) : 0;

      robotsInSector.forEach((robo, idx) => {
        const col = idx % deskCols;
        const row = Math.floor(idx / deskCols);
        const rx = deskCols > 1 ? areaLeft + col * gapX : x + Math.round(w / 2);
        const ry = deskRows > 1 ? areaTop + row * gapY : areaTop;

        // With only one desk in the room, let the robot roam the whole
        // floor like before. With several desks, each robot gets its own
        // "leash" around its own desk (half the pitch to the next one, minus
        // a safety margin) so idle robots can't wander into a neighbor's
        // space and pile up on top of each other.
        let bounds;
        if (robotsInSector.length <= 1) {
          bounds = { minX: x + 24, maxX: x + w - 24, minY: y + 55, maxY: y + h - 24 };
        } else {
          const leash = Math.max(20, Math.min(gapX || Infinity, gapY || Infinity) / 2 - 15);
          bounds = {
            minX: Math.max(x + 24, rx - leash),
            maxX: Math.min(x + w - 24, rx + leash),
            minY: Math.max(y + 55, ry - leash),
            maxY: Math.min(y + h - 24, ry + leash),
          };
        }

        this.createRobotSprite(robo, rx, ry, bounds, roomInfo);
      });
    });
  }

  // ---- room decoration (right-click editor, admins only) ----

  // Redraws a room's furniture from room.itens (positions are fractions of
  // the room's width and height, so pieces follow the room when it changes size).
  renderRoomDecor(room) {
    for (const obj of room.decorObjs) destroyProp(obj.img);
    room.decorObjs = room.itens.map((item) => {
      const pos = this.decorPosition(room, item.tipo, room.x + item.x * room.w, room.y + item.y * room.h, false);
      return { img: addProp(this, item.tipo, pos.x, pos.y), item };
    });
    invalidateNav(room);
  }

  // Furniture can't stand on a desk or where its robot stands to work.
  decorBlocked(room, tipo, x, y) {
    const frame = this.textures.getFrame(tipo);
    const f = footprintAt(x, y, frame?.width || 24, frame?.height || 24);
    return room.deskImgs.some((d) =>
      rectsOverlap(f, {
        x0: d.x - d.width / 2 - 4,
        x1: d.x + d.width / 2 + 4,
        y0: d.y - d.height / 2,
        // down to the feet of the robot working there, plus a margin
        y1: d.y - DESK_OFFSET_Y + ROBOT_FEET_Y + 6,
      }),
    );
  }

  // Where a piece centered at (wx, wy) can actually stand: fully inside the
  // room with its base below the back wall, optionally on the 8px grid.
  decorPosition(room, tipo, wx, wy, snap = true) {
    const frame = this.textures.getFrame(tipo);
    const halfW = Math.ceil((frame?.width || 24) / 2);
    const halfH = Math.ceil((frame?.height || 24) / 2);
    const step = snap ? DECOR_GRID : 1;
    let lx = Math.round((wx - room.x) / step) * step;
    let ly = Math.round((wy - room.y) / step) * step;
    lx = Phaser.Math.Clamp(lx, halfW + 4, room.w - halfW - 4);
    ly = Phaser.Math.Clamp(ly, Math.max(halfH + 2, WALL_HEIGHT + 6 - halfH), room.h - halfH - 4);
    return { x: room.x + lx, y: room.y + ly, fx: arredondarFracao(lx / room.w), fy: arredondarFracao(ly / room.h) };
  }

  roomAt(wx, wy) {
    return this.roomRects.find((r) => wx >= r.x && wx <= r.x + r.w && wy >= r.y && wy <= r.y + r.h);
  }

  // the piece under the cursor; the one drawn in front wins
  decorAt(room, wx, wy) {
    let found = null;
    for (const obj of room.decorObjs) {
      if (obj.img.getBounds().contains(wx, wy) && (!found || obj.img.depth > found.img.depth)) found = obj;
    }
    return found;
  }

  setupDecorEditor() {
    this.decorMoving = null;
    this.roomEdit = null;
    this.events.once("shutdown", () => {
      fecharMenuDecoracao();
      esconderAviso();
      this.input.setDefaultCursor("default");
    });
    if (!me?.pode_editar) return;
    this.input.mouse?.disableContextMenu();

    this.input.on("pointerdown", (pointer) => {
      if (tvMode) {
        this.cancelDecorMove();
        this.cancelRoomEdit();
        return;
      }
      if (this.roomEdit) {
        this.roomEditPointerDown(pointer);
        return;
      }
      if (this.decorMoving) {
        if (pointer.rightButtonDown()) this.cancelDecorMove();
        else this.finishDecorMove();
        return;
      }
      if (!pointer.rightButtonDown() || this.minimapContains(pointer)) return;
      const p = this.cameras.main.getWorldPoint(pointer.x, pointer.y);
      const room = this.roomAt(p.x, p.y);
      if (room) abrirMenuDecoracao(this, pointer.event, room, this.decorAt(room, p.x, p.y), p);
    });

    this.input.on("pointermove", (pointer) => {
      if (this.roomEdit) {
        this.roomEditPointerMove(pointer);
        return;
      }
      const m = this.decorMoving;
      if (!m) return;
      const p = this.cameras.main.getWorldPoint(pointer.x, pointer.y);
      m.pos = this.decorPosition(m.room, m.obj.item.tipo, p.x, p.y);
      m.blocked = this.decorBlocked(m.room, m.obj.item.tipo, m.pos.x, m.pos.y);
      moveProp(m.obj.img, m.pos.x, m.pos.y);
      if (m.blocked) m.obj.img.setTint(0xff7a7a);
      else m.obj.img.clearTint();
    });

    this.input.on("pointerup", () => this.roomEditPointerUp());
    this.input.on("pointerupoutside", () => this.roomEditPointerUp());
  }

  startDecorMove(room, obj) {
    this.decorMoving = { room, obj, from: { x: obj.img.x, y: obj.img.y }, snapshot: copiarItens(room.itens) };
    obj.img.setAlpha(0.8);
    mostrarAviso("Clique para fixar a decoração · Esc ou botão direito cancela", { fixo: true });
  }

  finishDecorMove() {
    const m = this.decorMoving;
    if (!m) return;
    if (m.blocked) {
      // stays in move mode until dropped somewhere allowed (or cancelled)
      mostrarAviso("Aqui não: a decoração ficaria em cima de uma mesa. Escolha outro lugar ou tecle Esc.", {
        erro: true,
        fixo: true,
      });
      return;
    }
    this.decorMoving = null;
    m.obj.img.setAlpha(1).clearTint();
    esconderAviso();
    if (!m.pos) return; // clicked without moving
    m.obj.item.x = m.pos.fx;
    m.obj.item.y = m.pos.fy;
    invalidateNav(m.room);
    salvarDecoracao(this, m.room, m.snapshot);
  }

  cancelDecorMove() {
    const m = this.decorMoving;
    if (!m) return;
    this.decorMoving = null;
    m.obj.img.setAlpha(1).clearTint();
    moveProp(m.obj.img, m.from.x, m.from.y);
    esconderAviso();
  }

  addDecor(room, tipo, wx, wy) {
    const pos = this.decorPosition(room, tipo, wx, wy);
    if (this.decorBlocked(room, tipo, pos.x, pos.y)) {
      mostrarAviso("Aqui não: a decoração ficaria em cima de uma mesa. Clique em outro lugar da sala.", { erro: true });
      return;
    }
    const snapshot = copiarItens(room.itens);
    const item = { tipo, x: pos.fx, y: pos.fy };
    room.itens.push(item);
    room.decorObjs.push({ img: addProp(this, tipo, pos.x, pos.y), item });
    invalidateNav(room);
    salvarDecoracao(this, room, snapshot);
  }

  removeDecor(room, obj) {
    const snapshot = copiarItens(room.itens);
    room.itens = room.itens.filter((i) => i !== obj.item);
    room.decorObjs = room.decorObjs.filter((o) => o !== obj);
    destroyProp(obj.img);
    invalidateNav(room);
    salvarDecoracao(this, room, snapshot, "Decoração removida");
  }

  // Puts a previous state back (undo): a hand-arranged list, or automatic.
  applyDecor(room, itens, custom) {
    if (!custom) {
      this.restoreAutoDecor(room, { desfazivel: false });
      return;
    }
    const snapshot = copiarItens(room.itens);
    room.itens = copiarItens(itens);
    this.renderRoomDecor(room);
    salvarDecoracao(this, room, snapshot);
  }

  restoreAutoDecor(room, { desfazivel = true } = {}) {
    const snapshot = copiarItens(room.itens);
    const wasCustom = room.custom;
    room.custom = false;
    room.itens = autoDecor(room.name, room.w, room.h, room.robotCount);
    this.renderRoomDecor(room);
    filaDecoracao = filaDecoracao
      .then(() => decoracaoApi("DELETE", room.name))
      .then(() => {
        if (desfazivel) {
          mostrarAviso("Decoração automática restaurada", {
            acao: "Desfazer",
            onAcao: () => this.applyDecor(room, snapshot, wasCustom),
          });
        }
      })
      .catch((err) => {
        room.custom = wasCustom;
        room.itens = snapshot;
        this.renderRoomDecor(room);
        mostrarAviso(`Não foi possível restaurar: ${err.message}`, { erro: true });
      });
  }

  // ---- room layout editor (right-click > Mover/Redimensionar sala) ----
  //
  // The room itself stays put while it's edited: an outline shows where it
  // will go (green where it fits, red where it doesn't). Each change saves
  // the whole layout and rebuilds the office.

  // A room in office coordinates (without the exterior margin).
  roomRect(room) {
    return { x: room.x - EXTERIOR_MARGIN, y: room.y - EXTERIOR_MARGIN, w: room.w, h: room.h };
  }

  roomFits(room, rect) {
    return (
      rect.w >= ROOM_BASE_SIDE &&
      rect.w <= ROOM_MAX_SIDE &&
      rect.h <= ROOM_MAX_SIDE &&
      rect.h >= roomMinHeight(room.robotCount, rect.w) &&
      !this.roomRects.some((o) => o !== room && roomsClash(rect, this.roomRect(o)))
    );
  }

  startRoomEdit(room, kind, ponto) {
    this.cancelDecorMove();
    this.cancelRoomEdit();
    const rect = this.roomRect(room);
    this.roomEdit = {
      kind,
      room,
      start: { ...rect },
      rect,
      ok: true,
      // move: where the room was grabbed; resize: the edges being dragged
      offset: ponto ? { x: ponto.x - room.x, y: ponto.y - room.y } : { x: room.w / 2, y: room.h / 2 },
      hover: null,
      drag: null,
    };
    this.roomGhost = this.add.graphics().setDepth(LABEL_DEPTH + 10);
    this.roomGhostLabel = pixelText(this, 0, 0, "", { fontSize: "14px", color: "#ffffff" })
      .setOrigin(0.5, 0.5)
      .setDepth(LABEL_DEPTH + 11);
    // let the outline go past the building's edge: the building follows it
    const { w, h } = this.minimapWorld;
    this.cameras.main.setBounds(-600, -600, w + 1200, h + 1200);
    this.drawRoomGhost();
    mostrarAviso(
      kind === "move"
        ? "Clique onde a sala deve ficar · Esc ou botão direito cancela"
        : "Arraste uma parede ou um canto da sala · Esc ou botão direito cancela",
      { fixo: true },
    );
  }

  cancelRoomEdit() {
    if (!this.roomEdit) return;
    this.roomEdit = null;
    this.roomGhost?.destroy();
    this.roomGhostLabel?.destroy();
    this.roomGhost = this.roomGhostLabel = null;
    this.input.setDefaultCursor("default");
    this.limitarCamera();
    esconderAviso();
  }

  drawRoomGhost() {
    const e = this.roomEdit;
    const g = this.roomGhost;
    const x = e.rect.x + EXTERIOR_MARGIN;
    const y = e.rect.y + EXTERIOR_MARGIN;
    const { w, h } = e.rect;
    const color = e.ok ? COLOR_SUCCESS : COLOR_ERROR;
    g.clear();
    g.fillStyle(color, 0.18);
    g.fillRect(x, y, w, h);
    g.lineStyle(2, color, 1);
    g.strokeRect(x, y, w, h);
    if (e.kind === "resize") {
      // handles on the corners and in the middle of each wall
      g.fillStyle(0xffffff, 1);
      g.lineStyle(1, color, 1);
      for (const hx of [x, x + w / 2, x + w]) {
        for (const hy of [y, y + h / 2, y + h]) {
          if (hx === x + w / 2 && hy === y + h / 2) continue;
          g.fillRect(hx - 3, hy - 3, 6, 6);
          g.strokeRect(hx - 3, hy - 3, 6, 6);
        }
      }
    }
    // size in meters (40 px = 1 m) while resizing, the sector name while moving
    const m = (v) => (v / 40).toLocaleString("pt-BR", { maximumFractionDigits: 1 });
    const texto = e.kind === "resize" ? `${m(w)} × ${m(h)} m` : e.room.name;
    this.roomGhostLabel
      .setText(texto)
      .setBackgroundColor(e.ok ? "#1f7a44" : "#8a2323")
      .setPadding(4, 2)
      .setPosition(Math.round(x + w / 2), Math.round(y + h / 2));
  }

  // The walls under the pointer (within a few screen pixels), as {l, r, t, b}.
  roomEdgesAt(wx, wy) {
    const { rect } = this.roomEdit;
    const x = rect.x + EXTERIOR_MARGIN;
    const y = rect.y + EXTERIOR_MARGIN;
    const tol = 10 / this.cameras.main.zoom;
    if (wx < x - tol || wx > x + rect.w + tol || wy < y - tol || wy > y + rect.h + tol) return null;
    const edges = {
      l: Math.abs(wx - x) <= tol,
      r: Math.abs(wx - (x + rect.w)) <= tol,
      t: Math.abs(wy - y) <= tol,
      b: Math.abs(wy - (y + rect.h)) <= tol,
    };
    return edges.l || edges.r || edges.t || edges.b ? edges : null;
  }

  roomEditPointerMove(pointer) {
    const e = this.roomEdit;
    const p = this.cameras.main.getWorldPoint(pointer.x, pointer.y);
    const snap = (v) => Math.round(v / ROOM_GRID) * ROOM_GRID;

    if (e.kind === "move") {
      e.rect = {
        ...e.rect,
        x: snap(p.x - e.offset.x - EXTERIOR_MARGIN),
        y: snap(p.y - e.offset.y - EXTERIOR_MARGIN),
      };
    } else if (e.drag) {
      const { edges, from } = e.drag;
      const dx = snap(p.x - from.x);
      const dy = snap(p.y - from.y);
      const s = e.start;
      let { x, y, w, h } = s;
      if (edges.r) w = s.w + dx;
      if (edges.l) w = s.w - dx;
      w = Phaser.Math.Clamp(w, ROOM_BASE_SIDE, ROOM_MAX_SIDE);
      if (edges.l) x = s.x + s.w - w;
      if (edges.b) h = s.h + dy;
      if (edges.t) h = s.h - dy;
      h = Phaser.Math.Clamp(h, roomMinHeight(e.room.robotCount, w), ROOM_MAX_SIDE);
      if (edges.t) y = s.y + s.h - h;
      e.rect = { x, y, w, h };
    } else {
      // not dragging yet: show which wall would be grabbed
      e.hover = this.roomEdgesAt(p.x, p.y);
      const c = e.hover;
      const cursor = !c
        ? "default"
        : (c.l && c.t) || (c.r && c.b)
          ? "nwse-resize"
          : (c.r && c.t) || (c.l && c.b)
            ? "nesw-resize"
            : c.l || c.r
              ? "ew-resize"
              : "ns-resize";
      this.input.setDefaultCursor(cursor);
      return;
    }
    e.ok = this.roomFits(e.room, e.rect);
    this.drawRoomGhost();
  }

  roomEditPointerDown(pointer) {
    const e = this.roomEdit;
    if (pointer.rightButtonDown()) {
      this.cancelRoomEdit();
      return;
    }
    if (e.kind === "move") {
      this.roomEditPointerMove(pointer);
      if (!e.ok) {
        mostrarAviso("Aqui não: a sala precisa de um corredor entre ela e as outras. Escolha outro lugar ou tecle Esc.", {
          erro: true,
          fixo: true,
        });
        return;
      }
      if (e.rect.x === e.start.x && e.rect.y === e.start.y) this.cancelRoomEdit();
      else this.commitRoomEdit("Sala movida");
      return;
    }
    const p = this.cameras.main.getWorldPoint(pointer.x, pointer.y);
    const edges = this.roomEdgesAt(p.x, p.y);
    if (edges) e.drag = { edges, from: { x: p.x, y: p.y } };
  }

  roomEditPointerUp() {
    const e = this.roomEdit;
    if (!e || e.kind !== "resize" || !e.drag) return;
    e.drag = null;
    const s = e.start;
    const r = e.rect;
    if (r.x === s.x && r.y === s.y && r.w === s.w && r.h === s.h) return;
    if (!e.ok) {
      mostrarAviso("Assim não: a sala encostaria em outra. Ela precisa de um corredor em volta.", { erro: true });
      e.rect = { ...s };
      e.ok = true;
      this.drawRoomGhost();
      return;
    }
    e.start = { ...r };
    this.commitRoomEdit("Tamanho da sala alterado");
  }

  // Saves every room (the edited one at its new place/size) and rebuilds.
  async commitRoomEdit(mensagem) {
    const e = this.roomEdit;
    const salas = this.roomRects.map((r) => {
      const rect = r === e.room ? e.rect : this.roomRect(r);
      return { setor: r.name, x: rect.x, y: rect.y, largura: rect.w, altura: rect.h };
    });
    // the top-left room at (0, 0): a room moved past the left/top edge
    // pushes the rest of the building along
    const minX = Math.min(...salas.map((s) => s.x));
    const minY = Math.min(...salas.map((s) => s.y));
    for (const s of salas) {
      s.x -= minX;
      s.y -= minY;
    }
    const anterior = this.layoutCustom ? this.layoutSalas() : null;
    this.cancelRoomEdit();
    try {
      await layoutApi("PUT", { salas });
    } catch (err) {
      mostrarAviso(`Não foi possível salvar: ${err.message}`, { erro: true });
      return;
    }
    avisoPendente = { texto: mensagem, acao: "Desfazer", onAcao: () => voltarLayout(anterior) };
    // keep looking at the same rooms after the building shifted
    rebuildOffice(-minX, -minY);
  }

  // The current layout as the API takes it.
  layoutSalas() {
    return this.roomRects.map((r) => {
      const rect = this.roomRect(r);
      return { setor: r.name, x: rect.x, y: rect.y, largura: rect.w, altura: rect.h };
    });
  }

  async restoreAutoLayout() {
    const anterior = this.layoutSalas();
    try {
      await layoutApi("DELETE");
    } catch (err) {
      mostrarAviso(`Não foi possível restaurar: ${err.message}`, { erro: true });
      return;
    }
    avisoPendente = { texto: "Layout automático restaurado", acao: "Desfazer", onAcao: () => voltarLayout(anterior) };
    rebuildOffice();
  }

  createRobotSprite(robo, x, y, bounds, room) {
    // workstation: desk behind, robot standing in front of it
    const desk = addProp(this, "desk", x, y + DESK_OFFSET_Y);
    room?.deskImgs.push(desk);

    // The monitor's screen, drawn pixel by pixel over the desk sprite:
    // off (black) unless the robot is at the desk using it.
    const screen = createMonitor(
      this,
      x + DESK_SCREEN.dx,
      y + DESK_OFFSET_Y + DESK_SCREEN.dy,
      desk.depth + 0.5,
    );

    // Status is shown by a ring on the floor and the antenna light, not by
    // tinting the robot, so the sprite keeps its own colors and details.
    // The robot's depth follows its Y every frame (see update()).
    const shadow = this.add
      .ellipse(x, y + RING_OFFSET_Y, 18, 6, 0x000000, 0.3)
      .setDepth(FLOOR_DECAL_DEPTH);
    const ring = this.add
      .ellipse(x, y + RING_OFFSET_Y, 24, 9, COLOR_IDLE, 0.35)
      .setStrokeStyle(1, COLOR_IDLE, 0.9)
      .setDepth(FLOOR_DECAL_DEPTH + 1);

    const tex = ROBOT_TEXTURES[robo.aparencia] || ROBOT_TEXTURES.abelha;
    const sprite = this.add.sprite(x, y, tex, 0).play(`${tex}:idle`).setDepth(SORT_BASE + y + ROBOT_FEET_Y);
    sprite.setInteractive({ useHandCursor: true });
    // the mouse over a robot shows its name, even in the clean view
    sprite.on("pointerover", () => sprites[robo.id] && (sprites[robo.id].hover = true));
    sprite.on("pointerout", () => sprites[robo.id] && (sprites[robo.id].hover = false));
    sprite.on("pointerdown", (pointer) => {
      // right button and clicks that drop a piece of furniture belong to the decoration editor
      if (pointer.rightButtonDown() || this.decorMoving || this.roomEdit) return;
      // a finger acts when lifted, so a pinch that starts on a robot doesn't open it
      if (pointer.wasTouch) {
        this.toqueRobo = { id: robo.id, pointerId: pointer.id };
        return;
      }
      this.tocarRobo(robo.id, pointer);
    });
    sprite.on("pointerup", (pointer) => {
      const toque = this.toqueRobo;
      this.toqueRobo = null;
      if (!pointer.wasTouch || toque?.id !== robo.id || toque.pointerId !== pointer.id) return;
      if (Phaser.Math.Distance.Between(pointer.downX, pointer.downY, pointer.upX, pointer.upY) > TAP_SLOP) return;
      this.tocarRobo(robo.id, pointer);
    });

    const led = this.add
      .rectangle(x, y + LED_OFFSET_Y, 4, 2, COLOR_IDLE)
      .setDepth(sprite.depth + 0.1);

    const nameTag = pixelText(this, x, y + NAME_OFFSET_Y, robo.nome, {
      fontSize: "10px",
      color: "#ffffff",
      backgroundColor: "#000000aa",
      padding: { x: 3, y: 1 },
    })
      .setOrigin(0.5, 0)
      .setDepth(LABEL_DEPTH);

    // the second line under the name; aplicarRotulo() decides what it says
    const statusText = pixelText(this, x, y + STATUS_OFFSET_Y, "", {
      fontSize: "9px",
      color: "#e4e7f0",
      stroke: "#000000",
      strokeThickness: 2,
    })
      .setOrigin(0.5, 0)
      .setDepth(LABEL_DEPTH)
      .setVisible(false);

    const bubble = pixelText(this, x + BUBBLE_OFFSET_X, y + BUBBLE_OFFSET_Y, "", {
      fontSize: "10px",
      fontFamily: '"Segoe UI Emoji", "Noto Color Emoji", sans-serif',
    })
      .setOrigin(0.5, 1)
      .setVisible(false)
      .setDepth(LABEL_DEPTH + 1);

    // reaction to clicks, on the other side of the head so it never hides
    // the status bubble
    const pokeBubble = pixelText(this, x - BUBBLE_OFFSET_X, y + BUBBLE_OFFSET_Y, "", {
      fontSize: "10px",
      fontFamily: '"Segoe UI Emoji", "Noto Color Emoji", sans-serif',
    })
      .setOrigin(0.5, 1)
      .setVisible(false)
      .setDepth(LABEL_DEPTH + 1);

    sprites[robo.id] = {
      tex,
      pokeBubble,
      id: robo.id,
      nome: robo.nome,
      sprite,
      shadow,
      ring,
      led,
      screen,
      nameTag,
      statusText,
      linha: null, // what the second line says while the robot does something
      erroFixo: false, // last event was an error: name and "erro" stay until the next one
      naoConcluida: false, // an AI run the person gave up on: a quiet grey label until the next event
      hover: false,
      bubble,
      homeX: x,
      homeY: y,
      bounds,
      setor: robo.setor,
      room,
      mode: "wander",
      path: [], // waypoints still to walk
      replan: null, // "wander" | "desk": plan a path on the next frame
      pausedUntil: null,
      pendingStatus: null,
      currentStatus: "idle",
      lastTimestamp: null,
      pulseTween: null,
    };

    estadoInicial(this, robo.id, robo.status || "idle");
  }

  // Lets the world be bigger than the viewport (as the sector grid grows)
  // and lets the user click-and-drag to pan around and see what's off-screen.
  setupCamera(worldWidth, worldHeight) {
    const totalW = worldWidth + EXTERIOR_MARGIN * 2;
    const totalH = worldHeight + EXTERIOR_MARGIN * 2;
    const cam = this.cameras.main;
    this.limitarCamera(totalW, totalH);

    // A cadastro/exclusão event rebuilds the whole scene from scratch, which
    // would otherwise snap the view back to the default position — jarring if
    // you were looking at a room elsewhere when someone (possibly in another
    // tab) registers something. Restore whatever view was saved right before
    // the restart; Phaser clamps it back into bounds on its own if the world
    // shrank since then.
    if (savedCameraScroll) {
      cam.setZoom(savedCameraScroll.zoom || DEFAULT_ZOOM);
      cam.scrollX = savedCameraScroll.x;
      cam.scrollY = savedCameraScroll.y;
    } else {
      cam.setZoom(DEFAULT_ZOOM);
      cam.centerOn(totalW / 2, totalH / 2);
    }
    updateZoomLabel(cam.zoom);

    this.setupMinimap(totalW, totalH);

    let panning = false;
    let minimapDragging = false;
    let panStart = { x: 0, y: 0 };
    let camStart = { x: 0, y: 0 };

    // Touch screens: two fingers pinch (zoom by ZOOM_STEPS around the
    // fingers) and drag the view; a double tap zooms in one step (back to
    // the default from the closest step). Until every finger is lifted, the
    // gesture doesn't turn into a pan, a tap or a robot poke.
    if (this.input.manager.pointersTotal < 3) this.input.addPointer(1);
    let pinch = null;
    let gesto = false; // a pinch happened since the first finger went down
    let ultimoToque = null;
    const dedos = () => {
      const a = this.input.pointer1;
      const b = this.input.pointer2;
      return a?.isDown && b?.isDown ? { dist: Phaser.Math.Distance.Between(a.x, a.y, b.x, b.y), x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 } : null;
    };

    this.input.on("pointerdown", (pointer) => {
      if (pointer.wasTouch) {
        const d = dedos();
        if (d) {
          pinch = { base: d.dist, x: d.x, y: d.y };
          gesto = true;
          panning = false;
          minimapDragging = false;
          this.toqueRobo = null;
          ultimoToque = null;
          return;
        }
        if (gesto) return;
      }
      // the decoration editor owns the right button and the click that drops
      // a piece or a room; grabbing a wall to resize doesn't pan either
      if (pointer.rightButtonDown() || this.decorMoving) return;
      if (this.roomEdit && (this.roomEdit.kind === "move" || this.roomEdit.hover)) return;
      if (this.minimapContains(pointer)) {
        minimapDragging = true;
        this.centerFromMinimap(pointer);
        return;
      }
      panning = true;
      panStart = { x: pointer.x, y: pointer.y };
      camStart = { x: cam.scrollX, y: cam.scrollY };
    });
    this.input.on("pointermove", (pointer) => {
      if (pinch) {
        const d = dedos();
        if (!d || tvMode) return;
        cam.scrollX -= (d.x - pinch.x) / cam.zoom;
        cam.scrollY -= (d.y - pinch.y) / cam.zoom;
        pinch.x = d.x;
        pinch.y = d.y;
        const razao = d.dist / pinch.base;
        if (razao >= PINCH_STEP || razao <= 1 / PINCH_STEP) {
          this.zoomBy(razao > 1 ? 1 : -1, d.x, d.y);
          pinch.base = d.dist;
        }
        return;
      }
      if (minimapDragging && pointer.isDown) {
        this.centerFromMinimap(pointer);
        return;
      }
      if (!panning || !pointer.isDown || tvMode) return;
      // pointer moves in screen px; scroll is in world px
      cam.scrollX = camStart.x - (pointer.x - panStart.x) / cam.zoom;
      cam.scrollY = camStart.y - (pointer.y - panStart.y) / cam.zoom;
    });

    // Trackpads fire many wheel events per gesture; one zoom step per burst.
    let lastWheel = 0;
    this.input.on("wheel", (pointer, _over, _dx, dy) => {
      const now = performance.now();
      if (dy === 0 || now - lastWheel < 150) return;
      lastWheel = now;
      this.zoomBy(dy > 0 ? -1 : 1, pointer.x, pointer.y);
    });
    const soltar = (pointer) => {
      panning = false;
      minimapDragging = false;
      if (!pointer.wasTouch) return;
      if (gesto) {
        pinch = null;
        if (!this.input.pointer1?.isDown && !this.input.pointer2?.isDown) gesto = false;
        return;
      }
      // double tap: one step closer, around the finger
      const moveu = Phaser.Math.Distance.Between(pointer.downX, pointer.downY, pointer.upX, pointer.upY) > TAP_SLOP;
      // when the finger really lifted: a slow frame may hand it over late
      const agora = pointer.event?.timeStamp ?? performance.now();
      const perto = ultimoToque && Phaser.Math.Distance.Between(ultimoToque.x, ultimoToque.y, pointer.x, pointer.y) < 40;
      if (!moveu && perto && agora - ultimoToque.t < DOUBLE_TAP_MS) {
        ultimoToque = null;
        const atual = ZOOM_STEPS.indexOf(cam.zoom);
        const passo = atual === ZOOM_STEPS.length - 1 ? ZOOM_STEPS.indexOf(DEFAULT_ZOOM) - atual : 1;
        this.zoomBy(passo, pointer.x, pointer.y);
      } else {
        ultimoToque = moveu ? null : { t: agora, x: pointer.x, y: pointer.y };
      }
    };
    this.input.on("pointerup", soltar);
    this.input.on("pointerupoutside", soltar);
  }

  // Dragging can go a little past the lot, onto the streets around it. The
  // bounds are never smaller than the view, centered on the lot: Phaser pins
  // a smaller area to the top-left corner instead of centering it.
  limitarCamera(w = this.minimapWorld?.w, h = this.minimapWorld?.h) {
    if (!w || !h) return;
    const cam = this.cameras.main;
    const bw = Math.max(w + CITY_PAN * 2, Math.ceil(cam.width / cam.zoom));
    const bh = Math.max(h + CITY_PAN * 2, Math.ceil(cam.height / cam.zoom));
    cam.setBounds(Math.round(w / 2 - bw / 2), Math.round(h / 2 - bh / 2), bw, bh);
    this.limiteCamera = `${cam.zoom}|${cam.width}|${cam.height}`;
  }

  // A second, zoomed-out camera in the bottom-right corner showing the whole
  // world, with a rectangle marking what the main view currently shows.
  // Click or drag on it to move the main view there.
  setupMinimap(totalW, totalH) {
    this.minimapWorld = { w: totalW, h: totalH };
    this.minimap = this.cameras.add(0, 0, 10, 10).setName("minimap").setBackgroundColor(0x111d2f);
    // the minimap shows the lot only
    if (this.cidade) this.minimap.ignore(this.cidade.objetos);

    // labels are unreadable at minimap scale; the main view never shows the frame
    for (const s of Object.values(sprites)) {
      this.minimap.ignore([s.nameTag, s.statusText, s.bubble, s.pokeBubble]);
    }
    this.viewportBox = this.add.graphics().setDepth(LABEL_DEPTH + 10);
    this.cameras.main.ignore(this.viewportBox);

    this.layoutMinimap();
    if (tvMode) this.fitToScreen();
    const onResize = () => {
      this.layoutMinimap();
      if (tvMode) this.fitToScreen();
    };
    // the scale manager outlives the scene, so drop the listener on restart
    this.scale.on("resize", onResize);
    this.events.once("shutdown", () => {
      this.scale.off("resize", onResize);
      document.getElementById("minimap-frame")?.classList.add("hidden");
    });
  }

  layoutMinimap() {
    if (!this.minimap) return;
    const { w: totalW, h: totalH } = this.minimapWorld;
    const zoom = Math.min(MINIMAP_MAX_W / totalW, MINIMAP_MAX_H / totalH);
    const w = Math.round(totalW * zoom);
    const h = Math.round(totalH * zoom);
    const x = this.scale.width - w - MINIMAP_MARGIN;
    const y = this.scale.height - h - MINIMAP_MARGIN;
    this.minimap.setViewport(x, y, w, h).setZoom(zoom).centerOn(totalW / 2, totalH / 2);

    const frame = document.getElementById("minimap-frame");
    if (frame) {
      frame.style.left = `${x - 2}px`;
      frame.style.top = `${y - 2}px`;
      frame.style.width = `${w + 4}px`;
      frame.style.height = `${h + 4}px`;
      frame.classList.remove("hidden");
    }
  }

  minimapContains(pointer) {
    const m = this.minimap;
    return !!m && pointer.x >= m.x && pointer.x <= m.x + m.width && pointer.y >= m.y && pointer.y <= m.y + m.height;
  }

  centerFromMinimap(pointer) {
    const p = this.minimap.getWorldPoint(pointer.x, pointer.y);
    this.cameras.main.centerOn(p.x, p.y);
  }

  // Smoothly moves the main view to a robot (on click and the panel button).
  // A click (or tap) on a robot opens its panel (closing it is the panel's
  // × button, so repeated clicks don't flicker it), centers the map on the
  // robot and pokes it, just for fun.
  tocarRobo(id, pointer) {
    const s = sprites[id];
    if (!s) return;
    selectedRoboId = id;
    refreshRobotPanel();
    const p = this.cameras.main.getWorldPoint(pointer.x, pointer.y);
    pokeRobot(this, s, p);
    if (!tvMode) this.focusOn(s.sprite.x, s.sprite.y);
  }

  focusOn(x, y) {
    this.cameras.main.pan(x, y, 450, "Sine.easeInOut");
  }

  drawViewportBox() {
    if (!this.viewportBox) return;
    const v = this.cameras.main.worldView;
    const lw = 2 / this.minimap.zoom; // ~2 screen px regardless of world size
    this.viewportBox.clear();
    this.viewportBox.lineStyle(lw, 0xffffff, 0.9);
    this.viewportBox.strokeRect(v.x, v.y, v.width, v.height);
  }

  // Steps through ZOOM_STEPS, keeping the world point under (screenX,
  // screenY) fixed on screen. Defaults to zooming around the view center.
  zoomBy(direction, screenX, screenY) {
    if (tvMode) return; // the TV view keeps the whole building fitted
    const cam = this.cameras.main;
    const current = ZOOM_STEPS.indexOf(cam.zoom);
    const idx = current === -1 ? ZOOM_STEPS.indexOf(DEFAULT_ZOOM) : current;
    const next = ZOOM_STEPS[Phaser.Math.Clamp(idx + direction, 0, ZOOM_STEPS.length - 1)];
    if (next === cam.zoom) return;

    const sx = screenX ?? cam.width / 2;
    const sy = screenY ?? cam.height / 2;
    // Phaser zooms around the view center: world = scroll + w/2 + (screen - w/2) / zoom
    const worldX = cam.scrollX + cam.width / 2 + (sx - cam.width / 2) / cam.zoom;
    const worldY = cam.scrollY + cam.height / 2 + (sy - cam.height / 2) / cam.zoom;

    cam.setZoom(next);
    cam.scrollX = worldX - cam.width / 2 - (sx - cam.width / 2) / next;
    cam.scrollY = worldY - cam.height / 2 - (sy - cam.height / 2) / next;
    updateZoomLabel(next);
  }

  // TV mode framing: the whole building, or the current carousel sector.
  // Bounds come off meanwhile, because Phaser pins a world smaller than the
  // view to the top-left corner instead of centering it.
  fitToScreen(animate = false) {
    if (!this.minimapWorld) return;
    this.cameras.main.removeBounds();
    this.minimap?.setVisible(false);
    const room = tvView === "carousel" ? this.roomRects[carouselIndex % Math.max(1, this.roomRects.length)] : null;
    if (room) {
      // the room plus a margin, so its walls and doormat stay in view
      const m = 14;
      this.frameRegion(room.x - m, room.y - m, room.w + m * 2, room.h + m * 2 + 8, animate);
    } else {
      const { w, h } = this.minimapWorld;
      this.frameRegion(0, 0, w, h, animate);
    }
    updateTvSector(room ? room.name : null, carouselIndex % Math.max(1, this.roomRects.length), this.roomRects.length);
  }

  // Centers the camera on a world region at the largest zoom step that
  // shows all of it; with `animate`, glides there.
  frameRegion(x, y, w, h, animate) {
    const cam = this.cameras.main;
    const fits = ZOOM_STEPS.filter((z) => w * z <= this.scale.width && h * z <= this.scale.height);
    const zoom = fits.length ? fits[fits.length - 1] : ZOOM_STEPS[0];
    const cx = x + w / 2;
    const cy = y + h / 2;
    if (animate) {
      // timed by the clock, not by frames: on a slow TV box it still takes
      // the same time, just with fewer steps
      this.camTransition = {
        from: { x: cam.midPoint.x, y: cam.midPoint.y, zoom: cam.zoom },
        to: { x: cx, y: cy, zoom },
        start: performance.now(),
      };
    } else {
      this.camTransition = null;
      cam.setZoom(zoom);
      cam.centerOn(cx, cy);
    }
    updateZoomLabel(zoom);
  }

  stepCamTransition() {
    const t = this.camTransition;
    if (!t) return;
    const p = Math.min(1, (performance.now() - t.start) / CAROUSEL_TRANSITION_MS);
    const e = (1 - Math.cos(Math.PI * p)) / 2; // sine ease-in-out
    const cam = this.cameras.main;
    cam.setZoom(t.from.zoom + (t.to.zoom - t.from.zoom) * e);
    cam.centerOn(t.from.x + (t.to.x - t.from.x) * e, t.from.y + (t.to.y - t.from.y) * e);
    if (p >= 1) this.camTransition = null;
  }

  // Back from TV mode to the regular view (or to `view`, if given).
  leaveTvView(view) {
    if (!this.minimapWorld) return;
    const { w, h } = this.minimapWorld;
    const cam = this.cameras.main;
    this.camTransition = null;
    this.limitarCamera();
    if (view) {
      cam.setZoom(view.zoom);
      cam.scrollX = view.x;
      cam.scrollY = view.y;
    } else {
      cam.setZoom(DEFAULT_ZOOM);
      cam.centerOn(w / 2, h / 2);
    }
    updateZoomLabel(cam.zoom);
    this.minimap?.setVisible(true);
  }

  update(time, delta) {
    this.stepCamTransition();
    this.cidade?.atualizar(delta);
    // zoom or window size changed: the camera's bounds follow (not in TV
    // mode, which frames the view itself, nor while editing rooms)
    const cam = this.cameras.main;
    if (!tvMode && !this.roomEdit && this.minimapWorld && this.limiteCamera !== `${cam.zoom}|${cam.width}|${cam.height}`) {
      this.limitarCamera();
    }
    for (const id in sprites) {
      const s = sprites[id];
      // paths go around furniture and desks (see "Robot navigation")
      if (s.replan) planRobotPath(s);

      if (s.mode === "wander") {
        // a poked-too-much robot runs off, then sulks there for a while
        if (followPath(s, s.fleeing ? RETURN_SPEED : WANDER_SPEED, delta)) {
          s.fleeing = false;
          if (s.visit) {
            tickVisit(this, s, time);
          } else if (s.pausedUntil == null) {
            s.pausedUntil = Math.max(time + Phaser.Math.Between(800, 2500), s.sulkUntil || 0);
          } else if (time >= s.pausedUntil) {
            pickNewWanderTarget(s);
          }
        }
      } else if (s.mode === "toDesk") {
        if (followPath(s, RETURN_SPEED, delta)) {
          resolveArrivalAtDesk(this, s);
        }
      }

      // legs move only while the robot is actually walking somewhere
      const moving = (s.mode === "wander" || s.mode === "toDesk") && s.path.length > 0 && !s.replan;
      const passo = moving ? (s.mode === "toDesk" || s.fleeing ? "run" : "walk") : null;
      const anim = currentAnim(s);
      if (passo && anim !== passo) playAnim(s, passo);
      else if (!passo && (anim === "walk" || anim === "run")) playAnim(s, "idle");

      // hop: the sprite is drawn higher without touching its position
      const hop = s.hopY || 0;
      s.sprite.setDisplayOrigin(16, 16 + hop);
      const depth = SORT_BASE + s.sprite.y + ROBOT_FEET_Y;
      s.sprite.setDepth(depth);
      s.led.setDepth(depth + 0.1);
      s.shadow.setPosition(s.sprite.x, s.sprite.y + RING_OFFSET_Y);
      s.ring.setPosition(s.sprite.x, s.sprite.y + RING_OFFSET_Y);
      s.led.setPosition(s.sprite.x, s.sprite.y + LED_OFFSET_Y - hop);
      s.nameTag.setPosition(s.sprite.x, s.sprite.y + NAME_OFFSET_Y);
      s.statusText.setPosition(s.sprite.x, s.sprite.y + STATUS_OFFSET_Y);
      aplicarRotulo(s);
      s.bubble.setPosition(s.sprite.x + BUBBLE_OFFSET_X, s.sprite.y + BUBBLE_OFFSET_Y - hop);
      s.pokeBubble.setPosition(s.sprite.x - BUBBLE_OFFSET_X, s.sprite.y + BUBBLE_OFFSET_Y - hop);
    }

    arrumarRotulos();
    this.drawViewportBox();

    if (selectedRoboId && time - lastPanelRefresh > PANEL_REFRESH_MS) {
      lastPanelRefresh = time;
      refreshRobotPanel();
    }
  }
}

// A room's side is derived straight from the desk grid it needs to hold —
// not an arbitrary capped curve — so however many robots a sector has, the
// room always grows enough to keep desks (and name tags) from overlapping.
// Used by the automatic layout, where every room is a square.
function computeRoomSide(robotCount) {
  if (robotCount <= 1) return ROOM_BASE_SIDE;
  const cols = Math.ceil(Math.sqrt(robotCount));
  const rows = Math.ceil(robotCount / cols);
  const neededWidth = DESK_MARGIN_SIDE * 2 + (cols - 1) * DESK_SPACING;
  const neededHeight = DESK_MARGIN_TOP + DESK_MARGIN_BOTTOM + (rows - 1) * DESK_SPACING;
  return Math.max(ROOM_BASE_SIDE, neededWidth, neededHeight);
}

// How many desk columns/rows fit in a room of that width/height.
function deskFitCols(w) {
  return Math.max(1, Math.floor((w - DESK_MARGIN_SIDE * 2) / DESK_SPACING) + 1);
}

function deskFitRows(h) {
  return Math.max(1, Math.floor((h - DESK_MARGIN_TOP - DESK_MARGIN_BOTTOM) / DESK_SPACING) + 1);
}

// The desk grid of a room: as square as the room allows (the automatic
// square rooms get exactly the ceil(sqrt) grid they were sized for), with
// more columns when the room is too short for that many rows.
function deskGrid(count, w, h) {
  if (count <= 1) return { cols: 1, rows: 1 };
  let cols = Math.min(Math.ceil(Math.sqrt(count)), deskFitCols(w));
  if (Math.ceil(count / cols) > deskFitRows(h)) cols = Math.ceil(count / deskFitRows(h));
  cols = Math.min(cols, count);
  return { cols, rows: Math.ceil(count / cols) };
}

// The smallest height a room of width `w` can have and still hold its desks.
function roomMinHeight(count, w) {
  if (count <= 1) return ROOM_BASE_SIDE;
  const rows = Math.ceil(count / Math.min(count, deskFitCols(w)));
  return Math.max(ROOM_BASE_SIDE, DESK_MARGIN_TOP + DESK_MARGIN_BOTTOM + (rows - 1) * DESK_SPACING);
}

// Two rooms (office coordinates, {x, y, w, h}) too close: they need a
// corridor between them.
function roomsClash(a, b) {
  return (
    a.x < b.x + b.w + ROOM_GAP &&
    b.x < a.x + a.w + ROOM_GAP &&
    a.y < b.y + b.h + ROOM_GAP &&
    b.y < a.y + a.h + ROOM_GAP
  );
}

// First spot (top to bottom, left to right, on the room grid) where a
// w x h room fits next to the ones already placed.
function firstFreeSpot(placed, w, h) {
  if (!placed.length) return { x: 0, y: 0 };
  const maxRight = Math.max(...placed.map((r) => r.x + r.w));
  const maxBottom = Math.max(...placed.map((r) => r.y + r.h));
  for (let y = 0; y <= maxBottom + ROOM_GAP; y += ROOM_GRID) {
    for (let x = 0; x <= maxRight + ROOM_GAP; x += ROOM_GRID) {
      const rect = { x, y, w, h };
      if (!placed.some((r) => roomsClash(rect, r))) return { x, y };
    }
  }
  return { x: 0, y: maxBottom + ROOM_GAP };
}

// The office's rooms: the automatic layout, or the one arranged by hand
// (`salvo`: {sectorName: {x, y, largura, altura}}). Rooms are returned in
// sector order (it picks each room's floor color), with the top-left one at
// (0, 0). worldHeight keeps a corridor under the lowest rooms, as wide as
// the ones between rooms: that's where their doors open.
function computeLayout(sectorNames, sectors, salvo) {
  if (!salvo || !Object.keys(salvo).length) return computeGridLayout(sectorNames, sectors);

  const placed = [];
  const pending = [];
  for (const name of sectorNames) {
    const count = sectors[name].length;
    const s = salvo[name];
    if (!s) {
      const side = computeRoomSide(count);
      pending.push({ name, count, w: side, h: side });
      continue;
    }
    // the saved size is a minimum: a room that got more robots grows down
    const w = Math.max(ROOM_BASE_SIDE, s.largura);
    const h = Math.max(s.altura, roomMinHeight(count, w));
    const room = { name, count, x: s.x, y: s.y, w, h };
    if (placed.some((r) => roomsClash(room, r))) pending.push(room);
    else placed.push(room);
  }
  for (const room of pending) placed.push({ ...room, ...firstFreeSpot(placed, room.w, room.h) });

  const minX = Math.min(...placed.map((r) => r.x));
  const minY = Math.min(...placed.map((r) => r.y));
  for (const r of placed) {
    r.x -= minX;
    r.y -= minY;
  }
  placed.sort((a, b) => sectorNames.indexOf(a.name) - sectorNames.indexOf(b.name));
  const worldWidth = Math.max(ROOM_BASE_SIDE, ...placed.map((r) => r.x + r.w));
  const worldHeight = Math.max(ROOM_BASE_SIDE, ...placed.map((r) => r.y + r.h)) + ROOM_GAP;
  return { placed, worldWidth, worldHeight, custom: true };
}

// Shelf-packs sectors left to right, wrapping into a new row once a row gets
// too wide. Each room keeps its own independent size (no shared cell), which
// is fine now that robots never travel between rooms — the streets between
// them are purely decorative, so nothing needs the rows/columns to align.
function computeGridLayout(sectorNames, sectors) {
  const rooms = sectorNames.map((name) => {
    const count = sectors[name].length;
    const side = computeRoomSide(count);
    return { name, count, w: side, h: side };
  });

  const MAX_ROW_WIDTH = 1400;
  const rows = [];
  let currentRow = [];
  let currentWidth = 0;
  for (const room of rooms) {
    if (currentRow.length > 0 && currentWidth + room.w > MAX_ROW_WIDTH) {
      rows.push(currentRow);
      currentRow = [];
      currentWidth = 0;
    }
    currentRow.push(room);
    currentWidth += room.w + STREET_WIDTH;
  }
  if (currentRow.length > 0) rows.push(currentRow);

  let cursorY = 0;
  let maxRowWidth = 0;
  const placed = [];
  for (const row of rows) {
    const rowHeight = Math.max(...row.map((r) => r.h));
    const rowBottomY = cursorY + rowHeight;
    let cursorX = 0;
    for (const room of row) {
      // bottom-align every room in the row (instead of centering) so their
      // doors all land on the same line, opening onto the shared hallway
      placed.push({ ...room, x: cursorX, y: rowBottomY - room.h });
      cursorX += room.w + STREET_WIDTH;
    }
    maxRowWidth = Math.max(maxRowWidth, cursorX - STREET_WIDTH);
    cursorY += rowHeight + STREET_WIDTH;
  }

  // worldWidth trims the trailing street after the last column — harmless,
  // since rooms have no side doors to open onto it. worldHeight must KEEP
  // its trailing gap (cursorY already includes one full STREET_WIDTH after
  // the last row): that's the hallway the bottom row's doors open into. Without
  // it, the last row's doors would sit flush against the building's outer
  // wall — i.e. opening onto the exterior instead of the interior corridor.
  const worldWidth = Math.max(maxRowWidth, ROOM_BASE_SIDE);
  const worldHeight = Math.max(cursorY, ROOM_BASE_SIDE);

  return { placed, worldWidth, worldHeight, custom: false };
}

// Rooms come from the registered sector list, not just from whichever
// sectors happen to have a robot — a freshly registered sector must still
// render as an (empty) room before any robot is added to it.
function buildSectorsMap(setoresList, robots) {
  const sectors = {};
  for (const setor of setoresList) {
    sectors[setor] = [];
  }
  for (const robo of robots) {
    if (!sectors[robo.setor]) sectors[robo.setor] = []; // safety net
    sectors[robo.setor].push(robo);
  }
  return sectors;
}

async function fetchRobots() {
  const res = await apiFetch(`${API_URL}/robos`);
  return res.json();
}

async function fetchSetores() {
  const res = await apiFetch(`${API_URL}/setores`);
  return res.json();
}

// { sectorName: {x, y, largura, altura} } once the rooms were arranged by hand
async function fetchLayout() {
  try {
    const res = await apiFetch(`${API_URL}/layout`);
    return res.ok ? res.json() : {};
  } catch {
    return {}; // the office still works with the automatic layout
  }
}

// { sectorName: [{tipo, x, y}] } for rooms arranged by hand
async function fetchDecoracao() {
  try {
    const res = await apiFetch(`${API_URL}/decoracao`);
    return res.ok ? res.json() : {};
  } catch {
    return {}; // the office still works with the automatic decoration
  }
}

// { sectorName: {material, cor} } for rooms whose floor was picked by hand
async function fetchPisos() {
  try {
    const res = await apiFetch(`${API_URL}/pisos`);
    return res.ok ? res.json() : {};
  } catch {
    return {}; // the office still works with the automatic floors
  }
}

// ---- decoration editor: saving, right-click menu, notice ----

// Identifies this screen in decoration broadcasts, so it skips its own.
const TELA_ID = Math.random().toString(36).slice(2, 12);
// saves run one after another, so the server ends with the latest state
let filaDecoracao = Promise.resolve();

// Shown once the office is rebuilt after a layout change (rebuilding hides
// any notice on screen).
let avisoPendente = null;

function decoracaoApi(method, setor, body) {
  return escritorioApi(method, `/decoracao/${encodeURIComponent(setor)}`, body);
}

// Saves a room's floor ({material, cor}; null = back to automatic) and
// redraws the office (the color also paints the wall and the sign), with
// an undo back to the floor it had.
async function salvarPiso(room, novo) {
  const anterior = room.piso;
  try {
    if (novo) await escritorioApi("PUT", `/pisos/${encodeURIComponent(room.name)}`, novo);
    else await escritorioApi("DELETE", `/pisos/${encodeURIComponent(room.name)}`);
  } catch (err) {
    mostrarAviso(`Não foi possível mudar o piso: ${err.message}`, { erro: true });
    return;
  }
  avisoPendente = {
    texto: novo ? "Piso alterado" : "Piso automático restaurado",
    acao: "Desfazer",
    onAcao: () => salvarPisoSemDesfazer(room.name, anterior),
  };
  rebuildOffice();
}

async function salvarPisoSemDesfazer(nome, piso) {
  try {
    if (piso) await escritorioApi("PUT", `/pisos/${encodeURIComponent(nome)}`, piso);
    else await escritorioApi("DELETE", `/pisos/${encodeURIComponent(nome)}`);
  } catch (err) {
    mostrarAviso(`Não foi possível desfazer: ${err.message}`, { erro: true });
    return;
  }
  rebuildOffice();
}

// A small picture of a floor texture for the menu (the canvas drawn by
// generateFloorTextures), tinted like the room would be.
function amostraPiso(scene, material) {
  const fonte = scene.textures.get(`floor_${material}`)?.getSourceImage();
  return fonte?.toDataURL ? fonte.toDataURL() : "";
}

function layoutApi(method, body) {
  return escritorioApi(method, "/layout", body);
}

// Puts a previous layout back (undo); null means the automatic one.
async function voltarLayout(salas) {
  try {
    if (salas) await layoutApi("PUT", { salas });
    else await layoutApi("DELETE");
  } catch (err) {
    mostrarAviso(`Não foi possível desfazer: ${err.message}`, { erro: true });
    return;
  }
  rebuildOffice();
}

async function escritorioApi(method, caminho, body) {
  const res = await apiFetch(`${API_URL}${caminho}`, {
    method,
    headers: { "Content-Type": "application/json", "X-Tela": TELA_ID },
    body: body ? JSON.stringify(body) : undefined,
  });
  if (!res.ok) {
    let msg = `erro ${res.status}`;
    try {
      const dados = await res.json();
      if (typeof dados.detail === "string") msg = dados.detail;
    } catch {}
    throw new Error(msg);
  }
  return res.json();
}

// Saves the room's current pieces. On failure the room goes back to
// `snapshot`; with `mensagem`, a notice offers to undo.
function salvarDecoracao(scene, room, snapshot, mensagem) {
  const wasCustom = room.custom;
  room.custom = true;
  const itens = copiarItens(room.itens);
  filaDecoracao = filaDecoracao
    .then(() => decoracaoApi("PUT", room.name, { itens }))
    .then(() => {
      if (mensagem) {
        mostrarAviso(mensagem, { acao: "Desfazer", onAcao: () => scene.applyDecor(room, snapshot, wasCustom) });
      }
    })
    .catch((err) => {
      room.custom = wasCustom;
      room.itens = snapshot;
      scene.renderRoomDecor(room);
      mostrarAviso(`Não foi possível salvar: ${err.message}`, { erro: true });
    });
}

let menuDecoracao = null;

function fecharMenuDecoracao() {
  menuDecoracao?.remove();
  menuDecoracao = null;
}

// Right-click menu: Mover/Remover on a piece, the furniture list on empty
// floor, and "back to automatic" once the room was arranged by hand.
function abrirMenuDecoracao(scene, ev, room, obj, ponto) {
  fecharMenuDecoracao();
  const menu = document.createElement("div");
  menu.className = "decor-menu";
  menu.setAttribute("role", "menu");
  menu.addEventListener("contextmenu", (e) => e.preventDefault());

  const titulo = (texto) => {
    const el = document.createElement("div");
    el.className = "decor-menu-title";
    el.textContent = texto;
    menu.append(el);
  };
  const opcao = (texto, acao, classe) => {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.setAttribute("role", "menuitem");
    btn.className = `decor-menu-item ${classe || ""}`;
    btn.textContent = texto;
    btn.addEventListener("click", () => {
      fecharMenuDecoracao();
      acao();
    });
    menu.append(btn);
    return btn;
  };

  if (obj) {
    titulo(NOMES_DECORACAO[obj.item.tipo] || "Decoração");
    opcao("Mover", () => scene.startDecorMove(room, obj));
    opcao("Remover", () => scene.removeDecor(room, obj), "perigo");
  } else {
    titulo(`Adicionar decoração · ${room.name}`);
    const grade = document.createElement("div");
    grade.className = "decor-menu-grid";
    for (const [tipo, nome] of Object.entries(NOMES_DECORACAO)) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.setAttribute("role", "menuitem");
      btn.className = "decor-menu-peca";
      const img = document.createElement("img");
      img.src = `assets/${tipo}.png`;
      img.alt = "";
      const rotulo = document.createElement("span");
      rotulo.textContent = nome;
      btn.append(img, rotulo);
      btn.addEventListener("click", () => {
        fecharMenuDecoracao();
        scene.addDecor(room, tipo, ponto.x, ponto.y);
      });
      grade.append(btn);
    }
    menu.append(grade);
  }

  if (room.custom) {
    menu.append(Object.assign(document.createElement("hr"), { className: "decor-menu-sep" }));
    opcao("Restaurar decoração automática", () => scene.restoreAutoDecor(room));
  }

  if (!obj) {
    menu.append(Object.assign(document.createElement("hr"), { className: "decor-menu-sep" }));
    titulo(`Sala · ${room.name}`);
    opcao("Mover sala", () => scene.startRoomEdit(room, "move", ponto));
    opcao("Redimensionar sala", () => scene.startRoomEdit(room, "resize"));
    if (scene.layoutCustom) opcao("Voltar ao layout automático", () => scene.restoreAutoLayout());
    menuPiso(scene, menu, room, titulo, opcao);
  }

  document.body.append(menu);
  // open at the cursor, kept inside the window
  const r = menu.getBoundingClientRect();
  menu.style.left = `${Math.max(8, Math.min(ev.clientX, innerWidth - r.width - 8))}px`;
  menu.style.top = `${Math.max(8, Math.min(ev.clientY, innerHeight - r.height - 8))}px`;
  menuDecoracao = menu;
  menu.querySelector("button")?.focus({ preventScroll: true });
}

// The "Piso" part of the room menu: the four floors, the room colors, and
// "back to automatic" once a floor was picked.
function menuPiso(scene, menu, room, titulo, opcao) {
  menu.append(Object.assign(document.createElement("hr"), { className: "decor-menu-sep" }));
  titulo("Piso");
  const escolher = (novo) => {
    fecharMenuDecoracao();
    salvarPiso(room, novo);
  };
  // the color stays automatic until someone picks one
  const corAtual = Number.isInteger(room.piso?.cor) ? room.piso.cor : null;

  const grade = document.createElement("div");
  grade.className = "decor-menu-grid decor-menu-pisos";
  for (const [material, nome] of Object.entries(NOMES_PISO)) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.setAttribute("role", "menuitemradio");
    btn.setAttribute("aria-checked", String(room.floorType === material));
    btn.className = "decor-menu-peca decor-menu-piso";
    const amostra = document.createElement("span");
    amostra.className = "decor-menu-amostra";
    amostra.style.backgroundImage = `url(${amostraPiso(scene, material)})`;
    // the same multiply tint Phaser applies to the room's floor
    const cor = corDoPiso(material, FLOOR_TINTS[room.corIndex]);
    if (cor !== null) amostra.style.backgroundColor = `#${cor.toString(16).padStart(6, "0")}`;
    const rotulo = document.createElement("span");
    rotulo.textContent = nome;
    btn.append(amostra, rotulo);
    btn.addEventListener("click", () => escolher({ material, cor: corAtual }));
    grade.append(btn);
  }
  menu.append(grade);

  const cores = document.createElement("div");
  cores.className = "decor-menu-cores";
  cores.setAttribute("role", "group");
  cores.setAttribute("aria-label", "Cor da sala");
  FLOOR_TINTS.forEach((cor, indice) => {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.setAttribute("role", "menuitemradio");
    btn.setAttribute("aria-checked", String(room.corIndex === indice));
    btn.className = "decor-menu-cor";
    btn.style.background = `#${cor.toString(16).padStart(6, "0")}`;
    btn.title = `Cor da sala: ${NOMES_CORES_PISO[indice]}`;
    btn.setAttribute("aria-label", btn.title);
    btn.addEventListener("click", () => escolher({ material: room.floorType, cor: indice }));
    cores.append(btn);
  });
  menu.append(cores);

  if (room.piso) opcao("Voltar ao piso automático", () => salvarPiso(room, null));
}

let avisoTimer = null;

// Small notice at the bottom of the office, optionally with an action
// button (Desfazer). `fixo` keeps it until hidden.
function mostrarAviso(texto, { acao, onAcao, erro = false, fixo = false } = {}) {
  let el = document.getElementById("decor-aviso");
  if (!el) {
    el = document.createElement("div");
    el.id = "decor-aviso";
    el.setAttribute("role", "status");
    document.body.append(el);
  }
  el.replaceChildren(Object.assign(document.createElement("span"), { textContent: texto }));
  el.classList.toggle("erro", erro);
  if (acao) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.textContent = acao;
    btn.addEventListener("click", () => {
      esconderAviso();
      onAcao();
    });
    el.append(btn);
  }
  el.classList.add("visivel");
  clearTimeout(avisoTimer);
  if (!fixo) avisoTimer = setTimeout(esconderAviso, acao ? 6000 : 4000);
}

function esconderAviso() {
  clearTimeout(avisoTimer);
  document.getElementById("decor-aviso")?.classList.remove("visivel");
}

document.addEventListener(
  "pointerdown",
  (e) => {
    if (menuDecoracao && !menuDecoracao.contains(e.target)) fecharMenuDecoracao();
  },
  true,
);
document.addEventListener("wheel", () => fecharMenuDecoracao(), { passive: true });
window.addEventListener("resize", () => fecharMenuDecoracao());
document.addEventListener("keydown", (e) => {
  if (e.key !== "Escape") return;
  if (menuDecoracao) fecharMenuDecoracao();
  else {
    currentScene?.cancelDecorMove?.();
    currentScene?.cancelRoomEdit?.();
  }
});

// The scene restarts (fully rebuilding the map) whenever a sector/robot gets
// registered or removed, but the websocket itself must survive that restart
// — reopening it every time would stack up duplicate connections and events.
let currentScene = null;
let wsInitialized = false;

// Captured right before each restart so setupCamera() can put the view back
// where it was instead of snapping to the top-left corner.
let savedCameraScroll = null;

function connectWebSocket(scene) {
  currentScene = scene;
  if (wsInitialized) return;
  wsInitialized = true;
  openSocket(false);
}

// Rebuilds the office from the server, keeping the camera where it was.
// dx/dy: how much the building moved (rooms rearranged), so the view stays
// on the same rooms
function rebuildOffice(dx = 0, dy = 0) {
  if (!currentScene) return;
  const cam = currentScene.cameras.main;
  savedCameraScroll = { x: cam.scrollX + dx, y: cam.scrollY + dy, zoom: cam.zoom };
  currentScene.scene.restart();
}

function openSocket(isReconnect) {
  const statusEl = document.getElementById("conn-status");
  const ws = new WebSocket(WS_URL);

  ws.onopen = () => {
    statusEl.textContent = "conectado";
    statusEl.title = "Conectado: o escritório atualiza ao vivo";
    statusEl.className = "connected";
    if (isReconnect) {
      // events may have been missed while offline: resync everything
      loadEventLog();
      rebuildOffice();
    }
  };

  ws.onclose = (e) => {
    if (e.code === 4401) {
      irParaLogin();
      return;
    }
    statusEl.textContent = "reconectando...";
    statusEl.title = "Sem conexão: tentando reconectar";
    statusEl.className = "disconnected";
    setTimeout(() => openSocket(true), 3000);
  };

  ws.onmessage = async (msg) => {
    const event = JSON.parse(msg.data);
    if (event.tipo === "tela") return mensagemDaTela(me, event);
    if (event.tipo === "decoracao") {
      // someone rearranged a room; this screen's own changes are already drawn
      if (event.tela !== TELA_ID) rebuildOffice();
      return;
    }
    if (event.tipo === "cadastro") {
      // a sector/robot was registered or removed, or the client's name,
      // color or logo changed: refresh the branding and rebuild the map
      try {
        aplicarSessao(await api("/auth/me"));
      } catch {}
      rebuildOffice();
      return;
    }
    if (event.tipo === "metricas") {
      // savings settings changed (costs, minutes, who sees R$)
      carregarEconomia();
      return;
    }
    recordEvent(event);
    handleStatusEvent(currentScene, event.robo_id, event.status, event.timestamp);
    if (event.status === "success") agendarEconomia();
  };
}

// ---- Savings this month (Economia) ----------------------------------------
//
// Hours of manual work the robots saved this month, from the server (which
// already leaves out R$ for viewers when their admin didn't allow it). The
// header and the TV show only the total hours; the robot panel shows that
// robot's line, with R$ when the server sent it.

let economiaMes = null;
let economiaTimer = null;

function horasEconomia(horas) {
  if (!horas) return "0 h";
  if (horas < 1) return `${Math.round(horas * 60)} min`;
  return `${horas.toLocaleString("pt-BR", { maximumFractionDigits: 1 })} h`;
}

async function carregarEconomia() {
  if (!me?.cliente) return;
  try {
    economiaMes = await api("/metricas/resultados?periodo=mes_atual");
  } catch {
    return; // savings are extra: the office works without them
  }
  const algumConfigurado = economiaMes.robos.some((r) => r.configurado);
  const texto = horasEconomia(economiaMes.total.horas);
  for (const [chip, valor] of [
    ["sum-economia-chip", "sum-economia"],
    ["tv-economia-chip", "tv-economia"],
  ]) {
    const el = document.getElementById(chip);
    if (el) el.hidden = !algumConfigurado;
    setText(valor, texto);
  }
  const sep = document.getElementById("sum-economia-sep");
  if (sep) sep.hidden = !algumConfigurado;
  if (selectedRoboId) mostrarEconomiaNoPainel(selectedRoboId);
}

// a few seconds after a success, so bursts of events cause one refresh
function agendarEconomia() {
  clearTimeout(economiaTimer);
  economiaTimer = setTimeout(carregarEconomia, 4000);
}

function mostrarEconomiaNoPainel(roboId) {
  const row = document.getElementById("robot-panel-economia-row");
  if (!row) return;
  const r = economiaMes?.robos.find((x) => x.id === roboId);
  row.hidden = !r?.configurado;
  if (!r?.configurado) return;
  const partes = [
    `${r.execucoes.toLocaleString("pt-BR")} ${r.execucoes === 1 ? "execução" : "execuções"}`,
    horasEconomia(r.horas),
  ];
  if (r.valor_centavos != null) {
    partes.push((r.valor_centavos / 100).toLocaleString("pt-BR", { style: "currency", currency: "BRL" }));
  }
  setText("robot-panel-economia", partes.join("\n"));
}

sessionReady.then(carregarEconomia);
setInterval(carregarEconomia, 60000);

// ---- Event history + live summary ---------------------------------------

// Recent status events (oldest first), seeded from the backend on load and
// extended by the websocket. Survives scene restarts.
let eventLog = [];
const EVENT_LOG_MAX = 2000;
const HOUR_MS = 60 * 60 * 1000;

function recordEvent(event) {
  eventLog.push(event);
  if (eventLog.length > EVENT_LOG_MAX) eventLog.splice(0, eventLog.length - EVENT_LOG_MAX);
  if (event.status === "success") bumpChip("sum-success");
  if (event.status === "error") bumpChip("sum-error");
}

async function loadEventLog() {
  try {
    const res = await apiFetch(`${API_URL}/eventos?limite=${EVENT_LOG_MAX}`);
    if (!res.ok) return;
    const past = await res.json();
    // keep anything the websocket already delivered while this was loading
    const seen = new Set(past.map((e) => `${e.robo_id}|${e.timestamp}`));
    eventLog = past.concat(eventLog.filter((e) => !seen.has(`${e.robo_id}|${e.timestamp}`)));
    refreshSummary();
  } catch {}
}

function eventsInLastHour(roboId) {
  const since = Date.now() - HOUR_MS;
  return eventLog.filter(
    (e) => (!roboId || e.robo_id === roboId) && new Date(e.timestamp).getTime() >= since,
  );
}

function bumpChip(id) {
  const chip = document.getElementById(id)?.parentElement;
  if (!chip) return;
  chip.classList.remove("bump");
  void chip.offsetWidth; // restart the CSS animation
  chip.classList.add("bump");
}

function setText(id, value) {
  const el = document.getElementById(id);
  if (el && el.textContent !== String(value)) el.textContent = value;
}

function refreshSummary() {
  const all = Object.values(sprites);
  const working = all.filter((s) => s.currentStatus === "working" || s.mode === "toDesk").length;
  setText("sum-working", working);
  setText("sum-idle", all.length - working);

  const recent = eventsInLastHour();
  setText("sum-success", recent.filter((e) => e.status === "success").length);
  setText("sum-error", recent.filter((e) => e.status === "error").length);
}

setInterval(refreshSummary, 1000);
loadEventLog();

// Moves sprite.sprite toward target at `speed` px/s. Returns true on arrival.
function moveToward(s, target, speed, delta) {
  const dx = target.x - s.sprite.x;
  const dy = target.y - s.sprite.y;
  const dist = Math.hypot(dx, dy);
  if (dist < 2) {
    s.sprite.x = target.x;
    s.sprite.y = target.y;
    return true;
  }
  const step = (speed * delta) / 1000;
  const t = Math.min(1, step / dist);
  s.sprite.x += dx * t;
  s.sprite.y += dy * t;
  return false;
}

// The next wander leg is planned on the following frame (see planRobotPath),
// once every desk and piece of furniture of the room exists.
function pickNewWanderTarget(s) {
  endVisit(s);
  s.pausedUntil = null;
  s.fleeing = false;
  s.path = [];
  s.replan = "wander";
}

// Walks the planned path one corner at a time. True once there's nothing
// left to walk (and no plan pending).
function followPath(s, speed, delta) {
  if (s.replan) return false;
  if (!s.path.length) return true;
  if (moveToward(s, s.path[0], speed, delta)) s.path.shift();
  return s.path.length === 0;
}

// ---- Robot navigation: going around furniture and desks ----------------
//
// Each room becomes a grid of NAV_CELL px cells over the floor. The whole
// picture of every piece of furniture and desk blocks cells, plus the
// robot's half-width on the sides, so a robot never walks behind a piece
// (most stand against a wall, with no room behind) nor brushes it. Paths
// are found with A* moving one axis at a time and preferring few turns, so
// robots keep the grid-based RPG walk. Furniture cells are expensive, not
// forbidden: a robot caught inside a piece that was just placed still gets
// out, and there is always some way home. Walls are the only hard limit.

const NAV_CELL = 8;
const NAV_OBSTACLE_COST = 40; // per cell crossed through furniture
const NAV_TURN_COST = 0.4; // keeps paths to a few straight segments
const NAV_CLEAR_X = 12; // robot half-width (wings included) beside a piece
const NAV_CLEAR_Y = 3;

// The area a piece or desk takes on the office floor for walking: its whole
// picture, from its top edge down to its base.
function navFootprint(img) {
  return {
    x0: img.x - img.width / 2,
    x1: img.x + img.width / 2,
    y0: img.y - img.height / 2,
    y1: img.y + img.height / 2,
  };
}

// The floor area a piece stands on (its base), centered at (x, y) with the
// image's size. Robots walk around it.
function footprintAt(x, y, w, h) {
  const baseY = y + h / 2;
  const fw = w * 0.85;
  const fh = Math.min(16, Math.round(h * 0.45));
  return { x0: x - fw / 2, x1: x + fw / 2, y0: baseY - fh - 2, y1: baseY };
}

function rectsOverlap(a, b) {
  return a.x0 < b.x1 && a.x1 > b.x0 && a.y0 < b.y1 && a.y1 > b.y0;
}

// Built lazily and dropped whenever the room's furniture changes.
function navGrid(room) {
  if (room.navGrid) return room.navGrid;
  const cols = Math.floor(room.w / NAV_CELL);
  const rows = Math.floor(room.h / NAV_CELL);
  const wall = new Uint8Array(cols * rows);
  const obstacle = new Uint8Array(cols * rows);
  const blocks = [...room.decorObjs.map((o) => o.img), ...room.deskImgs].map((img) => {
    const f = navFootprint(img);
    return { x0: f.x0 - NAV_CLEAR_X, x1: f.x1 + NAV_CLEAR_X, y0: f.y0 - NAV_CLEAR_Y, y1: f.y1 + NAV_CLEAR_Y };
  });
  for (let r = 0; r < rows; r++) {
    for (let c = 0; c < cols; c++) {
      const fx = room.x + c * NAV_CELL + NAV_CELL / 2;
      const fy = room.y + r * NAV_CELL + NAV_CELL / 2;
      const i = r * cols + c;
      // feet stay off the walls and below the back wall band
      wall[i] =
        fx < room.x + 8 || fx > room.x + room.w - 8 || fy < room.y + WALL_HEIGHT + 10 || fy > room.y + room.h - 6
          ? 1
          : 0;
      obstacle[i] = blocks.some((b) => fx >= b.x0 && fx <= b.x1 && fy >= b.y0 && fy <= b.y1) ? 1 : 0;
    }
  }
  room.navGrid = { cols, rows, wall, obstacle };
  return room.navGrid;
}

function cellOf(grid, room, fx, fy) {
  const c = Phaser.Math.Clamp(Math.floor((fx - room.x) / NAV_CELL), 0, grid.cols - 1);
  const r = Phaser.Math.Clamp(Math.floor((fy - room.y) / NAV_CELL), 0, grid.rows - 1);
  return r * grid.cols + c;
}

function cellFeet(grid, room, i) {
  return {
    x: room.x + (i % grid.cols) * NAV_CELL + NAV_CELL / 2,
    y: room.y + Math.floor(i / grid.cols) * NAV_CELL + NAV_CELL / 2,
  };
}

// A* over the grid, 4 directions. Returns the list of cells from start to
// goal, or null if the goal can't be reached (only walls can cause that).
function findPath(grid, start, goal) {
  const { cols, rows, wall, obstacle } = grid;
  const n = cols * rows;
  const g = new Float32Array(n).fill(Infinity);
  const came = new Int32Array(n).fill(-1);
  const dirOf = new Int8Array(n).fill(-1);
  const closed = new Uint8Array(n);
  const gc = goal % cols;
  const gr = Math.floor(goal / cols);
  const h = (i) => Math.abs((i % cols) - gc) + Math.abs(Math.floor(i / cols) - gr);
  const heap = new MinHeap();
  g[start] = 0;
  heap.push(h(start), start);
  const steps = [
    [1, 0],
    [-1, 0],
    [0, 1],
    [0, -1],
  ];
  while (heap.size) {
    const cur = heap.pop();
    if (cur === goal) break;
    if (closed[cur]) continue;
    closed[cur] = 1;
    const cc = cur % cols;
    const cr = Math.floor(cur / cols);
    for (let d = 0; d < 4; d++) {
      const nc = cc + steps[d][0];
      const nr = cr + steps[d][1];
      if (nc < 0 || nr < 0 || nc >= cols || nr >= rows) continue;
      const next = nr * cols + nc;
      if (closed[next] || (wall[next] && next !== goal)) continue;
      let cost = 1 + (obstacle[next] ? NAV_OBSTACLE_COST : 0);
      if (dirOf[cur] !== -1 && dirOf[cur] !== d) cost += NAV_TURN_COST;
      const ng = g[cur] + cost;
      if (ng < g[next]) {
        g[next] = ng;
        came[next] = cur;
        dirOf[next] = d;
        heap.push(ng + h(next), next);
      }
    }
  }
  if (start !== goal && came[goal] === -1) return null;
  const cells = [goal];
  while (cells[0] !== start) cells.unshift(came[cells[0]]);
  return cells;
}

// Turns a cell path into the robot's waypoints (sprite positions): the
// start cell's center, then only the corners, then the exact end point.
function pathToWaypoints(grid, room, cells, end) {
  const toSprite = (p) => ({ x: p.x, y: p.y - ROBOT_FEET_Y });
  const points = [toSprite(cellFeet(grid, room, cells[0]))];
  for (let k = 1; k < cells.length - 1; k++) {
    const a = cells[k - 1];
    const b = cells[k];
    const c = cells[k + 1];
    const horizontal1 = Math.floor(a / grid.cols) === Math.floor(b / grid.cols);
    const horizontal2 = Math.floor(b / grid.cols) === Math.floor(c / grid.cols);
    if (horizontal1 !== horizontal2) points.push(toSprite(cellFeet(grid, room, b)));
  }
  if (cells.length > 1) points.push(toSprite(cellFeet(grid, room, cells[cells.length - 1])));
  if (end) points.push(end);
  return points;
}

// Plans what the robot asked for: a fresh wander leg inside its own area,
// or the way back to its desk.
function planRobotPath(s) {
  const kind = s.replan;
  s.replan = null;
  const room = s.room;
  const home = { x: s.homeX, y: s.homeY };
  if (!room) {
    s.path = kind === "desk" ? [home] : [];
    return;
  }
  const grid = navGrid(room);
  const start = cellOf(grid, room, s.sprite.x, s.sprite.y + ROBOT_FEET_Y);

  if (kind === "desk") {
    const goal = cellOf(grid, room, home.x, home.y + ROBOT_FEET_Y);
    const cells = findPath(grid, start, goal);
    s.path = cells ? pathToWaypoints(grid, room, cells, home) : [home];
    return;
  }

  // flee (poked too much): the free spot of its area farthest from the cursor
  if (kind === "flee" && s.fleeFrom) {
    let best = null;
    for (let tries = 0; tries < 16; tries++) {
      const tx = Phaser.Math.Between(s.bounds.minX, s.bounds.maxX);
      const ty = Phaser.Math.Between(s.bounds.minY, s.bounds.maxY);
      const goal = cellOf(grid, room, tx, ty + ROBOT_FEET_Y);
      if (grid.wall[goal] || grid.obstacle[goal]) continue;
      const feet = cellFeet(grid, room, goal);
      const dist = Math.hypot(feet.x - s.fleeFrom.x, feet.y - s.fleeFrom.y);
      if (best && dist <= best.dist) continue;
      const cells = findPath(grid, start, goal);
      if (cells) best = { dist, cells };
    }
    if (best) {
      s.path = pathToWaypoints(grid, room, best.cells, null);
      s.fleeing = true;
      return;
    }
  }

  // now and then, a chat with another idle robot, or a piece of furniture,
  // instead of a random spot
  if (Math.random() < CHAT_CHANCE && planChat(s, room, grid, start)) return;
  if (Math.random() < VISIT_CHANCE && planVisit(s, room, grid, start)) return;

  // wander: a random free spot in the robot's own area, reachable without
  // crossing furniture; if none turns up, it just stays put for a while
  for (let tries = 0; tries < 12; tries++) {
    const tx = Phaser.Math.Between(s.bounds.minX, s.bounds.maxX);
    const ty = Phaser.Math.Between(s.bounds.minY, s.bounds.maxY);
    const goal = cellOf(grid, room, tx, ty + ROBOT_FEET_Y);
    if (grid.wall[goal] || grid.obstacle[goal]) continue;
    const cells = findPath(grid, start, goal);
    if (!cells) continue;
    s.path = pathToWaypoints(grid, room, cells, null);
    return;
  }
  s.path = [];
}

// ---- Idle robots using the furniture -------------------------------------

// Where a robot stands to use a piece: in front of it (below its base),
// else beside it. A free cell's feet position, or null.
function visitSpot(grid, room, img) {
  const f = navFootprint(img);
  const candidates = [
    { x: img.x, y: f.y1 + NAV_CLEAR_Y + 6 },
    { x: f.x0 - NAV_CLEAR_X - 6, y: f.y1 - 2 },
    { x: f.x1 + NAV_CLEAR_X + 6, y: f.y1 - 2 },
  ];
  for (const c of candidates) {
    const cell = cellOf(grid, room, c.x, c.y);
    const feet = cellFeet(grid, room, cell);
    // cellOf clamps to the room: make sure the spot really is that cell
    if (Math.abs(feet.x - c.x) > NAV_CELL || Math.abs(feet.y - c.y) > NAV_CELL) continue;
    if (!grid.wall[cell] && !grid.obstacle[cell]) return { cell, x: c.x, y: c.y };
  }
  return null;
}

// Sends the robot to a free piece of its room it can reach. False if
// there's none (it then just wanders).
function planVisit(s, room, grid, start) {
  const options = Phaser.Utils.Array.Shuffle(
    room.decorObjs.filter((o) => VISIT_ACTIVITIES[o.item.tipo] && !o.usedBy && o.item.tipo !== s.lastVisitTipo),
  );
  for (const obj of options) {
    const spot = visitSpot(grid, room, obj.img);
    if (!spot) continue;
    const cells = findPath(grid, start, spot.cell);
    if (!cells) continue;
    obj.usedBy = s.id;
    s.visit = { obj, until: null, effect: null };
    s.path = pathToWaypoints(grid, room, cells, { x: spot.x, y: spot.y - ROBOT_FEET_Y });
    return true;
  }
  return false;
}

// Called every frame while the robot stands at the piece: starts the
// activity on arrival, ends it after a while.
function tickVisit(scene, s, time) {
  const v = s.visit;
  if (v.chat) {
    tickChat(scene, s, v.chat, time);
    return;
  }
  const act = VISIT_ACTIVITIES[v.obj.item.tipo];
  if (v.until == null) {
    v.until = time + Phaser.Math.Between(...VISIT_MS);
    s.bubble.setText(act.emoji).setVisible(true);
    s.linha = act.texto;
    if (act.efeito) {
      v.effect = scene.time.addEvent({ delay: 650, loop: true, callback: () => visitEffect(scene, s, v.obj, act.efeito) });
    }
    return;
  }
  if (time < v.until) return;
  s.lastVisitTipo = v.obj.item.tipo;
  endVisit(s);
  // lingers a moment before the next wander leg
  s.pausedUntil = time + Phaser.Math.Between(800, 2000);
}

// Stops the activity (finished, or interrupted by a run or a poke) and
// frees the piece for the other robots.
function endVisit(s) {
  const v = s.visit;
  if (!v) return;
  if (v.chat) {
    endChat(v.chat);
    return;
  }
  s.visit = null;
  v.effect?.remove();
  if (v.obj.usedBy === s.id) v.obj.usedBy = null;
  if (v.until != null) {
    s.bubble.setVisible(false);
    if (s.currentStatus === "idle") s.linha = null;
  }
}

// ---- Two idle robots chatting --------------------------------------------

// A robot free to join a chat: idle, roaming, not busy with anything else.
// `agora` is the scene clock (scene.time.now), like the sulk timer.
function livreParaConversa(s, agora) {
  return (
    s.mode === "wander" &&
    s.currentStatus === "idle" &&
    !s.visit &&
    !s.fleeing &&
    s.replan !== "flee" &&
    !(s.sulkUntil > agora) &&
    !(s.chatCooldown > agora)
  );
}

// Picks another free robot of the room and a spot both reach, and sends
// both there. False if there's no partner or no spot (it then does
// something else).
function planChat(s, room, grid, start) {
  const agora = s.sprite.scene.time.now;
  if (!livreParaConversa(s, agora)) return false;
  const parceiros = Object.values(sprites).filter((p) => p !== s && p.room === room && livreParaConversa(p, agora));
  if (!parceiros.length) return false;
  const p = Phaser.Utils.Array.GetRandom(parceiros);
  const inicioP = cellOf(grid, room, p.sprite.x, p.sprite.y + ROBOT_FEET_Y);
  const livre = (cell) => !grid.wall[cell] && !grid.obstacle[cell];

  // somewhere between the two first, then anywhere in the room
  const meioX = (s.sprite.x + p.sprite.x) / 2;
  const meioY = (s.sprite.y + p.sprite.y) / 2 + ROBOT_FEET_Y;
  for (let tries = 0; tries < 16; tries++) {
    const perto = tries < 6;
    const fx = perto ? meioX + Phaser.Math.Between(-24, 24) : Phaser.Math.Between(room.x + 16, room.x + room.w - 16 - CHAT_GAP);
    const fy = perto ? meioY + Phaser.Math.Between(-16, 16) : Phaser.Math.Between(room.y + WALL_HEIGHT + 14, room.y + room.h - 10);
    const celA = cellOf(grid, room, fx - CHAT_GAP / 2, fy);
    const celB = cellOf(grid, room, fx + CHAT_GAP / 2, fy);
    if (celA === celB || !livre(celA) || !livre(celB)) continue;
    const pontoA = cellFeet(grid, room, celA);
    const pontoB = { x: pontoA.x + CHAT_GAP, y: pontoA.y };
    if (cellOf(grid, room, pontoB.x, pontoB.y) !== celB) continue;
    // whoever is more to the left takes the left spot
    const [esq, dir] = s.sprite.x <= p.sprite.x ? [s, p] : [p, s];
    const inicioEsq = esq === s ? start : inicioP;
    const inicioDir = esq === s ? inicioP : start;
    const caminhoEsq = findPath(grid, inicioEsq, celA);
    const caminhoDir = caminhoEsq && findPath(grid, inicioDir, celB);
    if (!caminhoDir) continue;

    const cera = s.tex === ROBOT_TEXTURES.abelha && p.tex === ROBOT_TEXTURES.abelha;
    const chat = { membros: [esq, dir], cera, chegaram: new Set(), esperaAte: null, until: null, turnos: null, efeito: null };
    for (const [r, cells, ponto] of [
      [esq, caminhoEsq, pontoA],
      [dir, caminhoDir, pontoB],
    ]) {
      r.visit = { chat };
      r.pausedUntil = null;
      r.replan = null;
      r.path = pathToWaypoints(grid, room, cells, { x: ponto.x, y: ponto.y - ROBOT_FEET_Y });
    }
    return true;
  }
  return false;
}

// Called every frame while a robot stands at the meeting spot: waits for
// the other one, then chats for a while.
function tickChat(scene, s, chat, time) {
  chat.chegaram.add(s);
  if (chat.until == null) {
    if (chat.chegaram.size < 2) {
      // the other one's walk left, plus a margin: past that it got stuck
      if (chat.esperaAte == null) {
        const outro = chat.membros.find((r) => r !== s);
        let falta = 0;
        let de = outro.sprite;
        for (const q of outro.path) {
          falta += Math.hypot(q.x - de.x, q.y - de.y);
          de = q;
        }
        chat.esperaAte = time + (falta / WANDER_SPEED) * 1000 + CHAT_WAIT_MS;
      }
      if (time >= chat.esperaAte) endChat(chat);
      return;
    }
    chat.until = time + Phaser.Math.Between(...CHAT_MS);
    const texto = chat.cera ? "fazendo cera" : "batendo papo";
    for (const r of chat.membros) r.linha = texto;
    let vez = Phaser.Math.Between(0, 1);
    const trocarVez = () => {
      chat.membros.forEach((r, i) => r.bubble.setText("💬").setVisible(i === vez));
      vez = 1 - vez;
    };
    trocarVez();
    chat.turnos = scene.time.addEvent({ delay: CHAT_TURN_MS, loop: true, callback: trocarVez });
    if (chat.cera) {
      chat.efeito = scene.time.addEvent({ delay: 550, loop: true, callback: () => hexagonoDeCera(scene, chat) });
    }
    return;
  }
  if (time >= chat.until) endChat(chat);
}

// Ends the chat for both (finished, or one of them was called away).
function endChat(chat) {
  chat.turnos?.remove();
  chat.efeito?.remove();
  const agora = chat.membros[0].sprite.scene?.time.now ?? 0;
  for (const r of chat.membros) {
    if (r.visit?.chat !== chat) continue;
    r.visit = null;
    r.chatCooldown = agora + CHAT_COOLDOWN_MS;
    if (chat.until != null) {
      r.bubble.setVisible(false);
      if (r.currentStatus === "idle" && r.mode === "wander") r.linha = null;
    }
  }
}

// A small golden hexagon (a bit of wax) floating up between the two bees.
function hexagonoDeCera(scene, chat) {
  const [a, b] = chat.membros;
  if (!a.sprite.active || !b.sprite.active) return;
  const pontos = [];
  for (let k = 0; k < 6; k++) {
    const ang = (Math.PI / 3) * k;
    pontos.push(3 + 3 * Math.cos(ang), 3 + 3 * Math.sin(ang));
  }
  const x = (a.sprite.x + b.sprite.x) / 2 + Phaser.Math.Between(-4, 4);
  const y = Math.min(a.sprite.y, b.sprite.y) - 4;
  const hex = scene.add
    .polygon(x, y, pontos, 0xf5b52e, 0.95)
    .setStrokeStyle(1, 0xfff1b8, 0.9)
    .setDepth(LABEL_DEPTH - 1);
  scene.tweens.add({
    targets: hex,
    y: y - Phaser.Math.Between(14, 22),
    x: x + Phaser.Math.Between(-6, 6),
    angle: Phaser.Math.Between(-60, 60),
    alpha: 0,
    duration: 1500,
    ease: "Sine.easeOut",
    onComplete: () => hex.destroy(),
  });
}

// Small particles while the activity lasts.
function visitEffect(scene, s, obj, efeito) {
  if (!s.sprite.active) return;
  if (efeito === "vapor") {
    // steam rising from the cup in the robot's hands
    const puff = scene.add
      .circle(s.sprite.x + Phaser.Math.Between(-2, 2), s.sprite.y - 2, 1.5, 0xf2f4f7, 0.8)
      .setDepth(LABEL_DEPTH - 1);
    scene.tweens.add({
      targets: puff,
      y: puff.y - Phaser.Math.Between(10, 16),
      x: puff.x + Phaser.Math.Between(-3, 3),
      alpha: 0,
      scale: 1.8,
      duration: 1100,
      ease: "Sine.easeOut",
      onComplete: () => puff.destroy(),
    });
  } else if (efeito === "bolhas") {
    // bubbles going up inside the water bottle
    const top = obj.img.y - obj.img.height / 2;
    const bubble = scene.add
      .circle(obj.img.x + Phaser.Math.Between(-3, 3), top + 18, 1, 0xffffff, 0.9)
      .setDepth(obj.img.depth + 0.5);
    scene.tweens.add({
      targets: bubble,
      y: top + 4,
      alpha: 0.2,
      duration: 900,
      onComplete: () => bubble.destroy(),
    });
  } else if (efeito === "gotas") {
    // drops falling on the plant
    for (let i = 0; i < 2; i++) {
      const drop = scene.add
        .rectangle(obj.img.x + Phaser.Math.Between(-6, 6), obj.img.y - 14, 1, 2, 0x7fc4f0, 0.95)
        .setDepth(obj.img.depth + 0.5);
      scene.tweens.add({
        targets: drop,
        y: drop.y + Phaser.Math.Between(8, 12),
        alpha: 0,
        delay: i * 200,
        duration: 500,
        ease: "Quad.easeIn",
        onComplete: () => drop.destroy(),
      });
    }
  }
}

// Furniture changed: rebuild the room's grid and send its walking robots
// on fresh paths (robots working at their desks stay where they are).
function invalidateNav(room) {
  room.navGrid = null;
  for (const s of Object.values(sprites)) {
    if (s.room !== room) continue;
    if (s.mode === "wander") pickNewWanderTarget(s);
    else if (s.mode === "toDesk") s.replan = "desk";
  }
}

// Minimal binary heap keyed by priority, for A*.
class MinHeap {
  constructor() {
    this.keys = [];
    this.vals = [];
  }
  get size() {
    return this.vals.length;
  }
  push(key, val) {
    const k = this.keys;
    const v = this.vals;
    let i = v.length;
    k.push(key);
    v.push(val);
    while (i > 0) {
      const p = (i - 1) >> 1;
      if (k[p] <= k[i]) break;
      [k[p], k[i]] = [k[i], k[p]];
      [v[p], v[i]] = [v[i], v[p]];
      i = p;
    }
  }
  pop() {
    const k = this.keys;
    const v = this.vals;
    const top = v[0];
    const lastK = k.pop();
    const lastV = v.pop();
    if (v.length) {
      k[0] = lastK;
      v[0] = lastV;
      let i = 0;
      for (;;) {
        const l = 2 * i + 1;
        const r = l + 1;
        let m = i;
        if (l < v.length && k[l] < k[m]) m = l;
        if (r < v.length && k[r] < k[m]) m = r;
        if (m === i) break;
        [k[m], k[i]] = [k[i], k[m]];
        [v[m], v[i]] = [v[i], v[m]];
        i = m;
      }
    }
    return top;
  }
}

const STATUS_COLORS = {
  idle: COLOR_IDLE,
  working: COLOR_WORKING,
  waiting: COLOR_WAITING,
  success: COLOR_SUCCESS,
  error: COLOR_ERROR,
};

// Colors the floor ring and antenna light; the robot sprite itself is never tinted.
function setStatusVisual(s, status) {
  const color = STATUS_COLORS[status] ?? COLOR_IDLE;
  const idle = status === "idle";
  s.ring.setFillStyle(color, idle ? 0.35 : 0.5);
  s.ring.setStrokeStyle(1, color, idle ? 0.9 : 1);
  s.led.setFillStyle(color, 1);
}

function goIdleAndWander(s) {
  stopPulse(s);
  setStatusVisual(s, "idle");
  // back to the calm idle loop: "bounce" stops on its last (jump) frame and
  // "typing" would keep running while the robot wanders
  playAnim(s, "idle", true);
  s.sprite.setAngle(0);
  s.bubble.setVisible(false);
  s.mode = "wander";
  pickNewWanderTarget(s);
}

// Called whenever a robot finishes walking back to its own desk. Only safe
// to decide the next move here, since this is the one moment the robot is
// guaranteed to be inside its own room bounds again.
function resolveArrivalAtDesk(scene, s) {
  s.mode = "atDesk";
  if (s.pendingStatus === "idle" || !s.pendingStatus) {
    goIdleAndWander(s);
  } else {
    applyDeskStatus(scene, s, s.pendingStatus);
  }
}

function stopPulse(s) {
  if (s.pulseTween) {
    s.pulseTween.stop();
    s.pulseTween = null;
  }
  s.ring.setScale(1).setAlpha(1);
  s.led.setAlpha(1);
  monitorOff(s.screen);
}

// "working": the floor ring breathes, the antenna light blinks and the
// monitor shows code being typed.
function startPulse(scene, s) {
  s.pulseTween = scene.tweens.add({
    targets: s.ring,
    scale: { from: 1, to: 1.25 },
    alpha: { from: 1, to: 0.55 },
    duration: 550,
    yoyo: true,
    repeat: -1,
    onYoyo: () => s.led.setAlpha(0.35),
    onRepeat: () => s.led.setAlpha(1),
  });

  monitorCode(scene, s.screen);
}

// ---- Desk monitor --------------------------------------------------------
// A 16x8 px screen drawn with a Graphics object on top of the desk sprite.
//   off:     black glass with a small reflection
//   code:    lines of colored "code" typed out with a blinking cursor,
//            scrolling up as each line finishes
//   result:  green check (success) or red "!" (error)

const SCREEN_OFF = 0x101216;
const SCREEN_GLARE = 0x2b303b;
const SCREEN_CODE_BG = 0x0f2a4a;
const CODE_COLORS = [0x7ec8ff, 0xffd479, 0x9be39b, 0xe0a8ff, 0xdfe6ee];
const CODE_TICK_MS = 110;

function createMonitor(scene, left, top, depth) {
  const m = {
    g: scene.add.graphics().setDepth(depth),
    left,
    top,
    timer: null,
    lines: [], // finished lines, newest last
    current: null, // line being typed
    typed: 0, // px of the current line typed so far
    cursorOn: true,
  };
  monitorOff(m);
  return m;
}

function stopMonitorTimer(m) {
  if (m.timer) {
    m.timer.remove();
    m.timer = null;
  }
}

function monitorOff(m) {
  stopMonitorTimer(m);
  const g = m.g;
  g.clear();
  g.fillStyle(SCREEN_OFF, 1);
  g.fillRect(m.left, m.top, DESK_SCREEN.w, DESK_SCREEN.h);
  g.fillStyle(SCREEN_GLARE, 1);
  g.fillRect(m.left + 12, m.top + 1, 2, 1);
  g.fillRect(m.left + 13, m.top + 2, 1, 1);
}

function randomCodeLine() {
  const indent = [0, 0, 2, 2, 4][Phaser.Math.Between(0, 4)];
  const segs = [];
  let used = indent;
  const parts = Phaser.Math.Between(1, 3);
  for (let i = 0; i < parts && used < 12; i++) {
    const len = Math.min(Phaser.Math.Between(2, 5), 13 - used);
    segs.push({ len, color: CODE_COLORS[Phaser.Math.Between(0, CODE_COLORS.length - 1)] });
    used += len + 1; // 1px gap between "tokens"
  }
  // total = typed width of the line, not counting the indent
  return { indent, segs, total: used - 1 - indent };
}

// Draws one line; only the first `upTo` px (after the indent) are visible.
function drawCodeLine(g, line, x, y, upTo) {
  let cx = x + line.indent;
  const limit = x + line.indent + upTo;
  for (const seg of line.segs) {
    const visible = Math.min(seg.len, limit - cx);
    if (visible <= 0) break;
    g.fillStyle(seg.color, 1);
    g.fillRect(cx, y, visible, 1);
    cx += seg.len + 1;
  }
}

function renderMonitorCode(m) {
  const g = m.g;
  const x = m.left + 1;
  g.clear();
  g.fillStyle(SCREEN_CODE_BG, 1);
  g.fillRect(m.left, m.top, DESK_SCREEN.w, DESK_SCREEN.h);

  // two finished lines above, the one being typed at the bottom
  const rows = [m.top + 1, m.top + 3, m.top + 5];
  const history = m.lines.slice(-2);
  history.forEach((line, i) => drawCodeLine(g, line, x, rows[2 - history.length + i], line.total));

  const typed = Math.min(m.typed, m.current.total);
  drawCodeLine(g, m.current, x, rows[2], typed);
  if (m.cursorOn) {
    const cursorX = Math.min(x + m.current.indent + typed + (typed ? 1 : 0), m.left + DESK_SCREEN.w - 2);
    g.fillStyle(0xffffff, 1);
    g.fillRect(cursorX, rows[2] - 1, 1, 3);
  }
}

function monitorCode(scene, m) {
  stopMonitorTimer(m);
  m.lines = [randomCodeLine(), randomCodeLine()];
  m.current = randomCodeLine();
  m.typed = 0;
  m.cursorOn = true;
  let tick = 0;
  m.timer = scene.time.addEvent({
    delay: CODE_TICK_MS,
    loop: true,
    callback: () => {
      tick += 1;
      if (tick % 3 === 0) m.cursorOn = !m.cursorOn;
      m.typed += Phaser.Math.Between(1, 2);
      if (m.typed >= m.current.total + 4) {
        // line done (after a short pause at the end): scroll up, start a new one
        m.lines.push(m.current);
        if (m.lines.length > 2) m.lines.shift();
        m.current = randomCodeLine();
        m.typed = 0;
      }
      renderMonitorCode(m);
    },
  });
  renderMonitorCode(m);
}

function monitorResult(m, kind) {
  stopMonitorTimer(m);
  const g = m.g;
  const l = m.left;
  const t = m.top;
  g.clear();
  g.fillStyle(kind === "success" ? 0x1f7a44 : kind === "waiting" ? 0x1d4f73 : 0x8a2323, 1);
  g.fillRect(l, t, DESK_SCREEN.w, DESK_SCREEN.h);
  g.fillStyle(0xffffff, 1);
  if (kind === "waiting") {
    // pause sign: the work is on hold until the person answers
    g.fillRect(l + 6, t + 2, 1, 4);
    g.fillRect(l + 9, t + 2, 1, 4);
  } else if (kind === "success") {
    // check mark
    for (const [px, py] of [[5, 4], [6, 5], [7, 6], [8, 5], [9, 4], [10, 3], [11, 2]]) {
      g.fillRect(l + px, t + py, 1, 1);
    }
  } else {
    // exclamation mark
    g.fillRect(l + 7, t + 1, 2, 4);
    g.fillRect(l + 7, t + 6, 2, 1);
  }
}

const CONFETTI_COLORS = [0x2ecc71, 0xf1c40f, 0x3498db, 0xe74c3c, 0x9b59b6];

// "success": confetti pops up over the robot and drifts down.
function spawnConfetti(scene, x, y) {
  for (let i = 0; i < 18; i++) {
    const color = CONFETTI_COLORS[i % CONFETTI_COLORS.length];
    const piece = scene.add.rectangle(x, y - 8, 2, 3, color).setDepth(LABEL_DEPTH - 1);
    const peakX = x + Phaser.Math.Between(-18, 18);
    const peakY = y - Phaser.Math.Between(18, 32);
    scene.tweens.add({
      targets: piece,
      x: peakX,
      y: peakY,
      duration: 280,
      ease: "Cubic.easeOut",
      onComplete: () =>
        scene.tweens.add({
          targets: piece,
          x: peakX + Phaser.Math.Between(-6, 6),
          y: peakY + Phaser.Math.Between(26, 40),
          angle: Phaser.Math.Between(-180, 180),
          alpha: 0,
          duration: 900,
          ease: "Sine.easeIn",
          onComplete: () => piece.destroy(),
        }),
    });
  }
}

// "error": a few sparks fly off and puffs of smoke rise from the head.
// ---- Poking a robot (just for fun) ---------------------------------------
//
// Each click on a robot is a poke, and it gets more annoyed the more you
// insist: a startled hop, then shaking, then a red face with steam, and
// finally it runs off and sulks. Purely visual and local to this screen:
// status, ring and monitor keep showing what the robot is really doing.

const POKE_RESET_MS = 2000; // stop poking this long and it calms down
const POKE_SULK_MS = 4500;

function pokeRobot(scene, s, from) {
  if (!s) return;
  // sons.js; the TV screen is always silent
  const som = (nome) => {
    if (!tvMode && typeof tocarSom === "function") tocarSom(nome);
  };
  const now = scene.time.now;
  if (now < (s.sulkUntil || 0)) {
    // still sulking: just a huff
    som("hmpf");
    showPokeBubble(scene, s, "😤", 900);
    hopRobot(scene, s, 2);
    return;
  }
  s.pokes = now - (s.lastPokeAt || 0) > POKE_RESET_MS ? 1 : (s.pokes || 0) + 1;
  s.lastPokeAt = now;
  const n = s.pokes;

  if (n === 1) {
    som("susto");
    hopRobot(scene, s, 6);
    showPokeBubble(scene, s, "❗", 900);
  } else if (n <= 3) {
    som("bzzt");
    hopRobot(scene, s, 3);
    shakeRobot(scene, s, 6, 2);
    showPokeBubble(scene, s, "💢", 1000);
  } else if (n <= 5) {
    som("brava");
    shakeRobot(scene, s, 10, 4);
    flushRobot(scene, s);
    spawnSteam(scene, s);
    showPokeBubble(scene, s, "💢", 1200);
  } else {
    s.pokes = 0;
    flushRobot(scene, s);
    spawnSteam(scene, s);
    showPokeBubble(scene, s, "😤", 2600);
    s.sulkUntil = now + POKE_SULK_MS;
    // a robot walking around runs off; one working at its desk stays put
    if (s.mode === "wander") {
      som("foge");
      endVisit(s);
      s.fleeFrom = { x: from.x, y: from.y };
      s.pausedUntil = null;
      s.path = [];
      s.replan = "flee";
    } else {
      som("hmpf");
    }
  }
}

function showPokeBubble(scene, s, emoji, ms) {
  s.pokeBubble.setText(emoji).setVisible(true);
  s.pokeBubbleTimer?.remove();
  s.pokeBubbleTimer = scene.time.delayedCall(ms, () => s.pokeBubble.setVisible(false));
}

// small jump, drawn through the sprite's origin (see update()) so it never
// fights the walking movement
function hopRobot(scene, s, height) {
  s.hopTween?.stop();
  s.hopY = 0;
  s.hopTween = scene.tweens.add({
    targets: s,
    hopY: height,
    duration: 110,
    yoyo: true,
    ease: "Quad.easeOut",
    onComplete: () => (s.hopY = 0),
  });
}

function shakeRobot(scene, s, degrees, repeat) {
  s.shakeTween?.stop();
  s.shakeTween = scene.tweens.add({
    targets: s.sprite,
    angle: { from: -degrees, to: degrees },
    duration: 60,
    yoyo: true,
    repeat,
    onComplete: () => s.sprite.setAngle(0),
    onStop: () => s.sprite.setAngle(0),
  });
}

// red in the face for a moment
function flushRobot(scene, s) {
  s.sprite.setTint(0xff8a8a);
  s.flushTimer?.remove();
  s.flushTimer = scene.time.delayedCall(700, () => s.sprite.clearTint());
}

// puffs of steam out of the antennae
function spawnSteam(scene, s) {
  for (const side of [-1, 1]) {
    for (let i = 0; i < 3; i++) {
      const puff = scene.add
        .circle(s.sprite.x + side * 6, s.sprite.y - 12, 1.5, 0xf2f4f7, 0.85)
        .setDepth(LABEL_DEPTH - 1);
      scene.tweens.add({
        targets: puff,
        x: puff.x + side * Phaser.Math.Between(3, 7),
        y: puff.y - Phaser.Math.Between(8, 14),
        scale: 2,
        alpha: 0,
        delay: i * 110,
        duration: 600,
        ease: "Sine.easeOut",
        onComplete: () => puff.destroy(),
      });
    }
  }
}

function spawnSmoke(scene, x, y) {
  for (let i = 0; i < 5; i++) {
    const angle = -Math.PI / 2 + Phaser.Math.FloatBetween(-1.2, 1.2);
    const spark = scene.add.rectangle(x, y - 10, 2, 2, 0xffd34d).setDepth(LABEL_DEPTH - 1);
    scene.tweens.add({
      targets: spark,
      x: x + Math.cos(angle) * 14,
      y: y - 10 + Math.sin(angle) * 14,
      alpha: 0,
      duration: 350,
      ease: "Cubic.easeOut",
      onComplete: () => spark.destroy(),
    });
  }
  for (let i = 0; i < 6; i++) {
    const puff = scene.add
      .circle(x + Phaser.Math.Between(-4, 4), y - 12, Phaser.Math.Between(2, 3), 0x6b6f7a, 0.8)
      .setDepth(LABEL_DEPTH - 1);
    scene.tweens.add({
      targets: puff,
      x: puff.x + Phaser.Math.Between(-6, 6),
      y: puff.y - Phaser.Math.Between(14, 22),
      scale: 2.2,
      alpha: 0,
      delay: i * 120,
      duration: 900,
      ease: "Sine.easeOut",
      onComplete: () => puff.destroy(),
    });
  }
}

// The robot's last status when the office is (re)built. A result that came
// before the page opened isn't news: no confetti or smoke replayed on every
// reload. Success just roams; an error keeps its label and red monitor
// (quietly) until the next event; working still goes to its desk.
function estadoInicial(scene, roboId, status) {
  const s = sprites[roboId];
  if (!s) return;
  if (status === "working" || status === "waiting") {
    handleStatusEvent(scene, roboId, status);
    return;
  }
  handleStatusEvent(scene, roboId, status === "abandoned" ? "abandoned" : "idle");
  if (status === "error") {
    s.erroFixo = true;
    monitorResult(s.screen, "error");
  }
}

// Entry point for live websocket events (and the initial working state).
// idle -> robot roams the room; working/success/error -> robot walks to its
// own desk (if not already there) and only then shows the corresponding
// effect. Robots never leave their own sector's room.
function handleStatusEvent(scene, roboId, status, timestamp) {
  const s = sprites[roboId];
  if (!s) return;

  if (timestamp) s.lastTimestamp = timestamp;
  // an error (or an AI run left unfinished) stays labelled until the next event
  s.erroFixo = status === "error";
  s.naoConcluida = status === "abandoned";

  // "abandoned": nothing to celebrate or mourn; the robot just goes back to roaming
  if (status === "idle" || status === "abandoned") {
    s.pendingStatus = "idle";
    s.currentStatus = "idle";
    s.linha = null;
    // "toDesk"/"atDesk" both mean the robot is physically inside its own
    // room right now, so it's safe to redirect it into a new wander leg
    // immediately — start and target both stay inside the room's bounds.
    if (s.mode !== "wander") {
      goIdleAndWander(s);
    }
    return;
  }

  s.pendingStatus = status;
  endVisit(s);

  if (s.mode === "atDesk") {
    applyDeskStatus(scene, s, status);
  } else if (s.mode === "wander") {
    s.mode = "toDesk";
    s.replan = "desk";
    s.linha = "indo para a mesa...";
  }
  // if already toDesk, let the robot finish that leg first — pendingStatus
  // above already captured the update
}

function applyDeskStatus(scene, s, status) {
  s.currentStatus = status;
  s.linha = STATUS_LABELS[status] || status;
  stopPulse(s);
  setStatusVisual(s, status);

  if (status === "working") {
    playAnim(s, "typing");
    startPulse(scene, s);
    s.bubble.setText("⚙️").setVisible(true);
  } else if (status === "waiting") {
    // an AI delivered and waits for the person: stays at the desk, hands off
    // the keyboard, the antenna light blinking slowly
    playAnim(s, "idle");
    monitorResult(s.screen, "waiting");
    s.pulseTween = scene.tweens.add({ targets: s.led, alpha: { from: 1, to: 0.25 }, duration: 900, yoyo: true, repeat: -1 });
    s.bubble.setText("⏳").setVisible(true);
  } else if (status === "success") {
    playAnim(s, "bounce");
    spawnConfetti(scene, s.sprite.x, s.sprite.y);
    monitorResult(s.screen, "success");
    s.bubble.setText("✅").setVisible(true);
    scene.time.delayedCall(1000, () => finishDeskVisit(s, "success"));
  } else if (status === "error") {
    playAnim(s, "idle");
    spawnSmoke(scene, s.sprite.x, s.sprite.y);
    monitorResult(s.screen, "error");
    scene.tweens.add({
      targets: s.sprite,
      angle: { from: -8, to: 8 },
      duration: 80,
      yoyo: true,
      repeat: 4,
      onComplete: () => s.sprite.setAngle(0),
    });
    s.bubble.setText("❗").setVisible(true);
    scene.time.delayedCall(1000, () => finishDeskVisit(s, "error"));
  }
}

// After a transient success/error, send the robot back to wandering — unless
// a newer event has already moved it on (e.g. straight into "working").
function finishDeskVisit(s, expectedStatus) {
  if (s.currentStatus !== expectedStatus) return;
  s.linha = null;
  s.currentStatus = "idle";
  s.pendingStatus = "idle";
  goIdleAndWander(s);
}

// ---- robot labels ----

// "normal": every robot shows its name (faint while idle) and a second line
// only while it does something. "limpo": nothing while idle or busy with the
// furniture (the emoji bubble is enough); name and line only while working
// at the desk or after an error. The mouse over a robot always shows its
// name. Saved per browser (the Mix view's office follows it); ?rotulos=limpo
// forces it.
const MODOS_ROTULOS = [
  { key: "normal", label: "Nomes", icon: "🏷️", titulo: "Nomes dos robôs: todos (clique para o visual limpo)" },
  { key: "limpo", label: "Limpo", icon: "✨", titulo: "Visual limpo: nomes só de quem está trabalhando ou com erro (clique para mostrar todos)" },
];
let modoRotulos = "normal";
try {
  const salvo = localStorage.getItem("colmeia:rotulos");
  if (MODOS_ROTULOS.some((m) => m.key === salvo)) modoRotulos = salvo;
} catch {}
const urlRotulos = new URLSearchParams(location.search).get("rotulos");
if (MODOS_ROTULOS.some((m) => m.key === urlRotulos)) modoRotulos = urlRotulos;

const COR_LINHA = "#e4e7f0";
const COR_LINHA_ERRO = "#ffb4b4";
const COR_LINHA_NAO_CONCLUIDA = "#9aa3b2";
const ALFA_OCIOSO = 0.6; // the idle robots' name tag, so the busy ones stand out
const ALFA_COBERTO = 0.2; // a label behind a more important one

// 0 idle, 1 busy with furniture, 2 walking to the desk or celebrating,
// 3 working at the desk, 4 error
function prioridadeRotulo(s) {
  if (s.erroFixo) return 4;
  if (s.mode === "atDesk" && (s.currentStatus === "working" || s.currentStatus === "waiting")) return 3;
  if (s.mode === "toDesk" || (s.mode === "atDesk" && s.currentStatus === "success")) return 2;
  return s.linha ? 1 : 0;
}

// Shows or hides the robot's name and second line for its current state.
function aplicarRotulo(s) {
  const prioridade = prioridadeRotulo(s);
  const linha = s.erroFixo ? STATUS_LABELS.error : s.linha || (s.naoConcluida ? STATUS_LABELS.abandoned : null);
  const aparece = s.hover || modoRotulos !== "limpo" || prioridade >= 3;
  const mostrarLinha = aparece && !!linha;
  if (s.nameTag.visible !== aparece) s.nameTag.setVisible(aparece);
  if (s.statusText.visible !== mostrarLinha) s.statusText.setVisible(mostrarLinha);
  if (mostrarLinha && s.statusText.text !== linha) s.statusText.setText(linha);
  const cor = s.erroFixo ? COR_LINHA_ERRO : !s.linha && s.naoConcluida ? COR_LINHA_NAO_CONCLUIDA : COR_LINHA;
  if (s.corLinha !== cor) {
    s.corLinha = cor;
    s.statusText.setColor(cor);
  }
  s.rotuloPrioridade = prioridade + (s.hover ? 10 : 0);
  s.rotuloAlfa = prioridade === 0 && !s.hover ? ALFA_OCIOSO : 1;
}

// Where labels touch, the most important robot's stays in front and the
// others fade (error > working > walking/celebrating > furniture > idle;
// the one under the mouse wins).
function arrumarRotulos() {
  const visiveis = [];
  for (const id in sprites) if (sprites[id].nameTag.visible) visiveis.push(sprites[id]);
  visiveis.sort((a, b) => b.rotuloPrioridade - a.rotuloPrioridade || b.sprite.y - a.sprite.y);
  const ocupadas = [];
  visiveis.forEach((s, i) => {
    const caixa = caixaRotulo(s);
    const coberto = ocupadas.some((o) => rectsOverlap(caixa, o));
    s.nameTag.setAlpha(coberto ? ALFA_COBERTO : s.rotuloAlfa);
    s.statusText.setAlpha(coberto ? ALFA_COBERTO : 1);
    const depth = LABEL_DEPTH + (visiveis.length - i) * 0.001;
    s.nameTag.setDepth(depth);
    s.statusText.setDepth(depth);
    ocupadas.push(caixa);
  });
}

function caixaRotulo(s) {
  const nome = s.nameTag;
  const largura = Math.max(nome.displayWidth, s.statusText.visible ? s.statusText.displayWidth : 0);
  const fundo = s.statusText.visible ? s.statusText.y + s.statusText.displayHeight : nome.y + nome.displayHeight;
  return { x0: nome.x - largura / 2, x1: nome.x + largura / 2, y0: nome.y, y1: fundo };
}

function atualizarBotaoRotulos() {
  const btn = document.getElementById("rotulos-modo");
  if (!btn) return;
  const modo = MODOS_ROTULOS.find((m) => m.key === modoRotulos) || MODOS_ROTULOS[0];
  btn.innerHTML = `${modo.icon}<span class="pill-texto"> ${modo.label}</span>`;
  btn.title = modo.titulo;
  btn.setAttribute("aria-label", modo.label);
  btn.setAttribute("aria-pressed", String(modoRotulos === "limpo"));
}

document.getElementById("rotulos-modo")?.addEventListener("click", () => {
  modoRotulos = modoRotulos === "limpo" ? "normal" : "limpo";
  try {
    localStorage.setItem("colmeia:rotulos", modoRotulos);
  } catch {}
  atualizarBotaoRotulos();
});
atualizarBotaoRotulos();
// another tab (or the dashboard around the Mix view) changed it
window.addEventListener("storage", (e) => {
  if (e.key !== "colmeia:rotulos" || !MODOS_ROTULOS.some((m) => m.key === e.newValue) || urlRotulos) return;
  modoRotulos = e.newValue;
  atualizarBotaoRotulos();
});

const STATUS_LABELS = {
  idle: "ocioso",
  working: "trabalhando",
  waiting: "aguardando você",
  success: "sucesso",
  error: "erro",
  abandoned: "não concluída",
};

const HISTORY_SIZE = 10;
let lastHistorySignature = "";

const STATUS_DOT_COLORS = {
  idle: "#a3abb6",
  working: "#e5a82e",
  waiting: "#5dade2",
  success: "#2ecc71",
  error: "#e74c3c",
  abandoned: "#6f7888",
};

function formatTimestamp(ts) {
  if (!ts) return "—";
  const d = new Date(ts);
  if (Number.isNaN(d.getTime())) return ts;
  return d.toLocaleTimeString("pt-BR");
}

let panelWasHidden = true;

function refreshRobotPanel() {
  const panel = document.getElementById("robot-panel");
  if (!panel) return;

  const s = selectedRoboId ? sprites[selectedRoboId] : null;
  // the panel is a column beside the map: showing or hiding it resizes the canvas
  if (panel.classList.toggle("hidden", !s)) {
    if (!panelWasHidden) resizeGameToContainer();
    panelWasHidden = true;
    return;
  }
  if (panelWasHidden) resizeGameToContainer();
  panelWasHidden = false;

  document.getElementById("robot-panel-name").textContent = s.nome;
  setText("robot-panel-id", s.id);
  document.getElementById("robot-panel-setor").textContent = s.setor;
  // an AI run left unfinished roams like idle, but the panel says what happened
  const statusPainel = s.currentStatus === "idle" && s.naoConcluida ? "abandoned" : s.currentStatus;
  document.getElementById("robot-panel-status-text").textContent =
    STATUS_LABELS[statusPainel] || statusPainel;
  document.getElementById("robot-panel-dot").style.background =
    STATUS_DOT_COLORS[statusPainel] || STATUS_DOT_COLORS.idle;
  const lastLogged = eventLog.findLast((e) => e.robo_id === s.id);
  setText("robot-panel-time", formatTimestamp(s.lastTimestamp || lastLogged?.timestamp));

  const recent = eventsInLastHour(s.id);
  const ok = recent.filter((e) => e.status === "success").length;
  const fail = recent.filter((e) => e.status === "error").length;
  setText("robot-panel-rate", ok + fail ? `${Math.round((ok / (ok + fail)) * 100)}% (${ok}/${ok + fail})` : "—");
  mostrarEconomiaNoPainel(s.id);

  // Only rebuild the list when something changed (this runs every 250ms).
  const history = eventLog.filter((e) => e.robo_id === s.id).slice(-HISTORY_SIZE).reverse();
  const signature = `${s.id}|${history.length}|${history[0]?.timestamp ?? ""}`;
  if (signature === lastHistorySignature) return;
  lastHistorySignature = signature;

  const list = document.getElementById("robot-panel-history");
  list.replaceChildren();
  if (!history.length) {
    const li = document.createElement("li");
    li.className = "empty";
    li.textContent = "Nenhum evento ainda";
    list.append(li);
    return;
  }
  for (const e of history) {
    const li = document.createElement("li");
    const what = document.createElement("span");
    const dot = document.createElement("i");
    dot.className = "status-dot";
    dot.style.background = STATUS_DOT_COLORS[e.status] || STATUS_DOT_COLORS.idle;
    what.append(dot, STATUS_LABELS[e.status] || e.status);
    const when = document.createElement("span");
    when.className = "when";
    when.textContent = formatTimestamp(e.timestamp);
    li.append(what, when);
    if (e.mensagem) {
      const msg = document.createElement("div");
      msg.className = "msg";
      msg.textContent = e.mensagem;
      msg.title = e.mensagem;
      li.append(msg);
    }
    list.append(li);
  }
}

document.getElementById("robot-panel-copy")?.addEventListener("click", (e) => {
  if (selectedRoboId) copiarTexto(selectedRoboId, e.currentTarget);
});

document.getElementById("robot-panel-focus")?.addEventListener("click", () => {
  const s = selectedRoboId ? sprites[selectedRoboId] : null;
  if (s && currentScene) currentScene.focusOn(s.sprite.x, s.sprite.y);
});

// ---- A robot's full history (dialog) ----------------------------------------
// The panel above only has the last few events the office loaded; this asks
// the server, filtered by status and period, 50 at a time.

const HIST_PAGINA = 50;
const HIST_STATUS = {
  fins: { status: "success,error,abandoned", vazio: "Nenhuma execução terminada" },
  error: { status: "error", vazio: "Nenhum erro" },
  success: { status: "success", vazio: "Nenhum sucesso" },
  abandoned: { status: "abandoned", vazio: "Nenhuma execução não concluída" },
  todos: { status: "", vazio: "Nenhum evento" },
};
const HIST_PERIODO = { hoje: "hoje", 7: "nos últimos 7 dias", 30: "nos últimos 30 dias", datas: "nessas datas" };
const hist = { robo: null, status: "fins", periodo: "7", eventos: [], mais: false, pedido: 0 };

// YYYY-MM-DD in Brasília (the server reads the days in that time zone)
function diaBrasilia(deslocamentoDias = 0) {
  const hoje = new Intl.DateTimeFormat("en-CA", { timeZone: "America/Sao_Paulo" }).format(new Date());
  const d = new Date(`${hoje}T12:00:00Z`);
  d.setUTCDate(d.getUTCDate() + deslocamentoDias);
  return d.toISOString().slice(0, 10);
}

function intervaloHistorico() {
  if (hist.periodo === "hoje") return { desde: diaBrasilia(), ate: diaBrasilia() };
  if (hist.periodo === "datas") {
    return { desde: document.getElementById("historico-desde").value, ate: document.getElementById("historico-ate").value };
  }
  return { desde: diaBrasilia(1 - Number(hist.periodo)), ate: diaBrasilia() };
}

function quandoHistorico(ts) {
  const d = new Date(ts);
  if (Number.isNaN(d.getTime())) return ts;
  const dia = d.toLocaleDateString("pt-BR", { day: "2-digit", month: "2-digit" });
  return `${dia} ${d.toLocaleTimeString("pt-BR")}`;
}

function marcarBotoesHistorico() {
  for (const b of document.querySelectorAll("[data-hist-status]")) {
    b.setAttribute("aria-pressed", String(b.dataset.histStatus === hist.status));
  }
  for (const b of document.querySelectorAll("[data-hist-periodo]")) {
    b.setAttribute("aria-pressed", String(b.dataset.histPeriodo === hist.periodo));
  }
  document.getElementById("historico-datas").hidden = hist.periodo !== "datas";
}

function linhaHistorico(e) {
  const li = document.createElement("li");
  if (e.status === "error") li.className = "erro";
  const what = document.createElement("span");
  const dot = document.createElement("i");
  dot.className = "status-dot";
  dot.style.background = STATUS_DOT_COLORS[e.status] || STATUS_DOT_COLORS.idle;
  const rotulo = STATUS_LABELS[e.status] || e.status;
  what.append(dot, rotulo.charAt(0).toUpperCase() + rotulo.slice(1));
  if (e.quantidade) what.append(` · ${e.quantidade.toLocaleString("pt-BR")} ${e.quantidade === 1 ? "item" : "itens"}`);
  const when = document.createElement("span");
  when.className = "quando";
  when.textContent = quandoHistorico(e.timestamp);
  li.append(what, when);
  if (e.mensagem) {
    const msg = document.createElement("div");
    msg.className = "msg";
    msg.textContent = e.mensagem;
    li.append(msg);
  }
  return li;
}

function mostrarHistorico(texto) {
  const lista = document.getElementById("historico-lista");
  lista.replaceChildren();
  if (texto) {
    const li = document.createElement("li");
    li.className = "carregando";
    li.textContent = texto;
    lista.append(li);
  } else if (!hist.eventos.length) {
    const li = document.createElement("li");
    li.className = "vazio";
    const periodo = hist.periodo === "hoje" ? "hoje" : HIST_PERIODO[hist.periodo];
    li.textContent = `${HIST_STATUS[hist.status].vazio} ${periodo}.`;
    lista.append(li);
  } else {
    lista.append(...hist.eventos.map(linhaHistorico));
  }
  document.getElementById("historico-mais").hidden = !hist.mais;
}

async function carregarHistorico(continuar = false) {
  const { desde, ate } = intervaloHistorico();
  const pedido = ++hist.pedido; // a newer filter wins over a slow older answer
  if (!continuar) {
    hist.eventos = [];
    hist.mais = false;
  }
  if (hist.periodo === "datas" && (!desde || !ate || desde > ate)) {
    mostrarHistorico(!desde || !ate ? "Escolha as duas datas." : "A data inicial é depois da final.");
    return;
  }
  if (!continuar) mostrarHistorico("Carregando...");
  const params = new URLSearchParams({ robo_id: hist.robo, limite: String(HIST_PAGINA + 1), desde, ate });
  if (HIST_STATUS[hist.status].status) params.set("status", HIST_STATUS[hist.status].status);
  if (continuar && hist.eventos.length) params.set("antes_de", String(hist.eventos.at(-1).id));
  const botao = document.getElementById("historico-mais");
  botao.disabled = true;
  try {
    const res = await apiFetch(`${API_URL}/eventos?${params}`);
    if (pedido !== hist.pedido) return;
    if (!res.ok) throw new Error();
    const novos = (await res.json()).reverse(); // newest first
    hist.mais = novos.length > HIST_PAGINA;
    hist.eventos = hist.eventos.concat(novos.slice(0, HIST_PAGINA));
    mostrarHistorico();
  } catch {
    if (pedido === hist.pedido) mostrarHistorico("Não foi possível carregar o histórico. Tente de novo.");
  } finally {
    botao.disabled = false;
  }
}

function abrirHistorico() {
  const s = selectedRoboId ? sprites[selectedRoboId] : null;
  const dialogo = document.getElementById("historico");
  if (!s || !dialogo) return;
  hist.robo = s.id;
  document.getElementById("historico-titulo").textContent = `Histórico · ${s.nome}`;
  const dias = me?.cliente?.retencao_dias;
  document.getElementById("historico-nota").textContent = dias
    ? `Os eventos ficam guardados por ${dias} ${dias === 1 ? "dia" : "dias"}.`
    : "";
  const desde = document.getElementById("historico-desde");
  const ate = document.getElementById("historico-ate");
  ate.max = desde.max = diaBrasilia();
  if (dias) desde.min = ate.min = diaBrasilia(1 - dias);
  if (!desde.value) desde.value = diaBrasilia(-6);
  if (!ate.value) ate.value = diaBrasilia();
  marcarBotoesHistorico();
  dialogo.showModal();
  carregarHistorico();
}

document.getElementById("robot-panel-historico")?.addEventListener("click", abrirHistorico);
document.getElementById("historico-fechar")?.addEventListener("click", () => document.getElementById("historico").close());
document.getElementById("historico")?.addEventListener("click", (e) => {
  if (e.target === e.currentTarget) e.currentTarget.close(); // a click on the backdrop
});
for (const b of document.querySelectorAll("[data-hist-status]")) {
  b.addEventListener("click", () => {
    hist.status = b.dataset.histStatus;
    marcarBotoesHistorico();
    carregarHistorico();
  });
}
for (const b of document.querySelectorAll("[data-hist-periodo]")) {
  b.addEventListener("click", () => {
    hist.periodo = b.dataset.histPeriodo;
    marcarBotoesHistorico();
    carregarHistorico();
  });
}
for (const id of ["historico-desde", "historico-ate"]) {
  document.getElementById(id)?.addEventListener("change", () => carregarHistorico());
}
document.getElementById("historico-mais")?.addEventListener("click", () => carregarHistorico(true));

const panelCloseBtn = document.getElementById("robot-panel-close");
if (panelCloseBtn) {
  panelCloseBtn.addEventListener("click", () => {
    selectedRoboId = null;
    refreshRobotPanel();
  });
}

// --- Cadastro panel: register/remove sectors and robots via the backend.
// The visual update itself doesn't happen here — it arrives via the
// websocket's "cadastro" broadcast, which every connected client (including
// this one) receives and reacts to the same way.
function setCadastroFeedback(message, isError) {
  const el = document.getElementById("cadastro-feedback");
  if (!el) return;
  el.textContent = message;
  el.className = isError ? "error" : "success";
}

async function refreshSetorSelect() {
  const select = document.getElementById("novo-robo-setor");
  if (!select) return;
  const setoresList = await fetchSetores();
  select.innerHTML = "";
  if (setoresList.length === 0) {
    const opt = document.createElement("option");
    opt.textContent = "cadastre um setor primeiro";
    opt.disabled = true;
    opt.selected = true;
    select.appendChild(opt);
    return;
  }
  for (const setor of setoresList) {
    const opt = document.createElement("option");
    opt.value = setor;
    opt.textContent = setor;
    select.appendChild(opt);
  }
}

async function deleteSetor(nome) {
  try {
    const res = await apiFetch(`${API_URL}/setores/${encodeURIComponent(nome)}`, { method: "DELETE" });
    const data = await res.json();
    if (!res.ok) {
      setCadastroFeedback(data.detail || "Não foi possível excluir o setor.", true);
      return;
    }
    setCadastroFeedback(`Setor "${nome}" excluído.`, false);
    refreshCadastroLists();
  } catch (err) {
    setCadastroFeedback("Falha de conexão com o backend.", true);
  }
}

async function deleteRobo(id, nome) {
  try {
    const res = await apiFetch(`${API_URL}/robos/${encodeURIComponent(id)}`, { method: "DELETE" });
    const data = await res.json();
    if (!res.ok) {
      setCadastroFeedback(data.detail || "Não foi possível excluir o robô.", true);
      return;
    }
    setCadastroFeedback(`Robô "${nome}" excluído.`, false);
    refreshCadastroLists();
  } catch (err) {
    setCadastroFeedback("Falha de conexão com o backend.", true);
  }
}

async function refreshSetorList() {
  const container = document.getElementById("lista-setores");
  if (!container) return;
  const setoresList = await fetchSetores();
  container.innerHTML = "";
  if (setoresList.length === 0) {
    container.innerHTML = '<div class="cadastro-list-empty">nenhum setor ainda</div>';
    return;
  }
  for (const setor of setoresList) {
    const row = document.createElement("div");
    row.className = "cadastro-list-item";
    const name = document.createElement("span");
    name.className = "item-name";
    name.textContent = setor;
    const btn = document.createElement("button");
    btn.textContent = "×";
    btn.title = `Excluir setor "${setor}" (remove os robôs dele também)`;
    btn.addEventListener("click", () => deleteSetor(setor));
    row.appendChild(name);
    row.appendChild(btn);
    container.appendChild(row);
  }
}

async function refreshRoboList() {
  const container = document.getElementById("lista-robos");
  if (!container) return;
  const robosList = await fetchRobots();
  container.innerHTML = "";
  if (robosList.length === 0) {
    container.innerHTML = '<div class="cadastro-list-empty">nenhum robô ainda</div>';
    return;
  }
  for (const robo of robosList) {
    const row = document.createElement("div");
    row.className = "cadastro-list-item";
    const name = document.createElement("span");
    name.className = "item-name";
    name.textContent = robo.nome;
    name.title = `ID: ${robo.id}`;
    const sub = document.createElement("span");
    sub.className = "item-sub";
    sub.textContent = robo.setor;
    const btn = document.createElement("button");
    btn.textContent = "×";
    btn.title = `Excluir robô "${robo.nome}"`;
    btn.addEventListener("click", () => deleteRobo(robo.id, robo.nome));
    row.appendChild(name);
    row.appendChild(sub);
    row.appendChild(btn);
    container.appendChild(row);
  }
}

function refreshCadastroLists() {
  refreshSetorSelect();
  refreshSetorList();
  refreshRoboList();
}

const cadastroToggleTab = document.getElementById("cadastro-toggle-tab");
const cadastroPanel = document.getElementById("cadastro-panel");

// The panel is a normal flex item now (not a floating overlay), so opening
// or closing it changes #game's available width — the Phaser canvas has to
// be resized to match, same as a browser window resize.
function resizeGameToContainer() {
  requestAnimationFrame(() => {
    // ?tv=1 changes the layout before Phaser has finished booting
    if (!game.isBooted) {
      game.events.once("ready", resizeGameToContainer);
      return;
    }
    const size = getGameSize();
    game.scale.resize(size.width, size.height);
  });
}

function openCadastroPanel() {
  cadastroPanel.classList.remove("hidden");
  cadastroToggleTab.classList.add("panel-open");
  cadastroToggleTab.textContent = "‹";
  cadastroToggleTab.setAttribute("aria-label", "Fechar cadastro");
  setCadastroFeedback("", false);
  refreshCadastroLists();
  resizeGameToContainer();
}

function closeCadastroPanel() {
  cadastroPanel.classList.add("hidden");
  cadastroToggleTab.classList.remove("panel-open");
  cadastroToggleTab.textContent = "›";
  cadastroToggleTab.setAttribute("aria-label", "Abrir cadastro");
  resizeGameToContainer();
}

if (cadastroToggleTab && cadastroPanel) {
  cadastroToggleTab.addEventListener("click", () => {
    if (cadastroPanel.classList.contains("hidden")) {
      openCadastroPanel();
    } else {
      closeCadastroPanel();
    }
  });
}

const cadastroCloseBtn = document.getElementById("cadastro-panel-close");
if (cadastroCloseBtn && cadastroPanel) {
  cadastroCloseBtn.addEventListener("click", closeCadastroPanel);
}

// Clicking anywhere outside the panel (and outside the tab that opens it)
// closes it, like a standard dropdown/drawer.
document.addEventListener("pointerdown", (event) => {
  if (cadastroPanel.classList.contains("hidden")) return;
  if (cadastroPanel.contains(event.target) || cadastroToggleTab.contains(event.target)) return;
  closeCadastroPanel();
});

const btnAddSetor = document.getElementById("btn-add-setor");
if (btnAddSetor) {
  btnAddSetor.addEventListener("click", async () => {
    const input = document.getElementById("novo-setor-nome");
    const nome = input.value.trim();
    if (!nome) {
      setCadastroFeedback("Digite um nome para o setor.", true);
      return;
    }
    try {
      const res = await apiFetch(`${API_URL}/setores`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ nome }),
      });
      const data = await res.json();
      if (!res.ok) {
        setCadastroFeedback(data.detail || "Não foi possível cadastrar o setor.", true);
        return;
      }
      input.value = "";
      setCadastroFeedback(`Setor "${data.nome}" cadastrado.`, false);
      refreshCadastroLists();
    } catch (err) {
      setCadastroFeedback("Falha de conexão com o backend.", true);
    }
  });
}

// Shows the ID that will be generated while the name is typed.
let sugestaoTimer = null;
document.getElementById("novo-robo-nome")?.addEventListener("input", (e) => {
  clearTimeout(sugestaoTimer);
  const nome = e.target.value.trim();
  const idInput = document.getElementById("novo-robo-id");
  if (!nome) {
    idInput.placeholder = "gerado a partir do nome";
    return;
  }
  sugestaoTimer = setTimeout(async () => {
    try {
      const { id } = await api(`/robos/sugerir-id?nome=${encodeURIComponent(nome)}`);
      idInput.placeholder = id;
    } catch {}
  }, 250);
});

const btnAddRobo = document.getElementById("btn-add-robo");
if (btnAddRobo) {
  btnAddRobo.addEventListener("click", async () => {
    const nomeInput = document.getElementById("novo-robo-nome");
    const setorSelect = document.getElementById("novo-robo-setor");
    const idInput = document.getElementById("novo-robo-id");
    const nome = nomeInput.value.trim();
    const id = idInput.value.trim();
    const setor = setorSelect.value;
    if (!nome) {
      setCadastroFeedback("Digite um nome para o robô.", true);
      return;
    }
    if (!setor) {
      setCadastroFeedback("Cadastre um setor primeiro.", true);
      return;
    }
    try {
      const res = await apiFetch(`${API_URL}/robos`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(id ? { nome, setor, id } : { nome, setor }),
      });
      const data = await res.json();
      if (!res.ok) {
        setCadastroFeedback(data.detail || "Não foi possível cadastrar o robô.", true);
        return;
      }
      nomeInput.value = "";
      idInput.value = "";
      idInput.placeholder = "gerado a partir do nome";
      setCadastroFeedback(`Robô "${data.nome}" cadastrado em ${data.setor} com o ID ${data.id}.`, false);
      refreshCadastroLists();
    } catch (err) {
      setCadastroFeedback("Falha de conexão com o backend.", true);
    }
  });
}

function getGameSize() {
  const el = document.getElementById("game");
  return {
    width: Math.max(200, el.clientWidth),
    height: Math.max(200, el.clientHeight),
  };
}

function updateZoomLabel(zoom) {
  const el = document.getElementById("zoom-label");
  if (el) el.textContent = `${Math.round(zoom * 100)}%`;
}

function updateLightModeButton() {
  const btn = document.getElementById("light-mode");
  if (!btn) return;
  const mode = LIGHT_MODES.find((m) => m.key === lightMode) || LIGHT_MODES[0];
  btn.innerHTML = `${mode.icon}<span class="pill-texto"> ${mode.label}</span>`;
  btn.title = `Iluminação: ${mode.label} (clique para trocar)`;
  btn.setAttribute("aria-label", `Iluminação: ${mode.label}`);
}

document.getElementById("light-mode")?.addEventListener("click", () => {
  const idx = LIGHT_MODES.findIndex((m) => m.key === lightMode);
  lightMode = LIGHT_MODES[(idx + 1) % LIGHT_MODES.length].key;
  try {
    localStorage.setItem("lightMode", lightMode);
  } catch {}
  updateLightModeButton();
  currentScene?.updateLighting();
});
updateLightModeButton();

document.getElementById("zoom-in")?.addEventListener("click", () => currentScene?.zoomBy(1));
document.getElementById("zoom-out")?.addEventListener("click", () => currentScene?.zoomBy(-1));

const initialSize = getGameSize();
const game = new Phaser.Game({
  type: Phaser.AUTO,
  width: initialSize.width,
  height: initialSize.height,
  parent: "game",
  backgroundColor: "#14151c",
  pixelArt: true,
  scene: OfficeScene,
});

window.addEventListener("resize", () => {
  const size = getGameSize();
  game.scale.resize(size.width, size.height);
});

// ---- TV mode ----------------------------------------------------------
// For a screen on the wall: the header, panels and minimap go away and a
// small corner summary remains. Two views:
//   - "all": the whole building fitted to the screen;
//   - "carousel": one sector at a time, moving on every few seconds.
// The 📺 button enters it in fullscreen. In the URL, ?tv=1 (all sectors) or
// ?tv=carrossel (one by one, &intervalo=<seconds>) enter it on load;
// fullscreen then starts on the first click, since browsers only allow it
// after a user gesture. Esc or the exit button leave it.

const TV_IDLE_MS = 3000; // cursor and controls hide after this long still
const CAROUSEL_TRANSITION_MS = 900;
const CAROUSEL_DEFAULT_S = 15;
const CAROUSEL_MIN_S = 5;
let tvSavedView = null; // camera before entering, restored on exit
let tvIdleTimer = null;
let carouselTimer = null;
let carouselPaused = false;
let carouselSeconds = CAROUSEL_DEFAULT_S;

function enterTvMode({ fullscreen, view }) {
  if (tvMode) return;
  tvMode = true;
  const cam = currentScene?.cameras.main;
  tvSavedView = cam ? { x: cam.scrollX, y: cam.scrollY, zoom: cam.zoom } : null;
  if (cadastroPanel && !cadastroPanel.classList.contains("hidden")) closeCadastroPanel();
  document.body.classList.add("tv-mode");
  sessionReady.then((sessao) => {
    const brand = document.getElementById("tv-brand");
    if (brand) brand.textContent = sessao?.cliente?.nome || "";
  });
  if (fullscreen) requestTvFullscreen();
  markTvActivity();
  setTvView(view || savedTvView(), { animate: false });
  resizeGameToContainer();
  requestAnimationFrame(() => requestAnimationFrame(() => currentScene?.fitToScreen()));
}

function exitTvMode() {
  // a paired TV stays in TV mode
  if (!tvMode || EMBUTIDO || document.body.classList.contains("tela-pareada")) return;
  tvMode = false;
  stopCarousel();
  document.body.classList.remove("tv-mode", "tv-idle", "tv-carousel");
  clearTimeout(tvIdleTimer);
  if (document.fullscreenElement) document.exitFullscreen().catch(() => {});
  setTvUrl(null);
  currentScene?.leaveTvView(tvSavedView);
  resizeGameToContainer();
}

// Switches between the whole building and the sector carousel.
function setTvView(view, { animate = true } = {}) {
  tvView = view === "carousel" ? "carousel" : "all";
  // the embedded carousel never changes this person's own TV choice
  if (!EMBUTIDO) {
    try {
      localStorage.setItem("tvView", tvView);
    } catch {}
  }
  document.body.classList.toggle("tv-carousel", tvView === "carousel");
  for (const btn of document.querySelectorAll("[data-tv-view]")) {
    btn.classList.toggle("active", btn.dataset.tvView === tvView);
  }
  setTvUrl(tvView);
  if (tvView === "carousel") startCarousel();
  else stopCarousel();
  currentScene?.fitToScreen(animate);
}

function savedTvView() {
  try {
    return localStorage.getItem("tvView") === "carousel" ? "carousel" : "all";
  } catch {
    return "all";
  }
}

// Keeps the address in sync, so it can be copied to a TV (or a kiosk shortcut).
function setTvUrl(view) {
  if (EMBUTIDO) return;
  const url = new URL(location.href);
  if (!view) {
    url.searchParams.delete("tv");
    url.searchParams.delete("intervalo");
  } else if (view === "carousel") {
    url.searchParams.set("tv", "carrossel");
    if (carouselSeconds !== CAROUSEL_DEFAULT_S) url.searchParams.set("intervalo", carouselSeconds);
  } else {
    url.searchParams.set("tv", "1");
    url.searchParams.delete("intervalo");
  }
  history.replaceState(null, "", url);
}

// ---- carousel ----

function startCarousel() {
  stopCarousel();
  updatePauseButton();
  if (carouselPaused) return;
  carouselTimer = setInterval(() => moveCarousel(1), carouselSeconds * 1000);
}

function stopCarousel() {
  clearInterval(carouselTimer);
  carouselTimer = null;
}

function moveCarousel(step) {
  const total = currentScene?.roomRects?.length || 0;
  if (!total) return;
  carouselIndex = (((carouselIndex + step) % total) + total) % total;
  currentScene.fitToScreen(true);
}

// manual navigation restarts the countdown, so the sector stays a full turn
function stepCarousel(step) {
  if (!tvMode || tvView !== "carousel") return;
  moveCarousel(step);
  startCarousel();
}

function toggleCarouselPause() {
  if (!tvMode || tvView !== "carousel") return;
  carouselPaused = !carouselPaused;
  startCarousel();
}

function updatePauseButton() {
  const btn = document.getElementById("tv-pause");
  if (!btn) return;
  btn.textContent = carouselPaused ? "▶" : "⏸";
  btn.setAttribute("aria-label", carouselPaused ? "Continuar carrossel" : "Pausar carrossel");
  btn.title = carouselPaused ? "Continuar (espaço)" : "Pausar (espaço)";
}

// "Financeiro · 2/3" in the corner summary, carousel only
function updateTvSector(name, index, total) {
  // the dashboard shows the sector's name and savings beside the office
  if (EMBUTIDO && window.parent !== window) {
    window.parent.postMessage({ tipo: "colmeia:setor", setor: name, indice: index, total }, location.origin);
  }
  const el = document.getElementById("tv-sector");
  if (!el) return;
  el.hidden = !name;
  el.textContent = name ? `${name} · ${index + 1}/${total}` : "";
}

// ---- input ----

function requestTvFullscreen() {
  document.documentElement.requestFullscreen?.().catch(() => {});
}

// any mouse or key activity shows the cursor and controls for a while
function markTvActivity() {
  if (!tvMode) return;
  document.body.classList.remove("tv-idle");
  clearTimeout(tvIdleTimer);
  tvIdleTimer = setTimeout(() => document.body.classList.add("tv-idle"), TV_IDLE_MS);
}

document.getElementById("tv-mode")?.addEventListener("click", () => enterTvMode({ fullscreen: true }));
document.getElementById("tv-exit")?.addEventListener("click", exitTvMode);
document.getElementById("tv-prev")?.addEventListener("click", () => stepCarousel(-1));
document.getElementById("tv-next")?.addEventListener("click", () => stepCarousel(1));
document.getElementById("tv-pause")?.addEventListener("click", toggleCarouselPause);
for (const btn of document.querySelectorAll("[data-tv-view]")) {
  btn.addEventListener("click", () => setTvView(btn.dataset.tvView));
}
document.addEventListener("pointermove", markTvActivity);
document.addEventListener("pointerdown", (e) => {
  markTvActivity();
  const exiting = e.target.closest?.("#tv-exit");
  if (tvMode && !EMBUTIDO && !exiting && !document.fullscreenElement) requestTvFullscreen();
});
document.addEventListener("keydown", (e) => {
  markTvActivity();
  if (!tvMode) return;
  if (e.key === "Escape") exitTvMode();
  else if (e.key === "ArrowRight") stepCarousel(1);
  else if (e.key === "ArrowLeft") stepCarousel(-1);
  else if (e.key === " ") {
    e.preventDefault();
    toggleCarouselPause();
  }
});
// Esc in fullscreen is handled by the browser: it only leaves fullscreen
document.addEventListener("fullscreenchange", () => {
  if (!document.fullscreenElement && tvMode) exitTvMode();
});

// The corner summary mirrors the header's counters and connection status.
function mirrorText(fromId, toId) {
  const from = document.getElementById(fromId);
  const to = document.getElementById(toId);
  if (!from || !to) return;
  const copy = () => (to.textContent = from.textContent);
  new MutationObserver(copy).observe(from, { childList: true, characterData: true, subtree: true });
  copy();
}
mirrorText("sum-working", "tv-working");
mirrorText("sum-error", "tv-error");
const connStatus = document.getElementById("conn-status");
if (connStatus) {
  const showConn = () => {
    const el = document.getElementById("tv-conn");
    if (el) el.hidden = connStatus.classList.contains("connected");
  };
  new MutationObserver(showConn).observe(connStatus, { attributes: true, attributeFilter: ["class"] });
  showConn();
}

{
  const params = new URLSearchParams(location.search);
  const intervalo = Number(params.get("intervalo"));
  if (intervalo) carouselSeconds = Math.max(CAROUSEL_MIN_S, Math.round(intervalo));
  const tv = params.get("tv");
  if (EMBUTIDO) {
    document.body.classList.add("embutido");
    if (!intervalo) carouselSeconds = 12;
    enterTvMode({ fullscreen: false, view: "carousel" });
  } else if (tv === "1") enterTvMode({ fullscreen: false, view: "all" });
  else if (tv === "carrossel") enterTvMode({ fullscreen: false, view: "carousel" });
}

// The dashboard's buttons (and hovering over the office) drive the carousel.
if (EMBUTIDO) {
  window.addEventListener("message", (e) => {
    if (e.origin !== location.origin || e.data?.tipo !== "colmeia:carrossel") return;
    const acao = e.data.acao;
    if (acao === "anterior") stepCarousel(-1);
    else if (acao === "proximo") stepCarousel(1);
    else if (acao === "pausar" || acao === "retomar") {
      carouselPaused = acao === "pausar";
      startCarousel();
    }
  });
}

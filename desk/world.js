/* ======================= THE LIBRARY · THE LIVING HALL =======================
   A click-only 3D library world. You look down from the second-floor level
   onto the hall: Jarvis and the concierge desk at the far end, freestanding
   shelves in the aisles, a gallery of doors and built-in shelves above.
   Click a book and it flies out, opens in your hands, and whisks you to the
   reading area by the fire. Click a gallery door and its room's history
   opens beside the fire. The blackboard door leads to the blackboard room.
   No walking. Only clicking.
   ======================================================================== */
import * as THREE from "three";

/* ------------------------------- helpers ---------------------------------- */
const $ = (s) => document.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

async function getJSON(url) {
  const r = await fetch(url);
  if (!r.ok) throw new Error(`${url} → ${r.status}`);
  return r.json();
}
async function postJSON(url, body) {
  const r = await fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body || {}) });
  const d = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(d.error || `${url} → ${r.status}`);
  return d;
}
function seeded(str) {
  let h = 2166136261;
  for (let i = 0; i < str.length; i++) { h ^= str.charCodeAt(i); h = Math.imul(h, 16777619); }
  return () => { h = Math.imul(h ^ (h >>> 15), 2246822507); h = Math.imul(h ^ (h >>> 13), 3266489909); return ((h ^= h >>> 16) >>> 0) / 4294967295; };
}
const BOOK_COLORS = [0x7a2e2e, 0x2e4a3a, 0x2e3a5a, 0x8a6a2e, 0x5a3a5a, 0x3a5a5a, 0x6b4a2e, 0x4a3a2a, 0x7a5a2e, 0x3a2e4a, 0x8c3b1e, 0x35563b];

/* ------------------------------ tiny tween engine ------------------------- */
const tweens = [];
const easeInOut = (t) => (t < 0.5 ? 2 * t * t : 1 - Math.pow(-2 * t + 2, 2) / 2);
const easeOut = (t) => 1 - Math.pow(1 - t, 3);
function tween(dur, update, onDone, ease = easeInOut) {
  tweens.push({ t0: performance.now(), dur, update, onDone, ease });
}
function runTweens(now) {
  for (let i = tweens.length - 1; i >= 0; i--) {
    const tw = tweens[i];
    const t = Math.min(1, (now - tw.t0) / tw.dur);
    tw.update(tw.ease(t), t);
    if (t >= 1) { tweens.splice(i, 1); tw.onDone && tw.onDone(); }
  }
}

/* --------------------------------- audio ---------------------------------- */
const AudioFX = {
  ctx: null, fireGain: null, fireSrc: null, popTimer: 0,
  ensure() {
    if (this.ctx) return this.ctx;
    const AC = window.AudioContext || window.webkitAudioContext;
    if (!AC) return null;
    this.ctx = new AC();
    return this.ctx;
  },
  noiseBuffer(ctx, seconds = 2) {
    const buf = ctx.createBuffer(1, ctx.sampleRate * seconds, ctx.sampleRate);
    const d = buf.getChannelData(0);
    for (let i = 0; i < d.length; i++) d[i] = Math.random() * 2 - 1;
    return buf;
  },
  startFire() {
    const ctx = this.ensure();
    if (!ctx || this.fireSrc) return;
    ctx.resume && ctx.resume();
    const src = ctx.createBufferSource();
    src.buffer = this.noiseBuffer(ctx, 3);
    src.loop = true;
    const lp = ctx.createBiquadFilter();
    lp.type = "lowpass"; lp.frequency.value = 420;
    const g = ctx.createGain(); g.gain.value = 0.035;
    src.connect(lp).connect(g).connect(ctx.destination);
    src.start();
    this.fireSrc = src; this.fireGain = g;
  },
  stopFire() {
    if (this.fireSrc) { try { this.fireSrc.stop(); } catch {} this.fireSrc = null; this.fireGain = null; }
  },
  pop() {
    const ctx = this.ctx;
    if (!ctx || !this.fireGain) return;
    const t = ctx.currentTime;
    const src = ctx.createBufferSource();
    src.buffer = this.noiseBuffer(ctx, 0.08);
    const bp = ctx.createBiquadFilter();
    bp.type = "bandpass"; bp.frequency.value = 900 + Math.random() * 2500; bp.Q.value = 6;
    const g = ctx.createGain();
    g.gain.setValueAtTime(0.10 + Math.random() * 0.12, t);
    g.gain.exponentialRampToValueAtTime(0.0001, t + 0.05 + Math.random() * 0.06);
    src.connect(bp).connect(g).connect(ctx.destination);
    src.start(t); src.stop(t + 0.15);
  },
  chime() {
    const ctx = this.ensure();
    if (!ctx) return;
    const t = ctx.currentTime;
    [523.25, 659.25, 783.99].forEach((f, i) => {
      const o = ctx.createOscillator(); o.type = "sine"; o.frequency.value = f;
      const g = ctx.createGain();
      g.gain.setValueAtTime(0.0001, t + i * 0.07);
      g.gain.exponentialRampToValueAtTime(0.06, t + i * 0.07 + 0.02);
      g.gain.exponentialRampToValueAtTime(0.0001, t + i * 0.07 + 0.9);
      o.connect(g).connect(ctx.destination);
      o.start(t + i * 0.07); o.stop(t + i * 0.07 + 1);
    });
  },
  page() {
    const ctx = this.ensure();
    if (!ctx) return;
    const t = ctx.currentTime;
    const src = ctx.createBufferSource();
    src.buffer = this.noiseBuffer(ctx, 0.25);
    const hp = ctx.createBiquadFilter(); hp.type = "highpass"; hp.frequency.value = 1200;
    const g = ctx.createGain();
    g.gain.setValueAtTime(0.0001, t);
    g.gain.exponentialRampToValueAtTime(0.08, t + 0.03);
    g.gain.exponentialRampToValueAtTime(0.0001, t + 0.22);
    src.connect(hp).connect(g).connect(ctx.destination);
    src.start(t); src.stop(t + 0.3);
  },
};

/* ------------------------------- three setup ------------------------------ */
const stage = $("#stage");
const renderer = new THREE.WebGLRenderer({ antialias: true, powerPreference: "high-performance" });
renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
renderer.setSize(window.innerWidth, window.innerHeight);
renderer.toneMapping = THREE.ACESFilmicToneMapping;
renderer.toneMappingExposure = 1.55;
stage.appendChild(renderer.domElement);

const scene = new THREE.Scene();
scene.background = new THREE.Color(0x0b0704);
scene.fog = new THREE.FogExp2(0x2a1a0a, 0.012);

const camera = new THREE.PerspectiveCamera(58, window.innerWidth / window.innerHeight, 0.1, 200);
const CAM_BASE = new THREE.Vector3(0, 7.6, 27.5);
const CAM_LOOK = new THREE.Vector3(0, 2.2, -8);
camera.position.copy(CAM_BASE);
camera.lookAt(CAM_LOOK);

/* ------------------------------- lights ----------------------------------- */
scene.add(new THREE.AmbientLight(0x8a6a42, 2.1));
scene.add(new THREE.HemisphereLight(0xd9a86a, 0x3a2410, 1.5));

function candle(x, y, z, color = 0xffb45e, intensity = 22, dist = 26) {
  const l = new THREE.PointLight(color, intensity, dist, 1.8);
  l.position.set(x, y, z);
  scene.add(l);
  return l;
}

/* ---------------------------- procedural textures ------------------------- */
function woodTexture(hex = "#5a3c22", dark = "#2e1d0e", plankW = 32) {
  const c = document.createElement("canvas");
  c.width = c.height = 256;
  const g = c.getContext("2d");
  g.fillStyle = hex; g.fillRect(0, 0, 256, 256);
  const rnd = seeded(hex + dark);
  for (let x = 0; x < 256; x += plankW) {
    g.fillStyle = `rgba(0,0,0,${0.12 + rnd() * 0.22})`;
    g.fillRect(x, 0, 2, 256);
    for (let i = 0; i < 30; i++) {
      g.fillStyle = rnd() > 0.5 ? `rgba(255,220,170,${rnd() * 0.05})` : `rgba(0,0,0,${rnd() * 0.10})`;
      g.fillRect(x + 3 + rnd() * (plankW - 6), rnd() * 256, 1.5, 20 + rnd() * 90);
    }
  }
  const grd = g.createLinearGradient(0, 0, 0, 256);
  grd.addColorStop(0, "rgba(0,0,0,0.12)"); grd.addColorStop(1, dark + "88");
  g.fillStyle = grd; g.fillRect(0, 0, 256, 256);
  const t = new THREE.CanvasTexture(c);
  t.wrapS = t.wrapT = THREE.RepeatWrapping;
  t.colorSpace = THREE.SRGBColorSpace;
  return t;
}
function labelTexture(text, { bg = "#241a10", fg = "#e9dcbc", border = "#c9a24d", w = 512, h = 128, font = "600 52px Cinzel, Georgia, serif" } = {}) {
  const c = document.createElement("canvas");
  c.width = w; c.height = h;
  const g = c.getContext("2d");
  g.fillStyle = bg; g.fillRect(0, 0, w, h);
  g.strokeStyle = border; g.lineWidth = 6; g.strokeRect(8, 8, w - 16, h - 16);
  g.fillStyle = fg; g.font = font; g.textAlign = "center"; g.textBaseline = "middle";
  g.fillText(text, w / 2, h / 2 + 2, w - 40);
  const t = new THREE.CanvasTexture(c);
  t.colorSpace = THREE.SRGBColorSpace;
  return t;
}
function chalkboardTexture(lines) {
  const c = document.createElement("canvas");
  c.width = 1024; c.height = 512;
  const g = c.getContext("2d");
  g.fillStyle = "#1c2f24"; g.fillRect(0, 0, 1024, 512);
  const rnd = seeded("chalk");
  for (let i = 0; i < 400; i++) {
    g.fillStyle = `rgba(220,230,220,${rnd() * 0.04})`;
    g.fillRect(rnd() * 1024, rnd() * 512, rnd() * 30, 1);
  }
  g.fillStyle = "#dfe8dd"; g.font = "italic 40px 'IM Fell English', Georgia, serif";
  lines.forEach((ln, i) => g.fillText(ln, 60, 100 + i * 62, 900));
  const t = new THREE.CanvasTexture(c);
  t.colorSpace = THREE.SRGBColorSpace;
  return t;
}

/* ------------------------------- materials -------------------------------- */
const floorTex = woodTexture("#4a3018", "#241505", 42); floorTex.repeat.set(6, 16);
const wallTex = woodTexture("#4e3520", "#281a0c", 64); wallTex.repeat.set(8, 3);
const shelfTex = woodTexture("#5a3c22", "#2e1d0e", 24);
const matFloor = new THREE.MeshStandardMaterial({ map: floorTex, roughness: 0.75, metalness: 0.08 });
const matWall = new THREE.MeshStandardMaterial({ map: wallTex, color: 0xcfa878, roughness: 0.9 });
const matShelfWood = new THREE.MeshStandardMaterial({ map: shelfTex, color: 0xd9b080, roughness: 0.85 });
const matDarkWood = new THREE.MeshStandardMaterial({ color: 0x6a4a2c, roughness: 0.9 });
const matBrass = new THREE.MeshStandardMaterial({ color: 0xc9a24d, roughness: 0.35, metalness: 0.8 });
const matGlow = (color, i = 1) => new THREE.MeshStandardMaterial({ color, emissive: color, emissiveIntensity: i, roughness: 0.4 });

function box(w, h, d, mat, x, y, z, parent = scene) {
  const m = new THREE.Mesh(new THREE.BoxGeometry(w, h, d), mat);
  m.position.set(x, y, z);
  parent.add(m);
  return m;
}

/* ------------------------------ interactables ------------------------------ */
const interactables = [];
function markInteract(mesh, data, tip) {
  mesh.userData.interact = data;
  mesh.userData.tip = tip;
  interactables.push(mesh);
  return mesh;
}

/* -------------------------------- the hall -------------------------------- */
const HALL_W = 17, HALL_L = 64, GALLERY_Y = 4.6;

// floor
const floor = new THREE.Mesh(new THREE.PlaneGeometry(HALL_W + 6, HALL_L + 10), matFloor);
floor.rotation.x = -Math.PI / 2;
floor.position.z = 0;
scene.add(floor);

// runner carpet down the centre aisle
const carpet = new THREE.Mesh(new THREE.PlaneGeometry(3.4, HALL_L - 8), new THREE.MeshStandardMaterial({ color: 0x7a2a30, roughness: 1 }));
carpet.rotation.x = -Math.PI / 2;
carpet.position.set(0, 0.02, 0);
scene.add(carpet);

// side + end walls
box(1, 14, HALL_L + 10, matWall, -(HALL_W / 2 + 0.5), 7, 0);
box(1, 14, HALL_L + 10, matWall, (HALL_W / 2 + 0.5), 7, 0);
box(HALL_W + 8, 14, 1, matWall, 0, 7, -(HALL_L / 2 + 5));
box(HALL_W + 8, 14, 1, matWall, 0, 7, (HALL_L / 2 + 5));
// ceiling (dark)
const ceil = box(HALL_W + 8, 0.6, HALL_L + 10, matDarkWood, 0, 13.6, 0);

// gallery platforms along both walls
for (const side of [-1, 1]) {
  const gx = side * (HALL_W / 2 - 1.6);
  box(3.4, 0.5, HALL_L - 6, matShelfWood, gx, GALLERY_Y - 0.25, 0);
  // railing
  const rail = box(0.12, 0.12, HALL_L - 6, matBrass, gx - side * 1.6, GALLERY_Y + 1.0, 0);
  for (let z = -(HALL_L / 2 - 6); z <= HALL_L / 2 - 6; z += 2.2) {
    box(0.08, 1.0, 0.08, matDarkWood, gx - side * 1.6, GALLERY_Y + 0.5, z);
  }
  // columns under the gallery
  for (let z = -(HALL_L / 2 - 8); z <= HALL_L / 2 - 8; z += 6) {
    box(0.55, GALLERY_Y, 0.55, matDarkWood, gx - side * 1.55, GALLERY_Y / 2, z);
  }
}

// chandeliers
const chandelierLights = [];
for (const z of [-16, 0, 16]) {
  const grp = new THREE.Group();
  grp.position.set(0, 10.5, z);
  const ring = new THREE.Mesh(new THREE.TorusGeometry(1.3, 0.09, 10, 40), matBrass);
  ring.rotation.x = Math.PI / 2;
  grp.add(ring);
  for (let i = 0; i < 8; i++) {
    const a = (i / 8) * Math.PI * 2;
    const flame = new THREE.Mesh(new THREE.SphereGeometry(0.13, 8, 8), matGlow(0xffc46e, 2.4));
    flame.position.set(Math.cos(a) * 1.3, 0.22, Math.sin(a) * 1.3);
    grp.add(flame);
  }
  box(0.06, 3.2, 0.06, matDarkWood, 0, 1.8, 0, grp);
  scene.add(grp);
  chandelierLights.push(candle(0, 9.6, z, 0xffb45e, 60, 44));
}

/* --------------------------- freestanding shelves -------------------------- */
// Five double-faced shelf units down the aisles. The first two are live.
function makeShelfUnit(x, z, opts = {}) {
  const grp = new THREE.Group();
  grp.position.set(x, 0, z);
  const W = 3.6, H = 3.4, D = 0.7;
  // frame
  box(W, 0.18, D, matShelfWood, 0, 0.09, 0, grp);            // base
  box(W, 0.18, D, matShelfWood, 0, H, 0, grp);               // top
  box(W, H, 0.1, matShelfWood, 0, H / 2, 0, grp);            // spine divider
  for (const sx of [-1, 1]) box(0.16, H, D, matShelfWood, sx * (W / 2 - 0.08), H / 2, 0, grp);
  const shelvesY = [0.75, 1.55, 2.35];
  for (const y of shelvesY) box(W - 0.3, 0.1, D, matShelfWood, 0, y, 0, grp);
  // decorative + live books on both faces
  const rnd = seeded(`unit${x}${z}`);
  const rows = [0.84, 1.64, 2.44];
  rows.forEach((y, ri) => {
    for (const face of [-1, 1]) {
      let bx = -(W / 2) + 0.25;
      while (bx < W / 2 - 0.3) {
        const bw = 0.09 + rnd() * 0.09;
        const bh = 0.42 + rnd() * 0.22;
        const color = BOOK_COLORS[Math.floor(rnd() * BOOK_COLORS.length)];
        const bm = new THREE.MeshStandardMaterial({ color, roughness: 0.7 });
        const bk = box(bw, bh, D * 0.62, bm, bx + bw / 2, y + bh / 2 - 0.02, face * D * 0.24, grp);
        bk.rotation.z = (rnd() - 0.5) * 0.05;
        if (opts.live) {
          markInteract(bk, { kind: "book", shelfId: opts.shelfId }, opts.name || "Open the shelf");
        }
        bx += bw + 0.012 + (rnd() < 0.12 ? 0.12 : 0);
      }
    }
  });
  // label plate on top, facing the camera side (+z)
  if (opts.name) {
    const plate = new THREE.Mesh(
      new THREE.PlaneGeometry(2.6, 0.62),
      new THREE.MeshBasicMaterial({ map: labelTexture(opts.name.toUpperCase()), transparent: false })
    );
    plate.position.set(0, H + 0.42, D / 2 + 0.02);
    grp.add(plate);
    const post = box(0.08, 0.4, 0.08, matBrass, 0, H + 0.2, D / 2 - 0.05, grp);
    if (opts.onShelf) markInteract(plate, { kind: "shelf", shelfId: opts.shelfId }, `Browse the ${opts.name}`);
  }
  scene.add(grp);
  return grp;
}

// First two units are the functional ones (memories + logs), nearest the door you came in from.
makeShelfUnit(-4.2, 15, { live: true, onShelf: true, shelfId: "day-books", name: "Memories" });
makeShelfUnit(4.2, 15, { live: true, onShelf: true, shelfId: "traces", name: "Logs" });
makeShelfUnit(-4.2, 8);
makeShelfUnit(4.2, 8);
makeShelfUnit(-4.2, 1);
makeShelfUnit(4.2, 1);

/* ------------------------- gallery: doors + built-ins ---------------------- */
const DOOR_ROOMS = [ // z positions alternate walls; each door = one shelf/room
  { side: -1, z: -20, shelfId: "day-books", label: "Day Books" },
  { side: 1, z: -20, shelfId: "dossiers", label: "Dossiers" },
  { side: -1, z: -10, shelfId: "conversations", label: "Conversations" },
  { side: 1, z: -10, shelfId: "mailroom", label: "Mailroom" },
  { side: -1, z: 0, shelfId: "projects", label: "Projects" },
  { side: 1, z: 0, shelfId: "study", label: "The Study" },
  { side: -1, z: 10, shelfId: "ledger", label: "The Ledger" },
  { side: 1, z: 10, shelfId: "librarian", label: "Librarian's Shelf" },
];

function makeDoor(side, z, label, kind = "door", shelfId = null) {
  const x = side * (HALL_W / 2 - 0.1);
  const rotY = side < 0 ? Math.PI / 2 : -Math.PI / 2;
  const grp = new THREE.Group();
  grp.position.set(x, GALLERY_Y, z);
  grp.rotation.y = rotY;
  // frame
  box(2.6, 3.6, 0.3, matDarkWood, 0, 1.8, -0.05, grp);
  // door slab
  const doorMat = new THREE.MeshStandardMaterial({ map: woodTexture("#6a4526", "#33200e", 30), roughness: 0.7 });
  const door = box(2.0, 3.1, 0.16, doorMat, 0, 1.55, 0.12, grp);
  // brass handle + glow seam
  const knob = new THREE.Mesh(new THREE.SphereGeometry(0.09, 10, 10), matBrass);
  knob.position.set(0.72, 1.5, 0.24);
  grp.add(knob);
  const seam = box(2.05, 3.15, 0.02, matGlow(0xd97b3f, 0.7), 0, 1.55, 0.05, grp);
  seam.material.transparent = true; seam.material.opacity = 0.0;
  // plaque
  const plate = new THREE.Mesh(
    new THREE.PlaneGeometry(1.9, 0.44),
    new THREE.MeshBasicMaterial({ map: labelTexture(label.toUpperCase(), { w: 512, h: 110, font: "600 44px Cinzel, Georgia, serif" }) })
  );
  plate.position.set(0, 3.6, 0.16);
  grp.add(plate);
  scene.add(grp);
  const data = kind === "blackboard" ? { kind: "blackboard" } : { kind: "door", shelfId, label };
  markInteract(door, data, kind === "blackboard" ? "The blackboard room" : `Open the ${label} room`);
  markInteract(plate, data, kind === "blackboard" ? "The blackboard room" : `Open the ${label} room`);
  return { grp, door, seam };
}

DOOR_ROOMS.forEach((r) => makeDoor(r.side, r.z, r.label, "door", r.shelfId));
// the blackboard room door, near the concierge end
const bbDoor = makeDoor(1, -27, "Blackboard Room", "blackboard");

// built-in shelf cases beside the gallery doors (cosmetic; the door is the way in)
function makeBuiltIn(side, z) {
  const x = side * (HALL_W / 2 - 0.25);
  const grp = new THREE.Group();
  grp.position.set(x, GALLERY_Y, z);
  grp.rotation.y = side < 0 ? Math.PI / 2 : -Math.PI / 2;
  box(2.4, 3.4, 0.5, matShelfWood, 0, 1.7, 0, grp);
  const rnd = seeded(`bi${side}${z}`);
  for (const y of [0.5, 1.3, 2.1, 2.9]) {
    let bx = -1.0;
    while (bx < 0.95) {
      const bw = 0.1 + rnd() * 0.1, bh = 0.4 + rnd() * 0.2;
      box(bw, bh, 0.3, new THREE.MeshStandardMaterial({ color: BOOK_COLORS[Math.floor(rnd() * BOOK_COLORS.length)], roughness: 0.75 }), bx + bw / 2, y + bh / 2 - 0.08, 0.2, grp);
      bx += bw + 0.02;
    }
  }
  scene.add(grp);
}
for (const side of [-1, 1]) {
  for (const z of [-24.5, -15, -5, 5, 15, 24]) makeBuiltIn(side, z);
}

/* --------------------------- the concierge desk ---------------------------- */
const deskGrp = new THREE.Group();
deskGrp.position.set(0, 0, -26);
// big wooden counter
const deskBody = box(5.4, 1.25, 1.7, matShelfWood, 0, 0.62, 0, deskGrp);
box(5.7, 0.14, 2.0, matDarkWood, 0, 1.3, 0, deskGrp);
// brass lamp
const lampBase = new THREE.Mesh(new THREE.CylinderGeometry(0.09, 0.14, 0.5, 10), matBrass);
lampBase.position.set(2.2, 1.6, 0);
deskGrp.add(lampBase);
const lampShade = new THREE.Mesh(new THREE.SphereGeometry(0.2, 12, 10, 0, Math.PI * 2, 0, Math.PI / 2), matGlow(0xffd9a0, 1.6));
lampShade.position.set(2.2, 1.9, 0);
deskGrp.add(lampShade);
candle(2.2, 2.2, -26, 0xffcf8e, 20, 18);
// warm wash over the concierge end and the hall
candle(0, 6, -14, 0xffb45e, 40, 40);
candle(0, 6, 8, 0xffb45e, 36, 40);
// Jarvis: a warm hovering spirit-orb with slow orbiting ring
const jarvisGrp = new THREE.Group();
jarvisGrp.position.set(0, 2.4, -0.4);
const orb = new THREE.Mesh(new THREE.SphereGeometry(0.42, 24, 24), matGlow(0x9ecfff, 1.6));
jarvisGrp.add(orb);
const halo = new THREE.Mesh(new THREE.TorusGeometry(0.75, 0.035, 10, 48), matGlow(0xc9a24d, 1.2));
halo.rotation.x = Math.PI / 2.6;
jarvisGrp.add(halo);
const halo2 = new THREE.Mesh(new THREE.TorusGeometry(0.95, 0.02, 10, 48), matGlow(0x9ecfff, 0.8));
halo2.rotation.x = Math.PI / 1.8;
jarvisGrp.add(halo2);
deskGrp.add(jarvisGrp);
candle(0, 3.2, -26.4, 0x9ecfff, 8, 14);
// the desk itself is clickable
markInteract(deskBody, { kind: "jarvis" }, "Speak with Jarvis at the concierge desk");
markInteract(orb, { kind: "jarvis" }, "Jarvis is listening");
scene.add(deskGrp);

// banner over the desk
const banner = new THREE.Mesh(
  new THREE.PlaneGeometry(6.5, 1.4),
  new THREE.MeshBasicMaterial({ map: labelTexture("THE LIBRARY", { w: 1024, h: 220, font: "600 120px Cinzel, Georgia, serif", bg: "#2a1608" }) })
);
banner.position.set(0, 8.2, -31.4);
scene.add(banner);

/* ------------------------------ the blackboard ----------------------------- */
const bbTexPlaceholder = chalkboardTexture([
  "The house keeps its books.",
  "Ask at the desk for anything.",
  "— the Librarian",
]);
const bbBoardMesh = new THREE.Mesh(
  new THREE.PlaneGeometry(4.6, 2.4),
  new THREE.MeshStandardMaterial({ map: bbTexPlaceholder, roughness: 0.95 })
);
bbBoardMesh.position.set(-(HALL_W / 2 - 0.4), 2.4, -24);
bbBoardMesh.rotation.y = Math.PI / 2;
scene.add(bbBoardMesh);
box(4.9, 2.7, 0.12, matDarkWood, -(HALL_W / 2 - 0.32), 2.4, -24).rotation.y = Math.PI / 2;
markInteract(bbBoardMesh, { kind: "blackboard" }, "The blackboard hums faintly — step closer");

/* -------------------------------- dust motes ------------------------------- */
const DUST_N = 380;
const dustGeo = new THREE.BufferGeometry();
const dustPos = new Float32Array(DUST_N * 3);
const dustRnd = seeded("dust");
for (let i = 0; i < DUST_N; i++) {
  dustPos[i * 3] = (dustRnd() - 0.5) * HALL_W;
  dustPos[i * 3 + 1] = dustRnd() * 11;
  dustPos[i * 3 + 2] = (dustRnd() - 0.5) * HALL_L;
}
dustGeo.setAttribute("position", new THREE.BufferAttribute(dustPos, 3));
const dust = new THREE.Points(dustGeo, new THREE.PointsMaterial({ color: 0xffd9a0, size: 0.05, transparent: true, opacity: 0.5, blending: THREE.AdditiveBlending, depthWrite: false }));
scene.add(dust);

/* ------------------------------ interaction -------------------------------- */
const raycaster = new THREE.Raycaster();
const pointer = new THREE.Vector2();
let hovered = null;
const tooltip = $("#tooltip");

function setPointer(e) {
  pointer.x = (e.clientX / window.innerWidth) * 2 - 1;
  pointer.y = -(e.clientY / window.innerHeight) * 2 + 1;
}

window.addEventListener("pointermove", (e) => {
  setPointer(e);
  parallax.x = pointer.x; parallax.y = pointer.y;
  raycaster.setFromCamera(pointer, camera);
  const hit = raycaster.intersectObjects(interactables, false)[0];
  if (hit && hit.object.userData.interact) {
    if (hovered !== hit.object) {
      if (hovered) unhover(hovered);
      hovered = hit.object;
      hover(hovered);
    }
    tooltip.hidden = false;
    tooltip.textContent = hovered.userData.tip || "";
    tooltip.style.left = e.clientX + "px";
    tooltip.style.top = e.clientY + "px";
    document.body.style.cursor = "pointer";
  } else {
    if (hovered) { unhover(hovered); hovered = null; }
    tooltip.hidden = true;
    document.body.style.cursor = "default";
  }
});

function hover(mesh) {
  mesh.userData._em = mesh.material.emissive ? mesh.material.emissive.getHex() : 0;
  mesh.userData._emi = mesh.material.emissiveIntensity ?? 1;
  if (mesh.material.emissive) {
    mesh.material.emissive.setHex(0xd97b3f);
    mesh.material.emissiveIntensity = Math.max(0.55, mesh.userData._emi);
  }
}
function unhover(mesh) {
  if (mesh.material.emissive && mesh.userData._em !== undefined) {
    mesh.material.emissive.setHex(mesh.userData._em);
    mesh.material.emissiveIntensity = mesh.userData._emi;
  }
}

let busy = false; // true while a transition/flight is playing
window.addEventListener("click", (e) => {
  if (busy || anyOverlayOpen()) return;
  setPointer(e);
  raycaster.setFromCamera(pointer, camera);
  const hit = raycaster.intersectObjects(interactables, false)[0];
  if (!hit) return;
  const data = hit.object.userData.interact;
  AudioFX.ensure();
  if (data.kind === "book") flyBook(hit, data);
  else if (data.kind === "shelf" || data.kind === "door") {
    AudioFX.chime();
    openWithFade(() => openReading(data.shelfId, data.label ? `The ${data.label} room — its history` : null));
  } else if (data.kind === "blackboard") {
    AudioFX.chime();
    openWithFade(openBlackboardRoom);
  } else if (data.kind === "jarvis") {
    AudioFX.page();
    openChat();
  }
});

function anyOverlayOpen() {
  return ["#reading", "#blackboard", "#chat"].some((s) => $(s).classList.contains("on"));
}

/* -------------------------- book-flight transition ------------------------- */
function flyBook(hit, data) {
  busy = true;
  AudioFX.page();
  const start = hit.point.clone();
  // build a little book: two covers + glowing pages
  const grp = new THREE.Group();
  const coverMat = new THREE.MeshStandardMaterial({ color: BOOK_COLORS[Math.floor(Math.random() * BOOK_COLORS.length)], roughness: 0.55 });
  const coverL = new THREE.Mesh(new THREE.BoxGeometry(0.62, 0.85, 0.05), coverMat);
  const coverR = coverL.clone();
  const pageMat = new THREE.MeshStandardMaterial({ color: 0xf2ead2, emissive: 0xffe9b8, emissiveIntensity: 0.9, roughness: 0.8 });
  const pages = new THREE.Mesh(new THREE.BoxGeometry(0.56, 0.78, 0.06), pageMat);
  coverL.position.x = -0.31; coverR.position.x = 0.31;
  grp.add(coverL, coverR, pages);
  grp.position.copy(start);
  grp.scale.setScalar(0.5);
  scene.add(grp);

  // fly to in front of the camera
  const camDir = new THREE.Vector3();
  camera.getWorldDirection(camDir);
  const target = camera.position.clone().add(camDir.multiplyScalar(2.2));
  const from = start.clone();
  tween(900, (t) => {
    grp.position.lerpVectors(from, target, t);
    grp.position.y += Math.sin(t * Math.PI) * 0.8;
    grp.scale.setScalar(0.5 + t * 1.4);
    grp.rotation.y = t * Math.PI * 1.5;
    grp.rotation.z = Math.sin(t * Math.PI) * 0.3;
  }, () => {
    // open the covers
    tween(450, (t) => {
      coverL.rotation.y = t * 2.1;
      coverR.rotation.y = -t * 2.1;
      pages.material.emissiveIntensity = 0.9 + t * 2.2;
    }, () => {
      openWithFade(() => {
        scene.remove(grp);
        busy = false;
        if (data.shelfId) openReading(data.shelfId);
      });
    }, easeOut);
  }, easeOut);
}

function openWithFade(fn) {
  const f = $("#fade");
  f.classList.add("on");
  setTimeout(() => {
    fn();
    setTimeout(() => f.classList.remove("on"), 120);
  }, 480);
}

/* ------------------------------- overlays ---------------------------------- */
function closeOverlays() {
  document.querySelectorAll(".overlay.on").forEach((o) => o.classList.remove("on"));
  AudioFX.stopFire();
  fire.running = false;
}
$("#readingBack").onclick = () => { AudioFX.page(); closeOverlays(); };
$("#bbBack").onclick = () => { AudioFX.page(); closeOverlays(); };
$("#chatClose").onclick = () => { AudioFX.page(); closeOverlays(); };
window.addEventListener("keydown", (e) => { if (e.key === "Escape") closeOverlays(); });

/* ------------------------------ the shelves -------------------------------- */
const state = { shelves: [], shelf: null, shelfPage: 1, shelfPages: 1, shelfQuery: "" };

async function loadShelves() {
  try {
    const d = await getJSON("/api/shelves");
    state.shelves = d.shelves || d || [];
  } catch (e) { console.warn("shelves", e); }
}

function shelfMeta(id) {
  return state.shelves.find((s) => s.id === id) || { id, name: id };
}

async function openReading(shelfId, titleOverride) {
  state.shelf = shelfMeta(shelfId);
  state.shelfPage = 1; state.shelfQuery = "";
  $("#shelfSearch").value = "";
  $("#readingTitle").textContent = titleOverride || state.shelf.name || shelfId;
  $("#readingDesc").textContent = state.shelf.description || "A chair by the fire, a book in your hands. Click an entry to read its source.";
  $("#reading").classList.add("on");
  AudioFX.startFire();
  fire.running = true;
  await loadShelf(shelfId);
}

async function loadShelf(shelfId, query) {
  if (!shelfId) return;
  state.shelf.id = shelfId;
  state.shelfQuery = query ?? state.shelfQuery;
  const list = $("#readingList");
  list.innerHTML = `<div class="book-page"><div class="bp-head"><b>Opening the shelf…</b></div></div>`;
  try {
    let d;
    if (state.shelfQuery) {
      d = await getJSON(`/api/shelves/${shelfId}/search?q=${encodeURIComponent(state.shelfQuery)}&limit=20`);
    } else {
      d = await getJSON(`/api/shelves/${shelfId}/entries?limit=20&page=${state.shelfPage}`);
    }
    const entries = d.entries || d.results || (Array.isArray(d) ? d : []);
    state.shelfPages = d.pages || Math.max(1, Math.ceil((d.total || entries.length) / 20));
    $("#pageInfo").textContent = state.shelfQuery ? `${entries.length} match${entries.length === 1 ? "" : "es"}` : `page ${d.page || state.shelfPage} of ${state.shelfPages}`;
    $("#pagePrev").style.visibility = (!state.shelfQuery && (d.page || 1) > 1) ? "visible" : "hidden";
    $("#pageNext").style.visibility = (!state.shelfQuery && (d.page || 1) < state.shelfPages) ? "visible" : "hidden";
    list.innerHTML = "";
    if (!entries.length) {
      list.innerHTML = `<div class="book-page"><div class="bp-head"><b>The shelf is quiet.</b></div><p class="bp-sum">Nothing filed here yet.</p></div>`;
      return;
    }
    entries.forEach((en) => list.appendChild(bookPage(en, shelfId)));
  } catch (e) {
    list.innerHTML = `<div class="book-page"><div class="bp-head"><b>Could not open the shelf.</b></div><p class="bp-sum">${esc(e.message)}</p></div>`;
  }
}

function bookPage(en, shelfId) {
  const el = document.createElement("div");
  el.className = "book-page";
  const title = en.title || en.subject || en.id || "Untitled";
  const when = [en.day || en.date || "", en.time || ""].filter(Boolean).join(" · ");
  el.innerHTML = `
    <div class="bp-head"><b>${esc(title)}</b><span>${esc(when)}</span></div>
    ${en.summary || en.snippet ? `<p class="bp-sum">${esc(en.summary || en.snippet)}</p>` : ""}
    <div class="bp-tags">
      ${en.kind ? `<span class="bp-tag">${esc(en.kind)}</span>` : ""}
      ${en.status ? `<span class="bp-tag">${esc(en.status)}</span>` : ""}
    </div>
    <div class="bp-body" hidden></div>`;
  el.onclick = async () => {
    AudioFX.page();
    const body = el.querySelector(".bp-body");
    if (!body.hidden) { body.hidden = true; return; }
    body.hidden = false;
    if (body.dataset.loaded) return;
    body.textContent = "Fetching from the stacks…";
    try {
      const src = en.source || {};
      const qs = new URLSearchParams();
      if (src.path) qs.set("path", src.path);
      if (src.line) qs.set("line", src.line);
      const d = await getJSON(`/api/shelves/${shelfId}/source?${qs}`);
      body.textContent = d.content ?? d.text ?? (d.lines ? d.lines.join("\n") : JSON.stringify(d, null, 1));
      body.dataset.loaded = "1";
    } catch (e) { body.textContent = `(source unavailable — ${e.message})`; }
  };
  return el;
}

$("#pagePrev").onclick = () => { AudioFX.page(); state.shelfPage = Math.max(1, state.shelfPage - 1); loadShelf(state.shelf.id); };
$("#pageNext").onclick = () => { AudioFX.page(); state.shelfPage = Math.min(state.shelfPages, state.shelfPage + 1); loadShelf(state.shelf.id); };
$("#shelfSearchBtn").onclick = () => { state.shelfPage = 1; loadShelf(state.shelf.id, $("#shelfSearch").value.trim()); };
$("#shelfSearch").addEventListener("keydown", (e) => { if (e.key === "Enter") $("#shelfSearchBtn").click(); });

/* ---------------------------- the blackboard room --------------------------- */
async function openBlackboardRoom() {
  $("#blackboard").classList.add("on");
  $("#bbTitle").textContent = "The House Blackboard";
  const body = $("#bbBody");
  body.innerHTML = `<span class="bb-line">The chalk is warm. It is writing itself…</span>`;
  AudioFX.startFire();
  fire.running = true;
  let lines = [];
  try {
    const hb = await getJSON("/api/heartbeat");
    const h = hb.heartbeat || hb;
    lines.push(`  the house is ${h.alive ? "awake" : "quiet"} · ${h.status || h.state || "well"}`);
    if (h.note) lines.push(`  note: ${h.note}`);
    const ent = await getJSON("/api/entries");
    const entries = (ent.entries || ent || []).slice(0, 3);
    entries.forEach((en) => lines.push(`  fresh folio: ${en.title || en.id || en}`));
  } catch (e) {
    lines.push("  the board is fogged. (" + e.message + ")");
  }
  body.innerHTML = lines.map((l) => `<span class="bb-line">${esc(l)}</span>`).join("");

  // shelves of history on the side: recent day-book memories
  const hist = $("#bbHistory");
  hist.innerHTML = `<button class="bb-book">Reading the day books…</button>`;
  try {
    const d = await getJSON("/api/shelves/day-books/entries?limit=14&page=1");
    const entries = d.entries || d.results || (Array.isArray(d) ? d : []);
    hist.innerHTML = "";
    if (!entries.length) {
      hist.innerHTML = `<button class="bb-book">The history shelves are bare.</button>`;
    }
    entries.forEach((en) => {
      const b = document.createElement("button");
      b.className = "bb-book";
      const when = [en.day || en.date || "", en.time || ""].filter(Boolean).join(" · ");
      b.innerHTML = `${esc(en.title || en.subject || en.id || "Untitled")}<small>${esc(when)}</small>`;
      b.onclick = () => { AudioFX.chime(); openWithFade(() => openReading("day-books", "Shelves of history")); };
      hist.appendChild(b);
    });
  } catch (e) {
    hist.innerHTML = `<button class="bb-book">(history unavailable — ${esc(e.message)})</button>`;
  }
}

/* ------------------------------- concierge --------------------------------- */
function openChat() {
  $("#chat").classList.add("on");
  const log = $("#chatLog");
  if (!log.dataset.greeted) {
    log.dataset.greeted = "1";
    const m = document.createElement("div");
    m.className = "con-msg jarvis";
    m.textContent = "Good evening. Jarvis at the desk — tell me what you need and the Librarian will fetch it.";
    log.appendChild(m);
  }
  $("#chatInput").focus();
}
$("#chatForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const input = $("#chatInput");
  const text = input.value.trim();
  if (!text) return;
  input.value = "";
  const log = $("#chatLog");
  const you = document.createElement("div");
  you.className = "con-msg you"; you.textContent = text;
  log.appendChild(you);
  const wait = document.createElement("div");
  wait.className = "con-msg jarvis"; wait.textContent = "…the Librarian is thinking.";
  log.appendChild(wait);
  log.scrollTop = log.scrollHeight;
  try {
    const r = await postJSON("/api/jarvis", { input: text, who: "librarian" });
    wait.textContent = r.reply || r.response || r.text || r.message || JSON.stringify(r);
  } catch (err) {
    wait.textContent = `(the desk crackles — ${err.message})`;
  }
  log.scrollTop = log.scrollHeight;
});

/* ------------------------------ the fireplace ------------------------------- */
const fire = { running: false, parts: [], ctx: null, canvas: $("#fireCanvas") };
{
  const c = fire.canvas;
  c.width = 900; c.height = 520;
  fire.ctx = c.getContext("2d");
}
function spawnFlame(ctx) {
  const w = ctx.canvas.width, h = ctx.canvas.height;
  for (let i = 0; i < 5; i++) {
    fire.parts.push({
      x: w / 2 + (Math.random() - 0.5) * 150,
      y: h - 90 - Math.random() * 20,
      vx: (Math.random() - 0.5) * 0.6,
      vy: -(1.2 + Math.random() * 2.2),
      r: 14 + Math.random() * 26,
      life: 1,
      decay: 0.012 + Math.random() * 0.02,
      ember: Math.random() < 0.12,
    });
  }
}
function drawFire(dt) {
  const ctx = fire.ctx;
  if (!ctx) return;
  const w = ctx.canvas.width, h = ctx.canvas.height;
  ctx.clearRect(0, 0, w, h);
  if (!fire.running) return;
  // hearth glow
  const g = ctx.createRadialGradient(w / 2, h - 60, 20, w / 2, h - 60, 320);
  const fl = 0.75 + Math.sin(performance.now() / 90) * 0.08 + Math.random() * 0.06;
  g.addColorStop(0, `rgba(255,170,60,${0.5 * fl})`);
  g.addColorStop(0.5, `rgba(200,80,20,${0.18 * fl})`);
  g.addColorStop(1, "rgba(0,0,0,0)");
  ctx.fillStyle = g;
  ctx.fillRect(0, 0, w, h);
  // logs
  ctx.save();
  ctx.translate(w / 2, h - 55);
  for (const [dx, rot, len] of [[-70, 0.28, 150], [60, -0.22, 150], [0, 0.05, 170]]) {
    ctx.save();
    ctx.translate(dx, 0); ctx.rotate(rot);
    const lg = ctx.createLinearGradient(-len / 2, 0, len / 2, 0);
    lg.addColorStop(0, "#2a1608"); lg.addColorStop(0.5, "#4a2a10"); lg.addColorStop(1, "#241206");
    ctx.fillStyle = lg;
    ctx.beginPath();
    ctx.roundRect(-len / 2, -14, len, 28, 14);
    ctx.fill();
    ctx.restore();
  }
  ctx.restore();
  // flames
  spawnFlame(ctx);
  ctx.globalCompositeOperation = "lighter";
  for (let i = fire.parts.length - 1; i >= 0; i--) {
    const p = fire.parts[i];
    p.x += p.vx + Math.sin(p.y / 24) * 0.8;
    p.y += p.vy;
    p.life -= p.decay;
    p.r *= 0.985;
    if (p.life <= 0) { fire.parts.splice(i, 1); continue; }
    const heat = p.life;
    const col = p.ember
      ? `rgba(255,${180 + Math.floor(heat * 60)},80,${heat * 0.9})`
      : `rgba(255,${Math.floor(90 + heat * 150)},${Math.floor(heat * 90)},${heat * 0.34})`;
    const fg = ctx.createRadialGradient(p.x, p.y, 0, p.x, p.y, p.r);
    fg.addColorStop(0, col);
    fg.addColorStop(1, "rgba(0,0,0,0)");
    ctx.fillStyle = fg;
    ctx.beginPath();
    ctx.arc(p.x, p.y, p.r, 0, Math.PI * 2);
    ctx.fill();
  }
  ctx.globalCompositeOperation = "source-over";
  // random crackle pops
  if (Math.random() < 0.06) AudioFX.pop();
}

/* ------------------------------- camera drift ------------------------------ */
const parallax = { x: 0, y: 0 };

/* --------------------------------- boot ------------------------------------ */
window.addEventListener("resize", () => {
  camera.aspect = window.innerWidth / window.innerHeight;
  camera.updateProjectionMatrix();
  renderer.setSize(window.innerWidth, window.innerHeight);
});

async function boot() {
  await loadShelves();
  try {
    const hb = await getJSON("/api/heartbeat");
    const h = hb.heartbeat || hb;
    $("#groundHealth").textContent = h.alive ? "the house is awake" : "the house is quiet";
  } catch { $("#groundHealth").textContent = "the house is quiet"; }
  setTimeout(() => $("#hint").classList.add("gone"), 12000);
}
boot();

/* ---------------------------------- loop ----------------------------------- */
let last = performance.now();
function tick(now) {
  requestAnimationFrame(tick);
  const dt = Math.min(0.05, (now - last) / 1000);
  last = now;
  runTweens(now);

  // camera: gentle breathing + mouse parallax (no walking, only looking)
  const t = now / 1000;
  camera.position.x += (CAM_BASE.x + parallax.x * 1.6 - camera.position.x) * 0.04;
  camera.position.y += (CAM_BASE.y - parallax.y * 0.9 + Math.sin(t * 0.5) * 0.06 - camera.position.y) * 0.04;
  camera.position.z = CAM_BASE.z;
  camera.lookAt(CAM_LOOK.x + parallax.x * 0.8, CAM_LOOK.y, CAM_LOOK.z);

  // jarvis hover + halo spin
  jarvisGrp.position.y = 2.4 + Math.sin(t * 1.3) * 0.12;
  halo.rotation.z = t * 0.6;
  halo2.rotation.z = -t * 0.4;
  orb.material.emissiveIntensity = 1.5 + Math.sin(t * 2.2) * 0.25;

  // chandelier flicker
  chandelierLights.forEach((l, i) => { l.intensity = 60 + Math.sin(t * 7 + i * 2.1) * 5 + Math.random() * 4; });

  // dust drift
  const pos = dustGeo.attributes.position;
  for (let i = 0; i < DUST_N; i++) {
    let y = pos.getY(i) + dt * 0.12;
    if (y > 11) y = 0.2;
    pos.setY(i, y);
    pos.setX(i, pos.getX(i) + Math.sin(t * 0.4 + i) * 0.0015);
  }
  pos.needsUpdate = true;

  drawFire(dt);
  renderer.render(scene, camera);
}
requestAnimationFrame(tick);

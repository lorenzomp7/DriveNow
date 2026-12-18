// DriveNow live map. Talks to drivenow/server.py: /api/network once, then /api/stream.
"use strict";

const C = {
  go: "#22c55e", slow: "#f59e0b", stop: "#ef4444", cap: "#818cf8",
  road: "#252d38", lane: "#3a4452", node: "#2b333e", text: "#e6edf3",
  dn: "#38bdf8", nn: "#9aa5b4", bg: "#0d1117",
};
const KIND = ["free", "go", "slow", "stop", "cap"];
const $ = (id) => document.getElementById(id);
// Where the server is (config.js):
// - window.DRIVENOW_APIS on GitHub Pages (tools/config_pages.py, from the secret VM_HOST): the servers in order,
//   first the demo on the Oracle VM (always on), then the backup on Render (falls asleep after 15 min). When the one
//   in use stops answering the page moves to the next; from a backup it tries the VM again every PRIMARY_RECHECK_MS
//   and when the tab comes back into view, and goes back as soon as it answers (as BoatRadar and QuantTradingSystem);
// - window.DRIVENOW_API: one address; empty = the server that serves this page (python -m drivenow.server).
const cleanUrl = (u) => String(u || "").replace(/\/+$/, "");
const SERVERS = Array.isArray(window.DRIVENOW_APIS) && window.DRIVENOW_APIS.length
  ? window.DRIVENOW_APIS.map((b) => ({ url: cleanUrl(b.url), name: b.name || b.url, sleeps: !!b.sleeps }))
  : [{ url: cleanUrl(window.DRIVENOW_API), name: "", sleeps: false }];
const FAILOVER = SERVERS.length > 1;
const PRIMARY_RECHECK_MS = Number(window.DRIVENOW_RECHECK_MS) || 5 * 60 * 1000;   // the test shortens it
const STALL_MS = Number(window.DRIVENOW_STALL_MS) || 20000;   // live stream silent this long: is the server there?
let srv = 0, lastPrimaryCheck = 0, waking = 0;
let es = null;   // the live stream in use (EventSource), null while connecting
const api = () => SERVERS[srv].url;

// Render Free answers a sleeping service only once it is awake (about a minute): longer wait there.
async function fetchT(url, opts, ms) {
  if (!ms) return fetch(url, opts);   // one server: as before, no time limit
  const ctl = new AbortController(), t = setTimeout(() => ctl.abort(), ms);
  try { return await fetch(url, { ...opts, signal: ctl.signal }); } finally { clearTimeout(t); }
}
const waitMs = (i) => (!FAILOVER ? 0 : SERVERS[i].sleeps ? 150000 : 12000);
// A request to a server that may be asleep: the badge says Render is waking up while it lasts.
async function toServer(i, path, opts) {
  const b = SERVERS[i];
  if (b.sleeps) { waking++; showServer(); }
  try { return await fetchT(b.url + path, { cache: "no-store", ...opts }, waitMs(i)); }
  finally { if (b.sleeps) { waking--; showServer(); } }
}
// /api/fleet is cheap and has its own lock (it is also Render's health check).
async function alive(i) {
  try { return (await toServer(i, "/api/fleet")).ok; } catch (e) { return false; }
}
function showServer() {
  const el = $("server");
  if (!FAILOVER || !el) return;
  const b = SERVERS[srv], backup = srv > 0;
  el.hidden = false;
  el.className = "srv" + (backup || waking || !es ? " backup" : "");
  // the long text on wide screens, the short one on a phone (style.css)
  const [long, short] = waking ? ["Sveglio Render (fino a un minuto)…", "Sveglio Render…"]
    : !es ? ["Connessione al server…", "Connessione…"]
    : backup ? [`Server di riserva (${b.name}): la VM non risponde`, `Riserva: ${b.name}`]
    : [`Server: ${b.name}`, b.name === "VM Oracle" ? "VM" : b.name];
  $("server-long").textContent = long;
  $("server-short").textContent = short;
  el.title = waking ? "Il server di riserva dormiva: si sveglia in circa un minuto"
    : !es ? "La pagina cerca un server che risponda"
    : backup ? "La VM non risponde: la simulazione arriva dal server di riserva, che riparte da capo e va più lenta. "
    + "La pagina torna alla VM da sola appena risponde." : "La simulazione arriva dalla VM";
}

// Punto 50: when frames stop coming the advice gets old. After STALE.greyMs without a
// frame the panel turns grey («Collegamento perso»), after STALE.hideMs the advice is
// hidden. Both can be set in the address: ?stale_grey=2&stale_hide=5 (seconds).
// The grey threshold stays above the server's 1 s heartbeat (at least 1.5 s), so a paused
// simulation never looks like a lost link; with only stale_grey, hide = max(grey, 5).
const STALE = (() => {
  const q = new URLSearchParams(location.search);
  const num = (k) => { const x = q.has(k) ? Number(q.get(k)) : NaN; return Number.isFinite(x) && x > 0 ? x : null; };
  const grey = Math.max(num("stale_grey") ?? 2, 1.5);
  const hide = Math.max(num("stale_hide") ?? Math.max(grey, 5), grey);
  return { checkMs: 500, greyMs: grey * 1000, hideMs: hide * 1000 };
})();
const STALE_GREY = "#4b5563";
let staleState = "ok";  // "ok" | "grey" | "hidden"

let NET = null;
const edges = new Map();
const nodes = new Map();
let frame = null, prevFrame = null, frameAt = 0, frameDur = 200;
let field = {};
let selected = null;
let follow = true;

// ---------------------------------------------------------------- geometry
function prepEdge(e) {
  let acc = 0;
  e.segs = [];
  for (let i = 0; i + 1 < e.shape.length; i++) {
    const [ax, ay] = e.shape[i], [bx, by] = e.shape[i + 1];
    const L = Math.hypot(bx - ax, by - ay);
    e.segs.push([ax, ay, bx, by, acc, L]);
    acc += L;
  }
  e.geo = acc;
}
function pointAt(e, pos) {
  const s = e.len > 0 ? pos * (e.geo / e.len) : 0;
  for (const [ax, ay, bx, by, acc, L] of e.segs) {
    if (s <= acc + L) {
      const f = L ? Math.min(Math.max((s - acc) / L, 0), 1) : 0;
      return [ax + (bx - ax) * f, ay + (by - ay) * f, Math.atan2(by - ay, bx - ax)];
    }
  }
  const last = e.shape[e.shape.length - 1];
  return [last[0], last[1], 0];
}

// ---------------------------------------------------------------- view
const canvas = $("map");
const ctx = canvas.getContext("2d");
const view = { cx: 0, cy: 0, s: 1, W: 0, H: 0 };
function resize() {
  const r = canvas.getBoundingClientRect();
  const dpr = window.devicePixelRatio || 1;
  canvas.width = Math.round(r.width * dpr);
  canvas.height = Math.round(r.height * dpr);
  view.W = r.width; view.H = r.height;
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
}
const toScreen = (x, y) => [(x - view.cx) * view.s + view.W / 2, view.H / 2 - (y - view.cy) * view.s];
const toWorld = (px, py) => [(px - view.W / 2) / view.s + view.cx, view.cy - (py - view.H / 2) / view.s];
function fit() {
  const [x0, y0, x1, y1] = NET.bounds;
  view.cx = (x0 + x1) / 2; view.cy = (y0 + y1) / 2;
  view.s = Math.min(view.W / (x1 - x0 + 80), view.H / (y1 - y0 + 80));
}

// ---------------------------------------------------------------- interaction
let drag = null;
canvas.addEventListener("pointerdown", (ev) => {
  drag = { x: ev.clientX, y: ev.clientY, cx: view.cx, cy: view.cy, moved: false };
  canvas.setPointerCapture(ev.pointerId);
});
canvas.addEventListener("pointermove", (ev) => {
  if (!drag) return;
  const dx = ev.clientX - drag.x, dy = ev.clientY - drag.y;
  if (Math.hypot(dx, dy) > 4) {
    drag.moved = true;
    canvas.classList.add("dragging");
    setFollow(false);
  }
  view.cx = drag.cx - dx / view.s; view.cy = drag.cy + dy / view.s;
});
canvas.addEventListener("pointerup", (ev) => {
  canvas.classList.remove("dragging");
  if (drag && !drag.moved) pick(ev);
  drag = null;
});
canvas.addEventListener("wheel", (ev) => {
  ev.preventDefault();
  const r = canvas.getBoundingClientRect();
  const [wx, wy] = toWorld(ev.clientX - r.left, ev.clientY - r.top);
  const k = Math.exp(-ev.deltaY * 0.0015);
  view.s = Math.min(Math.max(view.s * k, 0.15), 12);
  if (!follow) {
    const [nx, ny] = toWorld(ev.clientX - r.left, ev.clientY - r.top);
    view.cx += wx - nx; view.cy += wy - ny;
  }
}, { passive: false });

function pick(ev) {
  if (!frame) return;
  const r = canvas.getBoundingClientRect();
  const px = ev.clientX - r.left, py = ev.clientY - r.top;
  let best = null, bd = 22;
  for (const v of frame.vehicles) {
    const [sx, sy] = toScreen(v[1], v[2]);
    const d = Math.hypot(sx - px, sy - py);
    if (d < bd) { bd = d; best = v[0]; }
  }
  if (best !== null) { selected = best; setFollow(true); updateHud(); }
}
function setFollow(on) {
  follow = on;
  $("btn-follow").setAttribute("aria-pressed", on ? "true" : "false");
}
$("btn-fit").onclick = () => { setFollow(false); fit(); };
$("btn-follow").onclick = () => setFollow(!follow);
$("btn-next").onclick = () => { pickEquipped(true); setFollow(true); };
// With a vehicle chosen, show its next two lights in full and dim the rest of the map's lights.
let routeOnly = true;
$("btn-lights").onclick = () => {
  routeOnly = !routeOnly;
  $("btn-lights").setAttribute("aria-pressed", routeOnly ? "true" : "false");
};
function lightTiers() {
  if (!routeOnly || selected === null || !frame) return null;
  const v = frame.vehicles.find((r) => r[0] === selected);
  if (!v || !v[16] || !v[16].length) return null;
  // approach edge -> [tier (1 = next light), signal group of the movement the car takes]
  return new Map(v[16].map((l, i) => [l[3], [i + 1, l[1]]]));
}

function pickEquipped(other) {
  if (!frame) return;
  // Prefer a DriveNow car heading for a traffic light, where the advice is most interesting.
  let pool = frame.vehicles.filter((v) => v[5] === 1 && v[0] !== selected && v[7] >= 1 && v[7] <= 3);
  if (!pool.length) pool = frame.vehicles.filter((v) => v[5] === 1 && v[0] !== selected && v[7] >= 1);
  const any = frame.vehicles.filter((v) => v[5] === 1 && (!other || v[0] !== selected));
  const list = pool.length ? pool : any;
  if (list.length) selected = list[Math.floor(Math.random() * list.length)][0];
}

// ---------------------------------------------------------------- settings
// On the public demo (GET /api/admin says locked) only the administrator, with the code
// saved in this browser, changes speed, share of DriveNow cars and traffic; the others watch.
const ADMIN_KEY = "drivenow:admin";
const admin = { locked: false, token: null };
const canEdit = () => !admin.locked || admin.token !== null;
function settingsRequest(body, token) {
  const headers = { "Content-Type": "application/json" };
  if (token) headers["X-Admin-Token"] = token;
  return fetch(api() + "/api/settings", { method: "POST", headers, body });
}
function syncAdmin() {
  const edit = canEdit();
  for (const el of [...document.querySelectorAll("#speed-seg button"), $("pen"), $("dem")]) el.disabled = !edit;
  $("admin").hidden = !admin.locked;
  $("admin-note").hidden = edit;
  $("admin-form").hidden = edit;
  $("admin-out").hidden = !(admin.locked && admin.token);
}
function setAdmin(token) {
  admin.token = token;
  try {
    if (token) localStorage.setItem(ADMIN_KEY, token); else localStorage.removeItem(ADMIN_KEY);
  } catch (e) { /* storage off: the code lasts until the page is closed */ }
  syncAdmin();
}
async function tokenWorks(token) {
  try { return (await settingsRequest("{}", token)).status === 204; } catch (e) { return false; }
}
async function initAdmin() {
  // with VM and Render the public demo is always locked: a failed answer does not unlock the controls
  try { admin.locked = (await (await toServer(srv, "/api/admin")).json()).locked === true; } catch (e) { admin.locked = FAILOVER; }
  let saved = null;
  try { saved = localStorage.getItem(ADMIN_KEY); } catch (e) { /* storage off */ }
  admin.token = null;   // checked again on every server: after a switch the old server's answer does not count
  if (admin.locked && saved && await tokenWorks(saved)) admin.token = saved;
  // with VM and Render a code refused by one server stays saved: the other may still take it
  else if (saved && !FAILOVER) setAdmin(null);
  syncAdmin();
}
$("admin-form").onsubmit = async (e) => {
  e.preventDefault();
  const token = $("admin-token").value.trim();
  if (!token) return;
  if (await tokenWorks(token)) {
    $("admin-token").value = "";
    $("admin-error").textContent = "";
    setAdmin(token);
  } else {
    $("admin-error").textContent = "Codice sbagliato.";
  }
};
$("admin-out").onclick = () => { setAdmin(null); settingsSynced = false; };
async function post(settings) {
  if (!canEdit()) return;
  let r = null;
  try { r = await settingsRequest(JSON.stringify(settings), admin.token); } catch (e) { return; }
  if (r.status === 401) {
    admin.locked = true;
    // with VM and Render the code stays saved: the other server may still take it (initAdmin checks it there)
    if (FAILOVER) { admin.token = null; syncAdmin(); } else setAdmin(null);
    settingsSynced = false;
    $("admin-error").textContent = "Il codice non vale più: accedi di nuovo.";
  }
}
for (const b of document.querySelectorAll("#speed-seg button")) {
  b.onclick = () => post({ speed: Number(b.dataset.speed) });
}
$("pen").oninput = (e) => { $("pen-val").textContent = e.target.value + "%"; };
$("pen").onchange = (e) => post({ penetration: Number(e.target.value) / 100 });
$("dem").oninput = (e) => { $("dem-val").textContent = e.target.value; };
$("dem").onchange = (e) => post({ demand: Number(e.target.value) });
let settingsSynced = false;

// ---------------------------------------------------------------- drawing
function category(lo, hi, limit, isSignal) {
  if (isSignal) {
    if (lo === null && hi === null) return "stop";
    return hi >= limit - 1 ? "go" : "slow";
  }
  return hi >= limit - 1 ? null : "cap";
}

function strokePath(pts, width, color) {
  ctx.beginPath();
  pts.forEach(([x, y], i) => {
    const [sx, sy] = toScreen(x, y);
    i ? ctx.lineTo(sx, sy) : ctx.moveTo(sx, sy);
  });
  ctx.lineWidth = width; ctx.strokeStyle = color; ctx.stroke();
}

function lanePart(e, s0, s1) {
  const pts = [pointAt(e, s0)];
  for (const [ax, ay, , , acc] of e.segs) {
    const pos = acc * (e.len / e.geo);
    if (pos > s0 && pos < s1) pts.push([ax, ay]);
  }
  pts.push(pointAt(e, s1));
  return pts;
}

function pill(x, y, text, color) {
  ctx.font = "600 11px ui-sans-serif, system-ui, sans-serif";
  const w = ctx.measureText(text).width + 10;
  ctx.fillStyle = "rgba(13,17,23,.88)";
  ctx.strokeStyle = color; ctx.lineWidth = 1.2;
  ctx.beginPath();
  ctx.roundRect(x - w / 2, y - 9, w, 18, 9);
  ctx.fill(); ctx.stroke();
  ctx.fillStyle = color; ctx.textAlign = "center"; ctx.textBaseline = "middle";
  ctx.fillText(text, x, y + 0.5);
}

function draw() {
  // A stale advice (punto 50) must not stay on the map either: no colours, no speeds.
  const fld = staleState === "hidden" ? {} : field;
  requestAnimationFrame(draw);
  if (!NET) return;
  const vs = interpolated();
  if (follow && selected !== null) {
    const me = vs.find((v) => v[0] === selected);
    if (me) {
      view.cx += (me[1] - view.cx) * 0.15;
      view.cy += (me[2] - view.cy) * 0.15;
    }
  }
  ctx.fillStyle = C.bg;
  ctx.fillRect(0, 0, view.W, view.H);
  const m = view.s;

  // Asphalt along each lane's own shape, so curved streets stay curved.
  ctx.lineJoin = "round"; ctx.lineCap = "round";
  for (const e of edges.values()) strokePath(e.shape, Math.max(6.5 * m, 3), C.road);
  ctx.lineCap = "butt";
  for (const n of nodes.values()) {
    if (n.kind === "border") continue;
    const [sx, sy] = toScreen(n.x, n.y);
    ctx.fillStyle = C.node;
    ctx.beginPath(); ctx.arc(sx, sy, Math.max(Math.min(n.r + 3, 14) * m, 3), 0, 7); ctx.fill();
    if (n.kind === "roundabout") {
      ctx.fillStyle = "#16301e";
      ctx.beginPath(); ctx.arc(sx, sy, Math.max((n.r - 6) * m, 2), 0, 7); ctx.fill();
    }
  }

  // Lanes, coloured by the speed field.
  const laneW = Math.max(3 * m, 2);
  for (const e of edges.values()) {
    strokePath(e.shape, laneW, C.lane);
    const f = fld[e.id];
    if (!f) continue;
    const node = nodes.get(e.to);
    const isSignal = node.kind === "signal";
    for (let i = 0; i < f.length; i++) {
      const [s, lo, hi] = f[i];
      const s1 = i + 1 < f.length ? f[i + 1][0] : e.len;
      const cat = category(lo, hi, e.kmh, isSignal);
      if (!cat) continue;
      strokePath(lanePart(e, s, s1), laneW, staleState === "grey" ? STALE_GREY : C[cat]);
    }
  }

  // Signal heads and countdowns; give-way marks.
  const tiers = lightTiers();
  for (const e of edges.values()) {
    const node = nodes.get(e.to);
    const [x, y] = e.shape[e.shape.length - 1];
    const [sx, sy] = toScreen(x, y);
    if (node.kind === "signal" && frame && frame.signals[node.id]) {
      const tier = tiers ? tiers.get(e.id) : undefined;
      const g = tier && frame.signals[node.id][tier[1]] ? tier[1] : node.groups[e.id];
      const st = frame.signals[node.id][g];
      if (!st) continue;
      const dim = tiers !== null && !tier;  // not on the chosen vehicle's way
      // With the advice hidden (link lost for long) the colours are as old as it: grey.
      const col = staleState === "hidden" ? STALE_GREY : st[0] === "G" ? C.go : st[0] === "y" ? "#facc15" : C.stop;
      const sure = st[3] !== false;  // false: a timing learnt from the cars, or a forecast often wrong lately
      const poor = typeof st[4] === "number" && st[4] < 0.5;  // forecast too unreliable: not used at all
      const r = Math.max(2.6 * m, 3.5) * (tier && tier[0] === 1 ? 1.5 : 1);
      ctx.globalAlpha = dim ? 0.3 : 1;
      ctx.beginPath(); ctx.arc(sx, sy, r, 0, 7);
      if (poor) { ctx.strokeStyle = "#8b949e"; ctx.lineWidth = 1.6; ctx.stroke(); }
      else if (sure) { ctx.fillStyle = col; ctx.fill(); }
      else { ctx.strokeStyle = col; ctx.lineWidth = 1.6; ctx.stroke(); }
      if (tier && tier[0] === 1) {
        ctx.strokeStyle = "#e6edf3"; ctx.lineWidth = 1.5;
        ctx.beginPath(); ctx.arc(sx, sy, r + 2.5, 0, 7); ctx.stroke();
      }
      ctx.globalAlpha = 1;
      if (!dim && m > 0.75 && (st[1] !== null || poor) && staleState !== "hidden") {
        ctx.font = "600 10px ui-sans-serif, system-ui, sans-serif";
        ctx.fillStyle = staleState === "grey" ? "#6b7280" : poor ? "#8b949e" : col; ctx.textAlign = "center"; ctx.textBaseline = "middle";
        const [, , h] = pointAt(e, e.len);
        const ox = Math.cos(h + Math.PI / 2) * -9, oy = -Math.sin(h + Math.PI / 2) * -9;
        ctx.fillText(poor ? "?" : (sure ? "" : "~") + Math.ceil(st[1]) + "s", sx + ox, sy + oy);
      }
    } else if ((node.kind === "priority" && !node.major.includes(e.id)) || node.kind === "roundabout") {
      ctx.strokeStyle = "#e6edf3"; ctx.lineWidth = 1.5;
      const r = Math.max(2.4 * m, 3);
      ctx.beginPath(); ctx.moveTo(sx - r, sy - r * 0.6); ctx.lineTo(sx + r, sy - r * 0.6); ctx.lineTo(sx, sy + r); ctx.closePath(); ctx.stroke();
    }
  }

  // Speed labels along the approaches.
  if (m > 0.9) {
    for (const e of edges.values()) {
      const f = fld[e.id];
      if (!f) continue;
      const isSignal = nodes.get(e.to).kind === "signal";
      for (const target of [70, 190]) {
        if (target > e.len - 10) continue;
        if (e.len - f[0][0] < target - 20) continue;   // beyond the activation distance: no band
        let best = f[0];
        for (const row of f) if (Math.abs(e.len - row[0] - target) < Math.abs(e.len - best[0] - target)) best = row;
        const [, lo, hi] = best;
        const cat = category(lo, hi, e.kmh, isSignal);
        if (!cat) continue;
        const text = cat === "stop" ? "rosso" : cat === "cap" ? "≤ " + hi : lo + "–" + hi;
        const [x, y, h] = pointAt(e, best[0]);
        const off = 11 / m;
        const [px, py] = toScreen(x + Math.sin(h) * off, y - Math.cos(h) * off);
        pill(px, py, text, staleState === "grey" ? STALE_GREY : C[cat]);
      }
    }
  }

  // Zebra crossings and the people at them.
  for (const [x, y, h, st] of (frame && frame.crossings) || []) {
    const [sx, sy] = toScreen(x, y);
    ctx.save();
    ctx.translate(sx, sy); ctx.rotate(-h);
    const w = Math.max(3 * m, 4), len = Math.max(4 * m, 5);
    ctx.fillStyle = "rgba(255,255,255,.55)";
    for (let k = -1; k <= 1; k++) ctx.fillRect(k * len / 2 - 1, -w / 2, 2, w);
    if (st) {
      ctx.fillStyle = st === 2 ? "#f87171" : "#fbbf24";
      ctx.beginPath(); ctx.arc(0, st === 2 ? 0 : -w / 2 - 4, Math.max(1.2 * m, 3), 0, 7); ctx.fill();
    }
    ctx.restore();
  }

  // What the chosen self-driving car sees: the object ahead where its sensors put it.
  const mine = vs.find((v) => v[0] === selected);
  const seen = mine && seenOf(mine);
  if (seen && seen[3] !== null) {
    const [ax, ay] = toScreen(mine[1], mine[2]);
    const [bx, by] = toScreen(seen[3], seen[4]);
    ctx.save();
    ctx.strokeStyle = "#fbbf24"; ctx.lineWidth = 1.5; ctx.setLineDash([4, 4]);
    ctx.beginPath(); ctx.moveTo(ax, ay); ctx.lineTo(bx, by); ctx.stroke();
    const L = Math.max(4.5 * m, 12), W = Math.max(2 * m, 7);
    ctx.translate(bx, by); ctx.rotate(-mine[3]);
    ctx.strokeRect(-L / 2 - 2, -W / 2 - 2, L + 4, W + 4);
    ctx.restore();
  }

  // Vehicles.
  for (const v of vs) {
    const [id, x, y, h, , eq] = v;
    const [sx, sy] = toScreen(x, y);
    const me = id === selected;
    const L = Math.max(4.5 * m, me ? 13 : 7), W = Math.max(2 * m, me ? 6 : 3.5);
    ctx.save();
    ctx.translate(sx, sy); ctx.rotate(-h);
    if (me) {
      ctx.fillStyle = "rgba(56,189,248,.25)";
      ctx.beginPath(); ctx.arc(0, 0, L, 0, 7); ctx.fill();
    }
    ctx.fillStyle = me ? "#ffffff" : eq ? C.dn : C.nn;
    ctx.beginPath(); ctx.roundRect(-L / 2, -W / 2, L, W, Math.min(2, W / 2)); ctx.fill();
    if (me) {  // nose, to show the direction of travel
      ctx.fillStyle = eq ? C.dn : C.nn;
      ctx.beginPath(); ctx.moveTo(L / 2 + 5, 0); ctx.lineTo(L / 2 + 1, -W / 2); ctx.lineTo(L / 2 + 1, W / 2); ctx.closePath(); ctx.fill();
    }
    ctx.restore();
  }
}

function interpolated() {
  if (!frame) return [];
  if (!prevFrame) return frame.vehicles;
  const f = Math.min((performance.now() - frameAt) / frameDur, 1);
  const prev = new Map(prevFrame.vehicles.map((v) => [v[0], v]));
  return frame.vehicles.map((v) => {
    const p = prev.get(v[0]);
    if (!p || Math.hypot(v[1] - p[1], v[2] - p[2]) > 40) return v;
    const out = v.slice();
    out[1] = p[1] + (v[1] - p[1]) * f;
    out[2] = p[2] + (v[2] - p[2]) * f;
    let dh = v[3] - p[3];
    dh = Math.atan2(Math.sin(dh), Math.cos(dh));
    out[3] = p[3] + dh * f;
    return out;
  });
}

// ---------------------------------------------------------------- HUD
function gaugePoint(v, max) {
  const th = Math.PI * (1 - Math.min(Math.max(v / max, 0), 1));
  return [110 + 90 * Math.cos(th), 115 - 90 * Math.sin(th)];
}
const NEXT_NAME = { signal: "Semaforo", unknown: "Semaforo senza dati", far: "Semaforo", roundabout: "Rotonda", yield: "Precedenza", queue: "Coda", works: "Cantiere", closure: "Strada chiusa", crossing: "Strisce pedonali" };
const COLOR_NAME = { G: "verde", y: "giallo", r: "rosso" };
// Live quality of a recorded light's forecast (Hamburg): share of the last 120 s it was right.
function qualityText(q) {
  if (typeof q !== "number") return "";
  return q < 0.5 ? " · previsione troppo incerta: nessun consiglio" : ` · previsione affidabile al ${Math.round(q * 100)}%`;
}

// Age of the datum a recorded light's forecast is made from (Hamburg feed): shown from 1 s on.
function ageText(age) {
  return typeof age === "number" && age >= 1 ? ` · Dato di ${Math.round(age)} s fa` : "";
}

// [17] is what to do with the pedal (display.advice_direction), [18] what a self-driving car
// sees. Recordings made before the direction existed have the second at [17].
const DIRS = ["accelera", "mantieni", "rallenta", "aspetta", "riparti", "incerto"];
const dirOf = (v) => (DIRS.includes(v[17]) ? v[17] : null);
const seenOf = (v) => (Array.isArray(v[17]) ? v[17] : v[18] || null);
const DIR_ICON = { accelera: "↑", mantieni: "=", rallenta: "↓", aspetta: "⏱", riparti: "↗", incerto: "~" };
// A move to «Accelera» or «Velocità giusta» is shown only after it has lasted DIR_HOLD ms
// (1 s; ?dir_hold=ms), so the title does not flicker at the edge of the band. Directions that
// make the driver slower or more careful (riparti, incerto, rallenta, aspetta) show at once.
const DIR_AT_ONCE = new Set(["riparti", "incerto", "rallenta", "aspetta"]);
const DIR_HOLD = (() => {
  const q = Number(new URLSearchParams(location.search).get("dir_hold"));
  return Number.isFinite(q) && q >= 0 && new URLSearchParams(location.search).has("dir_hold") ? q : 1000;
})();
const dirState = { id: null, shown: null, pending: null, since: 0 };
function steadyDir(id, dir) {
  const st = dirState, now = performance.now();
  if (st.id !== id || st.shown === null || dir === null || DIR_AT_ONCE.has(dir) || DIR_HOLD === 0) {
    Object.assign(st, { id, shown: dir, pending: null });
  } else if (dir === st.shown) {
    st.pending = null;
  } else if (st.pending !== dir) {
    st.pending = dir; st.since = now;
  } else if (now - st.since >= DIR_HOLD) {
    st.shown = dir; st.pending = null;
  }
  return st.shown;
}

let lastAnnounce = { id: null, n: 0 };
function updateHud() {
  hudFromFrame();
  if (staleState !== "ok") setStale(staleState);  // choosing another car keeps an old advice grey
}
function hudFromFrame() {
  if (!frame) return;
  let v = frame.vehicles.find((r) => r[0] === selected);
  if (!v) { pickEquipped(false); v = frame.vehicles.find((r) => r[0] === selected); }
  if (!v) return;
  const [, , , , speed, eq, limit, kc, lo, hi, target, nk, nn, nd, ng, ann] = v;
  // A new announcement for the same car: flash the advice once (a voice or a chime would go here).
  if (ann !== undefined && v[0] === lastAnnounce.id && ann > lastAnnounce.n) {
    const hud = $("hud"); hud.classList.remove("flash"); void hud.offsetWidth; hud.classList.add("flash");
  }
  lastAnnounce = { id: v[0], n: ann };
  const kind = KIND[kc] || "free";
  const tag = $("veh-tag");
  const seen = seenOf(v);
  tag.textContent = seen ? "Guida da sola" : eq ? "Segue DriveNow" : "Non segue il consiglio";
  $("sees-row").hidden = !seen;
  $("legend-seen").hidden = !seen;
  if (seen) {
    const SENSOR = { camera: "telecamera", radar: "radar", lidar: "lidar", perfect: "verità" };
    const car = seen[0] === null ? "nessun ostacolo"
      : `auto a ${Math.round(seen[0])} m (${seen[1].split("+").map((x) => SENSOR[x] || x).join(" + ")})`;
    const lamp = seen[2] ? ` · semaforo ${COLOR_NAME[seen[2]]}` : "";
    const ped = seen[5] === "crossing" ? " · pedone sulle strisce" : seen[5] === "waiting" ? " · pedone che aspetta" : "";
    $("sees").textContent = car + lamp + ped;
  }
  tag.className = "tag" + (eq ? " dn" : "");

  $("target").textContent = target ?? "—";
  const labels = { free: "Strada libera", go: "Verde in arrivo", slow: "Rallenta senza frenare", stop: "Rosso inevitabile", cap: "Alza il piede" };
  const giveWay = nk === "yield";
  if (giveWay) labels.stop = "Dai precedenza";
  if (nk === "queue") labels.cap = Number(ng) < 8 ? "Coda ferma più avanti" : "Traffico lento più avanti";
  if (nk === "works") labels.cap = `Cantiere, limite ${ng} km/h`;
  if (nk === "closure") { labels.cap = "Strada chiusa più avanti"; labels.stop = "Strada chiusa più avanti"; }
  if (nk === "unknown") { labels.free = "Semaforo senza dati"; labels.cap = "Semaforo senza dati"; }
  // Lights and gaps at a give-way line: say what to do with the pedal, not only the kind of advice.
  // Never «Accelera» towards a zebra crossing or a closed road (the server already avoids it).
  let dir = steadyDir(v[0], dirOf(v));
  if (dir === "accelera" && (nk === "crossing" || nk === "closure")) dir = "mantieni";
  // Only towards a light or a give-way line: a zebra crossing, a closure or anything else keeps
  // its own texts («Strisce pedonali tra N m: non accelerare»).
  const steer = dir && (nk === "signal" || giveWay) && (kind === "go" || kind === "slow" || kind === "stop");
  const dirLabels = {
    accelera: `Accelera fino a ${target} km/h: ${giveWay ? "arrivi quando la strada è libera" : "arrivi col verde"}`,
    mantieni: "Velocità giusta",
    rallenta: `Alza il piede fino a ${target} km/h`,
    aspetta: giveWay ? "Dai precedenza" : "Il verde non si prende: lascia scorrere l'auto",
    riparti: "In coda: riparti con calma",
    incerto: giveWay ? "Varco incerto" : "Stima del verde incerta",
  };
  const k = $("kind");
  if (steer) { k.textContent = dirLabels[dir]; k.className = "kind " + kind + " dir-" + dir; }
  else { k.textContent = labels[kind]; k.className = "kind " + kind; }
  const icon = $("dir-icon");
  if (icon) { icon.textContent = steer ? DIR_ICON[dir] : ""; icon.className = "dir" + (steer ? " dir-" + dir : ""); }

  const node = nn ? nodes.get(nn) : null;
  const where = node ? node.name : "";
  const texts = giveWay ? {
    free: "Strada principale libera: guida normalmente entro il limite.",
    go: `Strada principale libera: puoi tenere fino a ${hi} km/h.`,
    slow: `Sulla strada principale arriva un'auto: scendi a circa ${target} km/h (tra ${lo} e ${hi}) e arrivi all'incrocio quando è passata, senza fermarti.`,
    stop: "La strada principale è trafficata: lascia scorrere l'auto fino alla linea e dai la precedenza.",
    cap: `Precedenza tra ${nd} m, strada principale libera: non superare ${hi} km/h e rallenterai solo rilasciando l'acceleratore.`,
  } : {
    free: "Niente semafori o rotonde a breve: guida normalmente entro il limite.",
    go: `Il verde ti aspetta: puoi tenere fino a ${hi} km/h e passi senza fermarti.`,
    slow: `Lascia l'acceleratore e scendi a circa ${target} km/h. Tra ${lo} e ${hi} km/h arrivi al semaforo quando scatta il verde, senza frenare.`,
    stop: "Nessuna velocità ragionevole prende il verde: lascia scorrere l'auto e arriverai piano alla linea, senza frenate brusche.",
    cap: `${NEXT_NAME[nk] || "Incrocio"} tra ${nd} m: non superare ${hi} km/h e rallenterai solo rilasciando l'acceleratore.`,
  };
  const sig = nk === "signal" && frame.signals[nn] ? frame.signals[nn][ng] : null;
  const unsure = sig && sig[3] === false;
  if (unsure && (kind === "free" || kind === "cap"))
    texts[kind] = kind === "free"
      ? "L'orario di questo semaforo è ancora incerto: guida normalmente entro il limite."
      : `L'orario del semaforo è ancora incerto. Più avanti c'è una coda o un incrocio: non superare ${hi} km/h e rallenterai solo rilasciando l'acceleratore.`;
  if (nk === "queue" && kind === "cap")
    texts.cap = Number(ng) < 8
      ? `Coda ferma tra ${nd} m: alza il piede, non superare ${hi} km/h e arriverai in fondo alla coda senza frenare.`
      : `Traffico a circa ${ng} km/h tra ${nd} m: alza il piede, non superare ${hi} km/h e lo raggiungerai alla sua velocità senza frenare.`;
  if (nk === "works" && kind === "cap")
    texts.cap = `Cantiere tra ${nd} m con limite a ${ng} km/h: alza il piede, non superare ${hi} km/h e ci arriverai alla velocità giusta senza frenare.`;
  if (nk === "crossing")
    texts[kind] = `Strisce pedonali tra ${nd} m: non accelerare, potrebbe attraversare qualcuno.`;
  if (nk === "far" && kind === "free")
    texts.free = `Semaforo tra ${nd} m: guida normalmente, il consiglio parte più vicino.`;
  if (nk === "unknown" && (kind === "free" || kind === "cap"))
    texts[kind] = `Semaforo senza dati tra ${nd} m: guida secondo il semaforo` + (kind === "cap" ? `; non superare ${hi} km/h.` : ".");
  if (nk === "closure" && (kind === "cap" || kind === "stop"))
    texts[kind] = `La strada è chiusa tra ${nd} m: alza il piede e lascia scorrere l'auto fino a fermarti prima della chiusura.`;
  if (steer && dir === "riparti")
    texts[kind] = `Quando la coda riparte, sali con calma fino a circa ${target} km/h.`;
  else if (steer && dir === "incerto")
    texts[kind] = giveWay
      ? `Il varco sulla strada principale è solo probabile: guida normalmente senza superare ${hi} km/h.`
      : `Il verde è solo probabile: guida normalmente senza superare ${hi} km/h, senza inseguire il verde.`;
  else if (steer && dir === "accelera")
    texts[kind] = giveWay
      ? `Quando la strada davanti è libera sali a circa ${target} km/h (tra ${lo} e ${hi}): arrivi all'incrocio quando la strada principale è libera, senza fermarti.`
      : `Quando la strada davanti è libera sali a circa ${target} km/h. Tra ${lo} e ${hi} km/h arrivi al semaforo col verde, senza frenare.`;
  else if (steer && dir === "mantieni" && kind === "slow")
    texts[kind] = giveWay
      ? `Tieni questa velocità: tra ${lo} e ${hi} km/h arrivi all'incrocio quando la strada principale è libera.`
      : `Tieni questa velocità: tra ${lo} e ${hi} km/h arrivi al semaforo col verde, senza frenare.`;
  $("advice").textContent = texts[kind];
  $("band").textContent = lo !== null && hi !== null ? `${lo}–${hi} km/h` : hi !== null ? `fino a ${hi} km/h` : "nessuna";
  $("speed").textContent = `${speed} km/h · limite ${limit}`;
  $("next").textContent = nk ? `${NEXT_NAME[nk]} · ${nd} m` : "—";
  $("next").title = where;

  let light = "—";
  if (nk === "signal" && frame.signals[nn] && frame.signals[nn][ng]) {
    const [st, dt, nx, , q, age] = frame.signals[nn][ng];
    light = dt === null ? COLOR_NAME[st] : `${COLOR_NAME[st]}, ${COLOR_NAME[nx]} tra ${Math.ceil(dt)} s`;
    if (unsure) light += " (stima incerta)";
    light += qualityText(q) + ageText(age);
  }
  $("light").textContent = light;

  // The light after the next one on the route.
  let light2 = "—";
  const ahead = v[16] || [];
  const second = nk === "signal" ? ahead[1] : ahead[0];
  if (second && frame.signals[second[0]] && frame.signals[second[0]][second[1]]) {
    const [st2, dt2, nx2, sure2, q2, age2] = frame.signals[second[0]][second[1]];
    light2 = `tra ${second[2]} m: ${COLOR_NAME[st2]}` + (dt2 === null ? "" : `, ${COLOR_NAME[nx2]} tra ${Math.ceil(dt2)} s`);
    if (sure2 === false && !(typeof q2 === "number" && q2 < 0.5)) light2 += " (stima incerta)";
    light2 += qualityText(q2) + ageText(age2);
  }
  $("light2").textContent = light2;

  // Gauge
  const max = Math.max(limit + 20, 70);
  const band = $("g-band");
  let a = null, b = null, cls = "g-band";
  if (kind === "slow" || kind === "go") { a = lo ?? 0; b = hi; cls += kind === "slow" ? " slow" : ""; }
  else if (kind === "cap") { a = 0; b = hi; cls += " cap"; }
  else if (kind === "free") { a = 0; b = limit; }
  if (a !== null && b !== null && b > a) {
    const [x0, y0] = gaugePoint(a, max), [x1, y1] = gaugePoint(b, max);
    band.setAttribute("d", `M${x0} ${y0} A90 90 0 0 1 ${x1} ${y1}`);
  } else band.setAttribute("d", "");
  band.setAttribute("class", cls);
  const [nx2, ny2] = gaugePoint(speed, max);
  const needle = $("g-needle");
  needle.setAttribute("x2", 110 + (nx2 - 110) * 0.85); needle.setAttribute("y2", 115 + (ny2 - 115) * 0.85);
  const [lx, ly] = gaugePoint(limit, max);
  const lim = $("g-limit");
  lim.setAttribute("x1", 110 + (lx - 110) * 0.82); lim.setAttribute("y1", 115 + (ly - 115) * 0.82);
  lim.setAttribute("x2", 110 + (lx - 110) * 1.1); lim.setAttribute("y2", 115 + (ly - 115) * 1.1);
}

function updateStats() {
  const d = frame.stats.drivenow, n = frame.stats.normal;
  const rows = [
    ["stops", "stops", (x) => x.toFixed(2), true],
    ["brakes", "brake_events", (x) => x.toFixed(2), true],
    ["energy", "brake_energy_kj", (x) => x.toFixed(0) + " kJ", true],
    ["time", "travel_time", (x) => x.toFixed(0) + " s", true],
    ["trips", "trips", (x) => String(x), false],
  ];
  for (const [id, key, fmt, lowerBetter] of rows) {
    const cd = $("s-" + id + "-d"), cn = $("s-" + id + "-n");
    cd.textContent = d.trips ? fmt(d[key]) : "—";
    cn.textContent = n.trips ? fmt(n[key]) : "—";
    const both = d.trips && n.trips && lowerBetter;
    cd.className = both && d[key] < n[key] ? "better" : "";
    cn.className = both && n[key] < d[key] ? "better" : "";
  }
}

function updateMeta() {
  if (frame.clock) {
    // Real recording: show Hamburg's local time of that moment.
    $("clock").textContent = new Date(frame.clock * 1000).toLocaleString("it-IT", {
      timeZone: "Europe/Berlin", weekday: "short", day: "numeric", month: "short", year: "numeric",
      hour: "2-digit", minute: "2-digit", second: "2-digit" });
  } else {
    const t = Math.floor(frame.t);
    $("clock").textContent = `${String(Math.floor(t / 60)).padStart(2, "0")}:${String(t % 60).padStart(2, "0")}`;
  }
  for (const b of document.querySelectorAll("#speed-seg button")) b.classList.toggle("on", Number(b.dataset.speed) === frame.speed);
  // who cannot change the settings sees them follow the administrator's
  if (!settingsSynced || !canEdit()) {
    settingsSynced = true;
    const pen = Math.round(frame.penetration * 100);
    $("pen").value = pen; $("pen-val").textContent = pen + "%";
    if (frame.demand === null) $("demand-row").style.display = "none";
    else { $("dem").value = frame.demand; $("dem-val").textContent = Math.round(frame.demand); }
  }
}

// ---------------------------------------------------------------- data
let drawing = false;
function loadNetwork(net) {
  const first = NET === null;
  NET = net;
  // after a switch between VM and Render the map is loaded again: start clean, keep the view
  nodes.clear(); edges.clear();
  for (const n of NET.nodes) nodes.set(n.id, n);
  for (const e of NET.edges) { prepEdge(e); edges.set(e.id, e); }
  $("net-name").textContent = NET.name;
  if (first) fit();
  if (!drawing) { drawing = true; requestAnimationFrame(draw); }
}

function showFrame(f) {
  prevFrame = frame;
  frame = f;
  frameAt = performance.now();
  if (staleState !== "ok") setStale("ok");
  if (selected === null) {
    pickEquipped(false);
    if (selected !== null) view.s = Math.max(view.s, 1.4);
  }
  updateHud(); updateStats(); updateMeta();
  $("legend-peds").hidden = !f.crossings;
}

function setStale(state) {
  staleState = state;
  const hud = $("hud");
  hud.classList.toggle("stale", state !== "ok");
  hud.classList.toggle("advice-hidden", state === "hidden");
  if (state === "ok") { delete hud.dataset.reason; $("live").classList.add("on"); return; }
  $("live").classList.remove("on");
  const k = $("kind"); k.className = "kind stale";
  const icon = $("dir-icon"); if (icon) { icon.textContent = ""; icon.className = "dir"; }
  const grey = Math.round(STALE.greyMs / 1000), hide = Math.round(STALE.hideMs / 1000);
  k.textContent = "Collegamento perso";
  if (state === "grey") {
    $("advice").textContent = `Nessun dato da più di ${grey} s: il consiglio potrebbe non valere più. Guida normalmente; riprova tra qualche secondo.`;
  } else {
    hud.dataset.reason = "stale";
    $("advice").textContent = `Consiglio nascosto: nessun dato dal server da più di ${hide} s. Guida normalmente entro il limite; il consiglio torna appena riprende il collegamento.`;
    for (const id of ["target", "band", "next", "light", "light2"]) $(id).textContent = "—";
    $("g-band").setAttribute("d", "");
  }
}
function checkStale() {
  if (!frameAt) return;  // nothing shown yet
  const age = performance.now() - frameAt;
  const want = age > STALE.hideMs ? "hidden" : age > STALE.greyMs ? "grey" : "ok";
  if (want !== staleState && want !== "ok") setStale(want);
}

// Live: frames from the Python server. With VM and Render (FAILOVER) a watchdog moves the page to the next
// server only when the one in use is really down: its stream is silent for STALL_MS and /api/fleet does not
// answer twice in a row (an isolated network error does not wake Render); with the device offline it never moves.
let lastFrameAt = 0, busy = false;
function openStream() {
  if (es) es.close();
  const s = new EventSource(api() + "/api/stream");
  es = s;
  lastFrameAt = performance.now();
  s.onopen = () => { if (es === s) $("live").classList.add("on"); };
  s.onerror = () => { if (es === s) $("live").classList.remove("on"); };
  s.addEventListener("frame", (ev) => {
    if (es !== s) return;
    lastFrameAt = performance.now();
    showFrame(JSON.parse(ev.data));
  });
  s.addEventListener("field", (ev) => { if (es === s) field = JSON.parse(ev.data).field; });
  showServer();
}
// Map, administrator and stream from SERVERS[i]; throws if the server does not give the map.
async function connect(i) {
  const r = await toServer(i, "/api/network");
  if (!r.ok) throw new Error(`${SERVERS[i].name || "server"}: HTTP ${r.status}`);
  const net = await r.json();
  if (es) { es.close(); es = null; }
  $("live").classList.remove("on");
  if (i !== srv) {
    srv = i;
    // until initAdmin has checked the code on this server, the old server's answer does not count
    admin.token = null; syncAdmin();
  }
  // a new connection, maybe another simulation (Render restarts from scratch): vehicles start again
  frame = prevFrame = null; field = {}; selected = null; settingsSynced = false;
  showServer();
  loadNetwork(net);
  await initAdmin();
  openStream();
}
async function down(i) {
  if (await alive(i)) return false;
  await new Promise((res) => setTimeout(res, 5000));
  return !(await alive(i));
}
// The first server that gives the map, starting from `from`; null if none does.
async function connectFirst(from) {
  for (let n = 0; n < SERVERS.length; n++) {
    const i = (from + n) % SERVERS.length;
    try { await connect(i); return i; } catch (e) { /* next server */ }
    if (navigator.onLine === false) return null;
  }
  return null;
}
const SOON_MS = Math.min(30000, PRIMARY_RECHECK_MS);
const recheckSoon = () => { lastPrimaryCheck = Date.now() - PRIMARY_RECHECK_MS + SOON_MS; };
async function backToPrimary(force) {
  if (srv === 0 || (!force && Date.now() - lastPrimaryCheck < PRIMARY_RECHECK_MS)) return;
  lastPrimaryCheck = Date.now();
  if (await alive(0)) {
    try { await connect(0); } catch (e) { lastPrimaryCheck = Date.now(); }
  }
}
async function watchdog(forcePrimary) {
  if (busy || document.hidden && !forcePrimary) return;
  busy = true;
  try {
    await backToPrimary(forcePrimary);
    if (performance.now() - lastFrameAt < STALL_MS || navigator.onLine === false) return;
    if (!(await down(srv))) {
      // the server answers but the stream stopped (e.g. a restart): open it again on the same server
      if (performance.now() - lastFrameAt >= STALL_MS) openStream();
      return;
    }
    const got = await connectFirst((srv + 1) % SERVERS.length);
    if (got !== null && got > 0) recheckSoon();
    if (got === null) {
      // nobody answers: the badge says so, and the watchdog tries again after STALL_MS
      if (es) { es.close(); es = null; }
      $("live").classList.remove("on");
      showServer();
      lastFrameAt = performance.now();
    }
  } finally { busy = false; }
}
async function startLive() {
  setInterval(checkStale, STALE.checkMs);  // only live: a replay has no link to lose
  if (!FAILOVER) {
    await connect(0);
    return;
  }
  showServer();
  if (await connectFirst(0) === null) lastFrameAt = 0;   // the watchdog tries again in a few seconds
  if (srv > 0) recheckSoon();
  setInterval(() => watchdog(false), 5000);
  document.addEventListener("visibilitychange", () => { if (!document.hidden) watchdog(true); });
}

// Replay: a recording made by tools/record_replay.py, played back in a loop.
async function startReplay(url) {
  const data = await (await fetch(url)).json();
  loadNetwork(data.network);
  const fields = new Map(data.fields);
  const stepMs = data.dt * 1000;
  let i = 0, speed = 1, acc = 0, last = performance.now();
  const live = $("live");
  live.textContent = "REPLAY"; live.classList.add("on");
  live.title = "Registrazione della simulazione, riprodotta in ciclo";
  $("replay-note").hidden = false;
  $("replay-note").textContent = data.note;
  for (const id of ["pen-row", "demand-row"]) $(id).hidden = true;
  for (const b of document.querySelectorAll("#speed-seg button")) {
    b.onclick = () => { speed = Number(b.dataset.speed); };
  }
  const tick = (now) => {
    acc += (now - last) * speed;
    last = now;
    let next = null;
    while (acc >= stepMs) {
      acc -= stepMs;
      i = (i + 1) % data.frames.length;
      if (i === 0) { prevFrame = null; frame = null; }
      next = data.frames[i];
      if (fields.has(i)) field = fields.get(i);
    }
    if (next) {
      frameDur = stepMs / speed;
      next.speed = speed;
      showFrame(next);
    }
    requestAnimationFrame(tick);
  };
  field = fields.get(0) || {};
  data.frames[0].speed = speed;
  showFrame(data.frames[0]);
  requestAnimationFrame(tick);
}

function start() {
  resize();
  window.addEventListener("resize", resize);
  const host = document.querySelector("[data-replay]");
  return host ? startReplay(host.dataset.replay) : startLive();
}
start();

// Isometric workflow renderer (inline SVG, no libraries). Geometry is computed from the recording, never hard-coded:
// one slab per Step, laid out on an isometric grid (time axis x lane axis), connectors routed along the iso axes,
// a guard gate + levitating prism wherever a step was rejected, and a camera that eases the SVG viewBox.
// All state the renderer shows (what exists at time t) comes from the Cypher slice the caller passes in.
import { ICON, TONES, iconForAction, planeGlyph } from "./icons.js";

const A = 88, W = 44, H = 22, D = 12;          // grid pitch, slab half-width, half-height, thickness
const REST = -5, HOVER = -13;                   // slab elevation above its floor shadow
const INK = "#14161D";
const reduced = () => matchMedia("(prefers-reduced-motion: reduce)").matches;
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const r1 = (n) => Math.round(n * 10) / 10;
const proj = (gx, gy) => ({ x: (gx - gy) * A, y: ((gx + gy) * A) / 2 });
const pts = (a) => a.map((p) => `${r1(p[0])},${r1(p[1])}`).join(" ");

function roundedPath(p, r = 15) {
  let d = `M${r1(p[0].x)},${r1(p[0].y)}`;
  for (let i = 1; i < p.length - 1; i++) {
    const a = p[i - 1], b = p[i], c = p[i + 1];
    const l1 = Math.hypot(b.x - a.x, b.y - a.y), l2 = Math.hypot(c.x - b.x, c.y - b.y);
    const rr = Math.min(r, l1 / 2, l2 / 2);
    d += ` L${r1(b.x - ((b.x - a.x) / l1) * rr)},${r1(b.y - ((b.y - a.y) / l1) * rr)}` +
      ` Q${r1(b.x)},${r1(b.y)} ${r1(b.x + ((c.x - b.x) / l2) * rr)},${r1(b.y + ((c.y - b.y) / l2) * rr)}`;
  }
  const z = p[p.length - 1];
  return d + ` L${r1(z.x)},${r1(z.y)}`;
}

export function toneOf(step, agentIndex) {
  if (["rejected", "refused", "failed"].includes(step.outcome)) return "coral";
  if (["accepted", "passed"].includes(step.outcome)) return "mint";
  if (step.action === "lock_invariant" || agentIndex === 1) return "lav";
  return "neutral";
}

export class IsoView {
  /** @param {HTMLElement} container  @param {{insets:()=>{l,r,t,b}, onSelect:(seq)=>void, onGate:(seq)=>void, onToggle:(seq,open)=>void}} hooks */
  constructor(container, hooks) {
    this.box = container;
    this.hooks = hooks;
    this.steps = []; this.pos = new Map(); this.links = new Map(); this.gates = []; this.expanded = new Set();
    this.t = 0; this.sel = null; this.layers = {}; this.focus = false; this.tests = []; this.recall = 0;
    this.cam = { x: 0, y: 0, w: 1200, h: 700 };
    this.userMoved = false;
    this.raf = 0; this.drag = null; this.moved = false;
    this.svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    this.svg.setAttribute("class", "iso");
    this.svg.setAttribute("preserveAspectRatio", "xMidYMid meet");
    this.svg.setAttribute("role", "group");
    this.svg.setAttribute("aria-label", "Isometric workflow of the recorded agent steps");
    container.appendChild(this.svg);
    this.wire();
    new ResizeObserver(() => this.resized()).observe(container);
  }

  // ------------------------------------------------------------------------------------------------ build
  /** data: {steps:[{id,seq,action,outcome,agent,summary}], agents:[ids], gates:[{step,locks:[{seq,inv}],invs:[]}], links:Map(seq->[{id,name,file,kind,tests}]), tests:[{id,failingFrom}], runs:[{seq,passed,failed}], recall } */
  build(data) {
    this.steps = data.steps; this.agents = data.agents; this.links = data.links; this.tests = data.tests || [];
    this.runs = data.runs || []; this.recall = data.recall || 0; this.rawGates = data.gates || [];
    this.expanded.clear();
    // iso coordinates: time along gx, lane along gy; the lane of a step comes from its agent
    const lane = new Map(data.agents.map((a, i) => [a, i]));
    this.pos.clear();
    this.steps.forEach((s, i) => { const gy = lane.get(s.agent) ?? 0; s.gy = gy; s.gx = i; this.pos.set(s.seq, { ...proj(i, gy), gx: i, gy }); });
    this.gates = this.rawGates.map((g) => {
      const i = this.steps.findIndex((s) => s.seq === g.seq);
      const a = this.pos.get(this.steps[Math.max(0, i - 1)].seq), b = this.pos.get(g.seq);
      const mid = { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 + D - 14 };
      return { ...g, i, prev: this.steps[Math.max(0, i - 1)], mid, prism: { x: mid.x + 74, y: mid.y - 96 } };
    });
    this.render();
    this.bbox = this.computeBox();
  }

  computeBox() {
    let x0 = 1e9, y0 = 1e9, x1 = -1e9, y1 = -1e9;
    const add = (x, y, rx, ry) => { x0 = Math.min(x0, x - rx); x1 = Math.max(x1, x + rx); y0 = Math.min(y0, y - ry); y1 = Math.max(y1, y + ry); };
    for (const p of this.pos.values()) add(p.x, p.y, W + 6, H + D + 26);
    for (const g of this.gates) { add(g.mid.x, g.mid.y, 24, 24); add(g.prism.x, g.prism.y, 54, 52); }
    this.agents.forEach((a, gy) => {
      const own = this.steps.filter((s) => s.agent === a);
      if (!own.length) return;
      for (const [gx, y] of [[own[0].gx - 0.62, gy + 0.55], [own[own.length - 1].gx + 0.62, gy - 0.55], [own[0].gx - 0.62, gy - 0.55], [own[own.length - 1].gx + 0.62, gy + 0.55]]) { const p = proj(gx, y); add(p.x, p.y + D + 6, 4, 10); }
    });
    return { x0, y0, x1, y1 };
  }

  render() {
    const steps = this.steps;
    const lanes = this.agents.map((a, gy) => {
      const own = steps.filter((s) => s.agent === a);
      if (!own.length) return "";
      const g0 = own[0].gx - 0.62, g1 = own[own.length - 1].gx + 0.62;
      const poly = [proj(g0, gy - 0.55), proj(g1, gy - 0.55), proj(g1, gy + 0.55), proj(g0, gy + 0.55)];
      const tone = gy === 0 ? "#D9DDE8" : gy === 1 ? "#CFC6FB" : "#B4E7B6";
      return `<polygon class="lane" points="${pts(poly.map((p) => [p.x, p.y + D + 6]))}" fill="${tone}" fill-opacity=".28" stroke="${tone}" stroke-width="1.25"/>` +
        `<text class="lane-cap" data-x="${r1((poly[2].x + poly[3].x) / 2)}" data-y="${r1((poly[2].y + poly[3].y) / 2 + D + 22)}">${esc(a)}</text>`;
    }).join("");
    const ghosts = steps.map((s) => { const p = this.pos.get(s.seq);
      return `<polygon class="ghost" points="${pts([[p.x, p.y + D - H], [p.x + W, p.y + D], [p.x, p.y + D + H], [p.x - W, p.y + D]])}"/>`; }).join("");
    // connectors on the floor plane, routed along the iso axes (lane axis first, then time axis)
    const links = [];
    for (let i = 0; i < steps.length - 1; i++) {
      const a = steps[i], b = steps[i + 1], pa = this.pos.get(a.seq), pb = this.pos.get(b.seq);
      const gate = this.gates.find((g) => g.seq === b.seq);
      const route = (from, to) => {
        const p = [{ x: from.x, y: from.y + D }];
        if (from.gy !== undefined && to.gy !== undefined && from.gy !== to.gy) { const c = proj(from.gx, to.gy); p.push({ x: c.x, y: c.y + D }); }
        p.push({ x: to.x, y: to.y + D });
        return roundedPath(p);
      };
      if (gate) {
        const m = { x: gate.mid.x, y: gate.mid.y + 14 };
        links.push({ to: a.seq === steps[gate.i - 1].seq ? a.seq : a.seq, from: a.seq, at: a.seq, d: roundedPath([{ x: pa.x, y: pa.y + D }, m]), kind: "in", gate });
        links.push({ to: b.seq, from: a.seq, at: b.seq, d: roundedPath([m, { x: pb.x, y: pb.y + D }]), kind: "blocked", gate });
      } else {
        links.push({ to: b.seq, from: a.seq, at: b.seq, d: route({ ...pa }, { ...pb }), kind: b.outcome === "accepted" || b.outcome === "passed" ? "ok" : "plain" });
      }
    }
    this.linkEls = links;
    const linkSvg = links.map((l, i) => `<g class="link ${l.kind}" data-i="${i}" data-at="${l.at}"><path class="base" d="${l.d}" pathLength="1"/><path class="beads" d="${l.d}"/></g>`).join("");
    // junctions (+/-) sit on the connector arriving at a step that has linked code
    const junc = steps.filter((s) => (this.links.get(s.seq) || []).length).map((s) => {
      const i = steps.indexOf(s), l = links.findIndex((x) => x.at === s.seq && x.from === (steps[i - 1] || {}).seq);
      if (i === 0 || l < 0) return "";
      return `<g class="junction" data-j="${s.seq}" data-l="${l}" role="button" tabindex="0" aria-label="Show code linked to step ${s.seq}"><circle r="8"/><path class="jh" d="M-3.4,0H3.4"/><path class="jv" d="M0,-3.4V3.4"/></g>`;
    }).join("");
    const slabs = [...steps].sort((a, b) => this.pos.get(a.seq).y - this.pos.get(b.seq).y).map((s) => this.slab(s)).join("");
    const gates = this.gates.map((g, k) => this.gateSvg(g, k)).join("");
    const grid = this.testGrid();
    this.svg.innerHTML = `<defs><pattern id="hatch" width="5" height="5" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">` +
      `<line x1="0" y1="0" x2="0" y2="5" stroke="${INK}" stroke-width="1" opacity=".32"/></pattern></defs>` +
      `<g class="world"><g class="L-agents">${lanes}${ghosts}</g><g class="L-agents links">${linkSvg}</g>` +
      `<g class="L-tests">${grid}</g><g class="L-memory">${this.recallSvg()}</g>` +
      `<g class="L-evidence arcs">${this.arcs()}</g>` +
      `<g class="L-agents steps">${slabs}</g><g class="L-evidence gates">${gates}</g>` +
      `<g class="L-agents junctions">${junc}</g><g class="L-code pills"></g><g class="labels"></g><g class="fx"></g></g>`;
    this.world = this.svg.querySelector(".world");
    this.buildLabels();
    this.setLayers(this.layers);
  }

  slab(s) {
    const p = this.pos.get(s.seq), tn = TONES[toneOf(s, s.gy)];
    const icon = iconForAction(s.action);
    const run = this.runs.find((r) => r.seq === s.seq);
    const gate = this.gates.find((g) => g.seq === s.seq);
    const badge = run && run.failed > 0 ? { n: run.failed, why: `${run.failed} failing tests` } :
      gate ? { n: gate.invs.length, why: `blocked by ${gate.invs.length} invariant${gate.invs.length === 1 ? "" : "s"}` } : null;
    const top = [[0, -H], [W, 0], [0, H], [-W, 0]];
    return `<g class="step" data-seq="${s.seq}" transform="translate(${r1(p.x)},${r1(p.y)})" tabindex="0" role="button" ` +
      `aria-label="Step ${s.seq} ${esc(s.action)}, ${esc(s.outcome)}">` +
      `<polygon class="halo" points="${pts([[0, D - H * 1.55], [W * 1.5, D], [0, D + H * 1.55], [-W * 1.5, D]])}"/>` +
      `<ellipse class="shadow" cx="0" cy="${D + 2}" rx="${W * 0.92}" ry="${H * 0.9}"/>` +
      `<g class="lift"><g class="walls" stroke="${INK}" stroke-width="1.5" stroke-linejoin="round">` +
      `<polygon points="${pts([[-W, 0], [0, H], [0, H + D], [-W, D]])}" fill="${tn.l}"/>` +
      `<polygon points="${pts([[0, H], [W, 0], [W, D], [0, H + D]])}" fill="${tn.r}"/>` +
      `<polygon points="${pts([[0, H], [W, 0], [W, D], [0, H + D]])}" fill="url(#hatch)" stroke="none"/>` +
      `<polygon class="top" points="${pts(top)}" fill="${tn.t}"/></g>` +
      `<g class="glyph" transform="translate(0,1)">${planeGlyph(icon, 0.8, tn.a)}</g>` +
      (badge ? `<g class="badge L-evidence" transform="translate(${W - 8},-8)"><title>${esc(badge.why)}</title><circle r="9.5"/><text y="3.6">${badge.n}</text></g>` : "") +
      `</g></g>`;
  }

  gateSvg(g, k) {
    const inv = g.invs.map((i) => "#" + (i.seq ?? i.id)).join(", ");
    const px = g.prism.x, py = g.prism.y;
    return `<g class="gate" data-gate="${g.seq}" role="button" tabindex="0" aria-label="Guard gate before step ${g.seq}: invariants ${esc(inv)}">` +
      `<line class="tether" x1="${r1(g.mid.x)}" y1="${r1(g.mid.y - 14)}" x2="${r1(px)}" y2="${r1(py + 40)}"/>` +
      `<g class="prism" transform="translate(${r1(px)},${r1(py)})"><ellipse class="ring" cx="0" cy="40" rx="46" ry="23"/>` +
      `<ellipse class="ring r2" cx="0" cy="40" rx="46" ry="23"/>` +
      `<g class="bob" stroke="${INK}" stroke-width="1.5" stroke-linejoin="round">` +
      `<polygon points="-30,8 0,23 0,45 -30,30" fill="#CFC6FB"/><polygon points="0,23 30,8 30,30 0,45" fill="#B5A8F7"/>` +
      `<polygon points="0,23 30,8 30,30 0,45" fill="url(#hatch)" stroke="none"/><polygon points="0,-7 30,8 0,23 -30,8" fill="#E8E3FE"/>` +
      `<g class="shield" transform="translate(-11,-33) scale(.92)">${ICON.shield}<path class="x" d="M9 9l6 6M15 9l-6 6"/></g>` +
      `</g></g>` +
      `<g class="diamond" transform="translate(${r1(g.mid.x)},${r1(g.mid.y)})"><g class="dflash"><rect x="-13" y="-13" width="26" height="26" rx="4" transform="rotate(45)"/>` +
      `<path d="M-5,-5L5,5M5,-5L-5,5" class="cross"/></g></g></g>`;
  }

  arcs() {
    const out = [];
    for (const g of this.gates) for (const lk of g.locks) {
      const p = this.pos.get(lk.seq);
      if (!p) continue;
      const x0 = p.x, y0 = p.y - 18, x1 = g.prism.x - 8, y1 = g.prism.y + 28;
      out.push(`<path class="arc" data-at="${lk.seq}" d="M${r1(x0)},${r1(y0)} C${r1(x0)},${r1(Math.min(y0, y1) - 60)} ${r1(x1 - 40)},${r1(y1 - 30)} ${r1(x1)},${r1(y1)}"/>`);
    }
    return out.join("");
  }

  testGrid() {
    if (!this.tests.length) return "";
    const b = this.computeBox();
    const cols = 8, org = { x: b.x0 + 4, y: b.y1 - 40 };
    const cells = this.tests.map((tc, i) => {
      const gx = i % cols, gy = Math.floor(i / cols);
      const x = org.x + (gx - gy) * 20 + 80, y = org.y - 118 + (gx + gy) * 10;
      return `<g class="tcube" data-test="${esc(tc.id)}" transform="translate(${r1(x)},${r1(y)})"><title>${esc(tc.name)}</title>` +
        `<polygon class="l" points="-9,0 0,4.5 0,10.5 -9,6"/><polygon class="r" points="0,4.5 9,0 9,6 0,10.5"/><polygon class="t" points="0,-4.5 9,0 0,4.5 -9,0"/></g>`;
    }).join("");
    return cells + `<text class="grid-cap" data-x="${r1(org.x + 78)}" data-y="${r1(org.y - 140)}" id="tests-cap"></text>`;
  }

  recallSvg() {
    if (!this.recall) return "";
    const b = this.computeBox();
    const x = b.x1 - 60, y = b.y0 + 40;
    return `<g class="recall" transform="translate(${r1(x)},${r1(y)})"><polygon points="-30,8 0,23 0,35 -30,20" fill="#DCEB6E" stroke="${INK}" stroke-width="1.5"/>` +
      `<polygon points="0,23 30,8 30,20 0,35" fill="#C7DA4B" stroke="${INK}" stroke-width="1.5"/><polygon points="0,-7 30,8 0,23 -30,8" fill="#EEF998" stroke="${INK}" stroke-width="1.5" stroke-dasharray="4 3"/>` +
      `</g><text class="lab-sm" data-x="${r1(x)}" data-y="${r1(y + 54)}">${this.recall} vector recalls (synthetic)</text>`;
  }

  // ------------------------------------------------------------------------------------------------ labels (constant screen size)
  buildLabels() {
    const box = this.svg.querySelector(".labels");
    const items = this.steps.map((s) => ({ seq: s.seq, text: `#${s.seq} ${s.action}`, tone: toneOf(s, s.gy) }));
    box.innerHTML = items.map((it) => `<g class="lab" data-lab="${it.seq}"><rect height="20" rx="10"/><circle r="3.5" cx="11" cy="10" fill="${TONES[it.tone].a}"/>` +
      `<text x="20" y="14">${esc(it.text)}</text></g>`).join("") +
      this.gates.map((g) => `<g class="lab guard" data-labg="${g.seq}"><rect height="20" rx="10"/><text x="12" y="14">GUARD · invariant ${esc(g.invs.map((i) => "#" + (i.seq ?? i.id)).join(", "))}</text></g>`).join("") +
      this.gates.map((g) => `<g class="lab gatelab" data-labgg="${g.seq}"><text x="0" y="0" text-anchor="middle">Invariant ${esc(g.invs.map((i) => "#" + (i.seq ?? i.id)).join(", "))} check?</text></g>`).join("");
    this.svg.querySelectorAll(".lab:not(.gatelab) rect").forEach((r) => { const t = r.parentNode.querySelector("text"); r.setAttribute("width", Math.ceil(t.getComputedTextLength?.() || t.textContent.length * 6.4) + 30); });
    this.placeLabels();
  }

  /** Greedy placement in SCREEN space so labels never sit on a slab or on each other. */
  placeLabels() {
    const k = this.k();
    const rects = [];
    const hit = (r) => rects.reduce((n, q) => n + (Math.max(0, Math.min(r.x1, q.x1) - Math.max(r.x0, q.x0)) * Math.max(0, Math.min(r.y1, q.y1) - Math.max(r.y0, q.y0)) > 4 ? 1 : 0), 0);
    for (const p of this.pos.values()) rects.push({ x0: (p.x - W) * k, x1: (p.x + W) * k, y0: (p.y - H - 8) * k, y1: (p.y + H + D + 6) * k });
    for (const g of this.gates) { rects.push({ x0: (g.mid.x - 16) * k, x1: (g.mid.x + 16) * k, y0: (g.mid.y - 16) * k, y1: (g.mid.y + 16) * k });
      rects.push({ x0: (g.prism.x - 34) * k, x1: (g.prism.x + 34) * k, y0: (g.prism.y - 36) * k, y1: (g.prism.y + 48) * k }); }
    const fr = this.free(), fx0 = this.cam.x * k + fr.l + 4, fx1 = this.cam.x * k + fr.l + fr.w - 4, fy0 = this.cam.y * k + fr.t + 4, fy1 = this.cam.y * k + fr.t + fr.h - 4;
    this.svg.querySelectorAll(".lane-cap").forEach((el) => { const x = Number(el.dataset.x) * k, hw = el.textContent.length * 4.2 + 6; rects.push({ x0: x - hw, x1: x + hw, y0: Number(el.dataset.y) * k - 14, y1: Number(el.dataset.y) * k + 4 }); });
    const place = (el, cx, cy, w, h, cands, keepRect = true) => {
      let best = null;
      for (const [dx, dy] of cands) {
        const r = { x0: cx + dx - w / 2, x1: cx + dx + w / 2, y0: cy + dy - h / 2, y1: cy + dy + h / 2 };
        const out = r.x0 < fx0 || r.x1 > fx1 || r.y0 < fy0 || r.y1 > fy1;
        const n = hit(r) + (out ? 20 : 0);
        if (!best || n < best.n) best = { n, r, dx, dy };
        if (n === 0) break;
      }
      if (keepRect) rects.push(best.r);
      el.dataset.wx = r1((cx + best.dx - w / 2) / k); el.dataset.wy = r1((cy + best.dy - h / 2) / k);
    };
    for (const s of this.steps) {
      const el = this.svg.querySelector(`[data-lab="${s.seq}"]`), p = this.pos.get(s.seq);
      const w = Number(el.querySelector("rect").getAttribute("width")), h = 20;
      const cx = p.x * k, cy = p.y * k, rx = W * k, ry = (H + D) * k;
      place(el, cx, cy, w, h, [[0, -ry - 6], [rx * 0.9 + w / 2 - 4, -ry * 0.7], [-rx * 0.9 - w / 2 + 4, -ry * 0.7], [0, ry + 20], [rx + w / 2, ry * 0.4],
        [-rx - w / 2, ry * 0.4], [rx * 0.6 + w / 2, -ry - 16], [-rx * 0.6 - w / 2, ry + 18]]);
    }
    for (const g of this.gates) {
      const el = this.svg.querySelector(`[data-labg="${g.seq}"]`), w = Number(el.querySelector("rect").getAttribute("width"));
      place(el, g.prism.x * k, g.prism.y * k, w, 20, [[w / 2 + 38, -6], [-w / 2 - 38, -6], [0, -62]]);
      const gl = this.svg.querySelector(`[data-labgg="${g.seq}"]`), gw = 150;
      place(gl, g.mid.x * k, g.mid.y * k, gw, 16, [[0, 34], [0, -34], [gw / 2 + 24, 8], [-gw / 2 - 24, 8]]);
      gl.dataset.wx = Number(gl.dataset.wx) + gw / 2 / k; gl.dataset.wy = Number(gl.dataset.wy) + 12 / k;
    }
    this.positionLabels();
  }

  positionLabels() {
    const k = this.k(), inv = 1 / k;
    this.svg.classList.toggle("sparse", k < 0.55);
    this.svg.querySelectorAll(".lab").forEach((el) => {
      const x = Number(el.dataset.wx), y = Number(el.dataset.wy);
      if (!Number.isNaN(x)) el.setAttribute("transform", `translate(${x},${y}) scale(${r1(inv * 1000) / 1000})`);
    });
    this.svg.querySelectorAll("[data-x]").forEach((el) => el.setAttribute("transform", `translate(${el.dataset.x},${el.dataset.y}) scale(${r1(inv * 1000) / 1000})`));
    this.svg.querySelectorAll(".pills > g").forEach((el) => el.setAttribute("transform", `translate(${el.dataset.ax},${el.dataset.ay}) scale(${r1(inv * 1000) / 1000})`));
  }

  // ------------------------------------------------------------------------------------------------ pills for expanded junctions
  renderPills() {
    const g = this.svg.querySelector(".pills");
    const k = this.k(), fr = this.free(), right = this.cam.x * k + fr.l + fr.w - 8;
    g.innerHTML = [...this.expanded].map((seq) => {
      const p = this.pos.get(seq), all = this.links.get(seq) || [], list = all.slice(0, 5), more = all.length - list.length;
      const labelOf = (l) => `${l.name}${this.layers.files ? "  " + l.file : ""}${l.tests ? "  \u00b7  " + l.tests + " tests" : ""}`;
      const widths = list.map((l) => Math.ceil(labelOf(l).length * 6.2) + 28);
      const flip = p.x * k + 30 + Math.max(0, ...widths) > right;
      const x0 = (w) => (flip ? -30 - w : 30);
      const rows = list.map((l, i) => {
        const c = l.kind === "modified" ? "#0F7A56" : l.kind === "proposed" ? "#D92D3A" : "#14161D", y = -44 - i * 24, w = widths[i], x = x0(w);
        return `<g class="pill" data-sym="${esc(l.id)}"><path class="leader" d="M0,0 L${flip ? -28 : 28},${y}"/>` +
          `<rect x="${x}" y="${y - 10}" width="${w}" height="20" rx="10"/><circle cx="${x + 11}" cy="${y}" r="3.5" fill="${c}"/><text x="${x + 20}" y="${y + 3.6}">${esc(labelOf(l))}</text></g>`;
      }).join("") + (more > 0 ? `<g class="pill more"><rect x="${x0(58)}" y="${-44 - list.length * 24 - 10}" width="58" height="20" rx="10"/><text x="${x0(58) + 10}" y="${-44 - list.length * 24 + 3.6}">+${more} more</text></g>` : "");
      return `<g data-ax="${r1(p.x)}" data-ay="${r1(p.y - H - 4)}">${rows}</g>`;
    }).join("");
    this.positionLabels();
  }

  toggle(seq) {
    const open = !this.expanded.has(seq);
    open ? this.expanded.add(seq) : this.expanded.delete(seq);
    const j = this.svg.querySelector(`.junction[data-j="${seq}"]`);
    if (j) j.classList.toggle("open", open);
    this.renderPills();
    this.hooks.onToggle?.(seq, open);
  }

  // ------------------------------------------------------------------------------------------------ time
  /** Reveal everything at or before t. `animate` plays the arrival choreography for newly shown steps. */
  setT(t, { animate = true, testsFailing = null, health = null } = {}) {
    const prev = this.t;
    this.t = t;
    const fresh = this.steps.filter((s) => s.seq > prev && s.seq <= t);
    const play = animate && !reduced() && fresh.length > 0 && fresh.length <= 3 && t > prev;
    this.svg.querySelectorAll(".step").forEach((el) => {
      const seq = Number(el.dataset.seq);
      el.classList.toggle("future", seq > t);
      el.classList.toggle("active", seq === t);
      if (play && fresh.some((s) => s.seq === seq)) this.once(el.querySelector(".lift"), "enter");
    });
    this.linkEls.forEach((l, i) => {
      const el = this.svg.querySelector(`.link[data-i="${i}"]`);
      const on = l.at <= t;
      el.classList.toggle("on", on);
      el.classList.toggle("latest", on && l.at === t);
      if (play && on && l.at > prev) { this.once(el, "draw"); this.bead(l.d, l.kind === "blocked" ? "#E5484D" : l.kind === "ok" ? "#149B6B" : INK, l.kind === "blocked" ? 0.9 : 0.7); }
    });
    this.svg.querySelectorAll(".junction").forEach((el) => {
      const seq = Number(el.dataset.j), l = this.linkEls[Number(el.dataset.l)];
      const p = this.pathMid(l.d);
      el.setAttribute("transform", `translate(${r1(p.x)},${r1(p.y)})`);
      el.classList.toggle("future", seq > t);
    });
    this.svg.querySelectorAll(".arc").forEach((el) => el.classList.toggle("on", Number(el.dataset.at) <= t));
    for (const g of this.gates) {
      const el = this.svg.querySelector(`.gate[data-gate="${g.seq}"]`);
      const armed = t >= g.prev.seq && t >= Math.min(...g.locks.map((x) => x.seq), g.prev.seq);
      el.classList.toggle("future", !armed);
      el.classList.toggle("tripped", t >= g.seq);
      const was = prev >= g.seq;
      if (play && t >= g.seq && !was) this.guardFire(g);
    }
    for (const lab of this.svg.querySelectorAll(".lab")) {
      const seq = Number(lab.dataset.lab ?? lab.dataset.labg ?? lab.dataset.labgg);
      lab.classList.toggle("future", seq > t && lab.dataset.lab !== undefined);
    }
    for (const lab of this.svg.querySelectorAll(".lab.guard, .lab.gatelab")) {
      const g = this.gates.find((x) => String(x.seq) === (lab.dataset.labg ?? lab.dataset.labgg));
      lab.classList.toggle("future", t < g.prev.seq);
    }
    this.svg.dataset.t = t;
    this.markLabels();
    if (testsFailing) this.paintTests(testsFailing, health);
  }

  paintTests(failing, health) {
    this.svg.querySelectorAll(".tcube").forEach((c) => c.classList.toggle("fail", failing.has(c.dataset.test)));
    const cap = this.svg.querySelector("#tests-cap");
    if (cap) cap.textContent = health ? `${health.passed}/${health.total} tests pass` : "tests (no run yet)";
  }

  guardFire(g) {
    const ring = this.svg.querySelector(`.gate[data-gate="${g.seq}"] .prism`);
    const step = this.svg.querySelector(`.step[data-seq="${g.seq}"]`);
    const pa = this.pos.get(g.prev.seq);
    // a crimson packet runs from the previous step into the diamond, then up the tether into the prism
    this.bead(roundedPath([{ x: pa.x, y: pa.y + D - 6 }, { x: g.mid.x, y: g.mid.y }, { x: g.prism.x, y: g.prism.y + 34 }], 10), "#E5484D", 0.9, 6);
    setTimeout(() => {
      this.once(ring, "shock"); this.once(this.svg.querySelector(`.gate[data-gate="${g.seq}"] .diamond`), "flash");
      if (step) this.once(step, "recoil");
    }, 650);
  }

  once(el, cls) {
    if (!el) return;
    el.classList.remove(cls); void el.getBoundingClientRect();
    el.classList.add(cls);
    const done = () => { el.classList.remove(cls); el.removeEventListener("animationend", done); };
    el.addEventListener("animationend", done);
    setTimeout(() => el.classList.remove(cls), 1800);
  }

  bead(d, color, dur = 0.7, r = 4.5) {
    if (reduced()) return;
    const fx = this.svg.querySelector(".fx");
    const c = document.createElementNS("http://www.w3.org/2000/svg", "circle");
    c.setAttribute("r", r); c.setAttribute("fill", color); c.setAttribute("stroke", "#fff"); c.setAttribute("stroke-width", 1.5);
    c.innerHTML = `<animateMotion dur="${dur}s" path="${d}" fill="freeze" calcMode="spline" keyTimes="0;1" keySplines=".4 0 .2 1"/>`;
    fx.appendChild(c);
    setTimeout(() => c.remove(), dur * 1000 + 250);
  }

  pathMid(d) {
    const p = document.createElementNS("http://www.w3.org/2000/svg", "path");
    p.setAttribute("d", d);
    const m = p.getPointAtLength(p.getTotalLength() / 2);
    return { x: m.x, y: m.y };
  }

  select(seq, { focus = false } = {}) {
    this.sel = seq;
    this.svg.querySelectorAll(".step").forEach((el) => el.classList.toggle("sel", seq !== null && Number(el.dataset.seq) === seq));
    this.markLabels();
    if (seq !== null) { this.expand(seq); if (focus) this.focusStep(seq); }
  }
  markLabels() {
    this.svg.querySelectorAll(".lab[data-lab]").forEach((l) => { const s = Number(l.dataset.lab); l.classList.toggle("on", s === this.t || s === this.sel); });
  }
  expand(seq) { if ((this.links.get(seq) || []).length && !this.expanded.has(seq)) { this.expanded.add(seq); this.svg.querySelector(`.junction[data-j="${seq}"]`)?.classList.add("open"); this.renderPills(); } }

  setLayers(layers) {
    this.layers = layers;
    this.svg.dataset.off = Object.entries(layers).filter(([, on]) => !on).map(([k]) => k).join(" ");
    this.svg.classList.toggle("focus", this.focus);
    this.renderPills();
  }
  setFocus(on) { this.focus = on; this.svg.classList.toggle("focus", on); }

  /** Light up a set of steps (a causal chain) and dim the rest; an empty list clears it. */
  mark(seqs) {
    const set = new Set(seqs);
    this.svg.classList.toggle("marking", set.size > 0);
    this.svg.querySelectorAll(".step").forEach((el) => el.classList.toggle("marked", set.has(Number(el.dataset.seq))));
  }

  highlightSymbol(id) {
    this.svg.querySelectorAll(".pill").forEach((p) => p.classList.toggle("spot", p.dataset.sym === id));
  }

  // ------------------------------------------------------------------------------------------------ camera
  k() { return this.box.clientWidth / this.cam.w || 1; }
  apply() {
    const c = this.cam;
    this.svg.setAttribute("viewBox", `${r1(c.x)} ${r1(c.y)} ${r1(c.w)} ${r1(c.h)}`);
    this.positionLabels();
  }
  free() {
    const i = this.hooks.insets ? this.hooks.insets() : { l: 0, r: 0, t: 0, b: 0 };
    const w = this.box.clientWidth, h = this.box.clientHeight;
    return { ...i, w: Math.max(120, w - i.l - i.r), h: Math.max(120, h - i.t - i.b) };
  }
  fitCam() {
    const f = this.free(), b = this.bbox, pad = 22;
    const bw = b.x1 - b.x0 + pad * 2, bh = b.y1 - b.y0 + pad * 2;
    const k = Math.min(f.w / bw, f.h / bh, 1.5);
    const w = this.box.clientWidth / k, h = this.box.clientHeight / k;
    return { k, x: (b.x0 + b.x1) / 2 - (f.l + f.w / 2) / k, y: (b.y0 + b.y1) / 2 - (f.t + f.h / 2) / k, w, h };
  }
  fit({ animate = true } = {}) {
    if (!this.bbox || !this.box.clientWidth) return;
    this.userMoved = false;
    this.animateTo(this.fitCam(), animate);
    this.afterCam(animate ? 480 : 0);
  }
  afterCam(ms) { clearTimeout(this.lt); this.lt = setTimeout(() => { this.placeLabels(); if (this.expanded.size) this.renderPills(); }, ms + 20); }

  focusStep(seq) {
    const p = this.pos.get(seq);
    if (!p) return;
    const f = this.free(), k = Math.min(1.6, Math.max(this.fitCam().k * 1.5, this.k()));
    const w = this.box.clientWidth / k, h = this.box.clientHeight / k;
    this.userMoved = true;
    this.animateTo({ x: p.x - (f.l + f.w / 2) / k, y: p.y - 10 - (f.t + f.h / 2) / k, w, h });
  }
  zoomBy(factor, cx = null, cy = null) {
    const rect = this.box.getBoundingClientRect(), k0 = this.k();
    const sx = cx ?? this.free().l + this.free().w / 2, sy = cy ?? this.free().t + this.free().h / 2;
    const k = Math.min(3, Math.max(0.18, k0 * factor));
    const wx = this.cam.x + sx / k0, wy = this.cam.y + sy / k0;
    const w = rect.width / k, h = rect.height / k;
    this.userMoved = true;
    return { x: wx - sx / k, y: wy - sy / k, w, h };
  }
  animateTo(target, animate = true) {
    cancelAnimationFrame(this.raf);
    const from = { ...this.cam }, to = { x: target.x, y: target.y, w: target.w, h: target.h };
    if (!animate || reduced()) { this.cam = to; this.apply(); return; }
    const t0 = performance.now(), dur = 460, ease = (u) => (u < 0.5 ? 4 * u * u * u : 1 - Math.pow(-2 * u + 2, 3) / 2);
    const step = (now) => {
      const u = Math.min(1, (now - t0) / dur), e = ease(u);
      // interpolate scale geometrically so zooming feels even
      const kf = this.box.clientWidth / from.w, kt = this.box.clientWidth / to.w, k = kf * Math.pow(kt / kf, e);
      const cxf = from.x + from.w / 2, cyf = from.y + from.h / 2, cxt = to.x + to.w / 2, cyt = to.y + to.h / 2;
      const cx = cxf + (cxt - cxf) * e, cy = cyf + (cyt - cyf) * e, w = this.box.clientWidth / k, h = w * (to.h / to.w);
      this.cam = { x: cx - w / 2, y: cy - h / 2, w, h };
      this.apply();
      if (u < 1) this.raf = requestAnimationFrame(step); else { this.cam = to; this.apply(); }
    };
    this.raf = requestAnimationFrame(step);
  }
  resized() {
    if (!this.bbox || !this.box.clientWidth) return;
    if (!this.userMoved) { this.cam = (({ x, y, w, h }) => ({ x, y, w, h }))(this.fitCam()); this.apply(); this.afterCam(0); return; }
    const k = this.k(), w = this.box.clientWidth / k, h = this.box.clientHeight / k;
    this.cam = { ...this.cam, w, h }; this.apply();
  }

  // ------------------------------------------------------------------------------------------------ pointer wiring
  wire() {
    const svg = this.svg;
    svg.addEventListener("wheel", (e) => {
      e.preventDefault();
      const rect = this.box.getBoundingClientRect();
      const target = this.zoomBy(Math.exp(-e.deltaY * 0.0016), e.clientX - rect.left, e.clientY - rect.top);
      this.cam = target; this.apply(); this.afterCam(120);
    }, { passive: false });
    svg.addEventListener("pointerdown", (e) => {
      if (e.button !== 0) return;
      this.drag = { x: e.clientX, y: e.clientY, cam: { ...this.cam }, k: this.k() };
      this.moved = false;
    });
    window.addEventListener("pointermove", (e) => {
      if (!this.drag) return;
      const dx = e.clientX - this.drag.x, dy = e.clientY - this.drag.y;
      if (!this.moved && Math.hypot(dx, dy) < 5) return;
      if (!this.moved) { this.moved = true; this.svg.classList.add("panning"); cancelAnimationFrame(this.raf); }
      this.userMoved = true;
      this.cam = { ...this.drag.cam, x: this.drag.cam.x - dx / this.drag.k, y: this.drag.cam.y - dy / this.drag.k };
      this.apply();
    });
    window.addEventListener("pointerup", () => { if (this.drag && this.moved) this.afterCam(0); this.drag = null; this.svg.classList.remove("panning"); });
    svg.addEventListener("click", (e) => {
      if (this.moved) { this.moved = false; return; }
      const j = e.target.closest(".junction"); if (j) { this.toggle(Number(j.dataset.j)); return; }
      const g = e.target.closest(".gate"); if (g) { this.hooks.onGate?.(Number(g.dataset.gate)); return; }
      const s = e.target.closest(".step"); if (s) { const seq = Number(s.dataset.seq); if (seq <= this.t) { this.hooks.onSelect?.(seq); } return; }
      const p = e.target.closest(".pill"); if (p) { this.hooks.onSymbol?.(p.dataset.sym); return; }
    });
    svg.addEventListener("keydown", (e) => {
      if (e.key !== "Enter" && e.key !== " ") return;
      const el = e.target.closest?.(".step, .gate, .junction");
      if (!el) return;
      e.preventDefault(); e.stopPropagation();
      el.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    });
  }
}

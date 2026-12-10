// Blackbox.relate, act 2: the causal event graph. Everything on screen is a Cypher result from the committed trace store
// (stores/trace.rl), opened in Relate WASM. Statements that come from the Python code (questions, cones, diffs) are shipped in
// data/questions.json, exported from blackbox/trace/questions.py, so the browser shows the text the tests ran.
import cytoscape from "./vendor/cytoscape/cytoscape.esm.min.js";
import { TraceClient } from "./trace-client.js";
import { iconSvg, previewSvg } from "./icons.js";

const $ = (sel, root = document) => root.querySelector(sel);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const WASM_VERSION = "1.5.0";
const DX = 6, ROW = 24, LANE = 205;
const ROWS = { message: 0, tool_call: 1, tool_result: 2, file_read: 3, file_write: 4, test_run: 5, error: 6, commit: 7 };
const SHAPE = { message: "round-rectangle", tool_call: "ellipse", tool_result: "ellipse", file_read: "rhomboid", file_write: "tag", test_run: "barrel", error: "octagon", commit: "star" };
const KIND_ICON = { message: "bulb", tool_call: "bolt", tool_result: "func", file_read: "search", file_write: "diff", test_run: "flask", error: "alert", commit: "check" };
const AGENT_FILL = ["#E8E3FE", "#D5F5D6", "#EEF998", "#FFE0E2"];
const CLASS_FILL = { contributing: "#D5F5D6", no_op: "#F8B9BD", reverted: "#B5A8F7", unused: "#EEF998" };
const CLASS_NOTE = { contributing: "upstream of the final outcome", no_op: "changed nothing", reverted: "work another agent discarded", unused: "not upstream of the outcome" };

const S = { db: null, Q: null, runs: [], run: "planted", events: [], bySeq: new Map(), agents: [], head: 0, t: 0, sel: null, layers: { edges: true, hazards: false, waste: false },
  mode: "graph", haz: { stale: [], clobbered: [], loops: new Set(), hallu: new Set(), seqs: new Set() }, tab: "inspect", token: 0, playing: false, timer: null,
  cmp: null, askId: null, lastRows: null, storage: "", cones: null, health: null };

// ------------------------------------------------------------------------------------------------ graph
class TraceGraph {
  constructor(container) {
    this.cy = cytoscape({ container, elements: [], minZoom: 0.05, maxZoom: 4, boxSelectionEnabled: false, autoungrabify: true, style: [
      { selector: "node", style: { "background-color": "data(fill)", "border-color": "#14161D", "border-width": 1.5, width: 22, height: 22, shape: "data(shape)", "overlay-opacity": 0, label: "" } },
      { selector: "node[kind = 'file_write']", style: { width: 28, height: 24 } },
      { selector: "node[kind = 'commit']", style: { width: 34, height: 34 } },
      { selector: "node[kind = 'test_run']", style: { width: 27, height: 24 } },
      { selector: "node.err", style: { "border-color": "#D92D3A", "border-width": 2.5 } },
      { selector: "node.dim", style: { opacity: 0.16 } },
      { selector: "node.future", style: { display: "none" } },
      { selector: "node.anc", style: { "border-color": "#4A3FB0", "border-width": 3.5, "underlay-color": "#B5A8F7", "underlay-opacity": 0.55, "underlay-padding": 5 } },
      { selector: "node.desc", style: { "border-color": "#D92D3A", "border-width": 3.5, "underlay-color": "#F8B9BD", "underlay-opacity": 0.6, "underlay-padding": 5 } },
      { selector: "node.hit", style: { "border-color": "#14161D", "border-width": 4, "underlay-color": "#E4FA70", "underlay-opacity": 0.95, "underlay-padding": 7, "z-index": 30 } },
      { selector: "node.haz", style: { "border-color": "#D92D3A", "border-width": 3.5, "underlay-color": "#FFE0E2", "underlay-opacity": 0.9, "underlay-padding": 6 } },
      { selector: "node.loop", style: { "border-style": "double", "border-width": 4 } },
      { selector: "node:selected", style: { "border-color": "#14161D", "border-width": 4, "underlay-color": "#E4FA70", "underlay-opacity": 0.95, "underlay-padding": 7 } },
      { selector: "edge", style: { width: 1.5, "line-color": "#9AA2BD", "target-arrow-color": "#9AA2BD", "target-arrow-shape": "triangle", "arrow-scale": 0.7, "curve-style": "bezier", opacity: 0.4, "overlay-opacity": 0 } },
      { selector: "edge[rule = 'workspace']", style: { "line-style": "dashed", opacity: 0.22 } },
      { selector: "edge[rule = 'supersedes']", style: { "line-color": "#B5A8F7", "target-arrow-color": "#B5A8F7", opacity: 0.6 } },
      { selector: "edge.off", style: { display: "none" } },
      { selector: "edge.future", style: { display: "none" } },
      { selector: "edge.hl", style: { width: 2.2, opacity: 0.95, "line-color": "#14161D", "target-arrow-color": "#14161D", "z-index": 20 } },
      { selector: "edge.hazard.kept", style: { width: 1.6, "line-color": "#B7791F", "target-arrow-color": "#B7791F", color: "#B7791F" } },
      { selector: "edge.hazard", style: { width: 3, opacity: 1, "line-color": "#D92D3A", "target-arrow-color": "#D92D3A", "line-style": "solid", label: "data(label)", "font-size": 10, "font-family": "JetBrains Mono, monospace", color: "#D92D3A", "text-background-color": "#fff", "text-background-opacity": 1, "text-background-padding": 2, "curve-style": "unbundled-bezier", "control-point-distances": [-60], "control-point-weights": [0.5], "z-index": 25 } },
    ] });
    this.onTap = () => {};
    this.cy.on("tap", "node", (e) => this.onTap(e.target.data("seq")));
    this.cy.on("tap", (e) => { if (e.target === this.cy) this.onTap(null); });
  }
  build(events, edges, agents, hazEdges) {
    const els = [];
    for (const e of events) {
      const lane = Math.max(0, agents.indexOf(e.agent));
      els.push({ group: "nodes", data: { id: "e" + e.seq, seq: e.seq, kind: e.kind, agent: e.agent, shape: SHAPE[e.kind] || "ellipse", fill: AGENT_FILL[lane % AGENT_FILL.length], waste: e.waste || "" },
        position: { x: e.seq * DX, y: lane * LANE + (ROWS[e.kind] ?? 0) * ROW }, classes: e.status === "error" || e.kind === "error" ? "err" : "" });
    }
    for (const d of edges) els.push({ group: "edges", data: { id: `d${d.src}_${d.dst}`, source: "e" + d.src, target: "e" + d.dst, rule: d.rule, seq: Math.max(d.src, d.dst) } });
    for (const h of hazEdges) els.push({ group: "edges", classes: keptChange(h) ? "hazard kept off" : "hazard off", data: { id: `h${h.type}${h.src}_${h.dst}`, source: "e" + h.src, target: "e" + h.dst, label: h.type === "CLOBBERED" ? (h.effect === "partial" ? "clobbered (partly)" : "clobbered") : keptChange(h) ? "stale read, change kept" : "stale read", seq: Math.max(h.src, h.dst) } });
    this.cy.elements().remove();
    this.cy.add(els);
  }
  setSlice(t) {
    this.cy.batch(() => {
      this.cy.nodes().forEach((n) => n.toggleClass("future", n.data("seq") > t));
      this.cy.edges().forEach((e) => e.toggleClass("future", e.data("seq") > t));
    });
  }
  fill(mode, cmpClass) {
    this.cy.batch(() => this.cy.nodes().forEach((n) => {
      const d = n.data();
      const lane = n.position("y") / LANE | 0;
      let fill = AGENT_FILL[Math.max(0, Math.min(3, lane))];
      if (mode === "waste") fill = CLASS_FILL[d.waste] || "#fff";
      if (cmpClass) fill = { same: "#FFFFFF", changed: "#EEF998", added: "#93D897", removed: "#F8B9BD" }[cmpClass.get(d.seq)] || "#FFFFFF";
      n.data("fill", fill);
    }));
  }
  clear() { this.cy.elements().removeClass("anc desc hit hl haz loop dim").unselect(); }
  fit(ins) {
    const { cy } = this;
    const vis = cy.nodes().filter((n) => !n.hasClass("future"));
    if (!vis.length) return;
    cy.resize();
    const bb = cy.nodes().boundingBox({ includeLabels: false }), W = cy.width(), H = cy.height(), pad = 18;
    const fw = Math.max(80, W - ins.l - ins.r - 2 * pad), fh = Math.max(60, H - ins.t - ins.b - 2 * pad);
    const zoom = Math.min(fw / Math.max(1, bb.w), fh / Math.max(1, bb.h), 2);
    cy.zoom(zoom);
    cy.pan({ x: ins.l + pad + fw / 2 - ((bb.x1 + bb.x2) / 2) * zoom, y: ins.t + pad + fh / 2 - ((bb.y1 + bb.y2) / 2) * zoom });
  }
}

let A, B;   // the main graph and the lower graph of the split view

// ------------------------------------------------------------------------------------------------ helpers
const showError = (msg) => { const el = $("#error"); el.textContent = msg; el.hidden = !msg; };
function readHash() { const o = {}; for (const p of location.hash.replace(/^#/, "").split("&")) { if (!p) continue; const i = p.indexOf("="); o[decodeURIComponent(i < 0 ? p : p.slice(0, i))] = i < 0 ? "" : decodeURIComponent(p.slice(i + 1)); } return o; }
function writeHash(patch) {
  const h = { ...readHash(), ...patch };
  for (const k of Object.keys(h)) if (h[k] === null || h[k] === undefined || h[k] === "") delete h[k];
  const s = Object.entries(h).map(([k, v]) => `${encodeURIComponent(k)}=${encodeURIComponent(v)}`).join("&");
  history.replaceState(null, "", s ? `#${s}` : location.pathname + location.search);
}
function table(rows, columns) {
  if (!rows.length) return '<p class="dim">(no rows)</p>';
  const cols = columns && columns.length ? columns : Object.keys(rows[0]);
  const cell = (v) => v === null || v === undefined ? '<span class="dim">null</span>' : esc(typeof v === "object" ? JSON.stringify(v) : v);
  return `<div class="res-wrap"><table class="res"><thead><tr>${cols.map((c) => `<th>${esc(c)}</th>`).join("")}</tr></thead><tbody>` +
    rows.map((r) => `<tr>${cols.map((c) => `<td>${cell(r[c])}</td>`).join("")}</tr>`).join("") + "</tbody></table></div>";
}
function insets() {
  if (matchMedia("(max-width: 900px)").matches) return { l: 4, r: 56, t: 4, b: 4 };
  const stage = $("#stage").getBoundingClientRect(), pad = 14;
  const vis = (el) => el && el.offsetParent !== null && !el.classList.contains("hidden");
  let l = 8, r = 8, t = 8, b = 8;
  const ex = $("#explorer"); if (vis(ex)) l = Math.max(l, ex.getBoundingClientRect().right - stage.left + pad);
  t = Math.max(t, $("#topbar").getBoundingClientRect().bottom - stage.top + pad);
  b = Math.max(b, stage.bottom - $("#timeline").getBoundingClientRect().top + pad);
  const side = $("#side"); if (vis(side)) r = Math.max(r, stage.right - side.getBoundingClientRect().left + pad);
  r = Math.max(r, stage.right - $("#tools").getBoundingClientRect().left + pad);
  return { l, r, t, b };
}
function fitAll() {
  const ins = insets();
  if (document.body.classList.contains("compare")) {
    // the upper graph owns the top half of the stage (the dock never reaches it); the lower one owns the bottom half
    A.fit({ ...ins, b: 8, t: Math.max(ins.t, 40) });
    B.fit({ ...ins, t: 34, b: ins.b });
  } else A.fit(ins);
}

// ------------------------------------------------------------------------------------------------ loading
async function loadStore() {
  const get = async (u, kind = "json") => { const r = await fetch(u, { cache: "no-cache" }); if (!r.ok) throw new Error(`${u}: HTTP ${r.status}`); return kind === "json" ? r.json() : new Uint8Array(await r.arrayBuffer()); };
  const [manifest, Q] = await Promise.all([get("./data/MANIFEST.json"), get("./data/questions.json")]);
  S.manifest = manifest; S.Q = Q;
  const expect = { nodes: manifest.plain.counts, relationships: manifest.plain.relationships };
  const [graph, mf, schema] = await Promise.all([get("./data/native/graph.json", "bytes"), get("./data/native/manifest.json", "bytes"), get("./data/native/schema.cypher", "bytes")]);
  S.db = new TraceClient();
  let mode;
  const wantNative = new URLSearchParams(location.search).get("native") !== "0";   // ?native=0 forces the JSON-projection fallback
  try { mode = await S.db.open({ files: wantNative ? { graph, manifest: mf, schema } : null, expect, preferNative: wantNative, reason: wantNative ? "" : "native load not requested (?native=0)" }); }
  catch (err) {
    if (err.message !== "NEED_PLAIN") throw err;
    const plain = await get("./data/trace.graph.json");
    mode = await S.db.open({ files: null, plain, expect, preferNative: false, reason: "native load unavailable here; the JSON projection of the same store was replayed" });
  }
  S.storage = mode.kind;
  const short = mode.kind === "native" ? "native store opened in Relate WASM (OPFS)" : "JSON projection replayed (fallback, not the native store)";
  const full = `Relate WASM ${WASM_VERSION} | ${short} | ${mode.nodes} nodes, ${mode.relationships} rels | trace.rl${mode.reason ? " | " + mode.reason : ""} | 0 external network calls`;
  const b = $("#modeBadge");
  $(".b-full", b).textContent = full;
  b.dataset.tip = full;
  b.classList.toggle("warn", mode.kind !== "native");
  b.setAttribute("aria-label", full);
}

async function loadRuns() {
  S.runs = await S.db.rows("MATCH (r:Run) OPTIONAL MATCH (r)-[f:FORKED_FROM]->(p:Run) " +
    "RETURN r.id AS id, r.kind AS kind, r.head_hash AS head, r.events AS events, r.reexecuted_pct AS pct, r.reexecuted AS reexecuted, r.reused AS reused, r.inserted AS inserted, r.assessment_algo AS algo, r.assessment_coverage AS coverage, r.root AS root, " +
    "p.id AS parent, f.at_seq AS at ORDER BY CASE r.kind WHEN 'recorded' THEN 0 WHEN 'control' THEN 1 WHEN 'fork' THEN 2 ELSE 3 END, r.id");
  $("#runSel").innerHTML = S.runs.map((r) => `<option value="${esc(r.id)}">${esc(r.id)} (${esc(r.kind)})</option>`).join("");
}

async function loadRun(run) {
  S.run = run;
  $("#runSel").value = run;
  const p = { run };
  const [events, edges, hz, loops, hallu] = await Promise.all([
    S.db.rows("MATCH (e:Event {run: $run}) RETURN e.seq AS seq, e.id AS id, e.kind AS kind, e.agent AS agent, e.name AS name, e.status AS status, e.step AS step, " +
      "e.waste AS waste, e.duration_ms AS duration_ms, e.ekey AS ekey, e.ts AS ts, e.payload_hash AS payload_hash, e.hash AS hash, e.payload_bytes AS bytes ORDER BY seq", p),
    S.db.rows("MATCH (a:Event {run: $run})-[d:DERIVED_FROM]->(b:Event) RETURN a.seq AS src, b.seq AS dst, d.rule AS rule", p),
    S.db.rows("MATCH (a:Event {run: $run})-[h:STALE_READ|CLOBBERED]->(b:Event) RETURN type(h) AS type, a.seq AS src, b.seq AS dst, h.effect AS effect, h.end_state AS end_state, h.severity AS severity, h.affected AS affected", p),
    S.db.rows("MATCH (l:Loop {run: $run})-[:REPEATS]->(e:Event) RETURN e.seq AS seq, l.agent AS agent", p),
    S.db.rows("MATCH (err:Event {run: $run, kind: 'error'}) WHERE err.payload CONTAINS 'has no attribute' " +
      "WITH split(split(err.payload, 'has no attribute \\'')[1], '\\'')[0] AS missing " +
      "MATCH (w:Event {run: $run, kind: 'file_write'})-[:WROTE]->(v:FileVersion) WHERE v.content CONTAINS (missing + '(') " +
      "RETURN DISTINCT w.seq AS seq, missing", p),
  ]);
  S.events = events; S.bySeq = new Map(events.map((e) => [e.seq, e]));
  S.agents = [...new Set(events.map((e) => e.agent))].sort();
  S.head = Math.max(0, ...events.map((e) => e.seq));
  S.haz = { stale: hz.filter((h) => h.type === "STALE_READ"), clobbered: hz.filter((h) => h.type === "CLOBBERED"), loops: new Set(loops.map((l) => l.seq)),
    hallu: new Set(hallu.map((h) => h.seq)), missing: hallu.map((h) => h.missing), seqs: new Set() };
  for (const h of hz) if (!keptChange(h)) { S.haz.seqs.add(h.src); S.haz.seqs.add(h.dst); }
  for (const s of S.haz.loops) S.haz.seqs.add(s);
  for (const s of S.haz.hallu) S.haz.seqs.add(s);
  A.build(events, edges, S.agents, hz);
  for (const n of A.cy.nodes()) if (S.haz.loops.has(n.data("seq"))) n.addClass("loop");
  A.onTap = (seq) => selectEvent(seq);
  $("#slider").max = String(S.head);
  S.cones = null;
  renderRunInfo(); renderLanes(); await renderWaste();
  await applyLayers();
}

// A stale read is a fact about order. It is a loss only when the content check says the change was removed.
const keptChange = (h) => h.type === "STALE_READ" && (h.effect === "preserved" || h.effect === "absent_at_head");
function assessedText(r) {
  if (r.algo !== "assess/2") return "NOT assessed: this store holds hazard edges from an older rule or none; rebuild with scripts/migrate_derived.py";
  const c = JSON.parse(r.coverage || "{}");
  return `${c.assessed} of ${c.writes} file writes` + (c.unassessable ? `; ${c.unassessable} could not be assessed (not the same as clean)` : "");
}

// ------------------------------------------------------------------------------------------------ rendering
function renderRunInfo() {
  const r = S.runs.find((x) => x.id === S.run) || {};
  const rows = [["kind", r.kind], ["events", S.events.length], ["agents", S.agents.join(", ")], ["chain head", String(r.head || "").slice(0, 16) + "..."]];
  if (r.parent) rows.push(["forked from", `${r.parent} at #${r.at}`]);
  if (r.kind === "replay") {
    // The denominator is the ORIGINAL run's event count; rerun + reused + removed = original, rerun + reused + inserted = this replay.
    const orig = (S.runs.find((x) => x.id === r.root) || {}).events;
    const removed = orig - r.reexecuted - r.reused;
    rows.push(["re-executed", `${r.reexecuted} of ${orig} (${Number(r.pct).toFixed(1)}%), reused ${r.reused}, removed ${removed}, inserted ${r.inserted}`]);
  }
  const kept = S.haz.stale.filter(keptChange).length;
  rows.push(["hazards", `${S.haz.stale.length} stale read${kept ? ` (${kept} kept the change)` : ""}, ${S.haz.clobbered.length} clobber, ${S.haz.loops.size ? "loop of " + S.haz.loops.size : "no loop"}, ${S.haz.hallu.size ? "invented API" : "no invented API"}`]);
  rows.push(["assessed", assessedText(r)]);
  $("#runInfo").innerHTML = rows.map(([k, v]) => `<div><b>${esc(k)}</b> ${esc(v)}</div>`).join("");
  $("#runName").textContent = S.run;
}

async function renderWaste() {
  const q = S.Q.questions.find((x) => x.id === "waste");
  const rows = await S.db.rows(q.cypher, { run: S.run });
  const byAgent = new Map();
  for (const r of rows) { if (!byAgent.has(r.agent)) byAgent.set(r.agent, {}); byAgent.get(r.agent)[r.class] = r.events; }
  const order = ["contributing", "no_op", "reverted", "unused"];
  if (!rows.some((r) => r.class)) { $("#wasteBars").innerHTML = '<p class="note">This run has no waste classes stored.</p>'; return; }
  $("#wasteBars").innerHTML = [...byAgent].map(([agent, c]) => {
    const total = order.reduce((a, k) => a + (c[k] || 0), 0), wasted = total - (c.contributing || 0);
    return `<div class="wbar"><b>${esc(agent)}</b> ${wasted} of ${total} wasted (${Math.round((100 * wasted) / total)}%)<div class="track">${order.map((k) => c[k] ? `<i class="c-${k}" style="width:${(100 * c[k]) / total}%" title="${k}: ${c[k]}"></i>` : "").join("")}</div></div>`;
  }).join("") + `<div class="wlegend">${order.map((k) => `<span title="${esc(CLASS_NOTE[k])}"><i class="c-${k}"></i>${k.replace("_", "-")}</span>`).join("")}</div>`;
}

function renderLanes() {
  const lanes = $("#lanes");
  lanes.innerHTML = "";
  const frac = (s) => (S.head ? s / S.head : 0);
  S.agents.forEach((agent) => {
    const lane = document.createElement("div");
    lane.className = "lane";
    lane.innerHTML = `<span class="name" title="${esc(agent)}">${esc(agent)}</span>`;
    for (const e of S.events.filter((x) => x.agent === agent && ["file_write", "test_run", "commit"].includes(x.kind) || (x.agent === agent && S.haz.seqs.has(x.seq)))) {
      const b = document.createElement("button");
      const hz = S.haz.seqs.has(e.seq);
      b.className = "tick " + (hz ? "haz" : e.kind === "file_write" ? "w" : e.kind === "commit" ? "c" : e.status === "error" ? "tf" : "t");
      b.style.left = `calc(var(--thumb) / 2 + (100% - var(--thumb)) * ${frac(e.seq)})`;
      b.dataset.seq = e.seq;
      b.title = `#${e.seq} ${e.agent}: ${e.kind} ${e.name}${hz ? " (hazard)" : ""}`;
      b.setAttribute("aria-label", b.title);
      b.addEventListener("click", () => { stop(); setT(e.seq).then(() => selectEvent(e.seq)); });
      lane.appendChild(b);
    }
    lanes.appendChild(lane);
  });
}

async function setT(t) {
  t = Math.max(0, Math.min(S.head, Math.round(t)));
  const token = ++S.token;
  S.t = t;
  $("#slider").value = String(t);
  $("#tlabel").textContent = `t = ${t} / ${S.head}`;
  const [slice, test] = await Promise.all([
    S.db.exec("MATCH (e:Event {run: $run}) WHERE e.seq <= $t RETURN count(e) AS n, max(e.seq) AS last", { run: S.run, t }),
    S.db.exec("MATCH (e:Event {run: $run, kind: 'test_run'}) WHERE e.seq <= $t WITH e ORDER BY e.seq DESC LIMIT 1 " +
      "MATCH (e)-[r:TRIGGERED]->(:Test) RETURN e.seq AS seq, sum(CASE WHEN r.result = 'fail' THEN 1 ELSE 0 END) AS failing, count(*) AS total", { run: S.run, t }),
  ]);
  if (token !== S.token) return;
  const n = slice.rows[0].n;
  A.setSlice(t); if (document.body.classList.contains("compare")) B.setSlice(t);
  document.querySelectorAll(".tick").forEach((b) => { const s = Number(b.dataset.seq); b.classList.toggle("future", s > t); b.classList.toggle("now", s === t); });
  $("#playhead").style.left = `calc(var(--thumb) / 2 + (100% - var(--thumb)) * ${S.head ? t / S.head : 0})`;
  $("#slicestat").textContent = `slice seq<=${t}: ${n} events shown`;
  $("#slicebadge").textContent = `seq <= ${t} · ${n} events`;
  const h = test.rows[0];
  const el = $("#health");
  if (!h) { el.textContent = "no test run yet"; el.className = "health mono"; }
  else { el.textContent = h.failing ? `${h.failing}/${h.total} tests failing` : `${h.total}/${h.total} pass`; el.className = "health mono " + (h.failing ? "bad" : "good"); el.title = `test run at seq ${h.seq}`; }
  writeHash({ t: t === S.head ? "" : t });
}

// ------------------------------------------------------------------------------------------------ layers and modes
async function applyLayers() {
  A.cy.edges().filter((e) => !e.hasClass("hazard")).forEach((e) => e.toggleClass("off", !S.layers.edges));
  A.cy.edges().filter((e) => e.hasClass("hazard")).forEach((e) => e.toggleClass("off", !S.layers.hazards));
  A.cy.nodes().removeClass("haz dim");
  if (S.layers.hazards) A.cy.nodes().forEach((n) => { if (S.haz.seqs.has(n.data("seq"))) n.addClass("haz"); else n.addClass("dim"); });
  A.fill(S.layers.waste ? "waste" : "agent");
  document.querySelectorAll("#layers .chip").forEach((c) => { const on = !!S.layers[c.dataset.layer]; c.classList.toggle("on", on); c.setAttribute("aria-pressed", String(on)); });
  await setT(Math.min(S.t || S.head, S.head) || S.head);
  fitAll();
}
function renderLayerChips() {
  const defs = [["edges", "Derived-from edges"], ["hazards", "Hazard overlay"], ["waste", "Waste heatmap"]];
  $("#layers").innerHTML = defs.map(([k, l]) => `<button class="chip" data-layer="${k}"><span>${l}</span></button>`).join("");
  $("#layers").addEventListener("click", async (e) => { const c = e.target.closest(".chip"); if (c) { S.layers[c.dataset.layer] = !S.layers[c.dataset.layer]; await applyLayers(); } });
}

async function setMode(mode) {
  S.mode = mode;
  document.querySelectorAll(".rail-btn[data-mode]").forEach((b) => b.classList.toggle("on", b.dataset.mode === mode));
  const wasCompare = document.body.classList.contains("compare");
  document.body.classList.toggle("compare", mode === "compare");
  $("#cyB").classList.toggle("on", mode === "compare");
  $("#side").classList.remove("wide");
  if (mode === "graph") S.layers = { edges: true, hazards: false, waste: false };
  if (mode === "hazards") S.layers = { edges: true, hazards: true, waste: false };
  if (mode === "waste") S.layers = { edges: false, hazards: false, waste: true };
  if (mode === "ask") { $("#side").classList.add("wide"); setInspector(true); showTab("ask"); }
  if (mode === "compare") {
    const base = await baseOf(S.run);
    if (!base) { const target = S.runs.find((r) => r.id === "fix-race-replay") || S.runs.find((r) => r.kind === "replay"); await loadRun(target.id); }
    await buildCompare();
    showTab("diff"); setInspector(true);
  } else if (wasCompare) { A.cy.resize(); }
  writeHash({ mode: mode === "graph" ? "" : mode });
  if (mode !== "compare") await applyLayers(); else { await setT(S.t); requestAnimationFrame(() => { A.cy.resize(); B.cy.resize(); fitAll(); }); }
}

function setInspector(open) {
  $("#side").classList.toggle("hidden", !open);
  $("#inspOpen").hidden = open;
  requestAnimationFrame(fitAll);
}

// ------------------------------------------------------------------------------------------------ compare (fork split view)
async function baseOf(run) {
  const r = await S.db.rows(S.Q.base_run, { run });
  return r[0] ? r[0].base : null;
}
async function buildCompare() {
  const other = S.run, base = await baseOf(other);
  const d = S.Q.diffs, p = { a: base, b: other };
  const [align, added, same, flips] = await Promise.all([S.db.rows(d.align, p), S.db.rows(d.added, p), S.db.rows(d.same_count, p), S.db.rows(d.test_flips, p)]);
  const aCls = new Map(), bCls = new Map();
  for (const r of align) { if (r.change === "removed") aCls.set(r.a_seq, "removed"); else { aCls.set(r.a_seq, "changed"); bCls.set(r.b_seq, "changed"); } }
  for (const r of added) bCls.set(r.b_seq, "added");
  S.cmp = { base, other, changed: align.filter((r) => r.change === "changed").length, removed: align.filter((r) => r.change === "removed").length, added: added.length, same: same[0].n, flips, align, addedRows: added };
  const [evB, edB, hzB] = await Promise.all([
    S.db.rows("MATCH (e:Event {run: $run}) RETURN e.seq AS seq, e.kind AS kind, e.agent AS agent, e.name AS name, e.status AS status, e.waste AS waste ORDER BY seq", { run: base }),
    S.db.rows("MATCH (a:Event {run: $run})-[d:DERIVED_FROM]->(b:Event) RETURN a.seq AS src, b.seq AS dst, d.rule AS rule", { run: base }), Promise.resolve([])]);
  // top graph = the recording (base), bottom graph = the replayed counterfactual; both coloured by the diff
  const baseEvents = evB, otherEvents = S.events;
  const agents = [...new Set([...baseEvents, ...otherEvents].map((e) => e.agent))].sort();
  A.build(baseEvents, edB, agents, hzB);
  const edOther = await S.db.rows("MATCH (a:Event {run: $run})-[d:DERIVED_FROM]->(b:Event) RETURN a.seq AS src, b.seq AS dst, d.rule AS rule", { run: other });
  B.build(otherEvents, edOther, agents, []);
  A.fill("agent", aCls); B.fill("agent", bCls);
  A.cy.edges().addClass("off"); B.cy.edges().addClass("off");
  $("#cmpTagA").hidden = $("#cmpTagB").hidden = false;
  $("#cmpTagA").textContent = `${base} (recorded)`; $("#cmpTagB").textContent = `${other} (replayed counterfactual)`;
  S.head = Math.max(S.head, ...baseEvents.map((e) => e.seq));
  $("#slider").max = String(S.head);
  A.onTap = (seq) => selectEvent(seq, base); B.onTap = (seq) => selectEvent(seq, other);
  renderDiff();
}
function renderDiff() {
  const c = S.cmp, pane = $("#pane-diff");
  if (!c) { pane.innerHTML = '<h3>Diff</h3><p class="dim">Pick a replay run (for example <code>fix-race-replay</code>) in the run list, or press the split-view button in the rail, to compare a replayed counterfactual with the recording.</p>'; return; }
  const r = S.runs.find((x) => x.id === c.other) || {};
  pane.innerHTML = `<h3>${esc(c.other)} vs ${esc(c.base)}</h3>
    <div class="kvs"><div><small>identical</small><b>${c.same}</b></div><div><small>changed</small><b>${c.changed}</b></div><div><small>added</small><b>${c.added}</b></div></div>
    <p class="note">Legend: white = identical to the recording, lime = changed, green = added by the replay, coral = removed. ${r.kind === "replay" ? `The replay re-executed ${r.reexecuted} events (${Number(r.pct).toFixed(1)}% of the recording) and reused the rest.` : ""}</p>
    <h4>Tests that flipped</h4>${c.flips.length ? table(c.flips) : '<p class="dim">none</p>'}
    <h4>Cypher</h4><details><summary class="note">align (changed / removed)</summary><pre class="block">${esc(S.Q.diffs.align.trim())}</pre></details>
    <details><summary class="note">added</summary><pre class="block">${esc(S.Q.diffs.added.trim())}</pre></details>
    <details><summary class="note">test flips</summary><pre class="block">${esc(S.Q.diffs.test_flips.trim())}</pre></details>`;
}

// ------------------------------------------------------------------------------------------------ inspector
function showTab(name) {
  S.tab = name;
  document.querySelectorAll("#tabs button").forEach((b) => b.classList.toggle("on", b.dataset.tab === name));
  for (const t of ["inspect", "cone", "ask", "diff"]) $(`#pane-${t}`).hidden = t !== name;
  $("#cta").hidden = name !== "inspect" || S.sel === null;
  writeHash({ v: name === "inspect" ? "" : name });
}

function eventIcon(e) { return KIND_ICON[e.kind] || "dot"; }
async function selectEvent(seq, run = null) {
  if (run && run !== S.run) return;   // taps in the lower split graph describe the replayed run
  if (seq === null) { S.sel = null; A.cy.nodes().unselect(); $("#pane-inspect").innerHTML = inspectorHome(); $("#preview").innerHTML = previewSvg({ icon: "dot", label: "nothing selected" }); $("#cta").hidden = true; return; }
  const e = S.bySeq.get(seq);
  if (!e) return;
  S.sel = seq;
  A.cy.nodes().unselect(); A.cy.$(`#e${seq}`).select();
  const hazards = [];
  for (const h of S.haz.stale) if (h.src === seq || h.dst === seq) hazards.push(`stale read: ${h.src === seq ? "this read" : "its target"} (#${h.src} read a version replaced at #${h.dst}); ${keptChange(h) ? "the later write kept that change" : h.effect === "indeterminate" ? "whether the change survived could not be established" : "the change was removed"}`);
  for (const h of S.haz.clobbered) { const lines = (() => { try { return JSON.parse(h.affected || "[]"); } catch { return []; } })().slice(0, 3).map(([k, x]) => (k === "added" ? "lost " : "re-added ") + JSON.stringify(x.trim())).join("; ");
    if (h.src === seq) hazards.push(`clobbered: this write ${h.effect === "partial" ? "partly removed" : "removed"} the change at #${h.dst}${lines ? " (" + lines + ")" : ""}; end state: ${h.end_state}`); else if (h.dst === seq) hazards.push(`clobbered: ${h.effect === "partial" ? "partly removed" : "removed"} by the write at #${h.src}; end state: ${h.end_state}`); }
  if (S.haz.loops.has(seq)) hazards.push("part of a doom loop: the same failing call, the same failing result");
  if (S.haz.hallu.has(seq)) hazards.push(`introduced a call to an API that does not exist (${S.haz.missing.join(", ")})`);
  const bad = e.status === "error" || e.waste === "no_op" || e.waste === "reverted" || hazards.length;
  const state = hazards.length || e.kind === "error" ? "bad" : e.waste === "contributing" ? "good" : "active";
  $("#preview").innerHTML = previewSvg({ icon: eventIcon(e), tone: bad ? "coral" : e.waste === "contributing" ? "mint" : "neutral", state, label: `event ${seq}` });
  const kv = [["agent", e.agent], ["kind", e.kind], ["name", e.name], ["step", e.step], ["status", e.status], ["waste class", e.waste || "(not stored)"],
    ["duration", e.duration_ms == null ? "n/a" : `${Number(e.duration_ms).toFixed(2)} ms`], ["payload", `${e.bytes ?? "?"} bytes`], ["ekey", e.ekey], ["hash", String(e.hash || "").slice(0, 16) + "..."], ["recorded at", e.ts]];
  $("#pane-inspect").innerHTML = `<h3><span class="mono">#${e.seq} ${esc(e.kind)}</span> ${hazards.length ? '<span class="tag bad">hazard</span>' : ""}${e.waste ? `<span class="tag ${e.waste === "contributing" ? "ok" : e.waste === "unused" ? "syn" : "bad"}">${esc(e.waste.replace("_", "-"))}</span>` : ""}</h3>
    <p class="lede">${esc(e.agent)} · ${esc(e.name)}</p>
    ${hazards.length ? `<div class="diff">${hazards.map((h) => `<div class="del">${esc(h)}</div>`).join("")}</div>` : ""}
    <dl class="kv">${kv.map(([k, v]) => `<dt>${esc(k)}</dt><dd>${esc(v)}</dd>`).join("")}</dl>`;
  showTab("inspect");
  $("#cta").hidden = false;
  writeHash({ sel: seq });
  if (seq > S.t) await setT(seq);
}
function inspectorHome() {
  return `<h3>Event</h3><p class="dim">Click an event. <b>Trace the causal cone</b> lights up everything it depended on and everything that depended on it.
    <b>Ask</b> runs a canned question and shows the exact Cypher. Keys: left/right = step, space = play, h = first hazard.</p>`;
}

async function cone(seq) {
  const e = S.bySeq.get(seq);
  if (!e) return;
  showTab("cone");
  const p = { run: S.run, seq };
  const [anc, desc] = await Promise.all([S.db.exec(S.Q.cones.ancestors, p), S.db.exec(S.Q.cones.descendants, p)]);
  A.clear();
  A.cy.$(`#e${seq}`).addClass("hit");
  const ancSet = new Set(anc.rows.map((r) => r.seq)), descSet = new Set(desc.rows.map((r) => r.seq));
  A.cy.batch(() => {
    for (const s of ancSet) A.cy.$(`#e${s}`).addClass("anc");
    for (const s of descSet) A.cy.$(`#e${s}`).addClass("desc");
    A.cy.nodes().forEach((n) => { const s = n.data("seq"); if (s !== seq && !ancSet.has(s) && !descSet.has(s)) n.addClass("dim"); });
    A.cy.edges().filter((x) => !x.hasClass("hazard")).forEach((ed) => {
      const a = Number(ed.data("source").slice(1)), b = Number(ed.data("target").slice(1));
      const inCone = (x) => x === seq || ancSet.has(x) || descSet.has(x);
      ed.removeClass("off");
      ed.toggleClass("hl", inCone(a) && inCone(b) && ((ancSet.has(b) || b === seq) && (ancSet.has(a) || a === seq) || (descSet.has(a) || a === seq) && (descSet.has(b) || b === seq)));
    });
  });
  const per = (rows) => { const m = new Map(); for (const r of rows) m.set(r.agent, (m.get(r.agent) || 0) + 1); return [...m].map(([a, n]) => `${a} ${n}`).join(", ") || "none"; };
  $("#pane-cone").innerHTML = `<h3>Causal cone of <span class="mono">#${seq}</span></h3>
    <div class="kvs"><div><small>depends on</small><b>${ancSet.size}</b></div><div><small>influenced</small><b>${descSet.size}</b></div><div><small>of ${S.events.length}</small><b>${Math.round((100 * (ancSet.size + descSet.size + 1)) / S.events.length)}%</b></div></div>
    <p class="note"><b style="color:#4A3FB0">Purple</b> = what #${seq} depended on (${esc(per(anc.rows))}). <b style="color:#D92D3A">Red</b> = what depended on it (${esc(per(desc.rows))}). Inferred from recorded data flow, not proven.</p>
    <h4>Depends on</h4>${table(anc.rows.slice(0, 40), ["seq", "agent", "kind", "name", "hops"])}${anc.rows.length > 40 ? `<p class="meta">first 40 of ${anc.rows.length}</p>` : ""}
    <h4>Influenced</h4>${table(desc.rows.slice(0, 40), ["seq", "agent", "kind", "name", "hops"])}${desc.rows.length > 40 ? `<p class="meta">first 40 of ${desc.rows.length}</p>` : ""}
    <h4>Cypher (${anc.elapsed_ms} + ${desc.elapsed_ms} ms in this tab)</h4><pre class="block">${esc(S.Q.cones.ancestors.trim())}</pre><pre class="block">${esc(S.Q.cones.descendants.trim())}</pre>`;
  fitAll();
}

// ------------------------------------------------------------------------------------------------ ask the graph
function renderAskList() {
  $("#askList").innerHTML = S.Q.questions.map((q) => `<button data-q="${q.id}">${esc(q.title)}</button>`).join("");
  $("#askList").addEventListener("click", (e) => { const b = e.target.closest("[data-q]"); if (b) { setInspector(true); $("#side").classList.add("wide"); pickQuestion(b.dataset.q, true); } });
  $("#pane-ask").innerHTML = `<h3>Ask the graph</h3><p class="dim">Each question is one read-only Cypher statement. The text below is exactly what the Python tests run.</p>
    <label class="f" for="askSel">question</label><select id="askSel">${S.Q.questions.map((q) => `<option value="${q.id}">${esc(q.title)}</option>`).join("")}</select>
    <p id="askAbout" class="dim"></p><div id="askParams"></div>
    <label class="f">Cypher</label><pre id="askCypher" class="block"></pre>
    <button class="cta" id="askRun" type="button">Run Cypher in this tab</button><div id="askOut"></div>`;
  $("#askSel").addEventListener("change", () => pickQuestion($("#askSel").value, false));
  $("#askRun").addEventListener("click", () => runAsk());
}
function pickQuestion(id, run) {
  S.askId = id;
  const q = S.Q.questions.find((x) => x.id === id);
  $("#askSel").value = id;
  document.querySelectorAll("#askList button").forEach((b) => b.classList.toggle("on", b.dataset.q === id));
  $("#askAbout").textContent = q.about;
  $("#askCypher").textContent = q.cypher.trim();
  const extra = Object.entries(q.params).filter(([, v]) => v !== "$run");
  $("#askParams").innerHTML = extra.map(([k, v]) => `<label class="f">$${esc(k)}${k === "seq" ? " (an event; selecting one in the graph fills it)" : ""}</label><input type="number" data-p="${esc(k)}" value="${k === "seq" && S.sel !== null ? S.sel : v}">`).join("");
  $("#askOut").innerHTML = "";
  showTab("ask");
  writeHash({ ask: id });
  if (run) runAsk();
}
async function runAsk() {
  const q = S.Q.questions.find((x) => x.id === S.askId) || S.Q.questions[0];
  const params = { run: S.run };
  document.querySelectorAll("#askParams [data-p]").forEach((el) => { params[el.dataset.p] = Number(el.value); });
  const out = $("#askOut");
  try {
    const env = await S.db.exec(q.cypher, params);
    if (params.run !== S.run || q.id !== S.askId) return;
    S.lastRows = env.rows;
    if (q.id === "who-broke-build" && S.events.findLast(e => e.kind === "test_run")?.status === "pass") {
      A.clear();
      out.innerHTML = '<p>Final test run passed.</p><button id="askContributors">Which changes contributed to this run?</button>';
      $("#askContributors").onclick = () => pickQuestion("contributors", true);
      return;
    }
    out.innerHTML = `${table(env.rows, env.columns)}<p class="meta">${env.rows.length} row${env.rows.length === 1 ? "" : "s"} in ${env.elapsed_ms} ms (Relate WASM, in this tab)</p>`;
    const seqs = new Set();
    for (const col of String(q.highlight || "").split(",").filter(Boolean)) for (const r of env.rows) { const v = r[col]; if (Array.isArray(v)) v.forEach((x) => seqs.add(x)); else if (typeof v === "number") seqs.add(v); }
    A.clear();
    if (seqs.size && seqs.size < S.events.length * 0.75) { for (const s of seqs) A.cy.$(`#e${s}`).addClass("hit"); out.insertAdjacentHTML("beforeend", `<p class="meta">${seqs.size} events highlighted in the graph</p>`); }
  } catch (err) { out.innerHTML = `<div class="error" style="position:static;transform:none">${esc(err.message)}</div>`; }
}

// ------------------------------------------------------------------------------------------------ time controls
function stepBy(d) { stop(); const evs = S.events.map((e) => e.seq); const cur = S.sel ?? S.t; const next = d > 0 ? evs.find((s) => s > cur) : [...evs].reverse().find((s) => s < cur); if (next !== undefined) { setT(Math.max(S.t, next)).then(() => selectEvent(next)); } }
function play() {
  if (S.playing) { stop(); return; }
  S.playing = true; setPlayLabel();
  if (S.t >= S.head) setT(0);
  S.timer = setInterval(() => { if (S.t >= S.head) stop(); else setT(S.t + 1); }, 90);
}
function stop() { S.playing = false; clearInterval(S.timer); setPlayLabel(); }
function setPlayLabel() { $("#play").innerHTML = `${iconSvg(S.playing ? "pause" : "play", 14)}<span>${S.playing ? "Pause" : "Play"}</span>`; }
async function firstHazard() {
  const seq = [...S.haz.seqs].sort((a, b) => a - b)[0];
  if (seq === undefined) { $("#slicestat").textContent = "this run has no recorded hazard"; return; }
  S.layers.hazards = true; await applyLayers();
  await setT(seq); await selectEvent(seq);
}

function initTips() {
  const tip = $("#tip");
  const show = (el) => {
    tip.textContent = el.dataset.tip; tip.hidden = false;
    const r = el.getBoundingClientRect(), w = tip.offsetWidth, h = tip.offsetHeight;
    let x = r.right + 10, y = r.top + r.height / 2 - h / 2;
    if (!el.closest("#rail") || x + w > innerWidth - 8) { x = r.left + r.width / 2 - w / 2; y = r.bottom + 8; }
    if (y + h > innerHeight - 8) y = r.top - h - 8;
    tip.style.left = Math.max(8, Math.min(innerWidth - w - 8, x)) + "px"; tip.style.top = Math.max(8, y) + "px";
  };
  document.addEventListener("mouseover", (e) => { const el = e.target.closest("[data-tip]"); if (el) show(el); });
  document.addEventListener("focusin", (e) => { const el = e.target.closest?.("[data-tip]"); if (el) show(el); });
  document.addEventListener("mouseout", (e) => { if (e.target.closest("[data-tip]")) tip.hidden = true; });
  document.addEventListener("focusout", () => { tip.hidden = true; });
}

function wire() {
  const set = (sel, name, size = 20) => { const el = $(sel); if (el) el.innerHTML = iconSvg(name, size); };
  set("#navGuard", "shield", 22); set("#navIncident", "alert", 22); set('[data-mode="graph"]', "graph", 22); set('[data-mode="hazards"]', "alert", 22); set('[data-mode="waste"]', "layers", 22);
  set('[data-mode="compare"]', "diff", 22); set('[data-mode="ask"]', "console", 22); set("#explToggle", "chevrons", 20); set("#cypherBtn", "console", 15);
  set("#toolSelect", "cursor", 17); set("#zoomIn", "zoomIn", 17); set("#zoomOut", "zoomOut", 17); set("#fitBtn", "fit", 17); set("#prev", "prev", 17); set("#next", "next", 17);
  setPlayLabel();
  document.querySelectorAll(".rail-btn[data-mode]").forEach((b) => b.addEventListener("click", () => setMode(b.dataset.mode)));
  $("#explToggle").addEventListener("click", () => { $(".app").classList.toggle("ex-open"); $("#explToggle").setAttribute("aria-expanded", String($(".app").classList.contains("ex-open"))); requestAnimationFrame(fitAll); });
  $("#cypherBtn").addEventListener("click", () => setMode("ask"));
  $("#runSel").addEventListener("change", async (e) => {
    stop();
    S.sel = null;
    S.t = 0;
    $("#askOut").replaceChildren();
    await loadRun(e.target.value);
    if (S.tab === "ask") await runAsk();
    if (document.body.classList.contains("compare")) {
      if (await baseOf(S.run)) await buildCompare();
      else await setMode("graph");
    }
    await setT(S.head);
    renderDiff();
    writeHash({ run: S.run === "planted" ? "" : S.run, sel: "" });
  });
  $("#inspClose").addEventListener("click", () => setInspector(false));
  $("#inspOpen").addEventListener("click", () => setInspector(true));
  $("#slider").addEventListener("input", (e) => { stop(); setT(Number(e.target.value)); });
  $("#play").addEventListener("click", play);
  $("#prev").addEventListener("click", () => stepBy(-1)); $("#next").addEventListener("click", () => stepBy(1));
  $("#hazBtn").addEventListener("click", firstHazard);
  $("#fitBtn").addEventListener("click", fitAll);
  $("#toolSelect").addEventListener("click", () => { A.clear(); B.clear(); applyLayers(); });
  const zoom = (f) => { for (const g of [A, B]) g.cy.zoom({ level: g.cy.zoom() * f, renderedPosition: { x: g.cy.width() / 2, y: g.cy.height() / 2 } }); };
  $("#zoomIn").addEventListener("click", () => zoom(1.3)); $("#zoomOut").addEventListener("click", () => zoom(1 / 1.3));
  document.querySelectorAll("#tabs button").forEach((b) => b.addEventListener("click", () => showTab(b.dataset.tab)));
  $("#cta").addEventListener("click", () => { if (S.sel !== null) cone(S.sel); });
  document.addEventListener("keydown", (e) => {
    if (/^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement.tagName) && document.activeElement.id !== "slider") return;
    const onControl = document.activeElement.closest?.("button, [role=button], label, a");
    if (e.key === "ArrowLeft") { e.preventDefault(); stepBy(-1); }
    else if (e.key === "ArrowRight") { e.preventDefault(); stepBy(1); }
    else if (e.key === " " && !onControl) { e.preventDefault(); play(); }
    else if (e.key.toLowerCase() === "h" && !e.ctrlKey && !e.metaKey) firstHazard();
    else if (e.key === "Escape") { A.clear(); B.clear(); applyLayers(); }
  });
  new ResizeObserver(() => { if (S.events.length) fitAll(); }).observe($("#stage"));
  initTips();
}

async function main() {
  try {
    A = new TraceGraph($("#cyA")); B = new TraceGraph($("#cyB"));
    $(".app").classList.toggle("ex-open", innerWidth >= 1400);
    wire();
    await loadStore();
    renderLayerChips();
    await loadRuns();
    renderAskList();
    const h = readHash();
    const run = S.runs.some((r) => r.id === h.run) ? h.run : "planted";
    await loadRun(run);
    $("#main").hidden = false; $("#boot").hidden = true;
    $("#pane-inspect").innerHTML = inspectorHome(); $("#preview").innerHTML = previewSvg({ icon: "dot", label: "nothing selected" });
    renderDiff();
    $("#cta").hidden = true;
    if (h.mode && ["hazards", "waste", "compare", "ask"].includes(h.mode)) await setMode(h.mode);
    await setT(h.t !== undefined && h.t !== "" ? Number(h.t) : S.head);
    if (h.ask) pickQuestion(h.ask, false); else pickQuestion("who-broke-build", false);
    showTab(["cone", "ask", "diff"].includes(h.v) ? h.v : h.mode === "compare" ? "diff" : h.mode === "ask" ? "ask" : "inspect");
    if (h.sel) { await selectEvent(Number(h.sel)); if (h.v === "cone") await cone(Number(h.sel)); }
    fitAll();
    window.__trace = { ready: true, state: S, graphs: () => ({ A, B }) };
  } catch (err) {
    $("#boot").hidden = false;
    $("#boot").innerHTML = "<b>The viewer could not start.</b>";
    showError(err.stack || err.message);
    window.__trace = { ready: false, error: String(err.message || err) };
  }
}
main();

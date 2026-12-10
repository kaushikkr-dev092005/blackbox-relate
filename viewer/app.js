// Blackbox.relate viewer. No bundler: native ES modules, Relate WASM in a dedicated worker, an inline-SVG isometric
// workflow view (iso.js) plus Cytoscape for the code graph. Every number on screen comes from a Cypher query run in this tab.
import { RelateClient } from "./db.js";
import { GraphView, nodeKey, edgeKey, LAYER_OF_LABEL } from "./graphview.js";
import { IsoView, toneOf } from "./iso.js";
import { iconSvg, iconForAction, previewSvg } from "./icons.js";
import { embed } from "./embedding.js";

const $ = (sel, root = document) => root.querySelector(sel);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
// The recording's URL comes from <meta name="blackbox-graph"> so a static host can point it elsewhere.
const metaGraph = document.querySelector('meta[name="blackbox-graph"]');
const GRAPH_URLS = [metaGraph ? metaGraph.content : "../stores/demo-flight.graph.json"];
const WRITE_WORDS = /\b(CREATE|MERGE|DELETE|DETACH|SET|REMOVE|DROP|FOREACH|LOAD|CALL)\b/i;
const WASM_VERSION = "1.5.0";
const AGENT_COLORS = ["#1B2A5C", "#B5A8F7", "#93D897", "#EEF998", "#F8B9BD"];
const PRESETS = {   // rail modes: which view and which layers
  workflow: { host: "iso", layers: { agents: true, evidence: true, code: true, tests: false, files: false, memory: true } },
  code: { host: "cy", layers: { code: true, files: true, agents: false, evidence: false, tests: false, memory: false } },
  evidence: { host: "cy", layers: { code: false, files: false, agents: true, evidence: true, tests: false, memory: false } },
  tests: { host: "cy", layers: { code: true, files: false, agents: false, evidence: true, tests: true, memory: false } },
};

const S = { db: null, view: null, iso: null, doc: null, queries: null, t: 0, head: 0, steps: [], stepBySeq: new Map(), agents: [], failures: [],
  tab: "inspect", playing: false, timer: null, token: 0, selected: null, lastRows: null, storage: null, mode: "workflow", follow: true,
  guardSeq: null, runs: [], links: new Map(), gates: [], tests: [], failureLinks: [], lastMs: 0, health: null, focus: false, badge: "", name: "" };

const NODE_Q = "MATCH (n) RETURN labels(n)[0] AS label, n.id AS id, n.seq AS seq, " +
  "coalesce(n.qname, n.name, n.path, n.title, n.statement, n.text, n.id) AS name, n.action AS action, n.outcome AS outcome, " +
  "n.confidence AS confidence, n.outcome_at_seed AS seedOutcome, n.test_nodeid AS testId, n.file AS file, " +
  "n.line_start AS lineStart, n.passed AS passed, n.failed AS failedCount, n.summary AS summary, n.detail AS detail";
const EDGE_Q = "MATCH (a)-[r]->(b) RETURN type(r) AS type, labels(a)[0] AS al, a.id AS aid, labels(b)[0] AS bl, b.id AS bid, " +
  "r.seq AS seq, r.hops AS hops, r.score AS score, r.before_hash AS before, r.after_hash AS after";
const AGENT_Q = "MATCH (a:Agent)-[:EXECUTED]->(s:Step) RETURN s.id AS step, a.id AS agent";
const SLICE_NODES = "MATCH (n) WHERE n.seq <= $t RETURN labels(n)[0] AS label, n.id AS id";
const SLICE_EDGES = "MATCH (a)-[r]->(b) WHERE r.seq <= $t RETURN type(r) AS type, labels(a)[0] AS al, a.id AS aid, labels(b)[0] AS bl, b.id AS bid";
const MARK_MODIFIED = "MATCH (:Step)-[m:MODIFIED]->(s:Symbol) WHERE m.seq <= $t RETURN s.id AS id, m.seq AS seq";
const MARK_REJECTED = "MATCH (st:Step {outcome: 'rejected'})-[:PROPOSED]->(s:Symbol) WHERE st.seq <= $t RETURN s.id AS id, st.seq AS seq";
const MARK_PROTECTED = "MATCH (i:Invariant {active: true})-[:PROTECTS]->(s:Symbol) WHERE i.seq <= $t RETURN s.id AS id";
const GUARD_Q = "MATCH (s:Step)-[b:BLOCKED_BY]->(i:Invariant) OPTIONAL MATCH (l:Step)-[:LOCKED]->(i) OPTIONAL MATCH (a:Agent)-[:EXECUTED]->(l) " +
  "OPTIONAL MATCH (ag:Agent)-[:EXECUTED]->(s) " +
  "RETURN s.id AS step, s.seq AS seq, s.summary AS summary, s.detail AS detail, ag.id AS agent, b.kind AS kind, b.hops AS hops, " +
  "b.path AS path, b.failing_test AS test, b.explanation AS explanation, i.id AS inv, i.statement AS statement, " +
  "i.test_nodeid AS invTest, a.id AS locker, l.seq AS lockSeq ORDER BY s.seq, i.id";

// ---------------------------------------------------------------------------------------------- utilities
function showError(msg) { const el = $("#error"); el.textContent = msg; el.hidden = !msg; }
function setBadge(text, warn = false) {
  const b = $("#badge");
  $(".b-full", b).textContent = text;
  b.classList.toggle("warn", warn);
  S.badge = `${text} | 0 external network calls`;
  b.dataset.tip = S.badge;
  $("#opfsBtn").dataset.tip = S.badge;
  b.setAttribute("aria-label", S.badge);
}

async function sha256Hex(text) {
  if (globalThis.crypto && crypto.subtle) {
    const buf = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(text));
    return [...new Uint8Array(buf)].map((b) => b.toString(16).padStart(2, "0")).join("");
  }
  return `len-${text.length}`;
}

function readHash() {
  const out = {};
  for (const part of location.hash.replace(/^#/, "").split("&")) {
    if (!part) continue;
    const i = part.indexOf("=");
    out[decodeURIComponent(i < 0 ? part : part.slice(0, i))] = i < 0 ? "" : decodeURIComponent(part.slice(i + 1));
  }
  return out;
}
function writeHash(patch) {
  const h = { ...readHash(), ...patch };
  for (const k of Object.keys(h)) if (h[k] === null || h[k] === undefined || h[k] === "") delete h[k];
  const s = Object.entries(h).map(([k, v]) => `${encodeURIComponent(k)}=${encodeURIComponent(v)}`).join("&");
  history.replaceState(null, "", s ? `#${s}` : location.pathname + location.search);
}

function cell(v) {
  if (v === null || v === undefined) return '<span class="dim">null</span>';
  if (typeof v === "object") return esc(JSON.stringify(v));
  return esc(v);
}

function table(rows, columns) {
  if (!rows.length) return '<p class="dim">(no rows)</p>';
  const cols = columns && columns.length ? columns : Object.keys(rows[0]);
  const head = cols.map((c) => `<th>${esc(c)}</th>`).join("");
  const body = rows.map((r) => `<tr>${cols.map((c) => `<td data-v="${esc(typeof r[c] === "object" ? "" : r[c])}">${cell(r[c])}</td>`).join("")}</tr>`).join("");
  return `<div class="res-wrap"><table class="res"><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table></div>`;
}

const shortSym = (n) => (n ? String(n.name).split(".").slice(2).join(".") || String(n.name) : "");
const baseName = (p) => String(p || "").split("/").pop();
const cap = (s) => String(s || "").charAt(0).toUpperCase() + String(s || "").slice(1);

// ---------------------------------------------------------------------------------------------- loading
async function fetchGraph() {
  const wanted = new URLSearchParams(location.search).get("graph");
  const urls = wanted ? [wanted] : GRAPH_URLS;
  let last = "";
  for (const url of urls) {
    try {
      const res = await fetch(url, { cache: "no-cache" });
      if (res.ok) return { text: await res.text(), name: url.split("/").pop() };
      last = `${url}: HTTP ${res.status}`;
    } catch (err) { last = `${url}: ${err.message}`; }
  }
  throw new Error("could not fetch the recording (" + last + "). Run the viewer from the repository root " +
    "(python -m http.server 8000) or use Open graph.json.");
}

async function loadGraphText(text, name) {
  showError("");
  let doc;
  try { doc = JSON.parse(text); } catch (err) { throw new Error(`${name}: not valid JSON (${err.message})`); }
  if (doc.format !== "blackbox-graph/1" || !Array.isArray(doc.nodes) || !Array.isArray(doc.relationships)) {
    throw new Error(`${name}: not a blackbox-graph/1 file. Create one with: python -m blackbox export`);
  }
  setBadge(`replaying ${doc.nodes.length} nodes / ${doc.relationships.length} relationships into Relate WASM...`);
  const key = await sha256Hex(text);
  const cachedKey = localStorage.getItem("blackbox.recording");
  const res = await S.db.load(doc, key, cachedKey);
  if (res.storage.kind === "opfs") localStorage.setItem("blackbox.recording", key);
  S.storage = res.storage;
  S.doc = doc;
  S.name = name;
  setBadge(`Relate WASM ${WASM_VERSION} | ${res.storage.kind === "opfs" ? "durable OPFS store" + (res.reused ? " (reopened)" : "") : "in-memory store"}` +
    ` | ${res.nodes} nodes, ${res.relationships} rels | ${name}`, res.storage.kind !== "opfs");
  if (res.storage.reason) $("#badge").dataset.tip += " | " + res.storage.reason;
  await bootstrapGraph();
}

async function bootstrapGraph() {
  const [nodes, edges, agentRows] = await Promise.all([S.db.rows(NODE_Q), S.db.rows(EDGE_Q), S.db.rows(AGENT_Q)]);
  const agentOf = new Map(agentRows.map((r) => [r.step, r.agent]));
  for (const n of nodes) if (n.label === "Step") n.agent = agentOf.get(n.id);
  S.nodes = nodes; S.edges = edges;
  S.steps = nodes.filter((n) => n.label === "Step").sort((a, b) => a.seq - b.seq);
  S.stepBySeq = new Map(S.steps.map((s) => [s.seq, s]));
  S.agents = nodes.filter((n) => n.label === "Agent").sort((a, b) => a.seq - b.seq).map((a) => a.id);
  S.head = Math.max(0, ...S.steps.map((s) => s.seq));
  S.failures = (await S.db.rows("MATCH (tf:TestFailure) RETURN tf.id AS id, tf.nodeid AS test, tf.seq AS seq ORDER BY id"));
  if (!S.steps.length) throw new Error("this graph has no agent steps; the viewer expects a Blackbox recording");
  deriveSceneData(nodes, edges);
  S.guardRows = await S.db.rows(GUARD_Q);
  S.view.build(nodes, edges);
  S.iso.build({ steps: S.steps, agents: S.agents, gates: S.gates, links: S.links, tests: S.tests, runs: S.runs, recall: S.recall });
  const slider = $("#slider");
  slider.max = String(S.head);
  renderLanes();
  renderExplorer();
  renderTopbar();
  buildQueryPane();
  buildChainPane();
  $("#main").hidden = false;
  $("#boot").hidden = true;
  applyMode(S.mode, { quiet: true });
  S.view.cy.resize();
  S.iso.fit({ animate: false });
}

/** Everything the isometric scene needs, derived from the same node/edge rows that Relate returned. */
function deriveSceneData(nodes, edges) {
  const stepSeq = new Map(S.steps.map((s) => [s.id, s.seq]));
  const sym = new Map(nodes.filter((n) => n.label === "Symbol").map((n) => [n.id, n]));
  const covers = new Map();
  for (const e of edges) if (e.type === "COVERS") { const id = e.bl === "Symbol" ? e.bid : e.aid; covers.set(id, (covers.get(id) || 0) + 1); }
  S.links = new Map();
  for (const e of edges) {
    if (e.al !== "Step" || !["INSPECTED", "PROPOSED", "MODIFIED"].includes(e.type)) continue;
    const seq = stepSeq.get(e.aid);
    if (!S.links.has(seq)) S.links.set(seq, []);
    const n = sym.get(e.bid);
    S.links.get(seq).push({ id: e.bid, name: shortSym(n) || e.bid, file: baseName(n && n.file), kind: e.type.toLowerCase(), tests: covers.get(e.bid) || 0,
      before: e.before, after: e.after });
  }
  const inv = new Map(nodes.filter((n) => n.label === "Invariant").map((n) => [n.id, n]));
  const lockers = edges.filter((e) => e.type === "LOCKED");
  const blocked = new Map();
  for (const e of edges) if (e.type === "BLOCKED_BY") { if (!blocked.has(e.aid)) blocked.set(e.aid, []); blocked.get(e.aid).push(e.bid); }
  S.gates = [...blocked].map(([stepId, ids]) => ({
    seq: stepSeq.get(stepId),
    invs: ids.map((id) => ({ id, seq: (inv.get(id) || {}).seq })).sort((a, b) => a.seq - b.seq),
    locks: ids.map((id) => lockers.find((l) => l.bid === id)).filter(Boolean).map((l) => ({ seq: stepSeq.get(l.aid), inv: l.bid })),
  })).sort((a, b) => a.seq - b.seq);
  S.guardSeq = S.gates.length ? S.gates[0].seq : null;
  S.runs = nodes.filter((n) => n.label === "TestRun").map((n) => ({ seq: n.seq, passed: n.passed, failed: n.failedCount })).sort((a, b) => a.seq - b.seq);
  S.tests = nodes.filter((n) => n.label === "TestCase").sort((a, b) => String(a.id).localeCompare(String(b.id))).map((n) => ({ id: n.id, name: String(n.name) }));
  const fseq = new Map(nodes.filter((n) => n.label === "TestFailure").map((n) => [n.id, n.seq]));
  S.failureLinks = edges.filter((e) => e.type === "FAILURE_OF").map((e) => ({ test: e.bid, seq: fseq.get(e.aid) }));
  S.recall = edges.filter((e) => e.type === "SIMILAR_TO").length;
  S.counts = { symbols: nodes.filter((n) => n.label === "Symbol").length, files: nodes.filter((n) => n.label === "File").length,
    incidents: nodes.filter((n) => n.label === "HistoricalIncident").length,
    evidence: nodes.filter((n) => ["TestFailure", "RootCause", "Invariant", "TestRun"].includes(n.label)).length };
}

// ---------------------------------------------------------------------------------------------- time machine
function healthAt(t) {
  const run = [...S.runs].filter((r) => r.seq <= t).pop();
  return run ? { passed: run.passed, failed: run.failed, total: run.passed + run.failed, seq: run.seq } : null;
}
function failingTestsAt(t) {
  const out = new Set();
  for (const f of S.failureLinks) {
    if (f.seq > t) continue;
    if (!S.runs.some((r) => r.seq > f.seq && r.seq <= t && r.failed === 0)) out.add(f.test);
  }
  return out;
}
function renderHealth(t, prev) {
  const h = healthAt(t);
  const el = $("#health");
  const was = S.health;
  S.health = h;
  if (!h) { el.textContent = "no test run yet"; el.className = "health mono"; return; }
  const ok = h.failed === 0;
  el.textContent = ok ? `${h.total}/${h.total} pass` : `${h.passed}/${h.total} pass`;
  el.className = "health mono " + (ok ? "good" : "bad");
  el.title = `test run at seq ${h.seq}: ${h.passed} passed, ${h.failed} failed`;
  if (ok && was && was.failed > 0 && prev < t) { el.classList.add("ripple"); setTimeout(() => el.classList.remove("ripple"), 1000); }
}

async function setT(t, { fit = false, auto = false, animate = auto } = {}) {
  t = Math.max(0, Math.min(S.head, Math.round(t)));
  const token = ++S.token;
  const prev = S.t;
  S.t = t;
  $("#slider").value = String(t);
  $("#tlabel").textContent = `t = ${t} / ${S.head}`;
  const p = { t };
  const [sn, se, mm, mr, mp] = await Promise.all([S.db.exec(SLICE_NODES, p), S.db.exec(SLICE_EDGES, p),
    S.db.exec(MARK_MODIFIED, p), S.db.exec(MARK_REJECTED, p), S.db.exec(MARK_PROTECTED, p)]);
  if (token !== S.token) return; // a newer scrub superseded this one
  S.lastMs = Math.round([sn, se, mm, mr, mp].reduce((a, e) => a + (e.elapsed_ms || 0), 0) * 100) / 100;
  S.view.setSlice({
    nodes: new Set(sn.rows.map((r) => nodeKey(r.label, r.id))),
    edges: new Set(se.rows.map((r) => edgeKey(r.type, r.al, r.aid, r.bl, r.bid))),
  }, {
    modified: new Map(mm.rows.map((r) => [r.id, r.seq])),
    proposedRejected: new Map(mr.rows.map((r) => [r.id, r.seq])),
    protected: new Set(mp.rows.map((r) => r.id)),
  });
  const failing = failingTestsAt(t);
  S.iso.setT(t, { animate, testsFailing: failing, health: healthAt(t) });
  updateLanes();
  renderHealth(t, prev);
  const st = S.view.stats();
  $("#slicestat").textContent = `slice seq<=${t}: ${st.nodes} nodes, ${st.edges} edges shown`;
  $("#slicebadge").textContent = `seq <= ${t} · ${sn.rows.length} nodes`;
  renderProps(st, sn.rows.length, se.rows.length);
  writeHash({ t });
  if (fit) { S.view.fitVisible(insets()); }
  if (auto && S.guardSeq !== null && t === S.guardSeq && prev !== t) { S.iso.select(t); await inspect(stepData(t), { quiet: true }); }
  else if (S.follow) await followStep(t);
}

function renderLanes() {
  const lanes = $("#lanes");
  lanes.innerHTML = "";
  const frac = (seq) => (S.head ? seq / S.head : 0);
  S.agents.forEach((agent, row) => {
    const lane = document.createElement("div");
    lane.className = "lane";
    lane.innerHTML = `<span class="name" title="${esc(agent)}">${esc(agent)}</span>`;
    for (const s of S.steps.filter((x) => x.agent === agent)) {
      const bad = ["rejected", "refused", "failed"].includes(s.outcome);
      const ok = ["accepted", "passed"].includes(s.outcome);
      const b = document.createElement("button");
      b.className = `tick ${bad ? "bad" : ok ? "ok" : ""}`;
      b.style.left = `calc(var(--thumb) / 2 + (100% - var(--thumb)) * ${frac(s.seq)})`;
      b.dataset.seq = s.seq;
      b.title = `#${s.seq} ${agent}: ${s.action} (${s.outcome})`;
      b.setAttribute("aria-label", b.title);
      b.addEventListener("click", () => { stop(); setT(s.seq, { auto: true }).then(() => selectStep(s.seq, { focus: true })); });
      lane.appendChild(b);
    }
    lanes.appendChild(lane);
  });
  // dotted hand-off arcs: the step that locked an invariant -> the step the guard later rejected
  const laneOf = new Map(S.steps.map((s) => [s.seq, Math.max(0, S.agents.indexOf(s.agent))]));
  const paths = S.gates.flatMap((g) => g.locks.map((l) => {
    const x1 = frac(l.seq) * 1000, x2 = frac(g.seq) * 1000, y1 = laneOf.get(l.seq) * 22 + 12, y2 = laneOf.get(g.seq) * 22 + 12;
    return `<path data-from="${l.seq}" data-to="${g.seq}" d="M${x1.toFixed(1)},${y1} C${x1.toFixed(1)},${y1 + 26} ${x2.toFixed(1)},${y2 - 26} ${x2.toFixed(1)},${y2}"/>`;
  }));
  const hv = $("#handoff");
  hv.setAttribute("viewBox", `0 0 1000 ${Math.max(22, S.agents.length * 22)}`);
  hv.innerHTML = paths.join("");
}
function updateLanes() {
  document.querySelectorAll(".tick").forEach((b) => {
    const seq = Number(b.dataset.seq);
    b.classList.toggle("future", seq > S.t);
    b.classList.toggle("now", seq === S.t);
  });
  document.querySelectorAll("#handoff path").forEach((p) => { p.style.opacity = Number(p.dataset.to) <= S.t ? "" : "0"; });
  $("#playhead").style.left = `calc(var(--thumb) / 2 + (100% - var(--thumb)) * ${S.head ? S.t / S.head : 0})`;
}

function play() {
  if (S.playing) { stop(); return; }
  S.playing = true;
  setPlayLabel();
  if (S.t >= S.head) setT(0, { auto: true });
  S.timer = setInterval(() => { if (S.t >= S.head) stop(); else setT(S.t + 1, { auto: true }); }, 1100);
}
function stop() { S.playing = false; clearInterval(S.timer); setPlayLabel(); }
function setPlayLabel() { $("#play").innerHTML = `${iconSvg(S.playing ? "pause" : "play", 14)}<span>${S.playing ? "Pause" : "Play"}</span>`; }

// ---------------------------------------------------------------------------------------------- explorer, top bar, modes
function renderExplorer() {
  const defs = [["agents", "Agent Steps", S.steps.length], ["code", "Code Symbols", S.counts.symbols], ["evidence", "Failures & Causes", S.counts.evidence],
    ["tests", "Tests + Coverage", S.tests.length], ["files", "Files", S.counts.files], ["memory", "Synthetic Incidents", S.counts.incidents]];
  const box = $("#layers");
  box.innerHTML = "";
  for (const [key, label, n] of defs) {
    const c = document.createElement("button");
    c.className = "chip";
    c.dataset.layer = key;
    c.innerHTML = `<span>${esc(label)}</span><span class="n">${n}</span>`;
    c.addEventListener("click", () => applyLayers({ ...S.view.layers, [key]: !S.view.layers[key] }));
    box.appendChild(c);
  }
  // symbols touched: inspected, proposed, modified, or protected by an invariant
  const protectedIds = new Set(S.edges.filter((e) => e.type === "PROTECTS").map((e) => e.bid));
  const seen = new Map();
  for (const list of S.links.values()) for (const l of list) seen.set(l.id, l);
  for (const id of protectedIds) if (!seen.has(id)) { const n = S.nodes.find((x) => x.label === "Symbol" && x.id === id); seen.set(id, { id, name: shortSym(n) || id, kind: "protected" }); }
  const bad = new Set([...S.links.values()].flat().filter((l) => l.kind === "proposed").map((l) => l.id));
  const good = new Set([...S.links.values()].flat().filter((l) => l.kind === "modified").map((l) => l.id));
  $("#symbols").innerHTML = [...seen.values()].sort((a, b) => a.name.localeCompare(b.name)).map((l) =>
    `<button class="sym ${good.has(l.id) ? "ok" : ""}" data-sym="${esc(l.id)}" title="${esc(l.id)}">${bad.has(l.id) && !good.has(l.id) ? "<i></i>" : good.has(l.id) ? '<i style="background:#149B6B"></i>' : ""}${esc(l.name.split(".").pop())}</button>`).join("") ||
    '<span class="dim">none</span>';
  const rejected = S.steps.filter((s) => s.outcome === "rejected").length;
  const items = S.agents.map((a, i) => {
    const own = S.steps.filter((s) => s.agent === a);
    const range = own.length ? (own.length === 1 ? `step ${own[0].seq}` : `steps ${own[0].seq}\u2013${own[own.length - 1].seq}`) : "no steps";
    return `<li><i style="background:${AGENT_COLORS[i % AGENT_COLORS.length]}"></i>${esc(cap(a))} (${range})</li>`;
  });
  items.push(`<li><i style="background:#F8B9BD"></i>Guard Rejections (${rejected})</li>`);
  items.push(`<li><i style="background:#EEF998"></i>Vector Recall Hits (${S.recall})</li>`);
  $("#agentsList").innerHTML = items.join("");
  $("#legend").innerHTML =
    `<i style="background:#D5F5D6"></i>accepted / passed / edited<br><i style="background:#FFE0E2"></i>rejected / failing<br>` +
    `<i style="background:#E8E3FE"></i>patcher / invariant / guard<br><i style="background:#EEF998"></i>focus / vector recall<br>` +
    `<i style="background:#fff;border-style:dashed"></i>synthetic seed incident (invented)`;
  syncChips();
}
function syncChips() {
  document.querySelectorAll("#layers .chip").forEach((c) => { const on = !!S.view.layers[c.dataset.layer]; c.classList.toggle("on", on); c.setAttribute("aria-pressed", on); });
}
function applyLayers(layers) {
  S.view.setLayers(layers);
  S.iso.setLayers(S.view.layers);
  syncChips();
}

function renderTopbar() {
  const run = S.nodes.find((n) => n.label === "Run");
  const num = run ? (String(run.id).match(/\d+/) || ["1"])[0] : "1";
  $("#flightName").textContent = `Flight #${Number(num)} · ${S.agents.length > 1 ? "Multi-Agent Fix" : "Agent Run"}`;
  $("#avatars").innerHTML = S.agents.map((a, i) => `<span class="avatar" title="${esc(a)}" style="background:${AGENT_COLORS[i % AGENT_COLORS.length]};color:${i === 0 ? "#fff" : "#14161D"}">${esc(a.charAt(0).toUpperCase())}</span>`).join("");
  $("#flightMenu").innerHTML = `<div class="dim">recording</div><button disabled>${esc(S.name)}</button><label for="file">Open graph.json&hellip;</label>`;
}

function renderProps(st, nodes, rels) {
  const rows = [["slice", `seq <= ${S.t}`], ["nodes in slice", nodes], ["rels in slice", rels], ["shown in this view", `${st.nodes} nodes, ${st.edges} edges`],
    ["slice Cypher", `${S.lastMs} ms (5 statements)`], ["store", S.storage ? (S.storage.kind === "opfs" ? "durable OPFS store" : "in-memory store") : "?"],
    ["engine", `Relate WASM ${WASM_VERSION}`], ["recording", S.name]];
  $("#propsList").innerHTML = rows.map(([k, v]) => `<dt>${esc(k)}</dt><dd>${esc(v)}</dd>`).join("");
}

function applyMode(mode, { quiet = false } = {}) {
  if (mode !== "console") S.lastView = mode;
  S.mode = mode;
  document.querySelectorAll(".rail-btn[data-mode]").forEach((b) => b.classList.toggle("on", b.dataset.mode === mode));
  if (mode === "console") {
    $("#side").classList.add("wide"); setInspector(true); showTab("query");
    S.iso.resized(); return;
  }
  $("#side").classList.remove("wide");
  const preset = PRESETS[mode];
  applyLayers({ ...S.view.layers, ...preset.layers });
  $("#isohost").classList.toggle("on", preset.host === "iso");
  $("#cy").classList.toggle("on", preset.host === "cy");
  S.host = preset.host;
  if (preset.host === "cy") { S.view.cy.resize(); S.view.fitVisible(insets()); } else if (!quiet) S.iso.fit();
  if (!quiet) writeHash({ m: mode === "workflow" ? "" : mode });
}

function setInspector(open) {
  if (!open && S.mode === "console") { $("#side").classList.remove("wide"); applyMode(S.lastView || "workflow", { quiet: true }); }
  $("#side").classList.toggle("hidden", !open);
  $("#inspOpen").hidden = open;
  S.iso.resized(); if (S.host === "iso") S.iso.fit();
}

function insets() {
  if (matchMedia("(max-width: 900px)").matches) return { l: 4, r: 56, t: 4, b: 4 };
  const stage = $("#stage").getBoundingClientRect(), pad = 14;
  const vis = (el) => el && el.offsetParent !== null && !el.classList.contains("hidden");
  let l = 8, r = 8, t = 8, b = 8;
  const ex = $("#explorer"); if (vis(ex)) l = Math.max(l, ex.getBoundingClientRect().right - stage.left + pad);
  const tb = $("#topbar").getBoundingClientRect(); t = Math.max(t, tb.bottom - stage.top + pad);
  const dock = $("#timeline").getBoundingClientRect(); b = Math.max(b, stage.bottom - dock.top + pad);
  const side = $("#side"); if (vis(side)) r = Math.max(r, stage.right - side.getBoundingClientRect().left + pad);
  r = Math.max(r, stage.right - $("#tools").getBoundingClientRect().left + pad);
  return { l, r, t, b };
}

// ---------------------------------------------------------------------------------------------- tabs
function showTab(name) {
  S.tab = name;
  document.querySelectorAll("#tabs button").forEach((b) => b.classList.toggle("on", b.dataset.tab === name));
  for (const t of ["inspect", "guard", "chain", "query"]) $(`#pane-${t}`).hidden = t !== name;
  const cta = $("#cta");
  cta.hidden = name === "query" || S.guardSeq === null;
  cta.textContent = "Inspect Guard Moment";
  writeHash({ v: name === "inspect" ? "" : name });
}

// ---------------------------------------------------------------------------------------------- inspector
function selectKey(key) {
  const data = S.view.select(key);
  if (data) inspect(data);
}

function stepData(seq) {
  const s = S.stepBySeq.get(seq);
  return s ? { kind: "Step", rawId: s.id, id: nodeKey("Step", s.id), info: s } : null;
}
async function selectStep(seq, { quiet = false, focus = true } = {}) {
  const d = stepData(seq);
  if (!d) return;
  S.iso.select(seq, { focus: focus && S.host === "iso" });
  if (S.view.cy.getElementById(d.id).length) S.view.cy.$(":selected").unselect(), S.view.cy.getElementById(d.id).select();
  await inspect(d, { quiet });
}
async function followStep(t) {
  const seq = t >= 1 ? t : (S.steps[0] || {}).seq;
  if (!S.stepBySeq.has(seq)) return;
  S.iso.select(null);
  await inspect(stepData(seq), { quiet: true });
}

const KIND_ICON = { Symbol: "func", TestCase: "tube", File: "file", TestFailure: "alert", Invariant: "lock", TestRun: "flask", RootCause: "bulb", Agent: "bolt", HistoricalIncident: "layers" };

function stepSummary(step) {
  const gate = S.gates.find((g) => g.seq === step.seq);
  const links = S.links.get(step.seq) || [];
  const agentIndex = S.agents.indexOf(step.agent);
  const bad = ["rejected", "refused", "failed"].includes(step.outcome), good = ["accepted", "passed"].includes(step.outcome);
  const lockers = gate ? gate.locks.map((l) => `#${l.seq} ${S.stepBySeq.get(l.seq).action}`) : [];
  const prevRejected = [...S.steps].filter((s) => s.seq < step.seq && s.outcome === "rejected" && s.action === step.action && s.agent === step.agent).pop();
  const next = S.steps.find((s) => s.seq > step.seq && s.action === step.action && s.agent === step.agent && ["accepted", "passed"].includes(s.outcome));
  const caused = bad && lockers.length ? lockers.join(", ") : prevRejected ? `retry after #${prevRejected.seq}` : step.seq > 1 ? `#${step.seq - 1} ${S.stepBySeq.get(step.seq - 1).action}` : "root of the run";
  const grid = [["agent", step.agent || "?"], ["blocked by", gate ? gate.invs.map((i) => `invariant #${i.seq}`).join(", ") : "nothing"],
    ["caused by", caused], ["replaced by", bad && next ? `#${next.seq} ${next.action}` : "n/a"]];
  const lines = String(step.summary || "").split("\n")[0];
  let diff = "";
  if (bad && gate) {
    const why = (S.guardRows || []).filter((r) => r.step === step.id);
    diff = `<div class="diff" aria-label="guard verdict">${why.map((r) => `<div class="del">- would break ${esc(r.path[r.path.length - 1])} (${esc(r.inv)})</div>`).join("")}` +
      `${why.slice(0, 1).map((r) => `<div class="del">- ${esc((r.explanation || "").split("\n").slice(-1)[0].trim().slice(0, 160))}</div>`).join("")}` +
      `<div class="add">+ nothing written: the guard refused the edit</div></div>`;
  } else {
    const mod = links.filter((l) => l.kind === "modified");
    if (mod.length) diff = `<div class="diff" aria-label="edit hashes">${mod.map((l) => `<div class="del">- ${esc(l.name)} ${esc(l.before)}</div><div class="add">+ ${esc(l.name)} ${esc(l.after)}</div>`).join("")}</div><p class="meta">hash of the symbol before and after, as recorded; not a source diff</p>`;
  }
  const proof = bad && gate ? `<h4>Invariant proof (Cypher)</h4><pre class="block">MATCH (s:Step {id: '${esc(step.id)}'})-[b:BLOCKED_BY]->(i:Invariant)\nRETURN i.id, b.kind, b.path, b.failing_test</pre>` : "";
  return { html: `<p class="lede">${esc(lines)}</p><div class="metagrid">${grid.map(([k, v]) => `<div><small>${esc(k)}</small><span>${esc(v)}</span></div>`).join("")}</div>${diff}${proof}`,
    tone: toneOf(step, agentIndex), state: bad ? "bad" : good ? "good" : "active", icon: iconForAction(step.action) };
}

async function inspect(data, { quiet = false } = {}) {
  if (!data) { S.selected = null; $("#pane-inspect").innerHTML = inspectorHome(); $("#preview").innerHTML = previewSvg({ icon: "dot", label: "nothing selected" }); writeHash({ sel: "" }); return; }
  if (!quiet) { S.follow = false; }
  S.selected = data;
  if (!quiet) writeHash({ sel: data.id });
  const label = data.kind;
  let props = {};
  if (/^[A-Za-z]+$/.test(label)) {
    const rows = await S.db.rows(`MATCH (n:\`${label}\` {id: $id}) RETURN properties(n) AS p`, { id: data.rawId });
    props = rows[0] ? rows[0].p : {};
  }
  const info = data.info || {};
  const tags = [];
  if (label === "HistoricalIncident") tags.push('<span class="tag syn">SYNTHETIC seed data</span>');
  if (info.outcome === "rejected") tags.push('<span class="tag bad">rejected</span>');
  if (info.outcome === "accepted" || info.outcome === "passed") tags.push('<span class="tag ok">' + esc(info.outcome) + "</span>");
  const kv = Object.entries(props).filter(([k, v]) => !(v && typeof v === "object" && v.type && v.dim) && !(label === "Step" && ["summary", "detail"].includes(k))).map(([k, v]) => {
    const text = typeof v === "object" ? JSON.stringify(v) : String(v);
    return `<dt>${esc(k)}</dt><dd>${text.length > 90 || text.includes("\n") ? `<pre class="block">${esc(text)}</pre>` : esc(text)}</dd>`;
  }).join("");
  const vec = Object.entries(props).filter(([, v]) => v && typeof v === "object" && v.type && v.dim).map(([k, v]) => `${esc(k)}: vector(${v.dim}, ${v.type})`);
  const actions = [];
  if (typeof props.seq === "number" && label !== "Symbol") actions.push(`<button class="btn" data-act="time" data-seq="${props.seq}">Time-travel to seq ${props.seq}</button>`);
  if (label === "TestFailure") actions.push(`<button class="btn ok" data-act="chain" data-id="${esc(data.rawId)}">Trace causal chain</button>`);
  if (label === "Step" && info.outcome === "rejected") actions.push('<button class="btn bad" data-act="guard">Show guard moment</button>');
  if (label === "Symbol") actions.push(`<button class="btn" data-act="q1" data-id="${esc(data.rawId)}">Blast radius (Q1)</button>`);
  let head = "", pv = { icon: KIND_ICON[label] || "dot", tone: "neutral", state: "active" };
  let title = `${esc(label)} <span class="mono dim">${esc(data.rawId)}</span>`;
  if (label === "Step") {
    const sum = stepSummary(info);
    head = sum.html; pv = sum;
    title = `<span class="mono">#${info.seq} ${esc(info.action)}</span>`;
  } else if (["TestFailure", "Invariant"].includes(label)) { pv.state = "bad"; pv.tone = label === "Invariant" ? "lav" : "coral"; }
  else if (label === "RootCause" || label === "HistoricalIncident") pv.tone = "lav";
  $("#preview").innerHTML = previewSvg({ ...pv, label: `${label} ${data.rawId}` });
  $("#pane-inspect").innerHTML = `<h3>${title} ${tags.join("")}</h3>${head}` +
    `<div class="actions">${actions.join("")}</div><dl class="kv">${kv}</dl>` +
    (vec.length ? `<p class="meta">${vec.join(" | ")} (not shown)</p>` : "");
  if (!quiet) showTab("inspect");
}
function inspectorHome() {
  return `<h3>Inspect</h3><p class="dim">Click a slab or a node. <b>Guard Moment</b> jumps to the rejection, a failure's causal chain lights up
    under <b>Causal</b>, and <b>Query</b> runs Q1&ndash;Q5 or your own Cypher against the graph in this tab.</p>
    <p class="dim">Keys: left/right = scrub, space = play, g = guard moment.</p>`;
}

$("#pane-inspect").addEventListener("click", (e) => {
  const b = e.target.closest("button[data-act]");
  if (!b) return;
  const act = b.dataset.act;
  if (act === "time") setT(Number(b.dataset.seq), { auto: true });
  if (act === "chain") traceFailure(b.dataset.id);
  if (act === "guard") guardMoment();
  if (act === "q1") runPreset("Q1", { id: b.dataset.id });
});

// ---------------------------------------------------------------------------------------------- guard moment
async function guardMoment() {
  const rows = await S.db.rows(GUARD_Q);
  S.guardRows = rows;
  const pane = $("#pane-guard");
  showTab("guard");
  if (!rows.length) { pane.innerHTML = '<h3>Guard</h3><p class="dim">This recording has no guard rejection.</p>'; return; }
  const first = rows[0];
  await setT(first.seq, { animate: true });
  S.follow = false;
  S.iso.select(first.seq, { focus: S.host === "iso" });
  const keys = [nodeKey("Step", first.step)];
  const ids = [];
  const parts = rows.filter((r) => r.step === first.step).map((r) => {
    ids.push(...r.path);
    keys.push(nodeKey("Invariant", r.inv), nodeKey("TestCase", r.test));
    const chain = r.path.map((p, i) => {
      const hit = `<span class="${i === 0 || i === r.path.length - 1 ? "hit" : ""}">${esc(p)}</span>`;
      if (i === 0) return hit;
      const dir = S.view.direction(r.path[i - 1], p, "CALLS");  // read from the CALLS edges, not assumed
      return ` <span class="arrow">${dir === "rev" ? "is called by" : "calls"}</span> ${hit}`;
    }).join("");
    return `<div class="step-card bad"><span class="tag bad">${esc(r.kind)}</span> <b>${esc(r.inv)}</b>
      <p>Locked by <b>${esc(r.locker)}</b> at seq ${r.lockSeq}: <span class="dim">${esc(r.statement)}</span></p>
      <h4>Graph path (${r.hops} call hop${r.hops === 1 ? "" : "s"})</h4><div class="path">${chain}</div>
      <h4>Failing test in the dry run</h4><div class="path">${esc(r.test)}</div>
      <pre class="block">${esc((r.explanation || "").split("\n").slice(-1)[0].trim())}</pre></div>`;
  });
  pane.innerHTML = `<h3>Guard rejected step #${first.seq} <span class="mono dim">${esc(first.agent)}</span></h3>
    <p>${esc(first.summary)}</p>${parts.join("")}
    <h4>Full guard message</h4><pre class="block">${esc(first.detail)}</pre>`;
  S.view.highlight(ids, { keys });
  await inspect(stepData(first.seq), { quiet: true });
}
$("#guardBtn").addEventListener("click", guardMoment);
$("#cta").addEventListener("click", guardMoment);

// ---------------------------------------------------------------------------------------------- causal chain (Q3)
function buildChainPane() {
  const opts = S.failures.map((f) => `<option value="${esc(f.id)}">${esc(f.id)}: ${esc(String(f.test).split("::").pop())}</option>`).join("");
  $("#pane-chain").innerHTML = `<h3>Causal chain (Q3)</h3>
    <p class="dim">Pick a failure. Relate walks from the root cause that explains it, through the test and the symbol,
    to the edit that fixed it, the rejection before that, and the final green run.</p>
    <label class="f" for="chainSel">failure</label>
    <div class="row"><select id="chainSel">${opts || '<option value="">(no failures in this recording)</option>'}</select>
    <button class="btn ok" id="chainGo">Trace</button></div><div id="chainOut"></div>`;
  $("#chainGo").addEventListener("click", () => traceFailure($("#chainSel").value));
}

async function traceFailure(id) {
  showTab("chain");
  if (!id) return;
  $("#chainSel").value = id;
  const out = $("#chainOut");
  await setT(S.head);
  const rows = await S.db.rows(S.queries.presets.Q3.cypher, { failure: id });
  writeHash({ chain: id, q: "" });
  if (!rows.length) { out.innerHTML = '<p class="dim">No accepted edit touches the code this failure\'s test covers, so there is no chain.</p>'; S.view.clearHighlight(); S.iso.mark([]); return; }
  const r = rows[0];
  const names = r.path_nodes, rels = r.path_rels;
  let html = '<h4>Path from the edit to the root cause</h4><div class="path">';
  names.forEach((n, i) => {
    html += `<span class="hit">${esc(n)}</span>`;
    if (i < rels.length) {
      const dir = S.view.direction(n, names[i + 1], rels[i]);
      html += dir === "rev" ? ` <span class="arrow">&larr;${esc(rels[i])}&mdash;</span> ` : ` <span class="arrow">&mdash;${esc(rels[i])}&rarr;</span> `;
    }
  });
  html += `</div><p class="meta">path length ${r.path_length}</p>`;
  // the same chain as an ink-accented vertical timeline of steps
  const stepsInChain = [...new Set([...r.rejected_steps, ...names, r.green_step].filter((x) => S.steps.some((s) => s.id === x)))]
    .map((x) => S.steps.find((s) => s.id === x)).sort((a, b) => a.seq - b.seq);
  if (stepsInChain.length) {
    html += '<h4>Steps on the chain</h4><ol class="chain">' + stepsInChain.map((s) =>
      `<li class="${["rejected", "failed"].includes(s.outcome) ? "bad" : ["accepted", "passed"].includes(s.outcome) ? "ok" : ""}">#${s.seq} ${esc(s.action)}${s.outcome === "rejected" ? " blocked" : s.outcome === "accepted" ? " accepted" : s.outcome === "passed" ? " passed" : ""}</li>`).join("") + "</ol>";
  }
  html += `<h4>Final green run</h4><div class="step-card ok"><span class="tag ok">passed</span> ${esc(r.green_run)} by step ${esc(r.green_step)}</div>`;
  if (r.rejected_steps.length) html += `<h4>Rejected before the edit</h4><div class="step-card bad"><span class="tag bad">rejected</span> ${r.rejected_steps.map(esc).join(", ")} blocked by ${r.blocking_invariants.map(esc).join(", ")}</div>`;
  out.innerHTML = html;
  const ids = [...names, r.green_step, r.green_run, ...r.rejected_steps, ...r.blocking_invariants];
  const n = S.view.highlight(ids);
  S.iso.mark(stepsInChain.map((s) => s.seq));
  out.insertAdjacentHTML("beforeend", `<p class="meta">${n} nodes highlighted in the graph</p>`);
}

// ---------------------------------------------------------------------------------------------- query bar
function buildQueryPane() {
  const presets = S.queries.presets;
  const opts = Object.entries(presets).map(([k, p]) => `<option value="${k}">${k}: ${esc(p.title)}</option>`).join("") +
    '<option value="free">free Cypher (read-only)</option>';
  const chips = Object.keys(presets).map((k) => `<button class="qchip" data-q="${k}">${k}</button>`).join("");
  $("#pane-query").innerHTML = `<h3>Query</h3><div class="qchips" id="qChips">${chips}</div>
    <label class="f" for="qSel">preset</label><select id="qSel">${opts}</select>
    <p id="qAbout" class="dim"></p><div id="qParams"></div>
    <label class="f" for="qText">Cypher (editable, runs in this tab)</label><textarea id="qText" spellcheck="false"></textarea>
    <button class="cta" id="qRun" type="button">Run Cypher in this tab</button>
    <div class="actions"><button class="btn" id="qHl">Highlight in graph</button>
    <button class="btn" id="qClear">Clear highlight</button></div><div id="qOut"></div>`;
  $("#qSel").addEventListener("change", () => selectPreset($("#qSel").value));
  $("#qChips").addEventListener("click", (e) => { const c = e.target.closest("[data-q]"); if (c) selectPreset(c.dataset.q); });
  $("#qRun").addEventListener("click", () => runQuery());
  $("#qHl").addEventListener("click", highlightResults);
  $("#qClear").addEventListener("click", () => { S.view.clearHighlight(); S.iso.mark([]); });
  $("#qOut").addEventListener("click", (e) => {
    const td = e.target.closest("td[data-v]");
    if (td && S.view.byId.has(td.dataset.v)) { const k = S.view.byId.get(td.dataset.v)[0]; selectKey(k); S.view.highlight([td.dataset.v]); }
  });
  selectPreset("Q2");
}

function selectPreset(key, overrides = {}) {
  $("#qSel").value = key;
  document.querySelectorAll("#qChips .qchip").forEach((c) => c.classList.toggle("on", c.dataset.q === key));
  const about = $("#qAbout"), params = $("#qParams"), text = $("#qText");
  params.innerHTML = "";
  if (key === "free") {
    about.textContent = "Any read-only Cypher. Writes are refused here so the recording stays intact.";
    text.value = "MATCH (s:Step)-[:MODIFIED]->(y:Symbol)\nRETURN s.seq AS seq, y.id AS symbol";
    return;
  }
  const p = S.queries.presets[key];
  about.textContent = p.about;
  text.value = p.cypher;
  for (const [name, def] of Object.entries(p.params)) {
    let html;
    if (def === "$head") html = `<label class="f">$${name} (the slider's t)</label><input type="number" data-p="${name}" value="${overrides[name] ?? S.t}">`;
    else if (def === "$failure") html = `<label class="f">$${name}</label><select data-p="${name}">${S.failures.map((f) => `<option ${f.id === (overrides[name]) ? "selected" : ""} value="${esc(f.id)}">${esc(f.id)}: ${esc(String(f.test).split("::").pop())}</option>`).join("")}</select>`;
    else if (typeof def === "string" && def.startsWith("$embed:")) html = `<label class="f">$${name}: text, embedded in this tab with the same hashing as Python</label><input type="text" data-p="${name}" data-embed="1" value="${esc(overrides[name] ?? def.slice(7))}">`;
    else html = `<label class="f">$${name}</label><input type="${typeof def === "number" ? "number" : "text"}" data-p="${name}" value="${esc(overrides[name] ?? def)}">`;
    params.insertAdjacentHTML("beforeend", html);
  }
}

function collectParams() {
  const out = {};
  document.querySelectorAll("#qParams [data-p]").forEach((el) => {
    const v = el.value;
    out[el.dataset.p] = el.dataset.embed ? embed(v) : el.type === "number" ? Number(v) : v;
  });
  return out;
}

async function runPreset(key, overrides = {}) {
  showTab("query");
  selectPreset(key, overrides);
  await runQuery();
}

async function runQuery() {
  const out = $("#qOut");
  const cypher = $("#qText").value;
  const key = $("#qSel").value;
  if (WRITE_WORDS.test(cypher.replace(/'(?:\\.|[^'\\])*'|"(?:\\.|[^"\\])*"/g, "''"))) {
    out.innerHTML = '<div class="error" style="position:static;transform:none">Writes and CALL are refused in the viewer so the recording stays intact.</div>';
    return;
  }
  try {
    const params = collectParams();
    const env = await S.db.exec(cypher, params);
    S.lastRows = env.rows;
    const textParam = document.querySelector("#qParams [data-embed]");
    writeHash({ q: key === "free" ? "" : key, f: params.failure || "", text: textParam ? textParam.value : "", chain: "" });
    out.innerHTML = `${table(env.rows, env.columns)}<p class="meta">${env.rows.length} row${env.rows.length === 1 ? "" : "s"} in ${env.elapsed_ms} ms (Relate WASM, in this tab). Click an id cell to select it.</p>`;
  } catch (err) {
    S.lastRows = null;
    out.innerHTML = `<div class="error" style="position:static;transform:none">${esc(err.message)}</div>`;
  }
}

function highlightResults() {
  if (!S.lastRows) return;
  const ids = new Set();
  const visit = (v) => { if (typeof v === "string" && S.view.byId.has(v)) ids.add(v); else if (Array.isArray(v)) v.forEach(visit); };
  for (const row of S.lastRows) Object.values(row).forEach(visit);
  const n = S.view.highlight([...ids]);
  S.iso.mark([...ids].map((id) => (S.steps.find((s) => s.id === id) || {}).seq).filter(Boolean));
  $("#qOut").insertAdjacentHTML("beforeend", `<p class="meta">${n ? `${n} nodes highlighted` : "nothing in the result matches a node id"}</p>`);
}

// ---------------------------------------------------------------------------------------------- search, symbols, tooltips, menus
function search(q) {
  const out = $("#searchOut");
  q = q.trim().toLowerCase();
  if (!q) { out.innerHTML = ""; return; }
  const hits = S.nodes.filter((n) => n.label !== "Meta" && n.label !== "Run" && (String(n.name).toLowerCase().includes(q) || String(n.id).toLowerCase().includes(q) ||
    (n.label === "Step" && `#${n.seq} ${n.action}`.includes(q)))).slice(0, 8);
  out.innerHTML = hits.map((n) => `<button data-k="${esc(nodeKey(n.label, n.id))}" data-label="${esc(n.label)}" data-id="${esc(n.id)}">${esc(n.label === "Step" ? `#${n.seq} ${n.action}` : shortSym(n) || String(n.name).slice(0, 40))} <span class="dim">${esc(n.label)}</span></button>`).join("") || '<span class="dim">no match</span>';
}
async function spotlightSymbol(id) {
  const linked = [...S.links].filter(([, list]) => list.some((l) => l.id === id)).map(([seq]) => seq);
  const lockSeq = (S.gates.flatMap((g) => g.locks).find((l) => (S.edges.some((e) => e.type === "PROTECTS" && e.aid === l.inv && e.bid === id))) || {}).seq;
  const seq = linked.length ? linked.filter((s) => s <= S.t).pop() ?? linked[0] : lockSeq;
  S.view.highlight([id]);
  if (seq) {
    if (seq > S.t) await setT(seq, { auto: true });
    await selectStep(seq, { focus: true });
    S.iso.expand(seq);
    S.iso.highlightSymbol(id);
  }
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
  const hide = () => { tip.hidden = true; };
  document.addEventListener("mouseout", (e) => { if (e.target.closest("[data-tip]")) hide(); });
  document.addEventListener("focusout", hide);
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") hide(); });
}

// ---------------------------------------------------------------------------------------------- wiring
function stepBy(delta) { stop(); setT(S.t + delta, { auto: true }); }
function zoom(f) {
  if (S.host === "iso") S.iso.animateTo(S.iso.zoomBy(f)), S.iso.afterCam(480);
  else S.view.cy.animate({ zoom: S.view.cy.zoom() * f, duration: 200 });
}
function wire() {
  // static icons
  const set = (sel, name, size = 20) => { const el = $(sel); if (el) el.innerHTML = iconSvg(name, size); };
  set('[data-mode="workflow"]', "layers", 22); set('[data-mode="code"]', "graph", 22); set('[data-mode="evidence"]', "alert", 22);
  set('[data-mode="tests"]', "flask", 22); set('[data-mode="console"]', "console", 22); set("#explToggle", "chevrons", 20);
  set("#navTrace", "graph", 22); set("#navIncident", "alert", 22); set("#searchBtn", "search", 15); set("#openLbl", "open", 15); set("#cypherBtn", "console", 15); set("#opfsBtn", "store", 15); set("#plusBtn", "plus", 16);
  set("#toolSelect", "cursor", 17); set("#toolFocus", "focus", 17); set("#zoomIn", "zoomIn", 17); set("#zoomOut", "zoomOut", 17); set("#fitBtn", "fit", 17);
  set("#prev", "prev", 17); set("#next", "next", 17);
  setPlayLabel();
  document.querySelectorAll(".rail-btn[data-mode]").forEach((b) => b.addEventListener("click", () => applyMode(b.dataset.mode)));
  $("#explToggle").addEventListener("click", () => { const open = !$(".app").classList.contains("ex-open"); setExplorer(open); });
  document.querySelectorAll(".seg button").forEach((b) => b.addEventListener("click", () => {
    document.querySelectorAll(".seg button").forEach((x) => x.classList.toggle("on", x === b));
    $("#ex-layers").hidden = b.dataset.ex !== "layers"; $("#ex-props").hidden = b.dataset.ex !== "props";
  }));
  $("#searchBtn").addEventListener("click", () => { const row = $("#searchRow"); row.hidden = !row.hidden; if (!row.hidden) $("#searchIn").focus(); });
  $("#searchIn").addEventListener("input", (e) => search(e.target.value));
  $("#searchOut").addEventListener("click", (e) => {
    const b = e.target.closest("button[data-k]"); if (!b) return;
    if (b.dataset.label === "Step") { const s = S.steps.find((x) => x.id === b.dataset.id); setT(Math.max(S.t, s.seq), { auto: true }).then(() => selectStep(s.seq, { focus: true })); }
    else { S.view.highlight([b.dataset.id]); selectKey(b.dataset.k); }
  });
  $("#symbols").addEventListener("click", (e) => { const b = e.target.closest("button[data-sym]"); if (b) spotlightSymbol(b.dataset.sym); });
  $("#cypherBtn").addEventListener("click", () => applyMode("console"));
  $("#flightBtn").addEventListener("click", () => { const m = $("#flightMenu"); m.hidden = !m.hidden; $("#flightBtn").setAttribute("aria-expanded", String(!m.hidden)); });
  document.addEventListener("click", (e) => { if (!e.target.closest("#pillLeft")) { $("#flightMenu").hidden = true; $("#flightBtn").setAttribute("aria-expanded", "false"); } });
  $("#inspClose").addEventListener("click", () => setInspector(false));
  $("#inspOpen").addEventListener("click", () => setInspector(true));
  $("#slider").addEventListener("input", (e) => { stop(); setT(Number(e.target.value), { auto: true }); });
  $("#play").addEventListener("click", play);
  $("#prev").addEventListener("click", () => stepBy(-1));
  $("#next").addEventListener("click", () => stepBy(1));
  $("#fitBtn").addEventListener("click", () => { S.view.clearHighlight(); S.iso.mark([]); S.view.fitVisible(insets()); S.iso.fit(); });
  $("#zoomIn").addEventListener("click", () => zoom(1.3));
  $("#zoomOut").addEventListener("click", () => zoom(1 / 1.3));
  $("#toolSelect").addEventListener("click", () => { S.view.clearHighlight(); S.iso.mark([]); S.iso.select(null); S.follow = true; followStep(S.t); });
  $("#toolFocus").addEventListener("click", () => {
    S.focus = !S.focus;
    $("#toolFocus").classList.toggle("on", S.focus); $("#toolFocus").setAttribute("aria-pressed", String(S.focus));
    S.iso.setFocus(S.focus); S.view.setFocus(S.focus);
  });
  document.querySelectorAll("#tabs button").forEach((b) => b.addEventListener("click", () => showTab(b.dataset.tab)));
  document.addEventListener("keydown", (e) => {
    if (/^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement.tagName) && document.activeElement.id !== "slider") return;
    const onControl = document.activeElement.closest?.("button, [role=button], label");
    if (e.key === "ArrowLeft") { e.preventDefault(); stepBy(-1); }
    else if (e.key === "ArrowRight") { e.preventDefault(); stepBy(1); }
    else if (e.key === " " && !onControl) { e.preventDefault(); play(); }
    else if (e.key.toLowerCase() === "g" && !e.ctrlKey && !e.metaKey) guardMoment();
    else if (e.key === "Escape") { S.view.clearHighlight(); S.iso.mark([]); }
  });
  const file = $("#file");
  file.addEventListener("change", async () => { if (file.files[0]) await openFile(file.files[0]); file.value = ""; });
  document.querySelectorAll("label.circ").forEach((l) => l.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); file.click(); } }));
  const drop = document.createElement("div");
  drop.className = "drop"; drop.textContent = "Drop a *.graph.json to replay it";
  drop.style.cssText = "position:fixed;inset:0;background:rgba(243,242,252,.92);display:none;align-items:center;justify-content:center;font-size:20px;font-weight:700;border:3px dashed #14161D;z-index:90";
  document.body.appendChild(drop);
  let depth = 0;
  window.addEventListener("dragenter", (e) => { e.preventDefault(); depth++; drop.style.display = "flex"; });
  window.addEventListener("dragleave", () => { if (--depth <= 0) { depth = 0; drop.style.display = "none"; } });
  window.addEventListener("dragover", (e) => e.preventDefault());
  window.addEventListener("drop", async (e) => {
    e.preventDefault(); depth = 0; drop.style.display = "none";
    if (e.dataTransfer.files[0]) await openFile(e.dataTransfer.files[0]);
  });
  initTips();
}

function setExplorer(open) {
  $(".app").classList.toggle("ex-open", open);
  $("#explToggle").setAttribute("aria-expanded", String(open));
  requestAnimationFrame(() => { S.iso.resized(); if (S.host === "iso") S.iso.fit(); });
}

async function openFile(file) {
  try {
    stop();
    await loadGraphText(await file.text(), file.name);
    await applyHash(true);
  } catch (err) { showError(err.message); }
}

async function applyHash(fresh = false) {
  const h = readHash();
  if (h.m && (PRESETS[h.m] || h.m === "console")) applyMode(h.m, { quiet: true });
  const t = h.t !== undefined && h.t !== "" ? Number(h.t) : S.head;
  await setT(Number.isFinite(t) ? t : S.head, { fit: true });
  if (h.v === "guard") await guardMoment();
  else if (h.chain) await traceFailure(h.chain);
  else if (h.q) {
    showTab("query");
    const overrides = {};
    if (h.f) overrides.failure = h.f;
    if (h.text) for (const [name, def] of Object.entries(S.queries.presets[h.q]?.params || {})) if (String(def).startsWith("$embed:")) overrides[name] = h.text;
    if (S.queries.presets[h.q]) { selectPreset(h.q, overrides); await runQuery(); }
  } else if (h.v && ["query", "chain"].includes(h.v)) showTab(h.v);
  else showTab("inspect");
  if (h.sel && !fresh) { const keys = S.view.byId.get(h.sel); if (keys) selectKey(keys[0]); }
  else if (!h.sel) {
    // never leave the inspector empty: the guard moment if we are on it, otherwise the step at t
    S.follow = true;
    await followStep(S.t);
  }
  S.iso.fit({ animate: false });
}

async function main() {
  try {
    wire();
    $("#pane-inspect").innerHTML = inspectorHome();
    S.queries = await (await fetch("./queries.json")).json();
    S.view = new GraphView($("#cy"));
    S.iso = new IsoView($("#isohost"), {
      insets,
      onSelect: (seq) => selectStep(seq, { focus: true }),
      onGate: () => guardMoment(),
      onSymbol: (id) => { S.view.highlight([id]); },
    });
    S.host = "iso";
    S.view.onSelect = (data) => {
      if (data && data.kind === "Step") S.iso.select(data.info.seq);
      if (data && data.kind === "TestFailure" && S.tab === "chain") traceFailure(data.rawId);
      inspect(data);
    };
    setExplorer(innerWidth >= 1400);
    S.db = new RelateClient();
    const wantOpfs = new URLSearchParams(location.search).get("opfs") !== "0"; // ?opfs=0 forces the in-memory store
    const { storage } = await S.db.init(wantOpfs);
    setBadge(storage.kind === "opfs" ? `Relate WASM ${WASM_VERSION} | OPFS ready` : `Relate WASM ${WASM_VERSION} | in-memory (` + storage.reason + ")", storage.kind !== "opfs");
    const { text, name } = await fetchGraph();
    await loadGraphText(text, name);
    await applyHash(true);
    window.__blackbox = { ready: true, state: S }; // for the browser test
  } catch (err) {
    $("#boot").hidden = false;
    $("#boot").innerHTML = "<b>The viewer could not start.</b>";
    showError(err.stack || err.message);
    window.__blackbox = { ready: false, error: String(err.message || err) };
  }
}
main();

// Blackbox.relate viewer. No bundler: native ES modules, Relate WASM in a dedicated worker, Cytoscape for drawing.
import { RelateClient } from "./db.js";
import { GraphView, nodeKey, edgeKey, LAYER_OF_LABEL } from "./graphview.js";
import { embed } from "./embedding.js";

const $ = (sel, root = document) => root.querySelector(sel);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
// The recording's URL comes from <meta name="blackbox-graph"> so a static host can point it elsewhere.
const metaGraph = document.querySelector('meta[name="blackbox-graph"]');
const GRAPH_URLS = [metaGraph ? metaGraph.content : "../stores/demo-flight.graph.json"];
const WRITE_WORDS = /\b(CREATE|MERGE|DELETE|DETACH|SET|REMOVE|DROP|FOREACH|LOAD|CALL)\b/i;

const S = { db: null, view: null, doc: null, queries: null, t: 0, head: 0, steps: [], agents: [], failures: [],
  tab: "inspect", playing: false, timer: null, token: 0, selected: null, lastRows: null, storage: null };

const NODE_Q = "MATCH (n) RETURN labels(n)[0] AS label, n.id AS id, n.seq AS seq, " +
  "coalesce(n.qname, n.name, n.path, n.title, n.statement, n.text, n.id) AS name, n.action AS action, n.outcome AS outcome, " +
  "n.confidence AS confidence, n.outcome_at_seed AS seedOutcome, n.test_nodeid AS testId, n.file AS file, " +
  "n.line_start AS lineStart, n.passed AS passed, n.failed AS failedCount";
const EDGE_Q = "MATCH (a)-[r]->(b) RETURN type(r) AS type, labels(a)[0] AS al, a.id AS aid, labels(b)[0] AS bl, b.id AS bid, " +
  "r.seq AS seq, r.hops AS hops, r.score AS score";
const AGENT_Q = "MATCH (a:Agent)-[:EXECUTED]->(s:Step) RETURN s.id AS step, a.id AS agent";
const SLICE_NODES = "MATCH (n) WHERE n.seq <= $t RETURN labels(n)[0] AS label, n.id AS id";
const SLICE_EDGES = "MATCH (a)-[r]->(b) WHERE r.seq <= $t RETURN type(r) AS type, labels(a)[0] AS al, a.id AS aid, labels(b)[0] AS bl, b.id AS bid";
const MARK_MODIFIED = "MATCH (:Step)-[m:MODIFIED]->(s:Symbol) WHERE m.seq <= $t RETURN s.id AS id, m.seq AS seq";
const MARK_REJECTED = "MATCH (st:Step {outcome: 'rejected'})-[:PROPOSED]->(s:Symbol) WHERE st.seq <= $t RETURN s.id AS id, st.seq AS seq";
const MARK_PROTECTED = "MATCH (i:Invariant {active: true})-[:PROTECTS]->(s:Symbol) WHERE i.seq <= $t RETURN s.id AS id";

// ---------------------------------------------------------------------------------------------- utilities
function showError(msg) { const el = $("#error"); el.textContent = msg; el.hidden = !msg; }
function setBadge(text, warn = false) { const b = $("#badge"); b.textContent = text; b.classList.toggle("warn", warn); b.title = text; }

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
  setBadge(`Relate WASM 1.5.0 | ${res.storage.kind === "opfs" ? "durable OPFS store" + (res.reused ? " (reopened)" : "") : "in-memory store"}` +
    ` | ${res.nodes} nodes, ${res.relationships} rels | ${name}`, res.storage.kind !== "opfs");
  if (res.storage.reason) $("#badge").title = res.storage.reason;
  await bootstrapGraph();
}

async function bootstrapGraph() {
  const [nodes, edges, agentRows] = await Promise.all([S.db.rows(NODE_Q), S.db.rows(EDGE_Q), S.db.rows(AGENT_Q)]);
  const agentOf = new Map(agentRows.map((r) => [r.step, r.agent]));
  for (const n of nodes) if (n.label === "Step") n.agent = agentOf.get(n.id);
  S.steps = nodes.filter((n) => n.label === "Step").sort((a, b) => a.seq - b.seq);
  S.agents = nodes.filter((n) => n.label === "Agent").sort((a, b) => a.seq - b.seq).map((a) => a.id);
  S.head = Math.max(0, ...S.steps.map((s) => s.seq));
  S.failures = (await S.db.rows("MATCH (tf:TestFailure) RETURN tf.id AS id, tf.nodeid AS test, tf.seq AS seq ORDER BY id"));
  if (!S.steps.length) throw new Error("this graph has no agent steps; the viewer expects a Blackbox recording");
  S.view.build(nodes, edges);
  const slider = $("#slider");
  slider.max = String(S.head);
  renderLanes();
  renderChips();
  renderLegend();
  buildQueryPane();
  buildChainPane();
  $("#main").hidden = false;
  $("#boot").hidden = true;
  S.view.cy.resize();
}

// ---------------------------------------------------------------------------------------------- time machine
async function setT(t, { fit = false } = {}) {
  t = Math.max(0, Math.min(S.head, Math.round(t)));
  const token = ++S.token;
  S.t = t;
  $("#slider").value = String(t);
  $("#tlabel").textContent = `t = ${t} / ${S.head}`;
  const p = { t };
  const [sn, se, mm, mr, mp] = await Promise.all([S.db.rows(SLICE_NODES, p), S.db.rows(SLICE_EDGES, p),
    S.db.rows(MARK_MODIFIED, p), S.db.rows(MARK_REJECTED, p), S.db.rows(MARK_PROTECTED, p)]);
  if (token !== S.token) return; // a newer scrub superseded this one
  S.view.setSlice({
    nodes: new Set(sn.map((r) => nodeKey(r.label, r.id))),
    edges: new Set(se.map((r) => edgeKey(r.type, r.al, r.aid, r.bl, r.bid))),
  }, {
    modified: new Map(mm.map((r) => [r.id, r.seq])),
    proposedRejected: new Map(mr.map((r) => [r.id, r.seq])),
    protected: new Set(mp.map((r) => r.id)),
  });
  updateLanes();
  const st = S.view.stats();
  $("#slicestat").textContent = `slice seq<=${t}: ${st.nodes} nodes, ${st.edges} edges shown`;
  writeHash({ t });
  if (fit) S.view.fitVisible();
}

function renderLanes() {
  const lanes = $("#lanes");
  lanes.innerHTML = "";
  for (const agent of S.agents) {
    const lane = document.createElement("div");
    lane.className = "lane";
    lane.innerHTML = `<span class="name">${esc(agent)}</span>`;
    for (const s of S.steps.filter((x) => x.agent === agent)) {
      const bad = ["rejected", "refused", "failed"].includes(s.outcome);
      const ok = ["accepted", "passed"].includes(s.outcome);
      const b = document.createElement("button");
      b.className = `tick ${bad ? "bad" : ok ? "ok" : ""}`;
      b.style.left = `calc(var(--thumb) / 2 + (100% - var(--thumb)) * ${S.head ? s.seq / S.head : 0})`;
      b.dataset.seq = s.seq;
      b.title = `#${s.seq} ${agent}: ${s.action} (${s.outcome})`;
      b.setAttribute("aria-label", b.title);
      b.addEventListener("click", () => { setT(s.seq); selectKey(nodeKey("Step", s.id)); });
      lane.appendChild(b);
    }
    lanes.appendChild(lane);
  }
}
function updateLanes() {
  document.querySelectorAll(".tick").forEach((b) => {
    const seq = Number(b.dataset.seq);
    b.classList.toggle("future", seq > S.t);
    b.classList.toggle("now", seq === S.t);
  });
}

function play() {
  if (S.playing) { stop(); return; }
  S.playing = true;
  $("#play").textContent = "Pause";
  if (S.t >= S.head) setT(0);
  S.timer = setInterval(() => { if (S.t >= S.head) stop(); else setT(S.t + 1); }, 850);
}
function stop() { S.playing = false; clearInterval(S.timer); $("#play").textContent = "Play"; }

// ---------------------------------------------------------------------------------------------- layers and legend
function renderChips() {
  const defs = [["code", "code"], ["agents", "agent steps"], ["evidence", "failures, causes, invariants"],
    ["tests", "all tests + coverage"], ["files", "files"], ["memory", "incidents (synthetic)"]];
  const box = $("#layers");
  box.innerHTML = "";
  for (const [key, label] of defs) {
    const c = document.createElement("button");
    c.className = "chip" + (S.view.layers[key] ? " on" : "");
    c.textContent = label;
    c.setAttribute("aria-pressed", S.view.layers[key]);
    c.addEventListener("click", () => {
      const on = !S.view.layers[key];
      S.view.setLayers({ [key]: on });
      c.classList.toggle("on", on);
      c.setAttribute("aria-pressed", on);
    });
    box.appendChild(c);
  }
}
function renderLegend() {
  $("#legend").innerHTML =
    `<i style="border-color:var(--ok);background:#12382b"></i>accepted / passed / edited symbol &nbsp; ` +
    `<i style="border-color:var(--bad);background:#42202a"></i>rejected / failing &nbsp; ` +
    `<i style="border-color:#e8f1ff"></i>protected by an invariant &nbsp; ` +
    `<i style="border-color:#8a7fd0;border-style:dashed"></i>synthetic seed incident (invented)`;
}

// ---------------------------------------------------------------------------------------------- tabs
function showTab(name) {
  S.tab = name;
  document.querySelectorAll("#tabs button").forEach((b) => b.classList.toggle("on", b.dataset.tab === name));
  for (const t of ["inspect", "guard", "chain", "query"]) $(`#pane-${t}`).hidden = t !== name;
  writeHash({ v: name === "inspect" ? "" : name });
}

// ---------------------------------------------------------------------------------------------- inspector
function selectKey(key) {
  const data = S.view.select(key);
  if (data) inspect(data);
}

async function inspect(data) {
  if (!data) { S.selected = null; $("#pane-inspect").innerHTML = inspectorHome(); writeHash({ sel: "" }); return; }
  S.selected = data;
  writeHash({ sel: data.id });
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
  const kv = Object.entries(props).filter(([, v]) => !(v && typeof v === "object" && v.type && v.dim)).map(([k, v]) => {
    const text = typeof v === "object" ? JSON.stringify(v) : String(v);
    return `<dt>${esc(k)}</dt><dd>${text.length > 90 || text.includes("\n") ? `<pre class="block">${esc(text)}</pre>` : esc(text)}</dd>`;
  }).join("");
  const vec = Object.entries(props).filter(([, v]) => v && typeof v === "object" && v.type && v.dim).map(([k, v]) => `${esc(k)}: vector(${v.dim}, ${v.type})`);
  const actions = [];
  if (typeof props.seq === "number" && label !== "Symbol") actions.push(`<button class="btn" data-act="time" data-seq="${props.seq}">Time-travel to seq ${props.seq}</button>`);
  if (label === "TestFailure") actions.push(`<button class="btn ok" data-act="chain" data-id="${esc(data.rawId)}">Trace causal chain</button>`);
  if (label === "Step" && info.outcome === "rejected") actions.push('<button class="btn bad" data-act="guard">Show guard moment</button>');
  if (label === "Symbol") actions.push(`<button class="btn" data-act="q1" data-id="${esc(data.rawId)}">Blast radius (Q1)</button>`);
  $("#pane-inspect").innerHTML = `<h3>${esc(label)} <span class="mono dim">${esc(data.rawId)}</span></h3>${tags.join("")}` +
    `<div class="actions">${actions.join("")}</div><dl class="kv">${kv}</dl>` +
    (vec.length ? `<p class="meta">${vec.join(" | ")} (not shown)</p>` : "");
  showTab("inspect");
}
function inspectorHome() {
  return `<h3>Inspect</h3><p class="dim">Click a node. Use the <b>Guard moment</b> button below to jump to the rejection,
    select a <b>failure</b> (octagon) to light up its causal chain, or open <b>Query</b> to run Q1&ndash;Q5 or your own Cypher
    against the graph in this tab.</p><p class="dim">Keys: left/right = scrub, space = play, g = guard moment.</p>`;
}

$("#pane-inspect").addEventListener("click", (e) => {
  const b = e.target.closest("button[data-act]");
  if (!b) return;
  const act = b.dataset.act;
  if (act === "time") setT(Number(b.dataset.seq));
  if (act === "chain") traceFailure(b.dataset.id);
  if (act === "guard") guardMoment();
  if (act === "q1") runPreset("Q1", { id: b.dataset.id });
});

// ---------------------------------------------------------------------------------------------- guard moment
async function guardMoment() {
  const rows = await S.db.rows(
    "MATCH (s:Step)-[b:BLOCKED_BY]->(i:Invariant) OPTIONAL MATCH (l:Step)-[:LOCKED]->(i) OPTIONAL MATCH (a:Agent)-[:EXECUTED]->(l) " +
    "OPTIONAL MATCH (ag:Agent)-[:EXECUTED]->(s) " +
    "RETURN s.id AS step, s.seq AS seq, s.summary AS summary, s.detail AS detail, ag.id AS agent, b.kind AS kind, b.hops AS hops, " +
    "b.path AS path, b.failing_test AS test, b.explanation AS explanation, i.id AS inv, i.statement AS statement, " +
    "i.test_nodeid AS invTest, a.id AS locker, l.seq AS lockSeq ORDER BY s.seq, i.id");
  const pane = $("#pane-guard");
  showTab("guard");
  if (!rows.length) { pane.innerHTML = '<h3>Guard</h3><p class="dim">This recording has no guard rejection.</p>'; return; }
  const first = rows[0];
  await setT(first.seq);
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
}
$("#guardBtn").addEventListener("click", guardMoment);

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
  if (!rows.length) { out.innerHTML = '<p class="dim">No accepted edit touches the code this failure\'s test covers, so there is no chain.</p>'; S.view.clearHighlight(); return; }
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
  html += `<h4>Final green run</h4><div class="step-card ok"><span class="tag ok">passed</span> ${esc(r.green_run)} by step ${esc(r.green_step)}</div>`;
  if (r.rejected_steps.length) html += `<h4>Rejected before the edit</h4><div class="step-card bad"><span class="tag bad">rejected</span> ${r.rejected_steps.map(esc).join(", ")} blocked by ${r.blocking_invariants.map(esc).join(", ")}</div>`;
  out.innerHTML = html;
  const ids = [...names, r.green_step, r.green_run, ...r.rejected_steps, ...r.blocking_invariants];
  const n = S.view.highlight(ids);
  out.insertAdjacentHTML("beforeend", `<p class="meta">${n} nodes highlighted in the graph</p>`);
}

// ---------------------------------------------------------------------------------------------- query bar
function buildQueryPane() {
  const presets = S.queries.presets;
  const opts = Object.entries(presets).map(([k, p]) => `<option value="${k}">${k}: ${esc(p.title)}</option>`).join("") +
    '<option value="free">free Cypher (read-only)</option>';
  $("#pane-query").innerHTML = `<h3>Query</h3>
    <label class="f" for="qSel">preset</label><select id="qSel">${opts}</select>
    <p id="qAbout" class="dim"></p><div id="qParams"></div>
    <label class="f" for="qText">Cypher (editable, runs in this tab)</label><textarea id="qText" spellcheck="false"></textarea>
    <div class="actions"><button class="btn ok" id="qRun">Run</button><button class="btn" id="qHl">Highlight in graph</button>
    <button class="btn" id="qClear">Clear highlight</button></div><div id="qOut"></div>`;
  $("#qSel").addEventListener("change", () => selectPreset($("#qSel").value));
  $("#qRun").addEventListener("click", () => runQuery());
  $("#qHl").addEventListener("click", highlightResults);
  $("#qClear").addEventListener("click", () => S.view.clearHighlight());
  $("#qOut").addEventListener("click", (e) => {
    const td = e.target.closest("td[data-v]");
    if (td && S.view.byId.has(td.dataset.v)) { const k = S.view.byId.get(td.dataset.v)[0]; selectKey(k); S.view.highlight([td.dataset.v]); }
  });
  selectPreset("Q2");
}

function selectPreset(key, overrides = {}) {
  $("#qSel").value = key;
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
    out.innerHTML = '<div class="error">Writes and CALL are refused in the viewer so the recording stays intact.</div>';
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
    out.innerHTML = `<div class="error">${esc(err.message)}</div>`;
  }
}

function highlightResults() {
  if (!S.lastRows) return;
  const ids = new Set();
  const visit = (v) => { if (typeof v === "string" && S.view.byId.has(v)) ids.add(v); else if (Array.isArray(v)) v.forEach(visit); };
  for (const row of S.lastRows) Object.values(row).forEach(visit);
  const n = S.view.highlight([...ids]);
  $("#qOut").insertAdjacentHTML("beforeend", `<p class="meta">${n ? `${n} nodes highlighted` : "nothing in the result matches a node id"}</p>`);
}

// ---------------------------------------------------------------------------------------------- wiring
function wire() {
  $("#slider").addEventListener("input", (e) => { stop(); setT(Number(e.target.value)); });
  $("#play").addEventListener("click", play);
  $("#prev").addEventListener("click", () => { stop(); setT(S.t - 1); });
  $("#next").addEventListener("click", () => { stop(); setT(S.t + 1); });
  $("#fitBtn").addEventListener("click", () => { S.view.clearHighlight(); S.view.fitVisible(); });
  document.querySelectorAll("#tabs button").forEach((b) => b.addEventListener("click", () => showTab(b.dataset.tab)));
  document.addEventListener("keydown", (e) => {
    if (/^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement.tagName) && document.activeElement.id !== "slider") return;
    if (e.key === "ArrowLeft") { e.preventDefault(); stop(); setT(S.t - 1); }
    else if (e.key === "ArrowRight") { e.preventDefault(); stop(); setT(S.t + 1); }
    else if (e.key === " " && document.activeElement.tagName !== "BUTTON") { e.preventDefault(); play(); }
    else if (e.key === "g") guardMoment();
    else if (e.key === "Escape") S.view.clearHighlight();
  });
  const file = $("#file");
  file.addEventListener("change", async () => { if (file.files[0]) await openFile(file.files[0]); file.value = ""; });
  const drop = document.createElement("div");
  drop.className = "drop"; drop.textContent = "Drop a *.graph.json to replay it";
  document.body.appendChild(drop);
  let depth = 0;
  window.addEventListener("dragenter", (e) => { e.preventDefault(); depth++; drop.classList.add("on"); });
  window.addEventListener("dragleave", () => { if (--depth <= 0) { depth = 0; drop.classList.remove("on"); } });
  window.addEventListener("dragover", (e) => e.preventDefault());
  window.addEventListener("drop", async (e) => {
    e.preventDefault(); depth = 0; drop.classList.remove("on");
    if (e.dataTransfer.files[0]) await openFile(e.dataTransfer.files[0]);
  });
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
  if (!h.sel) $("#pane-inspect").innerHTML = $("#pane-inspect").innerHTML || inspectorHome();
}

async function main() {
  try {
    $("#pane-inspect").innerHTML = inspectorHome();
    S.queries = await (await fetch("./queries.json")).json();
    S.view = new GraphView($("#cy"));
    S.view.onSelect = (data) => { if (data && data.kind === "TestFailure" && S.tab === "chain") traceFailure(data.rawId); inspect(data); };
    wire();
    S.db = new RelateClient();
    const wantOpfs = new URLSearchParams(location.search).get("opfs") !== "0"; // ?opfs=0 forces the in-memory store
    const { storage } = await S.db.init(wantOpfs);
    setBadge(storage.kind === "opfs" ? "Relate WASM 1.5.0 | OPFS ready" : "Relate WASM 1.5.0 | in-memory (" + storage.reason + ")", storage.kind !== "opfs");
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

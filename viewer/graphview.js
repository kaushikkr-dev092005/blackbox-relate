// Cytoscape view: layered layout (agent steps, evidence, tests, code, memory), styles, visibility and highlights.
import cytoscape from "./vendor/cytoscape/cytoscape.esm.min.js";

export const COLORS = {
  bg: "#FFFFFF", panel: "#FFFFFF", line: "#14161D", text: "#14161D", dim: "#5B6178",
  accept: "#0F7A56",   // accepted / passed / modified
  reject: "#D92D3A",   // rejected / failed / blocked
  node: "#FFFFFF", nodeBorder: "#14161D", step: "#FFFFFF", memory: "#EEF998",
};
const ALWAYS_HIDDEN_LABELS = new Set(["Meta", "Run"]);
const ALWAYS_HIDDEN_TYPES = new Set(["IN_RUN"]);

export const LAYER_OF_LABEL = {
  Symbol: "code", File: "files", TestCase: "tests", Agent: "agents", Step: "agents",
  TestRun: "evidence", TestFailure: "evidence", RootCause: "evidence", Invariant: "evidence",
  HistoricalIncident: "memory",
};
export const LAYER_OF_TYPE = {
  CALLS: "code", CONTAINS: "files", COVERS: "tests",
  EXECUTED: "agents", INSPECTED: "agents", PROPOSED: "agents", MODIFIED: "agents",
  RAN: "evidence", FAILED: "evidence", FAILURE_OF: "evidence", HYPOTHESIZED: "evidence", EXPLAINS: "evidence",
  LOCKED: "evidence", PROTECTS: "evidence", BLOCKED_BY: "evidence", CONFLICTS_WITH: "evidence",
  SIMILAR_TO: "memory",
};

const widthOf = (label) => Math.max(26, Math.round(String(label).length * 6.7 + 16));

export const nodeKey = (label, id) => `${label}|${id}`;
export const edgeKey = (type, al, aid, bl, bid) => `${type}|${al}:${aid}|${bl}:${bid}`;

function shortName(n) {
  switch (n.label) {
    case "Symbol": return String(n.name).split(".").slice(2).join(".") || String(n.name);
    case "TestCase": return String(n.name).replace(/^test_/, "").slice(0, 26);
    case "File": return String(n.name).replace(/^ledger\//, "").replace(/\.py$/, "");
    case "Step": return `#${n.seq} ${n.action}`;
    case "TestRun": return `run: ${n.passed ?? "?"} pass / ${n.failedCount ?? "?"} fail`;
    case "TestFailure": return String(n.id).replace(/^fail-0*/, "failure ");
    case "RootCause": return `root cause ${n.confidence ?? ""}`.trim();
    case "Invariant": return `invariant #${n.seq}`;
    case "HistoricalIncident": return `${n.id} (synthetic)`;
    case "Agent": return String(n.id);
    default: return String(n.name ?? n.id);
  }
}

/** Compute fixed positions for every node (stable across time-travel). */
export function computeLayout(nodes, edges) {
  const pos = new Map();
  const steps = nodes.filter((n) => n.label === "Step");
  const agents = nodes.filter((n) => n.label === "Agent").sort((a, b) => a.seq - b.seq);
  const lane = new Map(agents.map((a, i) => [a.id, i]));
  const DX = 150, X0 = 190, LANE = 62;
  const head = Math.max(1, ...steps.map((s) => s.seq));
  const width = Math.max(1500, X0 + (head - 1) * DX + 160);
  agents.forEach((a, i) => pos.set(nodeKey("Agent", a.id), { x: 60, y: 30 + i * LANE }));
  const stepX = new Map();
  for (const s of steps) {
    const x = X0 + (s.seq - 1) * DX;
    stepX.set(s.id, x);
    pos.set(nodeKey("Step", s.id), { x, y: 30 + (lane.get(s.agent) ?? 0) * LANE });
  }
  const evY = 30 + Math.max(1, agents.length) * LANE + 60;
  const parentOf = new Map(); // child key -> parent key
  for (const e of edges) {
    if (["RAN", "FAILED", "HYPOTHESIZED", "LOCKED"].includes(e.type)) parentOf.set(nodeKey(e.bl, e.bid), nodeKey(e.al, e.aid));
  }
  const xOfKey = (key) => {
    if (pos.has(key) && key.startsWith("Step|")) return pos.get(key).x;
    const p = parentOf.get(key);
    return p ? xOfKey(p) : null;
  };
  const failuresByRun = new Map();
  for (const n of nodes) {
    if (["TestRun", "RootCause", "Invariant"].includes(n.label)) {
      const x = xOfKey(nodeKey(n.label, n.id));
      pos.set(nodeKey(n.label, n.id), { x: x ?? X0, y: evY });
    } else if (n.label === "TestFailure") {
      const p = parentOf.get(nodeKey("TestFailure", n.id)) || "none";
      if (!failuresByRun.has(p)) failuresByRun.set(p, []);
      failuresByRun.get(p).push(n);
    }
  }
  for (const [p, list] of failuresByRun) {
    const base = xOfKey(nodeKey("TestFailure", list[0].id)) ?? X0;
    list.sort((a, b) => String(a.id).localeCompare(String(b.id)));
    list.forEach((n, i) => pos.set(nodeKey("TestFailure", n.id), {
      x: base + (i - (list.length - 1) / 2) * 52, y: evY + 78 + (i % 2) * 34 }));
  }
  const tests = nodes.filter((n) => n.label === "TestCase").sort((a, b) => String(a.id).localeCompare(String(b.id)));
  const testY = evY + 190, perRow = 20;
  tests.forEach((n, i) => pos.set(nodeKey("TestCase", n.id), {
    x: 60 + (i % perRow) * ((width - 120) / (perRow - 1)), y: testY + Math.floor(i / perRow) * 46 }));
  const files = nodes.filter((n) => n.label === "File").sort((a, b) => String(a.id).localeCompare(String(b.id)));
  const colW = (width - 100) / Math.max(1, files.length);
  const codeY = testY + 140;
  const colOf = new Map(files.map((f, i) => [f.id, i]));
  files.forEach((f, i) => pos.set(nodeKey("File", f.id), { x: 70 + i * colW, y: codeY - 38 }));
  const byFile = new Map();
  for (const n of nodes.filter((x) => x.label === "Symbol")) {
    if (!byFile.has(n.file)) byFile.set(n.file, []);
    byFile.get(n.file).push(n);
  }
  for (const [file, list] of byFile) {
    list.sort((a, b) => (a.lineStart ?? 0) - (b.lineStart ?? 0));
    const col = colOf.get(file) ?? 0;
    list.forEach((n, i) => pos.set(nodeKey("Symbol", n.id), { x: 70 + col * colW, y: codeY + i * 34 }));
  }
  const inc = nodes.filter((n) => n.label === "HistoricalIncident").sort((a, b) => String(a.id).localeCompare(String(b.id)));
  inc.forEach((n, i) => pos.set(nodeKey("HistoricalIncident", n.id), { x: width + 120, y: 20 + i * 52 }));
  return { pos, width, evY, testY, codeY };
}

const INK = "#14161D";
const STYLE = [
  { selector: "node", style: {
    "background-color": COLORS.node, "border-color": INK, "border-width": 1.25, color: INK,
    "font-family": "JetBrains Mono, ui-monospace, SFMono-Regular, Menlo, Consolas, monospace", "font-size": 11, label: "data(label)",
    "text-valign": "center", "text-halign": "center", "text-wrap": "none", shape: "round-rectangle",
    width: "data(w)", height: 24, padding: "6px", "min-zoomed-font-size": 5, "overlay-opacity": 0,
    "underlay-opacity": 0, "underlay-padding": 7, "underlay-color": "#E4FA70" } },
  { selector: "node[kind = 'File']", style: { shape: "tag", "background-color": "#F4F2FF", color: COLORS.dim, "font-size": 10 } },
  { selector: "node[kind = 'Agent']", style: { shape: "round-rectangle", "background-color": "#D9D2FD", "font-size": 12, "font-weight": "bold" } },
  { selector: "node[kind = 'Step']", style: { shape: "ellipse", "background-color": "#FFFFFF", "font-size": 11, height: 36, padding: "10px" } },
  { selector: "node[kind = 'TestCase']", style: { shape: "diamond", "background-color": "#FFFFFF", "font-size": 9, width: 26, height: 26, padding: "0px", "text-valign": "bottom", "text-margin-y": 5 } },
  { selector: "node[kind = 'TestRun']", style: { shape: "barrel", "background-color": "#F4F2FF" } },
  { selector: "node[kind = 'TestFailure']", style: { shape: "octagon", "background-color": "#FFE0E2", "border-color": COLORS.reject, "font-size": 10 } },
  { selector: "node[kind = 'RootCause']", style: { shape: "hexagon", "background-color": "#E8E3FE", "border-color": "#4A3FB0", height: 30 } },
  { selector: "node[kind = 'Invariant']", style: { shape: "pentagon", "background-color": "#E8E3FE", "border-color": INK, "border-width": 2, height: 32 } },
  { selector: "node[kind = 'HistoricalIncident']", style: { shape: "rhomboid", "background-color": COLORS.memory, "border-style": "dashed", "font-size": 10, height: 30 } },
  // semantics: mint = accepted/passed/modified, coral = rejected/failed/blocked
  { selector: "node.ok", style: { "border-color": COLORS.accept } },
  { selector: "node.accepted", style: { "background-color": "#D5F5D6", "border-color": COLORS.accept, "border-width": 2 } },
  { selector: "node.rejected", style: { "background-color": "#FFE0E2", "border-color": COLORS.reject, "border-width": 2 } },
  { selector: "node.failing", style: { "background-color": "#FFE0E2", "border-color": COLORS.reject, "border-width": 2 } },
  { selector: "node.modified", style: { "background-color": "#D5F5D6", "border-color": COLORS.accept, "border-width": 3 } },
  { selector: "node.proposedRejected", style: { "border-color": COLORS.reject, "border-width": 3, "border-style": "dashed" } },
  { selector: "node.protected", style: { "border-color": INK, "border-width": 3.5, "border-style": "double" } },
  { selector: "node.hl", style: { "underlay-opacity": 0.75, "z-index": 20 } },
  { selector: "node.dim", style: { opacity: 0.2 } },
  { selector: "node.untouched", style: { opacity: 0.18 } },
  { selector: "node:selected", style: { "border-color": INK, "border-width": 3, "underlay-opacity": 0.9 } },
  { selector: "edge", style: {
    width: 1.25, "line-color": "#9AA2BD", "target-arrow-color": "#9AA2BD", "target-arrow-shape": "triangle", "arrow-scale": 0.8,
    "curve-style": "bezier", opacity: 0.9, "font-size": 9, color: COLORS.dim, "overlay-opacity": 0 } },
  { selector: "edge[type = 'CALLS']", style: { "line-color": "#5B6178", "target-arrow-color": "#5B6178" } },
  { selector: "edge[type = 'COVERS']", style: { "line-style": "dashed", width: 1, opacity: 0.5 } },
  { selector: "edge[type = 'CONTAINS']", style: { opacity: 0.35, "target-arrow-shape": "none" } },
  { selector: "edge[type = 'EXECUTED']", style: { opacity: 0.4, "target-arrow-shape": "none" } },
  { selector: "edge[type = 'INSPECTED']", style: { "line-style": "dotted", opacity: 0.7 } },
  { selector: "edge[type = 'PROPOSED']", style: { "line-style": "dashed", opacity: 0.8 } },
  { selector: "edge[type = 'MODIFIED']", style: { "line-color": "#149B6B", "target-arrow-color": "#149B6B", width: 2.5, opacity: 1 } },
  { selector: "edge[type = 'BLOCKED_BY']", style: { "line-color": "#E5484D", "target-arrow-color": "#E5484D", width: 2.5, opacity: 1, label: "data(text)", "text-background-color": "#FFFFFF", "text-background-opacity": 1, "text-background-padding": 2 } },
  { selector: "edge[type = 'CONFLICTS_WITH']", style: { "line-color": "#E5484D", "target-arrow-color": "#E5484D", "line-style": "dashed", width: 2, label: "data(text)", "text-background-color": "#FFFFFF", "text-background-opacity": 1 } },
  { selector: "edge[type = 'PROTECTS']", style: { "line-color": INK, "target-arrow-color": INK, opacity: 0.8 } },
  { selector: "edge[type = 'SIMILAR_TO']", style: { "line-color": "#4A3FB0", "target-arrow-color": "#4A3FB0", "line-style": "dashed", label: "data(text)", "text-background-color": "#FFFFFF", "text-background-opacity": 1 } },
  { selector: "edge.hl", style: { width: 3.5, opacity: 1, "line-color": INK, "target-arrow-color": INK, "z-index": 20 } },
  { selector: "edge.dim", style: { opacity: 0.08 } },
];

export class GraphView {
  constructor(container) {
    this.cy = cytoscape({ container, style: STYLE, elements: [], minZoom: 0.05, maxZoom: 3,
      boxSelectionEnabled: false, autoungrabify: true });
    this.nodes = [];
    this.byId = new Map();   // plain id -> [node keys]
    this.visibleKeys = new Set();
    this.layers = { code: true, files: false, tests: false, agents: true, evidence: true, memory: true };
    this.slice = { nodes: new Set(), edges: new Set() };
    this.marks = { modified: new Map(), proposedRejected: new Map(), protected: new Set() };
    this.hlActive = false;
    this.onSelect = () => {};
    this.cy.on("select unselect", () => this.applyVisibility());
    this.cy.on("tap", "node", (e) => this.onSelect(e.target.data()));
    this.cy.on("tap", (e) => { if (e.target === this.cy) this.onSelect(null); });
  }

  build(nodes, edges) {
    this.nodes = nodes;
    const { pos } = computeLayout(nodes, edges);
    const failingTests = new Set(edges.filter((e) => e.type === "FAILURE_OF").map((e) => e.bid));
    const els = [];
    this.byId.clear();
    for (const n of nodes) {
      if (ALWAYS_HIDDEN_LABELS.has(n.label)) continue;
      const key = nodeKey(n.label, n.id);
      const classes = [];
      if (n.label === "Step") {
        if (n.outcome === "rejected" || n.outcome === "refused" || n.outcome === "failed") classes.push("rejected");
        else if (n.outcome === "accepted" || n.outcome === "passed") classes.push("accepted");
      }
      if (n.label === "TestCase" && n.seedOutcome && n.seedOutcome !== "passed") classes.push("failing");
      els.push({ group: "nodes", data: { id: key, kind: n.label, rawId: n.id, label: shortName(n), w: widthOf(shortName(n)), seq: n.seq ?? 0, info: n },
        position: pos.get(key) || { x: 0, y: 0 }, classes: classes.join(" ") });
      if (!this.byId.has(String(n.id))) this.byId.set(String(n.id), []);
      this.byId.get(String(n.id)).push(key);
    }
    let i = 0;
    for (const e of edges) {
      if (ALWAYS_HIDDEN_TYPES.has(e.type)) continue;
      const text = e.type === "BLOCKED_BY" ? `BLOCKED_BY ${e.hops ?? "?"} hop` : e.type === "SIMILAR_TO" ?
        `${Number(e.score).toFixed(2)}` : e.type === "CONFLICTS_WITH" ? "STALE_BASE" : "";
      els.push({ group: "edges", data: { id: `e${i++}`, source: nodeKey(e.al, e.aid), target: nodeKey(e.bl, e.bid),
        type: e.type, key: edgeKey(e.type, e.al, e.aid, e.bl, e.bid), seq: e.seq ?? 0, text } });
    }
    const have = new Set(els.filter((el) => el.group === "nodes").map((el) => el.data.id));
    this.cy.elements().remove();
    this.cy.add(els.filter((el) => el.group === "nodes" || (have.has(el.data.source) && have.has(el.data.target))));
    this.failingTests = failingTests;
  }

  /** Focus mode: dim symbols that no step touched (inspected, proposed, modified) and no invariant protects. */
  setFocus(on) {
    const touched = new Set();
    this.cy.edges().forEach((e) => { if (["INSPECTED", "PROPOSED", "MODIFIED", "PROTECTS"].includes(e.data("type"))) touched.add(e.data("target")); });
    this.cy.nodes("[kind = 'Symbol']").forEach((n) => n.toggleClass("untouched", on && !touched.has(n.id())));
  }

  setLayers(layers) { this.layers = { ...this.layers, ...layers }; this.applyVisibility(); }

  /** slice = {nodes:Set(nodeKey), edges:Set(edgeKey)} computed by Cypher for the chosen t. */
  setSlice(slice, marks) {
    this.slice = slice;
    this.marks = marks;
    this.applyVisibility();
  }

  applyVisibility() {
    const { cy, layers, slice } = this;
    const forced = this.forced || new Set();
    cy.batch(() => {
      // relevant tests: target of a visible FAILURE_OF edge or the test of a visible invariant
      const relevant = new Set();
      cy.edges().forEach((e) => {
        if (e.data("type") === "FAILURE_OF" && slice.edges.has(e.data("key"))) relevant.add(e.data("target"));
      });
      cy.nodes("[kind = 'Invariant']").forEach((n) => {
        if (slice.nodes.has(n.id())) relevant.add(nodeKey("TestCase", n.data("info").testId));
      });
      cy.nodes().forEach((n) => {
        const kind = n.data("kind");
        let show = slice.nodes.has(n.id()) && layers[LAYER_OF_LABEL[kind]] !== false;
        if (kind === "TestCase") show = slice.nodes.has(n.id()) && (layers.tests || (layers.evidence && relevant.has(n.id())));
        if (forced.has(n.id()) && slice.nodes.has(n.id())) show = true;
        n.style("display", show ? "element" : "none");
      });
      cy.edges().forEach((e) => {
        const type = e.data("type");
        let show = slice.edges.has(e.data("key")) && layers[LAYER_OF_TYPE[type]] !== false;
        if (type === "COVERS") show = slice.edges.has(e.data("key")) && (layers.tests || (layers.evidence && relevant.has(e.data("source"))));
        if (type === "SIMILAR_TO") show = slice.edges.has(e.data("key")) && (e.source().selected() || e.target().selected());
        if (forced.has(e.id())) show = slice.edges.has(e.data("key"));
        const ends = e.source().style("display") !== "none" && e.target().style("display") !== "none";
        e.style("display", show && ends ? "element" : "none");
      });
      cy.nodes("[kind = 'Symbol']").forEach((n) => {
        const id = n.data("rawId");
        n.toggleClass("modified", this.marks.modified.has(id));
        n.toggleClass("proposedRejected", this.marks.proposedRejected.has(id) && !this.marks.modified.has(id));
        n.toggleClass("protected", this.marks.protected.has(id));
        const mod = this.marks.modified.get(id);
        const base = n.data("info") ? String(n.data("info").name).split(".").slice(2).join(".") : id;
        const label = mod ? `${base}  [edited #${mod}]` : base;
        n.data("label", label);
        n.data("w", widthOf(label));
      });
    });
  }

  /** Highlight a set of plain ids (symbol qname, step id, ...) and optional extra node keys. */
  highlight(ids, { fit = true, keys = [] } = {}) {
    const { cy } = this;
    this.clearHighlight(false);
    const want = new Set(keys);
    for (const id of ids) for (const k of this.byId.get(String(id)) || []) want.add(k);
    const nodes = cy.nodes().filter((n) => want.has(n.id()));
    if (!nodes.length) return 0;
    this.forced = new Set(nodes.map((n) => n.id()));
    const edges = nodes.edgesWith(nodes);
    edges.forEach((e) => this.forced.add(e.id()));
    this.applyVisibility();
    const shown = nodes.filter((n) => n.style("display") !== "none");
    const shownEdges = shown.edgesWith(shown).filter((e) => e.style("display") !== "none");
    cy.elements().addClass("dim");
    shown.union(shownEdges).removeClass("dim").addClass("hl");
    this.hlActive = true;
    if (fit && shown.length) cy.animate({ fit: { eles: shown, padding: 70 }, duration: 350 });
    return shown.length;
  }

  clearHighlight(refresh = true) {
    this.cy.elements().removeClass("dim").removeClass("hl");
    this.hlActive = false;
    if (this.forced && refresh) { this.forced = null; this.applyVisibility(); }
    this.forced = refresh ? null : this.forced;
  }

  /** Direction of the `type` edge between two plain ids as stored in the graph: "fwd" (a to b), "rev" (b to a) or null. */
  direction(idA, idB, type) {
    for (const ka of this.byId.get(String(idA)) || []) {
      for (const kb of this.byId.get(String(idB)) || []) {
        const edges = this.cy.getElementById(ka).edgesWith(this.cy.getElementById(kb)).filter((e) => e.data("type") === type);
        for (const e of edges.toArray()) return e.data("source") === ka ? "fwd" : "rev";
      }
    }
    return null;
  }

  /** Fit the visible elements into the part of the canvas no floating panel covers (insets in px: l, r, t, b). */
  fitVisible(ins = { l: 30, r: 30, t: 30, b: 30 }) {
    const { cy } = this;
    const vis = cy.elements().filter((e) => e.style("display") !== "none");
    if (!vis.length) return;
    cy.resize();
    const bb = vis.boundingBox(), W = cy.width(), H = cy.height();
    const pad = 18, fw = Math.max(80, W - ins.l - ins.r - 2 * pad), fh = Math.max(80, H - ins.t - ins.b - 2 * pad);
    const zoom = Math.min(fw / Math.max(1, bb.w), fh / Math.max(1, bb.h), 1.6);
    const cx = (bb.x1 + bb.x2) / 2, cyy = (bb.y1 + bb.y2) / 2;
    cy.zoom(zoom);
    cy.pan({ x: ins.l + pad + fw / 2 - cx * zoom, y: ins.t + pad + fh / 2 - cyy * zoom });
  }

  select(key) {
    this.cy.$(":selected").unselect();
    const n = this.cy.getElementById(key);
    if (n.length) n.select();
    return n.length ? n.data() : null;
  }

  stats() {
    return { nodes: this.cy.nodes().filter((n) => n.style("display") !== "none").length,
      edges: this.cy.edges().filter((n) => n.style("display") !== "none").length };
  }
}

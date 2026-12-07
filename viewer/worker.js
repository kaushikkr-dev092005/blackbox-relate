// Dedicated module worker: owns the Relate WASM database.
// Storage: tries a durable OPFS store (opfs://blackbox, worker-only API); if OPFS is unavailable or locked by
// another tab, falls back to an in-memory store and reports why. The recording itself always comes from a
// graph.json projection of the native .rl artifact, replayed with batched UNWIND statements.
import init, { RelateDb } from "./vendor/relate-wasm/relate.js";

const EMBED_DIM = 256;
const ready = init();
let db = null;
let storage = { kind: "memory", reason: "" };

const q = (name) => "`" + String(name).replace(/`/g, "``") + "`";

function run(cypher, params) {
  const t0 = performance.now();
  const env = JSON.parse(db.execute(cypher, params ? JSON.stringify(params) : null));
  env.elapsed_ms = Math.round((performance.now() - t0) * 100) / 100;
  return env;
}

function runOrThrow(cypher, params) {
  const env = run(cypher, params);
  if (env.error) throw new Error(env.error + "\n  in: " + cypher.slice(0, 160));
  return env;
}

async function openStore(wantOpfs) {
  await ready;
  if (db) { try { db.free(); } catch (_) { /* already freed */ } db = null; }
  if (wantOpfs) {
    try {
      db = await RelateDb.open("opfs://blackbox");
      storage = { kind: "opfs", reason: "" };
      return;
    } catch (err) {
      storage = { kind: "memory", reason: "OPFS unavailable: " + (err && err.message ? err.message : String(err)) };
    }
  } else {
    storage = { kind: "memory", reason: "OPFS not requested" };
  }
  db = new RelateDb();
}

function replay(doc) {
  const groups = new Map();
  for (const n of doc.nodes) {
    const props = n.props || {};
    const vec = Object.keys(props).filter((k) => props[k] && typeof props[k] === "object" && "$vector" in props[k]).sort();
    const sca = Object.keys(props).filter((k) => !vec.includes(k)).sort();
    const key = JSON.stringify([n.label, sca, vec]);
    if (!groups.has(key)) groups.set(key, []);
    const row = { id: n.id };
    sca.forEach((k) => { row[k] = props[k]; });
    vec.forEach((k) => { row[k] = props[k].$vector; });
    groups.get(key).push(row);
  }
  for (const [key, rows] of groups) {
    const [label, sca, vec] = JSON.parse(key);
    const parts = ["id: r.id", ...sca.map((k) => `${q(k)}: r.${q(k)}`),
      ...vec.map((k) => `${q(k)}: vector(r.${q(k)}, ${EMBED_DIM}, FLOAT32)`)];
    const stmt = `UNWIND $rows AS r CREATE (:${q(label)} {${parts.join(", ")}})`;
    for (let i = 0; i < rows.length; i += 500) runOrThrow(stmt, { rows: rows.slice(i, i + 500) });
  }
  const rgroups = new Map();
  for (const r of doc.relationships) {
    const keys = Object.keys(r.props || {}).sort();
    const key = JSON.stringify([r.type, r.from[0], r.to[0], keys]);
    if (!rgroups.has(key)) rgroups.set(key, []);
    const row = { a: r.from[1], b: r.to[1] };
    keys.forEach((k) => { row[k] = r.props[k]; });
    rgroups.get(key).push(row);
  }
  for (const [key, rows] of rgroups) {
    const [type, fl, tl, keys] = JSON.parse(key);
    const props = keys.map((k) => `${q(k)}: r.${q(k)}`).join(", ");
    const stmt = `UNWIND $rows AS r MATCH (a:${q(fl)} {id: r.a}), (b:${q(tl)} {id: r.b}) ` +
      `CREATE (a)-[:${q(type)}${props ? " {" + props + "}" : ""}]->(b)`;
    for (let i = 0; i < rows.length; i += 500) runOrThrow(stmt, { rows: rows.slice(i, i + 500) });
  }
  runOrThrow("CREATE VECTOR INDEX incident_embedding IF NOT EXISTS FOR (n:HistoricalIncident) ON (n.embedding) " +
    "WITH [n.kind] OPTIONS {indexConfig: {`vector.dimensions`: " + EMBED_DIM + ", `vector.similarity_function`: 'cosine'}}");
}

function counts() {
  const n = runOrThrow("MATCH (n) RETURN count(n) AS c").rows[0].c;
  const r = runOrThrow("MATCH ()-[r]->() RETURN count(r) AS c").rows[0].c;
  return { nodes: n, relationships: r };
}

const handlers = {
  async init({ opfs }) {
    await openStore(opfs);
    return { storage };
  },
  async load({ graph, key, cachedKey }) {
    await ready;
    const want = { nodes: graph.nodes.length, relationships: graph.relationships.length };
    if (storage.kind === "opfs" && cachedKey && cachedKey === key) {
      const have = counts();
      if (have.nodes === want.nodes && have.relationships === want.relationships) {
        return { reused: true, storage, ...have };
      }
    }
    if (storage.kind === "opfs") db.reset();
    else { try { db.free(); } catch (_) { /* already freed */ } db = new RelateDb(); } // keep storage.reason as set by init
    replay(graph);
    return { reused: false, storage, ...counts() };
  },
  async exec({ cypher, params }) {
    await ready;
    return run(cypher, params);
  },
};

self.onmessage = async (event) => {
  const { id, op, payload } = event.data;
  try {
    self.postMessage({ id, ok: true, result: await handlers[op](payload || {}) });
  } catch (err) {
    self.postMessage({ id, ok: false, error: err && err.message ? err.message : String(err) });
  }
};
// Dedicated module worker for the post-mortem viewer (trace.html). Owns the Relate WASM database.
//
// Two ways to get the recording into Relate, tried in this order, and the UI states which one is active:
//   native  Open the committed store itself. `relate clone --to-snapshot-format json` produced graph.json, manifest.json and
//           schema.cypher; here they are written into the slots of an OPFS store (found by DECODING the store's catalog, not
//           assuming slot numbers) and opened with RelateDb.open. This relies on the OPFS layout of @relate/relate-wasm 1.5.0,
//           which is not a documented API (docs/RELATE_NOTES.md section 6), so it is version-checked and verified after loading.
//   replay  Rebuild the graph in memory from trace.graph.json with batched UNWIND statements.
import init, { RelateDb } from "./vendor/relate-wasm/relate.js";

const EXPECTED_WASM = "1.5.0";
const ready = init();
let db = null;
let mode = { kind: "none", reason: "" };

const q = (name) => "`" + String(name).replace(/`/g, "``") + "`";
const utf8 = (s) => new TextEncoder().encode(s);

function run(cypher, params) {
  const t0 = performance.now();
  const env = JSON.parse(db.execute(cypher, params ? JSON.stringify(params) : null));
  env.elapsed_ms = Math.round((performance.now() - t0) * 100) / 100;
  return env;
}
const must = (cypher, params) => {
  const env = run(cypher, params);
  if (env.error) throw new Error(env.error + "\n  in: " + cypher.slice(0, 140));
  return env;
};

// ------------------------------------------------------------------------------------------------ native store via OPFS slots
async function readCatalog(dir) {
  const bytes = new Uint8Array(await (await (await dir.getFileHandle("catalog")).getFile()).arrayBuffer());
  const magic = new TextDecoder().decode(bytes.slice(0, 8));
  if (magic !== "MDBOPF01") throw new Error(`unrecognised OPFS catalog (magic ${JSON.stringify(magic)}); this loader targets relate-wasm ${EXPECTED_WASM}`);
  const view = new DataView(bytes.buffer);
  const count = view.getUint32(12, true);
  let o = 16;
  const slots = {};
  for (let i = 0; i < count; i++) {
    const slot = view.getUint32(o, true), len = view.getUint32(o + 4, true);
    slots[new TextDecoder().decode(bytes.slice(o + 8, o + 8 + len))] = slot;
    o += 8 + len;
  }
  return slots;
}

async function putSlot(dir, slot, bytes) {
  const handle = await (await dir.getFileHandle("slot-" + slot)).createSyncAccessHandle();
  handle.truncate(0);
  handle.write(bytes, { at: 0 });
  handle.flush();
  handle.close();
}

async function loadNative(files, name) {
  const root = await navigator.storage.getDirectory();
  // start from a clean slate so a previous recording can never leak into this one
  try { await (await root.getDirectoryHandle("relate")).removeEntry(name, { recursive: true }); } catch (_) { /* nothing to remove */ }
  const seed = await RelateDb.open(`opfs://${name}`);
  seed.execute("CREATE (:Seed {id: 's'})", null);   // a write, so the store's files exist and its catalog can be read
  seed.free();
  const dir = await (await root.getDirectoryHandle("relate")).getDirectoryHandle(name);
  const slots = await readCatalog(dir);
  const need = ["graph.json", "manifest.json", ".relate/schema/schema.cypher"];
  for (const n of need) if (!(n in slots)) throw new Error(`OPFS catalog has no ${n}: layout differs from relate-wasm ${EXPECTED_WASM}`);
  await putSlot(dir, slots["graph.json"], files.graph);
  await putSlot(dir, slots["manifest.json"], files.manifest);
  await putSlot(dir, slots[".relate/schema/schema.cypher"], files.schema);
  const walSlot = Object.entries(slots).find(([k]) => k.startsWith("wal/"));
  // Drop the seed write's WAL so only the snapshot remains. An empty WAL is a bare magic header; zero bytes is "truncated".
  if (walSlot) await putSlot(dir, walSlot[1], utf8("MDBWAL01"));
  // The seed write also left a WAL tail in the highest slot; clear it the same way (see docs/RELATE_NOTES.md section 6).
  const used = new Set(Object.values(slots));
  for (let s = 63; s >= 56; s--) { if (!used.has(s)) { try { await putSlot(dir, s, utf8("MDBWAL01")); } catch (_) { /* slot not present */ } break; } }
  return await RelateDb.open(`opfs://${name}`);
}

// ------------------------------------------------------------------------------------------------ replay fallback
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
    const parts = ["id: r.id", ...sca.map((k) => `${q(k)}: r.${q(k)}`), ...vec.map((k) => `${q(k)}: vector(r.${q(k)}, 256, FLOAT32)`)];
    const stmt = `UNWIND $rows AS r CREATE (:${q(label)} {${parts.join(", ")}})`;
    for (let i = 0; i < rows.length; i += 200) must(stmt, { rows: rows.slice(i, i + 200) });
  }
  const rg = new Map();
  for (const r of doc.relationships) {
    const keys = Object.keys(r.props || {}).sort();
    const key = JSON.stringify([r.type, r.from[0], r.to[0], keys]);
    if (!rg.has(key)) rg.set(key, []);
    const row = { a: r.from[1], b: r.to[1] };
    keys.forEach((k) => { row[k] = r.props[k]; });
    rg.get(key).push(row);
  }
  for (const [key, rows] of rg) {
    const [type, fl, tl, keys] = JSON.parse(key);
    const props = keys.map((k) => `${q(k)}: r.${q(k)}`).join(", ");
    const stmt = `UNWIND $rows AS r MATCH (a:${q(fl)} {id: r.a}), (b:${q(tl)} {id: r.b}) CREATE (a)-[:${q(type)}${props ? " {" + props + "}" : ""}]->(b)`;
    for (let i = 0; i < rows.length; i += 400) must(stmt, { rows: rows.slice(i, i + 400) });
  }
}

const counts = () => ({ nodes: must("MATCH (n) RETURN count(n) AS c").rows[0].c, relationships: must("MATCH ()-[r]->() RETURN count(r) AS c").rows[0].c });

const handlers = {
  async open({ files, plain, expect, preferNative, reason: why = "" }) {
    await ready;
    if (db) { try { db.free(); } catch (_) { /* already freed */ } db = null; }
    let reason = why;
    if (preferNative && files) {
      try {
        db = await loadNative(files, "blackbox_trace");
        const got = counts();
        if (got.nodes !== expect.nodes || got.relationships !== expect.relationships) {
          throw new Error(`native store opened but its counts ${got.nodes}/${got.relationships} differ from the expected ${expect.nodes}/${expect.relationships}`);
        }
        mode = { kind: "native", reason: "", ...got };
        return mode;
      } catch (err) {
        reason = `native OPFS load failed (${err && err.message ? err.message : err}); replaying the JSON projection instead`;
        if (db) { try { db.free(); } catch (_) { /* ignore */ } db = null; }
      }
    } else if (!preferNative && !reason) {
      reason = "native load not requested";
    }
    // The caller sends the JSON projection only when the native load has already failed (it is 2.7 MB).
    if (!plain) { const e = new Error("NEED_PLAIN"); e.reason = reason; throw e; }
    db = new RelateDb();
    replay(plain);
    const got = counts();
    if (got.nodes !== expect.nodes || got.relationships !== expect.relationships) throw new Error("replayed graph counts differ from the expected counts");
    mode = { kind: "replay", reason, ...got };
    return mode;
  },
  async exec({ cypher, params }) {
    await ready;
    if (!db) throw new Error("no store is open");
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

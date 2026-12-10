// Opens the committed trace store in Relate WASM for pages other than trace.html (the incident view). Same two routes as the trace
// viewer, and the page says which one it got: the NATIVE store (OPFS slots) first, the JSON projection of the same store as fallback.
import { TraceClient } from "./trace-client.js";

export async function openTraceStore({ native = true } = {}) {
  const get = async (u, kind = "json") => {
    const r = await fetch(u, { cache: "no-cache" });
    if (!r.ok) throw new Error(`${u}: HTTP ${r.status}`);
    return kind === "json" ? r.json() : new Uint8Array(await r.arrayBuffer());
  };
  const [manifest, incident] = await Promise.all([get("./data/MANIFEST.json"), get("./data/incident.json")]);
  const expect = { nodes: manifest.plain.counts, relationships: manifest.plain.relationships };
  const db = new TraceClient();
  let mode;
  try {
    const files = native ? { graph: await get("./data/native/graph.json", "bytes"), manifest: await get("./data/native/manifest.json", "bytes"),
      schema: await get("./data/native/schema.cypher", "bytes") } : null;
    mode = await db.open({ files, expect, preferNative: native, reason: native ? "" : "native load not requested (?native=0)" });
  } catch (err) {
    if (err.message !== "NEED_PLAIN") throw err;
    const plain = await get("./data/trace.graph.json");
    mode = await db.open({ files: null, plain, expect, preferNative: false, reason: "native load unavailable here; the JSON projection of the same store was replayed" });
  }
  return { db, mode, manifest, incident };
}

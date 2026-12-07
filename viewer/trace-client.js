// Main-thread client for trace-worker.js (Relate WASM, native-store loader).
export class TraceClient {
  constructor() {
    this.worker = new Worker(new URL("./trace-worker.js", import.meta.url), { type: "module" });
    this.pending = new Map();
    this.next = 1;
    this.worker.onmessage = (e) => {
      const { id, ok, result, error } = e.data;
      const p = this.pending.get(id);
      if (!p) return;
      this.pending.delete(id);
      ok ? p.resolve(result) : p.reject(new Error(error));
    };
    this.worker.onerror = (e) => {
      const err = new Error("worker failed: " + (e.message || "could not start (is the page served over http?)"));
      for (const p of this.pending.values()) p.reject(err);
      this.pending.clear();
    };
  }
  call(op, payload) {
    const id = this.next++;
    return new Promise((resolve, reject) => { this.pending.set(id, { resolve, reject }); this.worker.postMessage({ id, op, payload }); });
  }
  open(payload) { return this.call("open", payload); }
  /** Run Cypher; resolves to the envelope {columns, rows, elapsed_ms}; rejects on an engine error. */
  async exec(cypher, params) {
    const env = await this.call("exec", { cypher, params: params || null });
    if (env.error) throw new Error(env.error);
    return env;
  }
  async rows(cypher, params) { return (await this.exec(cypher, params)).rows; }
}

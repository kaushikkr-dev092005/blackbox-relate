// Probe: can a NATIVE Relate store be opened by Relate WASM in the browser, without a Cypher replay?
// Method: `relate clone --to-snapshot-format json` writes graph.json + manifest.json + schema mirror. Relate WASM's
// OPFS store keeps those same three files in numbered "slots", named by a catalog. We create an OPFS store, decode its
// catalog to find which slot holds which file, overwrite those slots with the native files, empty the WAL tail, and
// reopen with RelateDb.open. Result is recorded in docs/RELATE_NOTES.md section 6.
//
// Usage: node viewer/test/wasm_store_probe.mjs [store.rl]   (needs the relate CLI, Chrome, `npm install` in viewer/test)
// Exit codes: 0 loaded and answered queries, 1 failed, 77 skipped (no browser / no relate CLI).
import { chromium } from "playwright-core";
import { spawn, spawnSync } from "node:child_process";
import { cpSync, existsSync, mkdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { join } from "node:path";

const root = fileURLToPath(new URL("../../", import.meta.url));
const store = process.argv[2] || join(root, "stores", "demo-flight.rl");
const work = join(root, "runs", "wasmprobe");
const exe = [process.env.CHROME_PATH, "C:/Program Files/Google/Chrome/Application/chrome.exe", "/usr/bin/google-chrome", "/usr/bin/chromium"]
  .filter(Boolean).find((p) => existsSync(p));
const relate = [process.env.RELATE, join(process.env.LOCALAPPDATA || "", "Programs/relate/relate.exe"), join(process.env.HOME || "", ".local/bin/relate")]
  .filter(Boolean).find((p) => existsSync(p)) || "relate";
if (!exe) { console.log("SKIP: no Chrome"); process.exit(77); }

rmSync(work, { recursive: true, force: true });
mkdirSync(work, { recursive: true });
const clone = spawnSync(relate, ["clone", "--to-snapshot-format", "json", store, join(work, "clone")], { env: { ...process.env, DO_NOT_TRACK: "1" } });
if (clone.status !== 0) { console.log("SKIP: relate clone failed:", String(clone.stderr || clone.error)); process.exit(77); }
for (const [src, dst] of [["clone/graph.json", "graph.json"], ["clone/manifest.json", "manifest.json"], ["clone/.relate/schema/schema.cypher", "schema.cypher"]]) {
  cpSync(join(work, src), join(work, dst));
}
cpSync(join(root, "viewer", "vendor"), join(work, "vendor"), { recursive: true });

writeFileSync(join(work, "worker.js"), `
import init, { RelateDb } from "./vendor/relate-wasm/relate.js";
await init();
const out = {};
const fsroot = await navigator.storage.getDirectory();
const dirOf = async (name) => (await fsroot.getDirectoryHandle("relate")).getDirectoryHandle(name);
const bytesOf = async (url) => new TextEncoder().encode(await (await fetch(url)).text());
const [graph, manifest, schema] = await Promise.all([bytesOf("./graph.json"), bytesOf("./manifest.json"), bytesOf("./schema.cypher")]);

// 1. a fresh store; its catalog says which slot holds which file
let db = await RelateDb.open("opfs://probe"); JSON.parse(db.execute("CREATE (:Seed {id: 's'})")); db.free();
const dir = await dirOf("probe");
const cat = new Uint8Array(await (await (await dir.getFileHandle("catalog")).getFile()).arrayBuffer());
const view = new DataView(cat.buffer);
// layout: "MDBOPF01" u32 version u32 count, then per entry: u32 slot, u32 nameLength, name bytes; trailing checksum
let o = 8 + 4; const count = view.getUint32(o, true); o += 4;
const slots = {};
for (let i = 0; i < count; i++) {
  const slot = view.getUint32(o, true), len = view.getUint32(o + 4, true);
  slots[new TextDecoder().decode(cat.slice(o + 8, o + 8 + len))] = slot; o += 8 + len;
}
out.catalogSlots = slots;
const put = async (slot, bytes) => {
  const ah = await (await dir.getFileHandle("slot-" + slot)).createSyncAccessHandle();
  ah.truncate(0); ah.write(bytes, { at: 0 }); ah.flush(); ah.close();
};
await put(slots["graph.json"], graph);
await put(slots["manifest.json"], manifest);
await put(slots[".relate/schema/schema.cypher"], schema);
// the WAL tail from the seed write would be replayed on top of the snapshot: empty it
const walTail = Math.max(...Object.values(slots)) + 1;
await put(walTail, new Uint8Array(0));

// 2. reopen and query
db = await RelateDb.open("opfs://probe");
const run = (q, p) => JSON.parse(db.execute(q, p ? JSON.stringify(p) : null));
out.nodes = run("MATCH (n) RETURN count(n) AS c").rows[0].c;
out.rels = run("MATCH ()-[r]->() RETURN count(r) AS c").rows[0].c;
out.seedNodeAbsent = run("MATCH (s:Seed) RETURN count(s) AS c").rows[0].c === 0;
const q4 = run("MATCH (tf:TestFailure {id: $f}) MATCH (h:HistoricalIncident) SEARCH h IN (VECTOR INDEX incident_embedding FOR tf.stack_embedding LIMIT 2) SCORE AS s RETURN h.id AS i, round(s, 3) AS s ORDER BY s DESC", { f: "fail-0001-2" });
out.vectorSearch = q4.error || q4.rows;
const w = run("CREATE (:Probe {id: 'written-after-load'})");
out.writableAfterLoad = !w.error;
db.free();
postMessage(out);
`);
writeFileSync(join(work, "index.html"), `<script type=module>const w=new Worker("./worker.js",{type:"module"});w.onmessage=e=>{window.R=e.data;document.title="done"};w.onerror=e=>{window.R={error:e.message};document.title="done"}</script>`);

const port = 8774;
const srv = spawn(process.env.PYTHON || "python", ["-m", "http.server", String(port), "--bind", "127.0.0.1"], { cwd: work, stdio: "ignore" });
await new Promise((r) => setTimeout(r, 1200));
const browser = await chromium.launch({ executablePath: exe, args: ["--no-sandbox"] });
let ok = false;
try {
  const page = await browser.newPage();
  await page.goto(`http://127.0.0.1:${port}/index.html`);
  await page.waitForFunction(() => document.title === "done", null, { timeout: 60000 });
  const r = await page.evaluate(() => window.R);
  console.log(JSON.stringify(r, null, 1));
  const want = JSON.parse(readFileSync(join(work, "graph.json"), "utf8"));
  ok = !r.error && r.nodes === want.nodes.length && r.rels === want.relationships.length && r.seedNodeAbsent && r.writableAfterLoad && Array.isArray(r.vectorSearch);
  console.log(ok ? "PASS: a native store opened in Relate WASM with no replay" : "FAIL");
} finally {
  await browser.close();
  srv.kill();
}
process.exit(ok ? 0 : 1);

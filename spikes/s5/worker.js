import init, { RelateDb } from "./node_modules/@relate/relate-wasm/relate.js";
await init();
const out = {};
try {
  let db = await RelateDb.open("opfs://probe");
  JSON.parse(db.execute("CREATE (:N {id:1})"));
  db.free();
  const root = await navigator.storage.getDirectory();
  const d = await (await root.getDirectoryHandle("relate")).getDirectoryHandle("probe");
  out.files = []; for await (const [n,h] of d.entries()) { const f = await h.getFile(); if (f.size) { const b = new Uint8Array(await f.arrayBuffer()); out.files.push([n,f.size, new TextDecoder().decode(b.slice(0,40))]); } }
  // try injecting .rl bytes into a fresh store's slot-00
  const bytes = new Uint8Array(await (await fetch("./sample.rl")).arrayBuffer());
  db = await RelateDb.open("opfs://inject"); db.free();
  const d2 = await (await root.getDirectoryHandle("relate")).getDirectoryHandle("inject");
  out.injectFiles = []; for await (const [n] of d2.entries()) out.injectFiles.push(n);
  const fh = await d2.getFileHandle("slot-00"); const ah = await fh.createSyncAccessHandle(); ah.truncate(0); ah.write(bytes,{at:0}); ah.flush(); ah.close();
  try { const db2 = await RelateDb.open("opfs://inject"); out.injected = JSON.parse(db2.execute("MATCH (n:N) RETURN count(n) AS c")); } catch(e) { out.injectErr = String(e); }
} catch(e) { out.err = String(e); }
postMessage(out);

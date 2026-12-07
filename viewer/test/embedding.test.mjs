// Parity check: node viewer/test/embedding.test.mjs  (exit code 1 on mismatch)
import { readFileSync } from "node:fs";
import { embed, fnv1a } from "../embedding.js";

const data = JSON.parse(readFileSync(new URL("../../tests/data/embedding_vectors.json", import.meta.url), "utf8"));
let worst = 0;
let bad = 0;
for (const [text, expected] of data.vectors) {
  const got = embed(text);
  if (got.length !== expected.length) { bad++; console.error("length mismatch for", JSON.stringify(text)); continue; }
  for (let i = 0; i < got.length; i++) worst = Math.max(worst, Math.abs(got[i] - expected[i]));
}
for (const [text, expected] of data.hashes) {
  if (fnv1a(text) !== expected) { bad++; console.error("fnv1a mismatch for", JSON.stringify(text)); }
}
console.log(`checked ${data.vectors.length} vectors, ${data.hashes.length} hashes; max abs diff ${worst}`);
if (bad || worst > 1e-6) { console.error("PARITY FAILURE"); process.exit(1); }
console.log("embedding parity OK");
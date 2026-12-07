// Deterministic zero-key text embedding: feature hashing into 256 dimensions.
// Mirrors blackbox/embedding.py exactly; both are checked against tests/data/embedding_vectors.json.
// Algorithm: see the docstring of blackbox/embedding.py.

export const DIM = 256;

const encoder = new TextEncoder();

export function fnv1a(text) {
  let h = 0x811c9dc5;
  for (const byte of encoder.encode(text)) {
    h ^= byte;
    h = Math.imul(h, 0x01000193) >>> 0;
  }
  return h >>> 0;
}

export function features(text) {
  const tokens = text.toLowerCase().match(/[a-z0-9]+/g) || [];
  const feats = tokens.map((t) => ["w:" + t, 1.0]);
  for (let i = 0; i + 1 < tokens.length; i++) feats.push(["b:" + tokens[i] + " " + tokens[i + 1], 1.0]);
  for (const t of tokens) {
    if (t.length >= 3) for (let i = 0; i + 3 <= t.length; i++) feats.push(["c:" + t.slice(i, i + 3), 0.5]);
  }
  return feats;
}

// Python's round(x, 6) rounds half to even on the exact binary value; toFixed rounds the exact
// binary value too (ties are practically impossible for these magnitudes), so they agree.
function round6(x) {
  const r = Number(x.toFixed(6));
  return r === 0 ? 0 : r;
}

export function embed(text, dim = DIM) {
  const vec = new Array(dim).fill(0);
  for (const [key, weight] of features(text)) {
    const h = fnv1a(key);
    vec[h % dim] += (h >>> 16) & 1 ? weight : -weight;
  }
  let sum = 0;
  for (const x of vec) sum += x * x;
  const norm = Math.sqrt(sum);
  return vec.map((x) => round6(norm > 0 ? x / norm : x));
}
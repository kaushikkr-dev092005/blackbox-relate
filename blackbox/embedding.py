"""Deterministic, zero-key text embedding: feature hashing into 256 dimensions.

The identical algorithm is implemented in JavaScript (viewer/embedding.js); both are checked
against the shared vectors in tests/data/embedding_vectors.json.

Algorithm (all arithmetic in float64):
  1. lowercase; tokens = maximal runs of [a-z0-9]
  2. features: every token ("w:" + token, weight 1.0), every adjacent token pair
     ("b:" + a + " " + b, weight 1.0), and every character trigram of each token of length >= 3
     ("c:" + trigram, weight 0.5)
  3. each feature is hashed with 32-bit FNV-1a over its UTF-8 bytes; the bucket is hash % dim and
     the sign is + when bit 16 of the hash is set, otherwise -
  4. buckets are summed in feature order, then the vector is L2-normalised (zero vector stays zero)
  5. each component is rounded to 6 decimals
"""
from __future__ import annotations

import math
import re

DIM = 256
_TOKEN = re.compile(r"[a-z0-9]+")


def fnv1a(text: str) -> int:
    h = 0x811C9DC5
    for byte in text.encode("utf-8"):
        h ^= byte
        h = (h * 0x01000193) & 0xFFFFFFFF
    return h


def features(text: str) -> list[tuple[str, float]]:
    tokens = _TOKEN.findall(text.lower())
    feats: list[tuple[str, float]] = [("w:" + t, 1.0) for t in tokens]
    feats += [("b:" + a + " " + b, 1.0) for a, b in zip(tokens, tokens[1:])]
    for t in tokens:
        if len(t) >= 3:
            feats += [("c:" + t[i:i + 3], 0.5) for i in range(len(t) - 2)]
    return feats


def embed(text: str, dim: int = DIM) -> list[float]:
    vec = [0.0] * dim
    for key, weight in features(text):
        h = fnv1a(key)
        vec[h % dim] += weight if (h >> 16) & 1 else -weight
    norm = math.sqrt(sum(x * x for x in vec))
    if norm > 0:
        vec = [x / norm for x in vec]
    return [round(x, 6) + 0.0 for x in vec]  # "+ 0.0" turns -0.0 into 0.0

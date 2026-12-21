#!/usr/bin/env python3
"""Deterministic lightweight text embeddings (feature hashing, no extra deps).

These are lexical hashed embeddings for local retrieval/dedupe. They are not
neural embeddings and should be described as such in reports.
"""
from __future__ import annotations

import hashlib
import math
import re

WORD_RE = re.compile(r"[a-z0-9][a-z0-9+.#-]*")
STOPWORDS = {
    "the", "and", "for", "with", "that", "this", "from", "are", "was", "were",
    "have", "has", "had", "not", "but", "you", "your", "into", "about", "what",
    "when", "where", "which", "who", "why", "how", "does", "did", "can", "could",
    "should", "would", "will", "than", "then", "them", "they", "their", "its",
    "our", "out", "use", "used", "using", "also", "more", "most", "some", "such",
}


def tokenize(text: str) -> list[str]:
    return [
        word
        for word in WORD_RE.findall((text or "").lower())
        if len(word) > 2 and word not in STOPWORDS
    ]


def embed_text(text: str, dims: int = 256) -> list[float]:
    vector = [0.0] * max(8, int(dims))
    tokens = tokenize(text)
    if not tokens:
        return vector
    for token in tokens:
        digest = hashlib.blake2b(token.encode("utf-8"), digest_size=8).digest()
        value = int.from_bytes(digest, "big")
        index = value % len(vector)
        sign = 1.0 if ((value >> 8) & 1) == 0 else -1.0
        vector[index] += sign
    norm = math.sqrt(sum(component * component for component in vector))
    if norm > 0:
        vector = [round(component / norm, 6) for component in vector]
    return vector


def cosine_similarity(first: list[float], second: list[float]) -> float:
    if not first or not second or len(first) != len(second):
        return 0.0
    return round(sum(a * b for a, b in zip(first, second)), 6)


def similarity(first: str, second: str, dims: int = 256) -> float:
    return cosine_similarity(embed_text(first, dims), embed_text(second, dims))

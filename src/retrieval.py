# BM25(문자 bigram) + 벡터(bge-m3) 하이브리드 검색, RRF로 합친다
import math
import os
import re
from collections import Counter
from typing import Callable

import numpy as np
import requests

from src.schemas import Chunk

# 공고에 비종속인 일반 질의. 특정 공고를 보고 고른 단어를 넣지 않는다(tests/test_generality.py 가 확인).
DEFAULT_QUERY = "입찰 참가 자격 요건 제출 서류 제출 기한 방법 qualification requirement required document submission"


def bigrams(text: str) -> list[str]:
    t = re.sub(r"\s+", "", text)
    return [t[i:i + 2] for i in range(len(t) - 1)] or [t]


def bm25_scores(query: list[str], docs: list[list[str]], k1: float = 1.5, b: float = 0.75) -> list[float]:
    n = len(docs)
    avg = sum(len(d) for d in docs) / max(n, 1)
    df: Counter[str] = Counter()
    for d in docs:
        df.update(set(d))
    scores: list[float] = []
    for d in docs:
        tf = Counter(d)
        s = 0.0
        for q in set(query):
            if q not in tf:
                continue
            idf = math.log(1 + (n - df[q] + 0.5) / (df[q] + 0.5))
            s += idf * tf[q] * (k1 + 1) / (tf[q] + k1 * (1 - b + b * len(d) / avg))
        scores.append(s)
    return scores


def ollama_embed(texts: list[str]) -> list[list[float]]:
    url = os.environ.get("OLLAMA_URL", "http://localhost:11434")
    model = os.environ.get("EMBED_MODEL", "bge-m3")
    r = requests.post(f"{url}/api/embed", json={"model": model, "input": texts}, timeout=600)
    r.raise_for_status()
    return r.json()["embeddings"]


def _ranks(scores: list[float]) -> list[int]:
    order = sorted(range(len(scores)), key=lambda i: -scores[i])
    ranks = [0] * len(scores)
    for r, i in enumerate(order):
        ranks[i] = r
    return ranks


def select_hybrid(chunks: list[Chunk], query: str, k: int,
                  embed: Callable[[list[str]], list[list[float]]] = ollama_embed) -> list[Chunk]:
    if not chunks:
        return []
    bm = bm25_scores(bigrams(query), [bigrams(c.text) for c in chunks])
    vecs = np.array(embed([query] + [c.text for c in chunks]), dtype=float)
    vecs /= np.linalg.norm(vecs, axis=1, keepdims=True) + 1e-9
    cos = (vecs[1:] @ vecs[0]).tolist()
    rb, rv = _ranks(bm), _ranks(cos)
    fused = [1 / (60 + rb[i]) + 1 / (60 + rv[i]) for i in range(len(chunks))]
    order = sorted(range(len(chunks)), key=lambda i: -fused[i])[:k]
    return [chunks[i] for i in order]

"""Lexical premise retrieval (BM25 over names, signatures and docstrings)."""

from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Iterable

from .problems import Premise

_CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")
_TOKEN = re.compile(r"[A-Za-z]+|[0-9]+|[^\sA-Za-z0-9()\[\]{},:]")

STOP = {"the", "a", "an", "of", "is", "and", "to", "in", "if", "for", "by", "with", "that", "then"}


def tokenize(text: str) -> list[str]:
    """Split identifiers at ``.``/``_``/camelCase and lowercase; keep unicode
    symbols (``⊆``, ``∑``, ...) as their own tokens."""
    out = []
    for piece in re.split(r"[\s._]+", text):
        for part in _CAMEL.sub(" ", piece).split():
            for tok in _TOKEN.findall(part):
                t = tok.lower()
                if t and t not in STOP:
                    out.append(t)
    return out


def premise_text(p: Premise) -> str:
    return " ".join([p.short, p.short, p.signature, p.doc or ""])


class BM25:
    def __init__(self, docs: Iterable[list[str]], k1: float = 1.2, b: float = 0.75):
        self.docs = [Counter(d) for d in docs]
        self.lens = [sum(d.values()) for d in self.docs]
        self.avg = sum(self.lens) / max(len(self.lens), 1)
        df: Counter = Counter()
        for d in self.docs:
            df.update(d.keys())
        n = len(self.docs)
        self.idf = {t: math.log(1 + (n - f + 0.5) / (f + 0.5)) for t, f in df.items()}
        self.k1, self.b = k1, b

    def scores(self, query: list[str]) -> list[float]:
        out = []
        for d, ln in zip(self.docs, self.lens, strict=True):
            s = 0.0
            for t in query:
                f = d.get(t)
                if f:
                    s += (
                        self.idf[t]
                        * f
                        * (self.k1 + 1)
                        / (f + self.k1 * (1 - self.b + self.b * ln / self.avg))
                    )
            out.append(s)
        return out


class PremiseIndex:
    def __init__(self, premises: list[Premise]):
        self.premises = premises
        self.bm25 = BM25(tokenize(premise_text(p)) for p in premises)

    def search(self, query: str, k: int = 8, allow=None) -> list[tuple[Premise, float]]:
        scores = self.bm25.scores(tokenize(query))
        ranked = sorted(range(len(scores)), key=lambda i: -scores[i])
        out = []
        for i in ranked:
            if scores[i] <= 0:
                break
            if allow is None or allow(self.premises[i]):
                out.append((self.premises[i], scores[i]))
            if len(out) >= k:
                break
        return out

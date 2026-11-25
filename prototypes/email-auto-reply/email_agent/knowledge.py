"""Knowledge base: Markdown files split by ``##`` headings, searched with BM25.

No embeddings on purpose: no extra model to download, and results are explainable.
"""

from __future__ import annotations

import math
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

_STOPWORDS = set(
    """
    les des une un le la de du et en au aux pour par sur dans avec est sont que qui quoi quel quelle
    quels quelles vous nous je il elle ils elles ce cet cette ces mon ma mes votre vos notre nos leur
    leurs pas plus ne se sa son ses tout tous toute toutes etre avoir fait faire peut pouvez bonjour
    merci cordialement madame monsieur bien est-ce comment combien quand ou donc mais car aussi tres
    the and for are you your with this that what when where how can could would please thanks hello
    have has from about our will
    """.split()
)


def tokenize(text: str) -> list[str]:
    text = unicodedata.normalize("NFKD", text.lower())
    text = "".join(c for c in text if not unicodedata.combining(c))
    words = re.findall(r"[a-z0-9]+", text)
    out = []
    for w in words:
        if len(w) < 3 or w in _STOPWORDS:
            continue
        # very light stemming: plural / feminine endings
        for suffix in ("ements", "ement", "tions", "tion", "es", "s", "e"):
            if len(w) > len(suffix) + 3 and w.endswith(suffix):
                w = w[: -len(suffix)]
                break
        out.append(w)
    return out


@dataclass
class Chunk:
    source: str
    title: str
    text: str
    tokens: list[str]


class KnowledgeBase:
    def __init__(self, folder: Path, k1: float = 1.5, b: float = 0.75):
        self.folder = folder
        self.k1, self.b = k1, b
        self.chunks: list[Chunk] = []
        for f in sorted(folder.glob("*.md")):
            self._add_file(f)
        n = len(self.chunks) or 1
        self.avgdl = sum(len(c.tokens) for c in self.chunks) / n
        df: Counter[str] = Counter()
        for c in self.chunks:
            df.update(set(c.tokens))
        self.idf = {t: math.log(1 + (n - d + 0.5) / (d + 0.5)) for t, d in df.items()}

    def _add_file(self, path: Path) -> None:
        title, lines = path.stem, []
        doc_title = path.stem

        def flush() -> None:
            text = "\n".join(lines).strip()
            if text:
                full = f"{title}\n{text}"
                self.chunks.append(Chunk(path.name, title, text, tokenize(full)))

        for line in path.read_text(encoding="utf-8").splitlines():
            if line.startswith("# "):
                doc_title = line[2:].strip()
                title = doc_title
            elif line.startswith("## "):
                flush()
                lines = []
                title = f"{doc_title} > {line[3:].strip()}"
            else:
                lines.append(line)
        flush()

    def search(self, query: str, top_k: int = 3) -> list[dict]:
        q = tokenize(query)
        scored = []
        for c in self.chunks:
            tf = Counter(c.tokens)
            score = 0.0
            for t in set(q):
                if t not in tf:
                    continue
                f = tf[t]
                score += self.idf.get(t, 0) * f * (self.k1 + 1) / (
                    f + self.k1 * (1 - self.b + self.b * len(c.tokens) / self.avgdl)
                )
            if score > 0:
                scored.append((score, c))
        scored.sort(key=lambda x: -x[0])
        return [
            {"source": c.source, "title": c.title, "excerpt": c.text, "score": round(s, 2)}
            for s, c in scored[:top_k]
        ]

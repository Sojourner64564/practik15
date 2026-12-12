"""CER и TEDS (по PubTabNet: дерево table/tr/td, цена замены td = нормированный Левенштейн по тексту, span'ы учитываются)."""
from __future__ import annotations
from apted import APTED, Config
from rapidfuzz.distance import Levenshtein

from .tables import Cell, norm


def table_text(rows) -> str:
    return norm(" ".join(c.text for r in rows for c in r if c.text))


def cer(gt: str, pred: str) -> float:
    return Levenshtein.distance(gt, pred) / max(len(gt), 1)


class _N:
    __slots__ = ("tag", "cs", "rs", "text", "children")

    def __init__(self, tag, cs=1, rs=1, text="", children=None):
        self.tag, self.cs, self.rs, self.text, self.children = tag, cs, rs, text, children or []


def _tree(rows):
    return _N("table", children=[_N("tr", children=[_N("td", c.cs, c.rs, norm(c.text)) for c in r]) for r in rows])


def _count(n):
    return 1 + sum(_count(c) for c in n.children)


class _Cfg(Config):
    def __init__(self, struct_only):
        self.struct_only = struct_only

    def rename(self, a, b):
        if a.tag != b.tag:
            return 1.0
        if a.tag == "td":
            if (a.cs, a.rs) != (b.cs, b.rs):
                return 1.0
            return 0.0 if self.struct_only else Levenshtein.normalized_distance(a.text, b.text)
        return 0.0

    def children(self, n):
        return n.children


def teds(pred_rows, gt_rows, struct_only=False) -> float:
    if not pred_rows:
        return 0.0
    t1, t2 = _tree(pred_rows), _tree(gt_rows)
    d = APTED(t1, t2, _Cfg(struct_only)).compute_edit_distance()
    return max(0.0, 1.0 - d / max(_count(t1), _count(t2)))

"""Контракт на таблицу: схема (число колонок), числовые типы, сумма строк == итог. Плохое -> карантин с причиной."""
from __future__ import annotations
from dataclasses import dataclass, field

from . import config as C
from .tables import Table, dense, parse_int, parse_number

SCHEMA_COLS, NON_NUMERIC, SUM_MISMATCH, NO_TOTAL, NO_DATA = (
    "SCHEMA_COLS_MISMATCH", "NON_NUMERIC_VALUE", "SUM_MISMATCH", "NO_TOTAL_ROW", "NO_DATA_ROWS")


@dataclass
class Result:
    ok: bool
    reasons: list = field(default_factory=list)   # [(code, detail)]
    records: list = field(default_factory=list)
    total: float | None = None


def validate(table: Table) -> Result:
    g = dense(table.rows)
    data_idx = [i for i, r in enumerate(g) if r and r[0] is not None and parse_int(r[0]) is not None]
    total_idx = next((i for i, r in enumerate(g) if any((x or "").lower().startswith("итого") for x in r)), None)
    reasons = []
    if not data_idx:
        return Result(False, [(NO_DATA, "не найдено строк с порядковым номером")])
    widths = sorted({len(g[i]) if all(x is not None for x in g[i]) else -len(g[i]) for i in data_idx})
    if widths != [C.N_COLS]:
        return Result(False, [(SCHEMA_COLS, f"ожидалось {C.N_COLS} колонок, в строках данных: {widths} (минус = пропуски)")])
    recs, bad = [], []
    for i in data_idx:
        r = g[i]
        vals = dict(item_no=parse_int(r[0]), name=r[1], qty=parse_number(r[2]), price=parse_number(r[3]), amount=parse_number(r[4]))
        for k in ("qty", "price", "amount"):
            if vals[k] is None:
                bad.append(f"строка {r[0]}: {k}='{r[{'qty': 2, 'price': 3, 'amount': 4}[k]]}'")
        conf = sum(c.conf for c in table.rows[i]) / max(len(table.rows[i]), 1)
        recs.append(dict(vals, row_idx=i, confidence=conf))
    total = None
    if total_idx is None:
        reasons.append((NO_TOTAL, "строка «Итого» не найдена"))
    else:
        tail = [x for x in g[total_idx] if x]
        total = parse_number(tail[-1]) if tail else None
        if total is None:
            bad.append(f"итог: '{tail[-1] if tail else ''}'")
    if bad:
        reasons.append((NON_NUMERIC, "; ".join(bad[:4]) + (f" (+{len(bad) - 4})" if len(bad) > 4 else "")))
    elif total is not None:
        s = round(sum(r["amount"] for r in recs), 2)
        if abs(s - total) > C.SUM_TOL:
            reasons.append((SUM_MISMATCH, f"сумма строк={s:.2f}, итог в документе={total:.2f}"))
    return Result(not reasons, reasons, recs, total)

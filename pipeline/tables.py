"""Модель таблицы: ячейки с rowspan/colspan, разворачивание в плотную сетку, разбор чисел."""
from __future__ import annotations
import re
from dataclasses import dataclass, field
from typing import Optional


@dataclass
class Cell:
    text: str
    cs: int = 1   # colspan
    rs: int = 1   # rowspan
    conf: float = 1.0


@dataclass
class Table:
    rows: list  # list[list[Cell]] — в каждой строке только «исходные» ячейки (как <td> в HTML)
    method: str = ""

    @property
    def n_cells(self) -> int:
        return sum(len(r) for r in self.rows)

    @property
    def conf(self) -> float:
        cs = [c.conf for r in self.rows for c in r]
        return float(sum(cs) / len(cs)) if cs else 0.0


def norm(s) -> str:
    return " ".join(str(s).replace("\u00a0", " ").split())


def layout(rows):
    """[(r, c, cell)] — позиции исходных ячеек с учётом rowspan/colspan. Возвращает (items, occ)."""
    occ, items = {}, []
    for r, row in enumerate(rows):
        c = 0
        for cell in row:
            while (r, c) in occ:
                c += 1
            for dr in range(cell.rs):
                for dc in range(cell.cs):
                    occ[(r + dr, c + dc)] = cell.text if (dr == 0 and dc == 0) else ""
            items.append((r, c, cell))
            c += cell.cs
    return items, occ


def dense(rows) -> list:
    """Плотная сетка; None — «дырка» (в строке меньше ячеек, чем в самой широкой)."""
    _, occ = layout(rows)
    if not occ:
        return []
    nr = max(r for r, _ in occ) + 1
    nc = max(c for _, c in occ) + 1
    return [[occ.get((r, c)) for c in range(nc)] for r in range(nr)]


def cells_from_grid(grid) -> list:
    """Сетка pdfplumber/PyMuPDF (None = область объединённой ячейки) -> строки Cell со span'ами."""
    nr = len(grid)
    nc = max((len(r) for r in grid), default=0)
    origin, cells = {}, {}
    for r in range(nr):
        for c in range(nc):
            v = grid[r][c] if c < len(grid[r]) else None
            if v is not None:
                cells[(r, c)] = Cell(norm(v))
                origin[(r, c)] = (r, c)
                continue
            left, up = origin.get((r, c - 1)), origin.get((r - 1, c))
            if left and left[0] == r:                 # продолжение colspan
                origin[(r, c)] = left
                cells[left].cs += 1
            elif up:                                   # продолжение rowspan
                origin[(r, c)] = up
                if up[1] == c:
                    cells[up].rs += 1
            else:
                cells[(r, c)] = Cell("")
                origin[(r, c)] = (r, c)
    rows = []
    for r in range(nr):
        rows.append([cells[(r, c)] for c in range(nc) if origin.get((r, c)) == (r, c)])
    return rows


_NUM = re.compile(r"^-?\d+(\.\d+)?$")


def parse_number(s) -> Optional[float]:
    """'12 345,67' -> 12345.67. Без «исправления» OCR-ошибок (O->0 и т.п.): контракт должен их ловить."""
    if s is None:
        return None
    t = re.sub(r"[\s\u00a0\u202f]", "", str(s)).replace(",", ".")
    return float(t) if _NUM.match(t) else None


def parse_int(s) -> Optional[int]:
    t = norm(s) if s is not None else ""
    return int(t) if re.fullmatch(r"\d+", t) else None

"""Извлечение таблиц из текстового слоя: два кандидата — pdfplumber и PyMuPDF find_tables."""
from __future__ import annotations
import fitz
import pdfplumber

from .tables import Table, cells_from_grid


def _ok(grid) -> bool:
    return len(grid) >= 3 and max(len(r) for r in grid) >= 3


def extract_pdfplumber(path, page_no: int) -> list:
    with pdfplumber.open(str(path)) as pdf:
        page = pdf.pages[page_no - 1]
        grids = page.extract_tables({"vertical_strategy": "lines", "horizontal_strategy": "lines"})
    return [Table(cells_from_grid(g), "pdfplumber") for g in grids if _ok(g)]


def extract_pymupdf(path, page_no: int) -> list:
    doc = fitz.open(str(path))
    tabs = doc[page_no - 1].find_tables()
    out = [t.extract() for t in tabs.tables]
    doc.close()
    return [Table(cells_from_grid(g), "pymupdf") for g in out if _ok(g)]

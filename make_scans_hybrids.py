"""Создаёт scan/hybrid версии всех PDF в data/corpus/ и генерирует manifest.csv.

Для каждого X.pdf создаёт:
  - X_scan.pdf   — только пиксели (растр), без текстового слоя, с лёгким наклоном и шумом
  - X_hybrid.pdf — растр + невидимый текстовый слой из оригинала

После этого пишет manifest.csv с одной записью на каждую страницу каждого PDF.

Запуск из корня проекта (в Docker):
    docker compose run --rm pipeline python make_scans_hybrids.py
"""
import csv
import io
import random
from pathlib import Path

import numpy as np
import pdfplumber
import pypdfium2 as pdfium
from PIL import Image, ImageFilter
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas

RNG = random.Random(20261211)
ROOT = Path(__file__).resolve().parent
CORPUS = ROOT / "data" / "my_pdfs"
OUT    = ROOT / "data" / "my_pdfs" / "my_altered_pdfs"  # куда писать
DPI = 250


def _render_page(page):
    return page.render(scale=DPI / 72).to_pil().convert("L")


def _add_scan_artifacts(img):
    angle = RNG.uniform(-1.2, 1.2)
    img = img.rotate(angle, resample=Image.BICUBIC, fillcolor=255)
    img = img.filter(ImageFilter.GaussianBlur(0.8))
    arr = np.asarray(img, dtype=np.float32)
    arr += np.random.RandomState(RNG.randint(0, 10**6)).normal(0, 8, arr.shape)
    return Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8))


def _to_jpeg(img, quality=12):
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=quality)
    buf.seek(0)
    return ImageReader(buf)


def make_scan(pdf_path, out_path):
    doc = pdfium.PdfDocument(str(pdf_path))
    c = canvas.Canvas(str(out_path))
    for page in doc:
        w, h = page.get_size()
        c.setPageSize((w, h))
        c.drawImage(_to_jpeg(_add_scan_artifacts(_render_page(page))), 0, 0, w, h)
        c.showPage()
    c.save()


def make_hybrid(pdf_path, out_path):
    doc = pdfium.PdfDocument(str(pdf_path))
    c = canvas.Canvas(str(out_path))
    with pdfplumber.open(str(pdf_path)) as plumber:
        for i, page in enumerate(doc):
            w, h = page.get_size()
            c.setPageSize((w, h))
            # без наклона: невидимый слой должен совпасть с картинкой
            img = _render_page(page).filter(ImageFilter.GaussianBlur(0.3))
            c.drawImage(_to_jpeg(img), 0, 0, w, h)
            for word in plumber.pages[i].extract_words():
                t = c.beginText()
                t.setTextRenderMode(3)  # invisible
                size = max(6, (word["bottom"] - word["top"]) * 0.85)
                t.setFont("Helvetica", size)
                t.setTextOrigin(word["x0"], h - word["bottom"] + size * 0.2)
                t.textOut(word["text"])
                c.drawText(t)
            c.showPage()
    c.save()


def classify(stem):
    """Вернуть (doc_kind, page_type, style, profile, origin) по имени файла."""
    if stem.endswith("_scan"):
        return "scan", "scan", "ruled", "generic", "generated"
    if stem.endswith("_hybrid"):
        return "hybrid", "hybrid_good_layer", "ruled", "generic", "generated"
    if stem.startswith("arxiv_"):
        return "digital", "digital", "borderless", "generic", "arxiv"
    return "digital", "digital", "ruled", "generic", "huggingface"


def main():
    pdfs = sorted(CORPUS.glob("*.pdf"))
    if not pdfs:
        print(f"Нет PDF в {CORPUS}/ — сначала положите документы.")
        return

    made = 0
    for pdf in pdfs:
        stem = pdf.stem
        if stem.endswith("_scan") or stem.endswith("_hybrid"):
            continue
        scan_path = OUT / f"{stem}_scan.pdf"
        hybrid_path = OUT / f"{stem}_hybrid.pdf"
        if not scan_path.exists():
            print(f"scan:   {pdf.name} -> {scan_path.name}")
            make_scan(pdf, scan_path)
            made += 1
        if not hybrid_path.exists():
            print(f"hybrid: {pdf.name} -> {hybrid_path.name}")
            make_hybrid(pdf, hybrid_path)
            made += 1

    print(f"\nСоздано новых PDF: {made}")

    # --- manifest.csv ---
    print("\nГенерация manifest.csv...")
    entries = []
    for pdf in sorted(CORPUS.glob("*.pdf")):
        kind, ptype, style, profile, origin = classify(pdf.stem)
        try:
            n_pages = len(pdfium.PdfDocument(str(pdf)))
        except Exception as e:
            print(f"  ! не удалось открыть {pdf.name}: {e}")
            continue
        for page_no in range(1, n_pages + 1):
            entries.append({
                "doc": pdf.stem, "page": page_no, "doc_kind": kind,
                "page_type": ptype, "style": style, "profile": profile,
                "expected_quarantine": "", "origin": origin,
            })
    manifest_path = OUT / "manifest.csv"
    with open(manifest_path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["doc", "page", "doc_kind", "page_type",
                                          "style", "profile", "expected_quarantine", "origin"])
        w.writeheader()
        w.writerows(entries)
    print(f"manifest.csv: {len(entries)} записей -> {manifest_path}")


if __name__ == "__main__":
    main()

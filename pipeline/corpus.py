"""Детерминированный генератор корпуса: 36 PDF (12 цифровых, 12 сканов, 12 гибридов).

Каждая страница создаётся из «истины» (rows из Cell), поэтому эталон известен точно.
Запуск:  python -m pipeline.corpus
"""
from __future__ import annotations
import csv, hashlib, io, json, random, shutil
from dataclasses import dataclass
from pathlib import Path

import cv2
import fitz
import numpy as np
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import cm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import Image as RLImage
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table as RLTable, TableStyle

from . import config as C
from .tables import Cell, layout

_FONT_DIRS = ["/usr/share/fonts/truetype/dejavu", "/usr/share/fonts/dejavu", "/usr/share/fonts/TTF"]


def _register_fonts():
    for d in _FONT_DIRS:
        if (Path(d) / "DejaVuSans.ttf").exists():
            pdfmetrics.registerFont(TTFont("DejaVu", str(Path(d) / "DejaVuSans.ttf")))
            pdfmetrics.registerFont(TTFont("DejaVu-Bold", str(Path(d) / "DejaVuSans-Bold.ttf")))
            return
    raise RuntimeError("Не найден шрифт DejaVu (apt install fonts-dejavu-core)")


ITEMS = ["Системный блок", "Монитор 24 дюйма", "Клавиатура беспроводная", "Мышь оптическая", "Принтер лазерный",
         "Картридж чёрный", "Бумага А4 500 листов", "Папка-регистратор", "Степлер офисный", "Стул офисный",
         "Стол письменный", "Тумба выкатная", "Лампа настольная", "Маршрутизатор", "Коммутатор 24 порта",
         "Кабель UTP 305 м", "Источник бесперебойного питания", "Жёсткий диск 2 ТБ", "Оперативная память 16 ГБ",
         "Ноутбук 15 дюймов", "Телефонный аппарат", "Флеш-накопитель 64 ГБ", "Сканер планшетный", "Проектор",
         "Экран проекционный", "Маркер для доски", "Доска магнитная", "Калькулятор", "Шредер", "Ламинатор",
         "Огнетушитель", "Аптечка офисная", "Вода питьевая 19 л", "Чай чёрный", "Кофе в зёрнах",
         "Услуги доставки", "Монтаж оборудования", "Настройка сети", "Техническая поддержка", "Лицензия на ПО"]
SUPPLIERS = ["ООО «Вектор»", "АО «Северный путь»", "ИП Кузнецов А. В.", "ООО «ТехноСнаб»", "ЗАО «Меридиан»",
             "ООО «Альфа-Комплект»", "АО «Балтика-Сервис»", "ООО «Грин Лайн»"]
BUYERS = ["ООО «Ромашка»", "МБУ «Школа № 12»", "АО «Нева-Строй»", "ГБУЗ «Городская поликлиника № 4»",
          "ООО «Лидер»", "ФГБОУ ВО «Университет»"]
LOREM = ["Настоящая записка составлена в целях пояснения порядка расчётов по договору поставки.",
         "Оплата производится в течение десяти рабочих дней с момента получения счёта покупателем.",
         "Стороны подтверждают, что спецификация является неотъемлемой частью договора.",
         "Все споры разрешаются путём переговоров, а при недостижении согласия — в судебном порядке."]

H = lambda: ParagraphStyle("h", fontName="DejaVu-Bold", fontSize=13, leading=17)
P = lambda: ParagraphStyle("p", fontName="DejaVu", fontSize=9.5, leading=14)


def fmt_money(cents: int) -> str:
    return f"{cents // 100:,}".replace(",", " ") + f",{cents % 100:02d}"


# ---------------------------------------------------------------- истина таблицы
def make_table(rng: random.Random, n_rows: int, merged: bool, defect: str | None):
    items = rng.sample(ITEMS, n_rows)
    data, total = [], 0
    for i, name in enumerate(items, 1):
        qty, price = rng.randint(1, 40), rng.randrange(5000, 9_500_000)
        data.append((i, name, qty, price, qty * price))
        total += qty * price
    if defect == "wrong_total":
        total += rng.randint(1, 9) * 10_000 + 50
    four = defect == "four_cols"
    rows = []
    if four:
        rows.append([Cell("№"), Cell("Наименование"), Cell("Цена, руб."), Cell("Сумма, руб.")])
    elif merged:
        rows.append([Cell("№", rs=2), Cell("Наименование", rs=2), Cell("Кол-во", rs=2), Cell("Стоимость, руб.", cs=2)])
        rows.append([Cell("Цена"), Cell("Сумма")])
    else:
        rows.append([Cell("№"), Cell("Наименование"), Cell("Кол-во"), Cell("Цена, руб."), Cell("Сумма, руб.")])
    bad_row = rng.randrange(n_rows) if defect == "text_amount" else -1
    for k, (i, name, qty, price, amount) in enumerate(data):
        amt = "по договору" if k == bad_row else fmt_money(amount)
        if four:
            rows.append([Cell(str(i)), Cell(name), Cell(fmt_money(price)), Cell(amt)])
        else:
            rows.append([Cell(str(i)), Cell(name), Cell(str(qty)), Cell(fmt_money(price)), Cell(amt)])
    if four:
        rows.append([Cell(""), Cell("Итого"), Cell(""), Cell(fmt_money(total))])
    elif merged:
        rows.append([Cell("Итого:", cs=4), Cell(fmt_money(total))])
    else:
        rows.append([Cell(""), Cell("Итого"), Cell(""), Cell(""), Cell(fmt_money(total))])
    return rows, (2 if merged and not four else 1)


# ---------------------------------------------------------------- рендер (reportlab)
def rl_table(rows, hdr_rows: int):
    items, occ = layout(rows)
    nr, nc = max(r for r, _ in occ) + 1, max(c for _, c in occ) + 1
    grid = [["" for _ in range(nc)] for _ in range(nr)]
    cmds = [("GRID", (0, 0), (-1, -1), 0.7, colors.black), ("FONTNAME", (0, 0), (-1, -1), "DejaVu"),
            ("FONTSIZE", (0, 0), (-1, -1), 9), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("ALIGN", (0, 0), (-1, -1), "RIGHT"), ("ALIGN", (1, hdr_rows), (1, -1), "LEFT"),
            ("ALIGN", (0, hdr_rows), (0, -1), "CENTER"), ("ALIGN", (0, 0), (-1, hdr_rows - 1), "CENTER"),
            ("BACKGROUND", (0, 0), (-1, hdr_rows - 1), colors.Color(0.88, 0.88, 0.88)),
            ("FONTNAME", (0, 0), (-1, hdr_rows - 1), "DejaVu-Bold"), ("FONTNAME", (0, nr - 1), (-1, nr - 1), "DejaVu-Bold")]
    for r, c, cell in items:
        grid[r][c] = cell.text
        if cell.cs > 1 or cell.rs > 1:
            cmds.append(("SPAN", (c, r), (c + cell.cs - 1, r + cell.rs - 1)))
    widths = [1.2, 7.0, 2.0, 3.2, 3.6] if nc == 5 else [1.2, 8.0, 3.8, 4.0]
    t = RLTable(grid, colWidths=[w * cm for w in widths], rowHeights=0.75 * cm)
    t.setStyle(TableStyle(cmds))
    return t


def render_pdf(story) -> bytes:
    buf = io.BytesIO()
    SimpleDocTemplate(buf, pagesize=A4, leftMargin=2 * cm, rightMargin=2 * cm, topMargin=2 * cm, bottomMargin=2 * cm,
                      invariant=1).build(story)
    return buf.getvalue()


def header_story(rng):
    num, d = rng.randint(100, 9999), f"{rng.randint(1, 28):02d}.{rng.randint(1, 12):02d}.2025"
    return [Paragraph(f"Счёт на оплату № {num} от {d}", H()), Spacer(1, 6),
            Paragraph(f"Поставщик: {rng.choice(SUPPLIERS)}<br/>ИНН {rng.randint(10**9, 10**10 - 1)}, "
                      f"КПП {rng.randint(10**8, 10**9 - 1)}<br/>Покупатель: {rng.choice(BUYERS)}", P()), Spacer(1, 12)]


def footer_story():
    return [Spacer(1, 16), Paragraph("Руководитель ______________ / Главный бухгалтер ______________", P())]


# ---------------------------------------------------------------- растр и «порча» скана
def rasterize(pdf_bytes: bytes, dpi=C.DPI) -> np.ndarray:
    doc = fitz.open("pdf", pdf_bytes)
    pix = doc[0].get_pixmap(dpi=dpi, colorspace=fitz.csGRAY)
    return np.frombuffer(pix.samples, np.uint8).reshape(pix.h, pix.w).copy()


def degrade(img: np.ndarray, rng: np.random.Generator, bad: bool) -> bytes:
    h, w = img.shape
    ang = rng.uniform(-1.3, 1.3) if bad else rng.uniform(-0.5, 0.5)
    out = cv2.warpAffine(img, cv2.getRotationMatrix2D((w / 2, h / 2), ang, 1.0), (w, h), flags=cv2.INTER_CUBIC, borderValue=255)
    if bad:
        out = cv2.resize(out, None, fx=0.55, fy=0.55, interpolation=cv2.INTER_AREA)
        out = cv2.resize(out, (w, h), interpolation=cv2.INTER_LINEAR)
    out = cv2.GaussianBlur(out, (0, 0), 1.5 if bad else 0.6)
    out = np.clip(out.astype(np.float32) + rng.normal(0, 38 if bad else 6, out.shape), 0, 255).astype(np.uint8)
    ok, enc = cv2.imencode(".jpg", out, [cv2.IMWRITE_JPEG_QUALITY, 45 if bad else 80])
    return enc.tobytes()


# ---------------------------------------------------------------- спецификация корпуса
@dataclass
class DocSpec:
    doc_id: str
    doc_type: str              # digital | scan | hybrid
    pages: list                # [(mode, has_table, merged, defect)]  mode: digital|scan|embedded


def corpus_specs():
    S = []
    T = lambda mode, merged=False, defect=None: (mode, True, merged, defect)
    NT = lambda mode: (mode, False, False, None)
    for i in range(1, 13):                      # цифровые
        pages = [T("digital", merged=i in (3, 7, 11))]
        if i % 3 == 0:
            pages.append(T("digital"))
        if i == 5: pages[0] = T("digital", defect="wrong_total")
        if i == 9: pages[0] = T("digital", defect="four_cols")
        if i == 12: pages[0] = T("digital", defect="text_amount")
        if i in (2, 8): pages.append(NT("digital"))
        S.append(DocSpec(f"d{i:02d}", "digital", pages))
    for i in range(1, 13):                      # сканы
        pages = [T("scan", merged=i in (2, 6, 10))]
        if i % 4 == 0:
            pages.append(T("scan"))
        if i == 8: pages.append(NT("scan"))
        if i in (11, 12): pages[0] = T("scan", defect="bad_scan")
        S.append(DocSpec(f"s{i:02d}", "scan", pages))
    for i in range(1, 7):                       # гибриды: страницы разных типов в одном файле
        pages = [T("digital"), T("scan", merged=i in (2, 5))]
        if i % 2 == 0:
            pages.append(T("digital"))
        S.append(DocSpec(f"h{i:02d}", "hybrid", pages))
    for i in range(7, 13):                      # гибриды: текст + таблица-картинка на одной странице
        pages = [T("embedded", merged=i in (8, 11))]
        if i == 10: pages.append(T("embedded"))
        if i == 12: pages[0] = T("embedded", defect="wrong_total")
        S.append(DocSpec(f"h{i:02d}", "hybrid", pages))
    return S


GOLDEN_PAGES = [("d01", 1), ("d03", 1), ("d04", 1), ("s01", 1), ("s02", 1), ("s03", 1), ("s06", 1),
                ("h01", 2), ("h07", 1), ("h08", 1)]   # 3 цифровых, 4 скана, 3 гибридных; 4 с объединёнными ячейками


def build_doc(spec: DocSpec, seed: int):
    rng = random.Random(f"{seed}-{spec.doc_id}")
    nrng = np.random.default_rng(int.from_bytes(hashlib.md5(f"{seed}-{spec.doc_id}".encode()).digest()[:4], "little"))
    out, man, truths = fitz.open(), [], []
    for pno, (mode, has_table, merged, defect) in enumerate(spec.pages, 1):
        rows = hdr = None
        if has_table:
            rows, hdr = make_table(rng, rng.randint(6, 11), merged, defect)
        bad = defect == "bad_scan"
        if not has_table:
            story = [Paragraph("Пояснительная записка", H()), Spacer(1, 8)] + [Paragraph(t, P()) for t in LOREM] * 2
        elif mode == "embedded":
            timg = degrade(rasterize(render_pdf([rl_table(rows, hdr)])), nrng, bad)
            arr = cv2.imdecode(np.frombuffer(timg, np.uint8), cv2.IMREAD_GRAYSCALE)
            ys, xs = np.where(arr < 200)
            arr = arr[max(ys.min() - 12, 0): ys.max() + 12, max(xs.min() - 12, 0): xs.max() + 12]
            _, enc = cv2.imencode(".jpg", arr, [cv2.IMWRITE_JPEG_QUALITY, 85])
            hh, ww = arr.shape
            story = header_story(rng) + [RLImage(io.BytesIO(enc.tobytes()), width=ww * 72 / C.DPI, height=hh * 72 / C.DPI,
                                                 hAlign="LEFT")] + footer_story()
        else:
            story = header_story(rng) + [rl_table(rows, hdr)] + footer_story()
        pdf = render_pdf(story)
        if mode == "scan":
            pg = out.new_page(width=A4[0], height=A4[1])
            pg.insert_image(pg.rect, stream=degrade(rasterize(pdf), nrng, bad))
        else:
            out.insert_pdf(fitz.open("pdf", pdf))
        true_route = "parser" if mode == "digital" else "ocr"
        man.append(dict(doc_id=spec.doc_id, file=f"{spec.doc_id}.pdf", doc_type=spec.doc_type, page=pno, page_mode=mode,
                        true_route=true_route, has_table=int(has_table), merged=int(merged), defect=defect or ""))
        if has_table:
            truths.append(dict(doc_id=spec.doc_id, page=pno, route=true_route, doc_type=spec.doc_type, merged=merged, defect=defect,
                               rows=[[dict(text=c.text, cs=c.cs, rs=c.rs) for c in r] for r in rows]))
    out.set_metadata({"title": spec.doc_id, "producer": "", "creator": "", "creationDate": "", "modDate": ""})
    return out.tobytes(garbage=4, deflate=True), man, truths


def write_golden_csv(path: Path, rows):
    from .tables import dense, Cell as Cl
    grid = dense([[Cl(c["text"], c["cs"], c["rs"]) for c in r] for r in rows])
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        csv.writer(f, delimiter=";").writerows([[x or "" for x in r] for r in grid])


def generate(seed=C.SEED):
    _register_fonts()
    for d in (C.CORPUS, C.TRUTH, C.GOLDEN):
        shutil.rmtree(d, ignore_errors=True)
        d.mkdir(parents=True)
    manifest, truth_all = [], {}
    for spec in corpus_specs():
        pdf, man, truths = build_doc(spec, seed)
        (C.CORPUS / f"{spec.doc_id}.pdf").write_bytes(pdf)
        sha = hashlib.sha256(pdf).hexdigest()
        for m in man:
            m["sha256"] = sha
            m["in_golden"] = int((m["doc_id"], m["page"]) in GOLDEN_PAGES)
        manifest += man
        for t in truths:
            truth_all[(t["doc_id"], t["page"])] = t
            (C.TRUTH / f"{t['doc_id']}_p{t['page']}.json").write_text(json.dumps(t, ensure_ascii=False, indent=1), encoding="utf-8")
    for key in GOLDEN_PAGES:
        t = truth_all[key]
        name = f"{key[0]}_p{key[1]}"
        (C.GOLDEN / f"{name}.json").write_text(json.dumps(t, ensure_ascii=False, indent=1), encoding="utf-8")
        write_golden_csv(C.GOLDEN / f"{name}.csv", t["rows"])
    with open(C.DATA / "manifest.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(manifest[0].keys()))
        w.writeheader(); w.writerows(manifest)
    return manifest


if __name__ == "__main__":
    m = generate()
    print(f"docs={len({r['doc_id'] for r in m})} pages={len(m)} golden={sum(r['in_golden'] for r in m)}")

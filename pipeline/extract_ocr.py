"""OCR-извлечение. Два кандидата:
 A) ocr_text_cluster — Tesseract по всей странице, строки/ячейки восстанавливаются кластеризацией слов (без модели структуры);
 B) ocr_grid — OpenCV: выравнивание, поиск линий таблицы, ячейки + объединения по отсутствию границ, Tesseract по каждой ячейке.
"""
from __future__ import annotations
import os
from concurrent.futures import ThreadPoolExecutor

import cv2
import fitz
import numpy as np
import pytesseract
from pytesseract import Output

from . import config as C
from .tables import Cell, Table


def render_gray(path, page_no: int) -> np.ndarray:
    doc = fitz.open(str(path))
    pix = doc[page_no - 1].get_pixmap(dpi=C.DPI, colorspace=fitz.csGRAY)
    img = np.frombuffer(pix.samples, np.uint8).reshape(pix.h, pix.w).copy()
    doc.close()
    return img


def _words(img, cfg=None):
    d = pytesseract.image_to_data(img, lang=C.OCR_LANG, config=cfg or C.OCR_CFG, output_type=Output.DICT)
    out = []
    for i, t in enumerate(d["text"]):
        t = t.strip().strip("|_—–-").strip()
        c = float(d["conf"][i])
        if t and c >= 0 and any(ch.isalnum() for ch in t):
            out.append(dict(x=d["left"][i], y=d["top"][i], w=d["width"][i], h=d["height"][i], t=t, c=c / 100))
    return out


# ------------------------------------------------------------------ кандидат A
def ocr_text_cluster(gray: np.ndarray) -> list:
    ws = _words(gray)
    if not ws:
        return []
    mh = float(np.median([w["h"] for w in ws]))
    lines = []
    for w in sorted(ws, key=lambda w: w["y"] + w["h"] / 2):
        yc = w["y"] + w["h"] / 2
        if lines and abs(yc - lines[-1]["yc"]) < 0.6 * mh:
            lines[-1]["w"].append(w)
            lines[-1]["yc"] = float(np.mean([x["y"] + x["h"] / 2 for x in lines[-1]["w"]]))
        else:
            lines.append(dict(yc=yc, w=[w]))
    rows = []
    for ln in lines:
        cells, cur = [], []
        for w in sorted(ln["w"], key=lambda w: w["x"]):
            if cur and w["x"] - (cur[-1]["x"] + cur[-1]["w"]) > 0.8 * mh:
                cells.append(cur); cur = []
            cur.append(w)
        cells.append(cur)
        rows.append([Cell(" ".join(x["t"] for x in c), conf=float(np.mean([x["c"] for x in c]))) for c in cells])
    best, run = [], []                      # самый длинный блок строк, где >=2 ячеек
    for r in rows + [[]]:
        if len(r) >= 2:
            run.append(r)
        else:
            if len(run) > len(best):
                best = run
            run = []
    return [Table(best, "tess_text")] if len(best) >= 4 else []


# ------------------------------------------------------------------ кандидат B
def _binarize(gray):
    return cv2.adaptiveThreshold(gray, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY_INV, 15, 10)


def _line_masks(bw):
    H, W = bw.shape
    hk = cv2.getStructuringElement(cv2.MORPH_RECT, (max(40, W // 30), 1))
    vk = cv2.getStructuringElement(cv2.MORPH_RECT, (1, max(30, H // 60)))
    h = cv2.dilate(cv2.morphologyEx(bw, cv2.MORPH_OPEN, hk), np.ones((3, 3), np.uint8))
    v = cv2.dilate(cv2.morphologyEx(bw, cv2.MORPH_OPEN, vk), np.ones((3, 3), np.uint8))
    return h, v


def _deskew(gray):
    h, _ = _line_masks(_binarize(gray))
    ln = cv2.HoughLinesP(h, 1, np.pi / 1800, threshold=80, minLineLength=gray.shape[1] // 4, maxLineGap=15)
    if ln is None:
        return gray
    angs = [np.degrees(np.arctan2(y2 - y1, x2 - x1)) for x1, y1, x2, y2 in ln[:, 0]]
    angs = [a for a in angs if abs(a) < 5]
    if not angs or abs(np.median(angs)) < 0.05:
        return gray
    H, W = gray.shape
    M = cv2.getRotationMatrix2D((W / 2, H / 2), float(np.median(angs)), 1.0)
    return cv2.warpAffine(gray, M, (W, H), flags=cv2.INTER_CUBIC, borderValue=255)


def _cluster(profile, thr):
    idx = np.where(profile >= thr)[0]
    groups, cur = [], []
    for i in idx:
        if cur and i - cur[-1] > 6:
            groups.append(cur); cur = []
        cur.append(i)
    if cur:
        groups.append(cur)
    return [int(np.mean(g)) for g in groups]


def _present_v(v, x, a0, a1, win=4):
    sub = v[a0:a1, max(0, x - win): x + win + 1]
    return sub.size > 0 and (sub.max(axis=1) > 0).mean() >= 0.5


def _present_h(h, y, a0, a1, win=4):
    sub = h[max(0, y - win): y + win + 1, a0:a1]
    return sub.size > 0 and (sub.max(axis=0) > 0).mean() >= 0.5


def _ocr_cell(gray, box):
    x0, y0, x1, y1 = box
    crop = gray[y0 + 5: y1 - 5, x0 + 5: x1 - 5]
    if crop.size == 0 or (crop < 140).mean() < 0.003:
        return "", 1.0
    single = crop.shape[0] < 90                       # одна строка текста
    crop = cv2.resize(crop, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC)
    crop = cv2.copyMakeBorder(crop, 20, 20, 20, 20, cv2.BORDER_CONSTANT, value=255)
    base = f"--oem 1 --psm {7 if single else 6} --dpi {2 * C.DPI}"
    ws = _words(crop, base)
    if not ws:
        return "", 0.0
    txt = " ".join(w["t"] for w in ws)
    digits = sum(ch.isdigit() for ch in txt)
    if digits >= 0.5 * max(len(txt.replace(" ", "")), 1) or len(txt) <= 2:   # похоже на число -> повтор с whitelist
        ws2 = _words(crop, base + " -c tessedit_char_whitelist=0123456789,.-")
        if ws2 and np.mean([w["c"] for w in ws2]) >= np.mean([w["c"] for w in ws]) - 0.05:
            ws = ws2
    return " ".join(w["t"] for w in ws), float(np.mean([w["c"] for w in ws]))


def ocr_grid(gray: np.ndarray) -> list:
    gray = _deskew(gray)
    H, W = gray.shape
    h, v = _line_masks(_binarize(gray))
    cnts, _ = cv2.findContours(cv2.bitwise_or(h, v), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not cnts:
        return []
    x0, y0, bw_, bh_ = max((cv2.boundingRect(c) for c in cnts), key=lambda b: b[2] * b[3])
    if bw_ < 0.4 * W or bh_ < 0.04 * H:
        return []
    x1, y1 = x0 + bw_, y0 + bh_
    ys = _cluster((h[y0:y1, x0:x1] > 0).sum(axis=1), 0.15 * bw_)
    xs = _cluster((v[y0:y1, x0:x1] > 0).sum(axis=0), 0.15 * bh_)
    ys, xs = [y0 + y for y in ys], [x0 + x for x in xs]
    if len(ys) < 3 or len(xs) < 3 or (len(ys) - 1) * (len(xs) - 1) > 400:
        return []
    nr, nc = len(ys) - 1, len(xs) - 1
    parent = {(r, c): (r, c) for r in range(nr) for c in range(nc)}

    def find(a):
        while parent[a] != a:
            parent[a] = parent[parent[a]]; a = parent[a]
        return a

    def union(a, b):
        parent[find(a)] = find(b)

    for r in range(nr):
        for c in range(nc):
            if c + 1 < nc and not _present_v(v, xs[c + 1], ys[r] + 6, ys[r + 1] - 6):
                union((r, c), (r, c + 1))
            if r + 1 < nr and not _present_h(h, ys[r + 1], xs[c] + 6, xs[c + 1] - 6):
                union((r, c), (r + 1, c))
    comps = {}
    for k in parent:
        comps.setdefault(find(k), []).append(k)
    cells = []
    for members in comps.values():
        rs_, cs_ = [m[0] for m in members], [m[1] for m in members]
        r0, r1, c0, c1 = min(rs_), max(rs_), min(cs_), max(cs_)
        cells.append((r0, c0, r1 - r0 + 1, c1 - c0 + 1, (xs[c0], ys[r0], xs[c1 + 1], ys[r1 + 1])))
    with ThreadPoolExecutor(max_workers=min(4, os.cpu_count() or 1)) as ex:
        res = list(ex.map(lambda t: _ocr_cell(gray, t[4]), cells))
    rows = [[] for _ in range(nr)]
    for (r0, c0, rs, cs, _), (txt, conf) in sorted(zip(cells, res), key=lambda z: (z[0][0], z[0][1])):
        rows[r0].append(Cell(txt, cs=cs, rs=rs, conf=conf))
    return [Table([r for r in rows if r], "tess_grid")]

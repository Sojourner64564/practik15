"""Роутер: для каждой страницы решает parser (текстовый слой) или ocr. Решение + причина логируются."""
from __future__ import annotations
import re
from dataclasses import dataclass, asdict

import fitz

from . import config as C


@dataclass
class Decision:
    route: str          # parser | ocr
    reason: str
    n_chars: int
    n_images: int
    img_cover: float
    bad_ratio: float


def decide(page: "fitz.Page") -> Decision:
    text = page.get_text("text")
    chars = re.sub(r"\s+", "", text)
    n = len(chars)
    bad = sum(1 for ch in chars if ch == "\ufffd" or 0xE000 <= ord(ch) <= 0xF8FF)
    bad_ratio = bad / n if n else 0.0
    area = page.rect.width * page.rect.height
    imgs = page.get_image_info()
    cover = 0.0
    for im in imgs:
        r = fitz.Rect(im["bbox"]) & page.rect
        cover += max(r.width, 0) * max(r.height, 0) / area
    cover = min(cover, 1.0)
    if n < C.ROUTER_MIN_CHARS:
        route, reason = "ocr", "no_text_layer"
    elif bad_ratio > C.ROUTER_MAX_BAD_RATIO:
        route, reason = "ocr", "garbled_text_layer"
    elif cover >= C.ROUTER_MAX_IMG_COVER:
        route, reason = "ocr", "image_dominated_page"
    else:
        route, reason = "parser", "text_layer_ok"
    return Decision(route, reason, n, len(imgs), round(cover, 3), round(bad_ratio, 3))


def decision_dict(d: Decision) -> dict:
    return asdict(d)

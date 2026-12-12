"""Единая конфигурация. Все параметры, влияющие на результат, лежат здесь (никаких переменных окружения)."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
CORPUS = DATA / "corpus"          # синтетический корпус (генерируется детерминированно)
REAL = DATA / "corpus_real"       # сюда можно положить реальные PDF — они будут обработаны тоже
TRUTH = DATA / "truth"            # эталон для всех синтетических страниц с таблицами
GOLDEN = DATA / "golden"          # golden set: 10 страниц
OUT = ROOT / "output"

SEED = 15
DPI = 200
OCR_LANG = "rus+eng"
OCR_CFG = f"--oem 1 --psm 6 --dpi {DPI}"

# Схема результата (контракт)
SCHEMA_COLUMNS = ["item_no", "name", "qty", "price", "amount"]
N_COLS = len(SCHEMA_COLUMNS)
SUM_TOL = 0.01

# Роутер
ROUTER_MIN_CHARS = 30        # меньше символов текстового слоя -> OCR
ROUTER_MAX_IMG_COVER = 0.15  # доля площади страницы под картинками, выше -> OCR
ROUTER_MAX_BAD_RATIO = 0.20  # доля «мусорных» символов в текстовом слое

os.environ.setdefault("OMP_THREAD_LIMIT", "1")  # tesseract: детерминизм и нормальная работа в пуле потоков

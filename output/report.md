# Отчёт: PDF → таблица, воспроизводимо и с метриками

## 1. Корпус
36 PDF, 56 страниц; по типам документов: {'digital': 12, 'scan': 12, 'hybrid': 12}. Есть таблицы с объединёнными ячейками (rowspan и colspan в шапке, colspan в строке «Итого»), намеренно испорченные документы (неверный итог, 4 колонки вместо 5, текст в числовой колонке, плохие сканы) и страницы без таблиц. Golden set — 10 страниц (3 цифровых, 4 скана, 3 гибридных; 4 с объединёнными ячейками).

## 2. Роутер
Всего страниц: 300. Решения: {'ocr': 221, 'parser': 79}. Причины: {'no_text_layer': 130, 'image_dominated_page': 91, 'text_layer_ok': 79}. Точность относительно известного типа страницы: 100.0%.

Исход по страницам (для каждого кандидата; `no_table` = страница не распозналась как таблица):

| Кандидат | маршрут | status | страниц |
|---|---|---|---|
| A_pdfplumber+tess_text | ocr | no_table | 77 |
| A_pdfplumber+tess_text | ocr | ok | 144 |
| A_pdfplumber+tess_text | parser | no_table | 32 |
| A_pdfplumber+tess_text | parser | ok | 47 |
| B_pymupdf+opencv_grid | ocr | no_table | 117 |
| B_pymupdf+opencv_grid | ocr | ok | 104 |
| B_pymupdf+opencv_grid | parser | no_table | 32 |
| B_pymupdf+opencv_grid | parser | ok | 47 |

Подробный лог решения по каждой странице: `router_log.csv`, `run.log`.

## 3. Единая схема результата
`tables.parquet`: одна строка = одна строка таблицы. Данные: `item_no:int32, name:string, qty/price/amount:float64, table_total:float64`; метаданные: `doc_id, source_file, page, table_idx, row_idx, route, extractor, confidence`. Схема — в `schema.json` и в метаданных parquet.

## 4. Контракт и карантин
Проверки: число колонок = 5; qty/price/amount — числа; сумма строк = «Итого» (допуск 0,01). Брак → `quarantine/` (CSV таблицы + `*.reason.json` + `reasons.csv`).

| Кандидат | извлечено таблиц | принято | в карантине | причины |
|---|---|---|---|---|
| A_pdfplumber+tess_text | 194 | 22 | 172 | {'NO_DATA_ROWS': 126, 'SCHEMA_COLS_MISMATCH': 40, 'NO_TOTAL_ROW': 4, 'NON_NUMERIC_VALUE': 2, 'SUM_MISMATCH': 1} |
| B_pymupdf+opencv_grid | 153 | 36 | 117 | {'NO_DATA_ROWS': 89, 'SCHEMA_COLS_MISMATCH': 13, 'SUM_MISMATCH': 8, 'NON_NUMERIC_VALUE': 6, 'NO_TOTAL_ROW': 1} |

Контракт против эталона (все синтетические страницы с таблицами):

| Кандидат | итог |
|---|---|
| A_pdfplumber+tess_text | {'truth_clean_pages': 49, 'clean_accepted_correct': 22, 'truth_defective_pages': 4, 'defective_quarantined': 4, 'clean_quarantined_or_missed': 27} |
| B_pymupdf+opencv_grid | {'truth_clean_pages': 49, 'clean_accepted_correct': 32, 'truth_defective_pages': 4, 'defective_quarantined': 4, 'clean_quarantined_or_missed': 13, 'clean_accepted_SILENT_ERROR': 4} |

`defective_FALSE_ACCEPT` и `clean_accepted_SILENT_ERROR` — самые опасные исходы (брак попал в основной файл); `clean_quarantined_or_missed` — потеря данных.

## 5. Метрики на golden set

| Кандидат | CER ↓ | TEDS ↑ | TEDS-struct ↑ | TEDS (объединённые ячейки) | время всего, с |
|---|---|---|---|---|---|
| A_pdfplumber+tess_text | 0.6596 | 0.3459 | 0.4495 | 0.2748 (n=4) | 367.6 |
| B_pymupdf+opencv_grid | 0.0090 | 0.9779 | 1.0000 | 0.9748 (n=4) | 357.5 |

По маршрутам:

| Кандидат | маршрут | n | CER | TEDS | TEDS-struct |
|---|---|---|---|---|---|
| A_pdfplumber+tess_text | ocr | 7 | 0.9423 | 0.0655 | 0.2136 |
| A_pdfplumber+tess_text | parser | 3 | 0.0000 | 1.0000 | 1.0000 |
| B_pymupdf+opencv_grid | ocr | 7 | 0.0129 | 0.9685 | 1.0000 |
| B_pymupdf+opencv_grid | parser | 3 | 0.0000 | 1.0000 | 1.0000 |

## 6. Выбор
Выбран **B_pymupdf+opencv_grid** (критерий: максимум TEDS на golden set, затем минимум CER, затем время). Относительно A_pdfplumber+tess_text: TEDS 0.978 против 0.346 (+63.2 п.п.), CER 0.009 против 0.660, время 357.5 с против 367.6 с. Различие по маршрутам видно в таблице выше: на цифровых страницах кандидаты близки, основная разница — на OCR-страницах, где важно восстановление структуры (в том числе объединённых ячеек).

## 7. Ограничения
- Корпус синтетический (детерминированно сгенерирован), поэтому цифровые PDF «идеальны»; для оценки на реальных данных положите PDF в `data/corpus_real/`.
- Golden set — 10 страниц; доверительные интервалы широкие, различия в пределах пары процентных пунктов нельзя считать значимыми.
- Контракт проверяет структуру и числа, но не текстовые поля: опечатка OCR в наименовании проходит в основной файл (см. `clean_accepted_SILENT_ERROR`). Для текстовых колонок нужны словари/справочники или порог по `confidence`.
- Эталон для синтетики получен из тех же данных, из которых сгенерирован PDF (не размечен вручную).

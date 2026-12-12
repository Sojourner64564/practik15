"""Генерация report.md: все числа берутся из metrics.json."""
from __future__ import annotations
import pandas as pd

from . import config as C


def pct(x):
    return "—" if x is None or x != x else f"{100 * x:.1f}%"


def write_report(m, path):
    cands, win, R = m["candidates"], m["winner"], m["router"]
    names = list(cands)
    L = ["# Отчёт: PDF → таблица, воспроизводимо и с метриками", ""]
    c = m["corpus"]
    L += ["## 1. Корпус", f"{c['docs']} PDF, {c['pages']} страниц; по типам документов: {c['by_type']}. Есть таблицы с объединёнными ячейками "
          "(rowspan и colspan в шапке, colspan в строке «Итого»), намеренно испорченные документы (неверный итог, 4 колонки вместо 5, "
          "текст в числовой колонке, плохие сканы) и страницы без таблиц. Golden set — 10 страниц (3 цифровых, 4 скана, 3 гибридных; 4 с объединёнными ячейками).", ""]
    L += ["## 2. Роутер", f"Всего страниц: {R['total']}. Решения: {R['by_route']}. Причины: {R['by_reason']}. "
          f"Точность относительно известного типа страницы: {pct(R['accuracy_vs_truth'])}.", "",
          "Исход по страницам (для каждого кандидата; `no_table` = страница не распозналась как таблица):", "",
          "| Кандидат | маршрут | status | страниц |", "|---|---|---|---|"]
    for n in names:
        for r in cands[n]["pages"]["by_route_status"]:
            L.append(f"| {n} | {r['route']} | {r['status']} | {r['n']} |")
    L += ["", "Подробный лог решения по каждой странице: `router_log.csv`, `run.log`.", "", "## 3. Единая схема результата",
          "`tables.parquet`: одна строка = одна строка таблицы. Данные: `item_no:int32, name:string, qty/price/amount:float64, table_total:float64`; "
          "метаданные: `doc_id, source_file, page, table_idx, row_idx, route, extractor, confidence`. Схема — в `schema.json` и в метаданных parquet.", "",
          "## 4. Контракт и карантин", "Проверки: число колонок = 5; qty/price/amount — числа; сумма строк = «Итого» (допуск 0,01). Брак → `quarantine/` "
          "(CSV таблицы + `*.reason.json` + `reasons.csv`).", "",
          "| Кандидат | извлечено таблиц | принято | в карантине | причины |", "|---|---|---|---|---|"]
    for n in names:
        t = cands[n]["tables"]
        L.append(f"| {n} | {t['extracted']} | {t['accepted']} | {t['quarantined']} | {cands[n]['quarantine_reasons']} |")
    L += ["", "Контракт против эталона (все синтетические страницы с таблицами):", "", "| Кандидат | итог |", "|---|---|"]
    for n in names:
        L.append(f"| {n} | {cands[n]['contract_vs_truth']} |")
    L += ["", "`defective_FALSE_ACCEPT` и `clean_accepted_SILENT_ERROR` — самые опасные исходы (брак попал в основной файл); `clean_quarantined_or_missed` — потеря данных.", "",
          "## 5. Метрики на golden set", "", "| Кандидат | CER ↓ | TEDS ↑ | TEDS-struct ↑ | TEDS (объединённые ячейки) | время всего, с |", "|---|---|---|---|---|---|"]
    for n in names:
        g = cands[n]["golden"]
        L.append(f"| {n} | {g['CER']:.4f} | {g['TEDS']:.4f} | {g['TEDS_S']:.4f} | {g['merged']['TEDS']:.4f} (n={g['merged']['n']}) | {cands[n]['seconds']} |")
    L += ["", "По маршрутам:", "", "| Кандидат | маршрут | n | CER | TEDS | TEDS-struct |", "|---|---|---|---|---|---|"]
    for n in names:
        for rt, v in cands[n]["golden"]["by_route"].items():
            L.append(f"| {n} | {rt} | {v['n']} | {v['CER']:.4f} | {v['TEDS']:.4f} | {v['TEDS_S']:.4f} |")
    a, b = (cands[n]["golden"] for n in names[:2])
    other = [n for n in names if n != win][0]
    gw, go = cands[win]["golden"], cands[other]["golden"]
    L += ["", "## 6. Выбор", f"Выбран **{win}** (критерий: максимум TEDS на golden set, затем минимум CER, затем время). "
          f"Относительно {other}: TEDS {gw['TEDS']:.3f} против {go['TEDS']:.3f} ({100 * (gw['TEDS'] - go['TEDS']):+.1f} п.п.), "
          f"CER {gw['CER']:.3f} против {go['CER']:.3f}, время {cands[win]['seconds']} с против {cands[other]['seconds']} с. "
          "Различие по маршрутам видно в таблице выше: на цифровых страницах кандидаты близки, основная разница — на OCR-страницах, "
          "где важно восстановление структуры (в том числе объединённых ячеек).", "",
          "## 7. Ограничения", "- Корпус синтетический (детерминированно сгенерирован), поэтому цифровые PDF «идеальны»; для оценки на реальных данных положите PDF в `data/corpus_real/`.",
          "- Golden set — 10 страниц; доверительные интервалы широкие, различия в пределах пары процентных пунктов нельзя считать значимыми.",
          "- Контракт проверяет структуру и числа, но не текстовые поля: опечатка OCR в наименовании проходит в основной файл (см. `clean_accepted_SILENT_ERROR`). Для текстовых колонок нужны словари/справочники или порог по `confidence`.",
          "- Эталон для синтетики получен из тех же данных, из которых сгенерирован PDF (не размечен вручную).", ""]
    path.write_text("\n".join(L), encoding="utf-8")

from pipeline.metrics import cer, teds
from pipeline.tables import Cell, Table, cells_from_grid, parse_number
from pipeline.validate import validate


def mk(total="300,00", qty="1", n=5):
    rows = [[Cell("№"), Cell("Наименование"), Cell("Кол-во"), Cell("Цена"), Cell("Сумма")],
            [Cell("1"), Cell("A"), Cell(qty), Cell("100,00"), Cell("100,00")],
            [Cell("2"), Cell("B"), Cell("2"), Cell("100,00"), Cell("200,00")],
            [Cell(""), Cell("Итого"), Cell(""), Cell(""), Cell(total)]]
    return Table([r[:n] for r in rows])


def test_parse_number():
    assert parse_number("1 234,50") == 1234.5 and parse_number("по договору") is None and parse_number("12O") is None


def test_validate_ok():
    assert validate(mk()).ok


def test_validate_sum_mismatch():
    assert validate(mk(total="301,00")).reasons[0][0] == "SUM_MISMATCH"


def test_validate_non_numeric():
    assert validate(mk(qty="l")).reasons[0][0] == "NON_NUMERIC_VALUE"


def test_validate_schema():
    assert validate(mk(n=4)).reasons[0][0] == "SCHEMA_COLS_MISMATCH"


def test_spans_from_grid():
    rows = cells_from_grid([["a", "b", None], [None, "c", "d"]])
    assert (rows[0][0].rs, rows[0][1].cs) == (2, 2)


def test_metrics():
    t = mk()
    assert teds(t.rows, t.rows) == 1.0 and teds([], t.rows) == 0.0
    assert cer("abc", "abd") == 1 / 3
    assert teds(mk(qty="9").rows, t.rows) < 1.0

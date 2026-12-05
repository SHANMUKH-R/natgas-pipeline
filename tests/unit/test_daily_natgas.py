import importlib.util
import re
import sys
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[2]
_spec = importlib.util.spec_from_file_location(
    "daily_natgas_checks", ROOT / "quality" / "daily_natgas_checks.py"
)
dn = importlib.util.module_from_spec(_spec)
sys.modules["daily_natgas_checks"] = dn
_spec.loader.exec_module(dn)

D = date.fromisoformat


def days(start: date, end: date) -> list[date]:
    return [start + timedelta(days=i) for i in range((end - start).days + 1)]


@pytest.fixture
def silver():
    """Feb 12 to Feb 19, 2021: weather every day, prices on trading days only."""
    span = days(D("2021-02-12"), D("2021-02-19"))
    weather = {}
    for day in span:
        weather[(day, "gas")] = (40, None)  # gas-weighted rows carry no cooling degree days
        weather[(day, "population")] = (35, 1)
    prices = {
        (D("2021-02-12"), "natural_gas"): Decimal("6.12"),
        (D("2021-02-16"), "natural_gas"): Decimal("11.32"),
        (D("2021-02-17"), "natural_gas"): Decimal("23.86"),
        (D("2021-02-17"), "wti_crude"): Decimal("61.10"),
    }
    return {"prices": prices, "weather": weather}


def test_every_calendar_day_has_a_row_even_without_a_price(silver):
    rows = dn.expected_rows(**silver)
    assert list(rows) == days(D("2021-02-12"), D("2021-02-19"))
    saturday = rows[D("2021-02-13")]
    assert saturday["hh_price"] is None and saturday["wti_price"] is None
    assert saturday["hdd"] == 40 and saturday["cdd"] == 1


def test_heating_is_gas_weighted_and_cooling_is_population_weighted(silver):
    row = dn.expected_rows(**silver)[D("2021-02-17")]
    assert row["hdd"] == 40  # not the population-weighted 35
    assert row["cdd"] == 1
    assert row["hh_price"] == Decimal("23.86")
    assert row["wti_price"] == Decimal("61.10")


def test_table_starts_with_the_weather_and_runs_to_the_newest_day_of_either_source(silver):
    silver["prices"][(D("2021-02-01"), "natural_gas")] = Decimal("2.90")  # before the weather
    silver["prices"][(D("2021-02-22"), "natural_gas")] = Decimal("3.00")  # after the weather
    rows = dn.expected_rows(**silver)
    assert min(rows) == D("2021-02-12")
    assert max(rows) == D("2021-02-22")
    late = rows[D("2021-02-21")]
    assert late["hdd"] is None and late["hh_price"] is None  # a row all the same: no gaps


def test_no_weather_means_no_rows():
    assert (
        dn.expected_rows(prices={(D("2021-02-12"), "natural_gas"): Decimal("6")}, weather={}) == {}
    )


def test_compare_reports_a_changed_value_and_a_missing_day(silver):
    expected = dn.expected_rows(**silver)
    actual = {day: dict(row) for day, row in expected.items()}
    assert dn.compare(expected, actual) == []
    actual[D("2021-02-17")]["hh_price"] = Decimal("4.96")
    del actual[D("2021-02-14")]
    diffs = dn.compare(expected, actual)
    assert (D("2021-02-17"), "hh_price", Decimal("23.86"), Decimal("4.96")) in diffs
    assert (D("2021-02-14"), "calendar_day", True, False) in diffs
    assert len(diffs) == 2


def test_table_definition_build_sql_and_checks_list_the_same_columns():
    ddl = (ROOT / "gold" / "tables" / "daily_natgas.sql").read_text()
    body = ddl.split("CREATE TABLE IF NOT EXISTS gold.daily_natgas (")[1].split("CONSTRAINT")[0]
    ddl_cols = [line.split()[0] for line in body.strip().splitlines()]
    assert ddl_cols == [*dn.COLUMNS, "updated_at"]

    build = (ROOT / "gold" / "jobs" / "daily_natgas_build.sql").read_text()
    insert_list = build.split("INSERT INTO gold.daily_natgas (")[1].split(")")[0]
    assert tuple(re.findall(r"[a-z0-9_]+", insert_list)) == dn.COLUMNS
    updated = re.findall(r"^    ([a-z0-9_]+) = excluded\.\1,$", build, flags=re.MULTILINE)
    assert updated == list(dn.COLUMNS[1:])

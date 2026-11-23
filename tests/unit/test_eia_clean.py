import importlib.util
import sys
from collections import Counter
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

_spec = importlib.util.spec_from_file_location(
    "eia_clean", Path(__file__).parents[2] / "silver" / "jobs" / "eia_clean.py"
)
clean = importlib.util.module_from_spec(_spec)
sys.modules["eia_clean"] = clean
_spec.loader.exec_module(clean)

GAS = {"series": "RNGWHHD", "period": "2026-11-17", "value": "3.1", "units": "$/MMBTU"}
WTI = {"series": "RWTC", "period": "2020-04-20", "value": "-36.98", "units": "$/BBL"}
STORAGE = {
    "series": "NW2_EPG0_SWO_R48_BCF",
    "period": "2026-11-13",
    "value": "3882",
    "units": "BCF",
}


def as_dict(table: str, row: tuple) -> dict:
    return dict(zip(clean.COLUMNS[table], row, strict=True))


def test_gas_price_is_typed_and_labelled():
    issues = Counter()
    table, row = clean.clean_record(GAS, issues)
    assert table == clean.PRICE_TABLE
    assert as_dict(table, row) == {
        "price_date": date(2026, 11, 17),
        "commodity": "natural_gas",
        "series_id": "RNGWHHD",
        "price": Decimal("3.1"),
        "unit": "$/MMBTU",
    }
    assert issues == Counter()


def test_negative_wti_price_is_kept_and_counted():
    issues = Counter()
    table, row = clean.clean_record(WTI, issues)
    assert as_dict(table, row)["price"] == Decimal("-36.98")
    assert as_dict(table, row)["commodity"] == "wti_crude"
    assert issues == Counter({"negative_price:wti_crude": 1})


def test_storage_week_gets_a_release_date():
    issues = Counter()
    table, row = clean.clean_record(STORAGE, issues)
    assert table == clean.STORAGE_TABLE
    assert as_dict(table, row) == {
        "week_ending": date(2026, 11, 13),
        "region": "lower_48",
        "series_id": "NW2_EPG0_SWO_R48_BCF",
        "working_gas_bcf": Decimal("3882"),
        "release_date_est": date(2026, 11, 19),
        "release_date_basis": "weekly_schedule",
        "unit": "BCF",
    }
    assert issues == Counter()


@pytest.mark.parametrize(
    "week_ending, release",
    [
        (date(2026, 11, 13), date(2026, 11, 19)),  # Friday -> the next Thursday
        (date(2010, 1, 1), date(2010, 1, 7)),
        (date(2026, 11, 12), date(2026, 11, 19)),  # a Thursday -> the Thursday after it
        (date(2026, 11, 14), date(2026, 11, 19)),  # a Saturday -> the next Thursday
    ],
)
def test_release_date_is_the_first_thursday_after_the_week(week_ending, release):
    assert clean.release_date(week_ending) == release
    assert release > week_ending and release.weekday() == 3


def test_week_not_ending_on_friday_is_kept_and_counted():
    issues = Counter()
    clean.clean_record({**STORAGE, "period": "2026-11-12"}, issues)
    assert issues == Counter({"week_ending_not_friday": 1})


@pytest.mark.parametrize("missing", [None, "", "  "])
def test_missing_value_becomes_null_and_is_counted(missing):
    issues = Counter()
    table, row = clean.clean_record({**GAS, "value": missing}, issues)
    assert as_dict(table, row)["price"] is None
    assert issues["null_value:RNGWHHD"] == 1


def test_stray_spaces_are_trimmed_and_counted():
    issues = Counter()
    table, row = clean.clean_record({**GAS, "series": "RNGWHHD ", "value": " 3.1"}, issues)
    assert as_dict(table, row)["series_id"] == "RNGWHHD"
    assert as_dict(table, row)["price"] == Decimal("3.1")
    assert issues == Counter({"trimmed:series": 1, "trimmed:value": 1})


@pytest.mark.parametrize(
    "overrides, message",
    [
        ({"series": "RBRTE"}, "not one we load"),
        ({"series": None}, "not one we load"),
        ({"period": "2026-11"}, "bad period"),
        ({"period": "2026-02-30"}, "bad period"),
        ({"period": None}, "bad period"),
        ({"value": "n/a"}, "not a number"),
        ({"value": "3,1"}, "not a number"),
        ({"units": "$/GAL"}, "unit"),
        ({"units": None}, "unit"),
    ],
)
def test_critical_problems_stop_the_job(overrides, message):
    with pytest.raises(clean.CriticalError, match=message):
        clean.clean_record({**GAS, **overrides}, Counter())


def test_storage_unit_is_checked_too():
    with pytest.raises(clean.CriticalError, match="unit"):
        clean.clean_record({**STORAGE, "units": "MMCF"}, Counter())


def test_rows_are_split_by_table_and_sorted():
    later = {**GAS, "period": "2026-11-18", "value": "3.2"}
    rows, issues = clean.build_rows([later, STORAGE, WTI, GAS])
    assert [r[0] for r in rows[clean.PRICE_TABLE]] == [
        date(2020, 4, 20),
        date(2026, 11, 17),
        date(2026, 11, 18),
    ]
    assert len(rows[clean.STORAGE_TABLE]) == 1
    assert issues == Counter({"negative_price:wti_crude": 1})


def test_same_day_for_two_commodities_is_not_a_duplicate():
    rows, _ = clean.build_rows([GAS, {**WTI, "period": "2026-11-17", "value": "89.53"}])
    assert len(rows[clean.PRICE_TABLE]) == 2


def test_duplicate_series_and_period_stops_the_job():
    with pytest.raises(clean.CriticalError, match="duplicate keys"):
        clean.build_rows([GAS, {**GAS, "value": "9.9"}])

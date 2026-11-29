import importlib.util
import math
import re
import sys
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[2]
_spec = importlib.util.spec_from_file_location(
    "weekly_natgas_checks", ROOT / "quality" / "weekly_natgas_checks.py"
)
wn = importlib.util.module_from_spec(_spec)
sys.modules["weekly_natgas_checks"] = wn
_spec.loader.exec_module(wn)

D = date.fromisoformat
WEEK = D("2021-02-19")  # a Friday


def days(start: date, end: date) -> list[date]:
    return [start + timedelta(days=i) for i in range((end - start).days + 1)]


def fridays(start: date, end: date) -> list[date]:
    return [d for d in days(start, end) if d.weekday() == 4]


# ---- helpers ---------------------------------------------------------------------------------


def test_five_year_avg_uses_the_same_week_in_each_of_the_five_previous_years():
    values = dict(zip(wn.YEARS_BACK_WEEKS, (10, 20, 30, 40, 50), strict=True))
    series = {WEEK - timedelta(weeks=w): v for w, v in values.items()}
    assert wn.five_year_avg(series, WEEK) == Decimal("30.0")
    # the five weeks are the Fridays nearest the same calendar date
    assert [str(WEEK - timedelta(weeks=w)) for w in wn.YEARS_BACK_WEEKS] == [
        "2020-02-21",
        "2019-02-22",
        "2018-02-16",
        "2017-02-17",
        "2016-02-19",
    ]


def test_five_year_avg_is_none_when_a_year_is_missing_or_there_is_no_week():
    series = {WEEK - timedelta(weeks=w): 10 for w in wn.YEARS_BACK_WEEKS[:4]}
    assert wn.five_year_avg(series, WEEK) is None
    assert wn.five_year_avg(series, None) is None


def test_five_year_avg_never_reads_the_week_itself_or_later_weeks():
    series = {WEEK - timedelta(weeks=w): 10 for w in wn.YEARS_BACK_WEEKS}
    before = wn.five_year_avg(series, WEEK)
    series[WEEK] = 9999
    series[WEEK + timedelta(weeks=1)] = 9999
    series[WEEK - timedelta(weeks=1)] = 9999
    assert wn.five_year_avg(series, WEEK) == before == Decimal("10.0")


def test_sum_7d_needs_all_seven_days():
    daily = {d: 10 for d in days(D("2021-02-13"), WEEK)}
    assert wn.sum_7d(daily, WEEK) == 70
    del daily[D("2021-02-15")]
    assert wn.sum_7d(daily, WEEK) is None


def test_last_price_walks_back_at_most_six_days():
    prices = {D("2021-02-12"): Decimal("6.12")}
    assert wn.last_price(prices, D("2021-02-16")) == Decimal("6.12")  # holiday Monday before
    assert wn.last_price(prices, D("2021-02-18")) == Decimal("6.12")
    assert wn.last_price(prices, D("2021-02-19")) is None
    assert wn.last_price(prices, None) is None


def test_log_return_is_none_for_a_zero_or_negative_price():
    assert wn.log_return(Decimal("4"), Decimal("2")) == pytest.approx(math.log(2))
    assert wn.log_return(Decimal("15.99"), Decimal("-36.98")) is None
    assert wn.log_return(None, Decimal("2")) is None


def test_same_allows_sql_rounding_but_not_a_real_difference():
    assert wn.same(Decimal("-18.9542"), -18.95424836)
    assert not wn.same(252, 253)
    assert wn.same(None, None) and not wn.same(None, 0)
    assert wn.same(True, True) and not wn.same(True, False)


# ---- the whole row ---------------------------------------------------------------------------


def calendar_row(week: date, *, storage_lag=7, cftc_lag=10, price_close=None) -> dict:
    return {
        "week_ending": week,
        "week_start": week - timedelta(days=6),
        "gas_season": "withdrawal",
        "price_close_date": price_close or week,
        "known_storage_week": week - timedelta(days=storage_lag),
        "known_cftc_report": week - timedelta(days=cftc_lag),
        "known_weather_through": week - timedelta(days=2),
    }


@pytest.fixture
def silver():
    """Six years of made-up weekly data ending 2021-02-26, simple enough to check by hand."""
    weeks = fridays(D("2015-01-02"), D("2021-02-26"))
    all_days = days(D("2014-12-20"), D("2021-02-26"))
    hh = {d: Decimal("3.00") for d in all_days if d.weekday() < 5}
    wti = {d: Decimal("50.00") for d in all_days if d.weekday() < 5}
    storage = {w: (w + timedelta(days=6), Decimal(2000)) for w in weeks}
    tuesdays = [w - timedelta(days=3) for w in weeks]
    return {
        "calendar": [calendar_row(w) for w in weeks],
        "hh": hh,
        "wti": wti,
        "storage": storage,
        "hdd": dict.fromkeys(all_days, 20),
        "cdd": dict.fromkeys(all_days, 0),
        "cftc": {
            "natural_gas": {t: (t + timedelta(days=3), 1000, 300, 100) for t in tuesdays},
            "wti_crude": {t: (t + timedelta(days=3), 2000, 500, 100) for t in tuesdays},
        },
    }


def test_storage_columns_describe_the_report_public_at_the_close_not_the_week_itself(silver):
    known = WEEK - timedelta(days=7)  # 2021-02-12, released Thu 2021-02-18
    silver["storage"][known] = (known + timedelta(days=6), Decimal(1763))
    silver["storage"][WEEK] = (WEEK + timedelta(days=6), Decimal(1))  # not public yet
    for w in wn.YEARS_BACK_WEEKS:  # the same week in earlier years fell by 100
        past = known - timedelta(weeks=w)
        silver["storage"][past] = (past + timedelta(days=6), Decimal(1900))
    row = wn.expected_rows(**silver)[WEEK]
    assert row["storage_week"] == known
    assert row["storage_new_report"] is True
    assert row["storage_bcf"] == 1763
    assert row["storage_change_bcf"] == -237
    assert row["storage_change_5yr_avg_bcf"] == Decimal("-100.0")
    assert row["storage_surprise_bcf"] == Decimal("-137.0")
    assert row["storage_vs_5yr_avg_bcf"] == Decimal("-137.0")


def test_weather_is_summed_over_the_storage_week_and_over_the_last_public_seven_days(silver):
    for d in days(D("2021-02-06"), D("2021-02-12")):  # the storage week: 10 colder each day
        silver["hdd"][d] = 30
    row = wn.expected_rows(**silver)[WEEK]
    assert row["storage_week_hdd"] == 210
    assert row["storage_week_hdd_5yr_avg"] == Decimal("140.0")
    assert row["storage_week_hdd_anomaly"] == Decimal("70.0")
    # public at the close: Thu 02-11 .. Wed 02-17, two of them inside the cold storage week
    assert row["weather_through"] == D("2021-02-17")
    assert row["hdd_7d"] == 160
    assert row["hdd_7d_anomaly"] == Decimal("20.0")


def test_price_change_is_friday_close_to_friday_close_and_range_is_inside_the_week(silver):
    silver["hh"][D("2021-02-12")] = Decimal("6.12")
    silver["hh"][D("2021-02-17")] = Decimal("23.86")
    silver["hh"][WEEK] = Decimal("4.96")
    row = wn.expected_rows(**silver)[WEEK]
    assert row["hh_change"] == Decimal("-1.16")
    assert float(row["hh_pct_change"]) == pytest.approx(-18.9542, abs=1e-4)
    assert row["hh_log_return"] == pytest.approx(math.log(4.96 / 6.12))
    assert row["hh_week_high"] == Decimal("23.86")
    assert row["hh_week_low"] == Decimal("3.00")


def test_positions_are_the_report_before_and_the_window_return_uses_report_days(silver):
    known, prev = D("2021-02-09"), D("2021-02-02")
    silver["cftc"]["natural_gas"][known] = (D("2021-02-12"), 1000, 400, 150)
    silver["hh"][known] = Decimal("3.30")
    row = wn.expected_rows(**silver)[WEEK]
    assert row["cftc_report_date"] == known
    assert row["cftc_prev_report_date"] == prev
    assert row["cftc_new_report"] is True
    assert row["ng_mm_net"] == 250
    assert row["ng_mm_net_change"] == 50
    assert row["ng_mm_net_pct_oi"] == pytest.approx(25.0)
    assert row["hh_log_return_cftc_window"] == pytest.approx(math.log(3.30 / 3.00))
    # this week's own Tuesday report (released after Friday's close) is not used
    silver["cftc"]["natural_gas"][D("2021-02-16")] = (WEEK, 1000, 999, 0)
    assert wn.expected_rows(**silver)[WEEK]["ng_mm_net"] == 250


def test_week_without_a_new_report_says_so(silver):
    for c in silver["calendar"]:
        if c["week_ending"] == WEEK:  # shutdown: newest public report is three weeks old
            c["known_cftc_report"] = WEEK - timedelta(days=24)
    row = wn.expected_rows(**silver)[WEEK]
    assert row["cftc_report_date"] == D("2021-01-26")
    assert row["cftc_new_report"] is False


def test_negative_oil_price_leaves_the_change_columns_empty(silver):
    silver["wti"][WEEK] = Decimal("-36.98")
    row = wn.expected_rows(**silver)[WEEK]
    assert row["wti_price"] == Decimal("-36.98")
    assert row["wti_change"] is None
    assert row["wti_pct_change"] is None
    assert row["wti_log_return"] is None
    after = wn.expected_rows(**silver)[WEEK + timedelta(days=7)]
    assert after["wti_log_return"] is None


def test_unfinished_week_is_left_out(silver):
    last = D("2021-02-26")
    for d in days(D("2021-02-24"), last):  # prices only loaded through Tuesday
        silver["hh"].pop(d, None)
    for c in silver["calendar"]:
        if c["week_ending"] == last:
            c["price_close_date"] = D("2021-02-23")
    rows = wn.expected_rows(**silver)
    assert last not in rows
    assert WEEK in rows


def test_holiday_friday_week_is_kept_once_later_prices_are_loaded(silver):
    del silver["hh"][WEEK]  # market closed on the Friday
    for c in silver["calendar"]:
        if c["week_ending"] == WEEK:
            c["price_close_date"] = D("2021-02-18")
    silver["hh"][D("2021-02-18")] = Decimal("3.50")
    row = wn.expected_rows(**silver)[WEEK]
    assert row["hh_price"] == Decimal("3.50")
    assert row["price_close_date"] == D("2021-02-18")


def test_compare_reports_a_changed_value_and_a_missing_week(silver):
    expected = wn.expected_rows(**silver)
    actual = {w: dict(r) for w, r in expected.items()}
    assert wn.compare(expected, actual) == []
    actual[WEEK]["storage_week_hdd"] += 1
    del actual[D("2021-02-12")]
    diffs = wn.compare(expected, actual)
    assert (WEEK, "storage_week_hdd", 140, 141) in diffs
    assert (D("2021-02-12"), "week_ending", True, False) in diffs
    assert len(diffs) == 2


# ---- the SQL files and the Python column list stay in step -----------------------------------


def test_table_definition_build_sql_and_checks_list_the_same_columns():
    ddl = (ROOT / "gold" / "tables" / "weekly_natgas.sql").read_text()
    body = ddl.split("CREATE TABLE IF NOT EXISTS gold.weekly_natgas (")[1].split("CONSTRAINT")[0]
    ddl_cols = [line.split()[0] for line in body.strip().splitlines()]
    assert ddl_cols == [*wn.COLUMNS, "updated_at"]

    build = (ROOT / "gold" / "jobs" / "weekly_natgas_build.sql").read_text()
    insert_list = build.split("INSERT INTO gold.weekly_natgas (")[1].split(")")[0]
    assert tuple(re.findall(r"[a-z0-9_]+", insert_list)) == wn.COLUMNS
    updated = re.findall(r"^    ([a-z0-9_]+) = excluded\.\1,$", build, flags=re.MULTILINE)
    assert updated == list(wn.COLUMNS[1:])

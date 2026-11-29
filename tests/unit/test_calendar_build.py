import importlib.util
import sys
from datetime import date, timedelta
from pathlib import Path

import pytest

_spec = importlib.util.spec_from_file_location(
    "calendar_build", Path(__file__).parents[2] / "silver" / "jobs" / "calendar_build.py"
)
cal = importlib.util.module_from_spec(_spec)
sys.modules["calendar_build"] = cal
_spec.loader.exec_module(cal)

D = date.fromisoformat
COL = {name: i for i, name in enumerate(cal.COLUMNS)}


def normal_storage(weeks):
    return [(w, w + timedelta(days=6), "weekly_schedule") for w in weeks]


def normal_cftc(weeks):
    return [(w - timedelta(days=3), w, "weekly_schedule") for w in weeks]


def row_for(rows, week):
    return next(r for r in rows if r[0] == week)


@pytest.mark.parametrize(
    "day, expected",
    [("2021-02-13", "2021-02-19"), ("2021-02-19", "2021-02-19"), ("2021-02-16", "2021-02-19")],
)
def test_week_ending_is_the_friday_of_a_saturday_to_friday_week(day, expected):
    assert cal.week_ending_for(D(day)) == D(expected)


def test_fridays_are_contiguous_and_start_on_first_storage_week():
    weeks = cal.fridays(cal.FIRST_WEEK, D("2026-11-29"))
    assert weeks[0] == D("2010-01-01")
    assert weeks[-1] == D("2026-12-04")
    assert all(b - a == timedelta(days=7) for a, b in zip(weeks, weeks[1:], strict=False))


@pytest.mark.parametrize(
    "today, expected",
    [
        ("2026-11-29", "2026-11-27"),  # Sunday -> the Friday just gone
        ("2026-11-28", "2026-11-27"),  # Saturday
        ("2026-11-27", "2026-11-20"),  # Friday: this week's close may not be past yet
        ("2026-12-03", "2026-11-27"),  # Thursday
    ],
)
def test_last_finished_week_is_the_latest_friday_before_today(today, expected):
    assert cal.last_finished_week(D(today)) == D(expected)


def test_known_weather_never_in_the_future_for_finished_weeks():
    today = D("2026-11-29")
    weeks = cal.fridays(cal.FIRST_WEEK, cal.last_finished_week(today))
    rows, _ = cal.build_rows(weeks, [], [], [])
    assert rows[-1][0] == D("2026-11-27")
    assert all(r[COL["known_weather_through"]] < today for r in rows)


def test_normal_week_knows_previous_storage_week_and_previous_tuesday_report():
    weeks = cal.fridays(D("2021-01-01"), D("2021-03-31"))
    rows, issues = cal.build_rows(weeks, normal_storage(weeks), normal_cftc(weeks), [])
    r = row_for(rows, D("2021-02-19"))
    assert r[COL["storage_release_date"]] == D("2021-02-25")
    assert r[COL["cftc_report_date"]] == D("2021-02-16")
    # storage for week 02-12 came out Thu 02-18 10:30 AM -> public at Friday's close
    assert r[COL["known_storage_week"]] == D("2021-02-12")
    # the 02-16 report comes out Fri 02-19 3:30 PM, after the close -> still the 02-09 one
    assert r[COL["known_cftc_report"]] == D("2021-02-09")
    assert r[COL["known_weather_through"]] == D("2021-02-17")
    assert r[COL["weather_release_date_est"]] == D("2021-02-21")
    assert r[COL["gas_season"]] == "withdrawal"
    assert issues["known_storage_not_previous_week"] == 0  # first week: nothing known yet
    assert issues["known_cftc_not_previous_tuesday"] == 0


def test_storage_released_late_is_not_known_early():
    weeks = cal.fridays(D("2025-12-01"), D("2026-01-15"))
    storage = normal_storage(weeks)
    late = D("2025-12-19")  # EIA published this week on Monday 2025-12-29
    storage = [(w, D("2025-12-29") if w == late else r, b) for w, r, b in storage]
    rows, _ = cal.build_rows(weeks, storage, normal_cftc(weeks), [])
    assert row_for(rows, D("2025-12-26"))[COL["known_storage_week"]] == D("2025-12-12")
    assert row_for(rows, D("2026-01-02"))[COL["known_storage_week"]] == D("2025-12-26")


def test_shutdown_catch_up_cftc_reports():
    weeks = cal.fridays(D("2013-09-20"), D("2013-11-15"))
    cftc = normal_cftc(weeks)
    delayed = {D("2013-10-01"): D("2013-10-25"), D("2013-10-08"): D("2013-11-01")}
    cftc = [(rep, delayed.get(rep, rel), b) for rep, rel, b in cftc]
    cftc = [(rep, rel, b) for rep, rel, b in cftc if rep < D("2013-10-15")]
    rows, _ = cal.build_rows(weeks, normal_storage(weeks), cftc, [])
    # during the shutdown nothing new came out: still the 2013-09-24 report
    assert row_for(rows, D("2013-10-25"))[COL["known_cftc_report"]] == D("2013-09-24")
    assert row_for(rows, D("2013-11-01"))[COL["known_cftc_report"]] == D("2013-10-01")
    assert row_for(rows, D("2013-11-08"))[COL["known_cftc_report"]] == D("2013-10-08")


def test_holiday_monday_report_stays_in_its_week_and_price_close_is_last_trading_day():
    weeks = [D("2021-01-01"), D("2021-01-08")]
    cftc = [(D("2020-12-28"), D("2021-01-04"), "weekly_schedule")]  # Monday report
    prices = [D("2020-12-28"), D("2020-12-30"), D("2020-12-31")]  # Fri 01-01 is a holiday
    rows, issues = cal.build_rows(weeks, normal_storage(weeks), cftc, prices)
    r = row_for(rows, D("2021-01-01"))
    assert r[COL["cftc_report_date"]] == D("2020-12-28")
    assert r[COL["price_close_date"]] == D("2020-12-31")
    assert row_for(rows, D("2021-01-08"))[COL["known_cftc_report"]] == D("2020-12-28")
    assert issues["week_without_price_day"] == 1


def test_missing_source_weeks_are_null_not_invented():
    weeks = cal.fridays(D("2026-11-06"), D("2026-11-27"))
    rows, issues = cal.build_rows(weeks, normal_storage(weeks[:2]), normal_cftc(weeks[:3]), [])
    last = rows[-1]
    assert last[COL["storage_release_date"]] is None
    assert last[COL["cftc_report_date"]] is None
    assert issues["week_without_storage"] == 2
    assert issues["week_without_cftc_report"] == 1


def test_release_not_after_as_of_is_critical():
    weeks = [D("2021-02-19")]
    with pytest.raises(cal.CriticalError):
        cal.build_rows(weeks, [(weeks[0], weeks[0], "weekly_schedule")], [], [])


def test_two_cftc_reports_in_one_week_is_critical():
    cftc = [(D("2021-02-15"), D("2021-02-19"), "x"), (D("2021-02-16"), D("2021-02-19"), "x")]
    with pytest.raises(cal.CriticalError):
        cal.build_rows([D("2021-02-19")], [], cftc, [])

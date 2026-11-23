import importlib.util
import sys
from collections import Counter
from datetime import date
from pathlib import Path

import pytest

_spec = importlib.util.spec_from_file_location(
    "cftc_clean", Path(__file__).parents[2] / "silver" / "jobs" / "cftc_clean.py"
)
clean = importlib.util.module_from_spec(_spec)
sys.modules["cftc_clean"] = clean
_spec.loader.exec_module(clean)


def make_record(**overrides) -> dict:
    rec = {field: "10" for field in (*clean.REQUIRED.values(), *clean.OPTIONAL.values())}
    rec.update(
        id="261117023651F",
        cftc_contract_market_code="023651",
        market_and_exchange_names="NAT GAS NYME - NEW YORK MERCANTILE EXCHANGE",
        report_date_as_yyyy_mm_dd="2026-11-17T00:00:00.000",
        futonly_or_combined="FutOnly",
        m_money_positions_long_all="180973",
        m_money_positions_short_all="392518",
    )
    rec.update(overrides)
    return rec


def as_dict(row: tuple) -> dict:
    return dict(zip(clean.SILVER_COLUMNS, row, strict=True))


def test_record_is_typed_and_labelled():
    issues = Counter()
    row = as_dict(clean.clean_record(make_record(), issues))
    assert row["report_date"] == date(2026, 11, 17)
    assert row["release_date_est"] == date(2026, 11, 20)
    assert row["release_date_basis"] == "weekly_schedule"
    assert (row["contract_code"], row["commodity"]) == ("023651", "natural_gas")
    assert (row["mm_long"], row["mm_short"]) == (180973, 392518)
    assert row["bronze_id"] == "261117023651F"
    assert issues == Counter({"release_basis:weekly_schedule": 1})


@pytest.mark.parametrize(
    "report, release",
    [
        (date(2026, 11, 17), date(2026, 11, 20)),  # Tuesday -> + 3 days
        (date(2023, 7, 3), date(2023, 7, 7)),  # Monday (July 4 week) -> same week's Friday
        (date(2007, 1, 3), date(2007, 1, 5)),  # Wednesday -> same week's Friday
    ],
)
def test_release_date_is_the_friday_of_the_report_week(report, release):
    assert clean.release_date(report) == release


@pytest.mark.parametrize(
    "raw, expected",
    [("0", 0), (" 42 ", 42), ("-7028", -7028), (None, None), ("", None), ("1.5", None)]
    + [("1,000", None), ("N/A", None)],
)
def test_only_whole_numbers_become_integers(raw, expected):
    assert clean.to_int(raw) == expected


def test_missing_change_fields_become_null_and_are_counted():
    rec = make_record()
    del rec["change_in_m_money_long_all"]
    issues = Counter()
    row = as_dict(clean.clean_record(rec, issues))
    assert row["chg_mm_long"] is None
    assert issues["null:chg_mm_long"] == 1


def test_spaces_are_trimmed_and_counted():
    issues = Counter()
    row = as_dict(clean.clean_record(make_record(cftc_contract_market_code="023651 "), issues))
    assert row["contract_code"] == "023651"
    assert issues["trimmed:cftc_contract_market_code"] == 1


def test_non_tuesday_report_is_kept_and_counted():
    issues = Counter()
    row = as_dict(
        clean.clean_record(make_record(report_date_as_yyyy_mm_dd="2023-07-03T00:00:00.000"), issues)
    )
    assert row["report_date"] == date(2023, 7, 3)
    assert issues["report_date_not_tuesday"] == 1


@pytest.mark.parametrize(
    "overrides",
    [
        {"cftc_contract_market_code": "999999"},  # a contract we do not load
        {"futonly_or_combined": "Combined"},  # wrong dataset
        {"report_date_as_yyyy_mm_dd": "17/11/2026"},  # not a date
        {"report_date_as_yyyy_mm_dd": None},
        {"open_interest_all": "N/A"},  # position not a number
        {"m_money_positions_long_all": None},  # position missing
    ],
)
def test_bad_key_fields_are_critical(overrides):
    with pytest.raises(clean.CriticalError):
        clean.clean_record(make_record(**overrides), Counter())


def test_two_records_for_the_same_contract_and_date_are_critical():
    with pytest.raises(clean.CriticalError, match="duplicate"):
        clean.build_rows([make_record(), make_record(id="other")])


def test_rows_come_out_sorted_by_date_then_contract():
    wti = make_record(id="w", cftc_contract_market_code="067651")
    older = make_record(id="o", report_date_as_yyyy_mm_dd="2026-11-10T00:00:00.000")
    rows, _ = clean.build_rows([wti, make_record(), older])
    assert [(r[0].day, r[3]) for r in rows] == [(10, "023651"), (17, "023651"), (17, "067651")]


OVERRIDE_HEADER = "report_date,release_date,basis,source_url,note"


def test_late_report_uses_the_date_cftc_rescheduled_it_to():
    overrides = clean.parse_overrides(
        [OVERRIDE_HEADER, "2025-09-30,2025-11-19,cftc_notice,https://example.test/notice,shutdown"]
    )
    late = make_record(id="late", report_date_as_yyyy_mm_dd="2025-09-30T00:00:00.000")
    rows, issues = clean.build_rows([late, make_record()], overrides)
    by_date = {r[0]: as_dict(r) for r in rows}
    assert by_date[date(2025, 9, 30)]["release_date_est"] == date(2025, 11, 19)  # not Oct 3
    assert by_date[date(2025, 9, 30)]["release_date_basis"] == "cftc_notice"
    assert by_date[date(2026, 11, 17)]["release_date_basis"] == "weekly_schedule"
    assert issues["release_basis:cftc_notice"] == 1


def test_override_for_a_report_that_is_not_in_the_data_is_critical():
    overrides = clean.parse_overrides(
        [OVERRIDE_HEADER, "2025-09-29,2025-11-19,cftc_notice,https://example.test/notice,typo"]
    )
    with pytest.raises(clean.CriticalError, match="not in the data"):
        clean.build_rows([make_record()], overrides)


@pytest.mark.parametrize(
    "line",
    [
        "2025-09-30,2025-09-30,cftc_notice,https://example.test/n,x",  # release not after report
        "2025-09-30,2025-11-19,guess,https://example.test/n,x",  # unknown basis
        "2025-09-30,2025-11-19,cftc_notice,,x",  # no source
        "30/09/2025,2025-11-19,cftc_notice,https://example.test/n,x",  # bad date
    ],
)
def test_malformed_override_rows_are_critical(line):
    with pytest.raises(clean.CriticalError):
        clean.parse_overrides([OVERRIDE_HEADER, line])


def test_duplicate_override_is_critical():
    line = "2025-09-30,2025-11-19,cftc_notice,https://example.test/n,x"
    with pytest.raises(clean.CriticalError, match="twice"):
        clean.parse_overrides([OVERRIDE_HEADER, line, line])


def test_override_file_in_the_repo_is_valid_and_never_early():
    overrides = clean.load_overrides()
    assert len(overrides) == 37
    assert {basis for _, basis in overrides.values()} == set(clean.OVERRIDE_BASES)
    # every override moves the date later than (or equal to) the normal Friday rule
    assert all(release >= clean.release_date(report) for report, (release, _) in overrides.items())

import importlib.util
import sys
from pathlib import Path

import pytest

_spec = importlib.util.spec_from_file_location(
    "noaa_ingest", Path(__file__).parents[2] / "bronze" / "jobs" / "noaa_ingest.py"
)
noaa = importlib.util.module_from_spec(_spec)
sys.modules["noaa_ingest"] = noaa
_spec.loader.exec_module(noaa)

SAMPLE = (
    b"Product: Daily Heating Degree Days\n"
    b"Regions: CPC::Regions::StatesCONUS\n"
    b"Weights: Population\n"
    b"Region|20210215|20210216\n"
    b"PA|40|38\n"
    b"TX|45| M \n"
)


def test_lines_are_kept_verbatim():
    lines = noaa.split_lines(SAMPLE)
    assert len(lines) == 6
    assert lines[0] == "Product: Daily Heating Degree Days"
    assert lines[-1] == "TX|45| M "  # odd values and spaces untouched


def test_records_number_every_line_from_one():
    records = noaa.to_records("url", "2021/StatesCONUS.Heating.txt", "abc", ["a", "", "b"])
    assert [(r[3], r[4]) for r in records] == [(1, "a"), (2, ""), (3, "b")]


def test_no_trailing_newline_keeps_last_line():
    assert noaa.split_lines(b"a\nb") == ["a", "b"]


def test_empty_file_is_critical():
    with pytest.raises(noaa.CriticalError):
        noaa.split_lines(b"  \n")


def test_non_utf8_file_is_critical():
    with pytest.raises(noaa.CriticalError):
        noaa.split_lines(b"\xff\xfe\x00bad")


def test_gas_weighted_heating_is_downloaded():
    assert ("UtilityGas", "Heating") in noaa.FILES

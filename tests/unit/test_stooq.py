import datetime as dt
import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[2]


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


ingest = _load("stooq_ingest", ROOT / "bronze" / "jobs" / "stooq_ingest.py")
clean = _load("stooq_clean", ROOT / "silver" / "jobs" / "stooq_clean.py")

HEADER = ("f.csv", "sha", 1, "date,open,high,low,close")


def line(no: int, text: str):
    return ("f.csv", "sha", no, text)


def test_parse_lines_types_rows_and_skips_header():
    rows = clean.parse_lines([HEADER, line(2, "2026-04-30,2.649,2.794,2.592,2.767")])
    assert rows == [(dt.date(2026, 4, 30), 2.649, 2.794, 2.592, 2.767, "f.csv", "sha")]


@pytest.mark.parametrize(
    "text, message",
    [
        ("2026-04-30,2.6,2.7,2.5", "5 fields"),
        ("30 Apr 2026,2.6,2.7,2.5,2.6", "YYYY-MM-DD"),
        ("2026-04-30,2.6,x,2.5,2.6", "not a number"),
        ("2026-04-30,2.6,2.7,2.5,0", "not positive"),
        ("2026-04-30,2.6,2.7,2.5,", "no close"),
        ("2026-04-30,2.6,2.4,2.5,2.6", "below low"),
    ],
)
def test_parse_lines_stops_on_bad_line(text, message):
    with pytest.raises(clean.CriticalError, match=message):
        clean.parse_lines([HEADER, line(2, text)])


def test_parse_lines_stops_on_duplicate_date():
    with pytest.raises(clean.CriticalError, match="already on"):
        clean.parse_lines(
            [HEADER, line(2, "2026-04-30,2.6,2.7,2.5,2.6"), line(3, "2026-04-30,2.6,2.7,2.5,2.6")]
        )


def test_read_file_checks_header(tmp_path):
    good = tmp_path / "good.csv"
    good.write_text("date,open,high,low,close\n2026-04-30,2.6,2.7,2.5,2.6\n")
    sha, lines = ingest.read_file(good)
    assert len(sha) == 64 and lines[1] == "2026-04-30,2.6,2.7,2.5,2.6"
    bad = tmp_path / "bad.csv"
    bad.write_text("Date;Open;High\n")
    with pytest.raises(ingest.CriticalError, match="header"):
        ingest.read_file(bad)
    empty = tmp_path / "empty.csv"
    empty.write_text("")
    with pytest.raises(ingest.CriticalError, match="empty"):
        ingest.read_file(empty)

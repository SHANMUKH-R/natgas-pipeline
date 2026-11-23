import importlib.util
import sys
from pathlib import Path

import pytest
import requests

_spec = importlib.util.spec_from_file_location(
    "eia_ingest", Path(__file__).parents[2] / "bronze" / "jobs" / "eia_ingest.py"
)
eia = importlib.util.module_from_spec(_spec)
sys.modules["eia_ingest"] = eia
_spec.loader.exec_module(eia)

KEY = "k3y-used-only-in-tests"
COLUMNS = ["period", "area_name", "series", "value", "units"]
RECORD = {
    "period": "2026-11-17",
    "area-name": "NA",
    "series": "RNGWHHD",
    "value": "3.1",
    "units": "$/MMBTU",
}


class FakeResponse:
    def __init__(self, body, url):
        self._body, self.url = body, url
        self.content = f'{{"echo": "{KEY}"}}'.encode()

    def raise_for_status(self):
        pass

    def json(self):
        return self._body


class FakeSession:
    """Serves `total` records of one series in pages, like the EIA API."""

    def __init__(self, total, reported_total=None):
        self.total, self.calls = total, []
        self.reported_total = total if reported_total is None else reported_total

    def get(self, url, params, timeout):
        self.calls.append(params)
        start, size = params["offset"], params["length"]
        data = [
            {"period": f"p{i:05d}", "series": params["facets[series][]"]}
            for i in range(start, min(start + size, self.total))
        ]
        body = {"response": {"total": str(self.reported_total), "data": data}}
        return FakeResponse(body, f"{url}?api_key={params['api_key']}")


class FailingSession:
    def get(self, url, params, timeout):
        raise requests.ConnectionError(f"could not reach {url}?api_key={params['api_key']}")


def test_bronze_table_columns_are_read_from_the_definition_file():
    columns = eia.published_columns(eia.DDL_FILE.read_text())
    assert len(columns) == len(set(columns))
    assert {"period", "series", "value", "units", "area_name"} <= set(columns)
    assert not set(eia.LINEAGE_COLUMNS) & set(columns)


def test_row_keeps_values_as_text_and_maps_hyphenated_names():
    row = eia.to_row(RECORD, "natural-gas/pri/fut", "https://example.test/page", COLUMNS)
    assert row[:2] == ("natural-gas/pri/fut", "https://example.test/page")
    assert row[2] == eia.record_sha(RECORD)
    assert row[3:] == ("2026-11-17", "NA", "RNGWHHD", "3.1", "$/MMBTU")


def test_row_writes_numbers_as_text_and_null_as_none():
    row = eia.to_row({**RECORD, "value": 3.1, "area-name": None}, "r", "u", COLUMNS)
    assert row[3:] == ("2026-11-17", None, "RNGWHHD", "3.1", "$/MMBTU")


def test_absent_field_is_none():
    record = {k: v for k, v in RECORD.items() if k != "units"}
    assert eia.to_row(record, "r", "u", COLUMNS)[-1] is None


def test_unknown_field_stops_the_job():
    with pytest.raises(eia.CriticalError, match="no column for"):
        eia.to_row({**RECORD, "new-field": "x"}, "r", "u", COLUMNS)


def test_record_hash_ignores_key_order_and_sees_revisions():
    assert eia.record_sha(RECORD) == eia.record_sha(dict(reversed(RECORD.items())))
    assert eia.record_sha(RECORD) != eia.record_sha({**RECORD, "value": "3.11"})


def test_stored_url_and_saved_page_never_contain_the_key():
    session = FakeSession(3)
    url, content, data, total = eia.get_page(
        session, KEY, "natural-gas/pri/fut", eia.page_params("RNGWHHD", "daily", 0)
    )
    assert session.calls[0]["api_key"] == KEY
    assert KEY not in url and "api_key" not in url
    assert url.startswith("https://api.eia.gov/v2/natural-gas/pri/fut/data/?")
    assert KEY.encode() not in content
    assert (len(data), total) == (3, 3)


def test_failed_request_message_masks_the_key():
    with pytest.raises(eia.CriticalError) as err:
        eia.get_page(FailingSession(), KEY, "natural-gas/pri/fut", {})
    assert KEY not in str(err.value) and eia.MASK in str(err.value)


@pytest.mark.parametrize("body", [[], {}, {"response": {"data": []}}, {"response": {"total": 1}}])
def test_page_without_data_and_total_stops_the_job(body):
    class Session:
        def get(self, url, params, timeout):
            return FakeResponse(body, url)

    with pytest.raises(eia.CriticalError):
        eia.get_page(Session(), KEY, "natural-gas/pri/fut", {})


@pytest.mark.parametrize("total, pages", [(0, 1), (3, 1), (5000, 2), (5001, 2), (12000, 3)])
def test_fetch_pages_until_a_short_page(total, pages):
    session = FakeSession(total)
    fetched, reported = eia.fetch_series(session, KEY, "RNGWHHD", save_dir=None)
    assert (len(fetched), reported, len(session.calls)) == (total, total, pages)
    assert [c["offset"] for c in session.calls] == [i * eia.PAGE_SIZE for i in range(pages)]
    assert all(c["facets[series][]"] == "RNGWHHD" for c in session.calls)


def test_fetch_saves_each_page_with_the_key_masked(tmp_path):
    eia.fetch_series(FakeSession(2), KEY, "RWTC", save_dir=tmp_path)
    saved = sorted(tmp_path.iterdir())
    assert [p.name for p in saved] == ["RWTC_offset_000000.json"]
    assert KEY.encode() not in saved[0].read_bytes()


def test_extract_must_match_the_api_total():
    records = [{"period": "2026-11-17", "series": "RNGWHHD"}]
    eia.check_records("RNGWHHD", records, 1)
    with pytest.raises(eia.CriticalError, match="API total is 2"):
        eia.check_records("RNGWHHD", records, 2)


def test_series_with_no_records_stops_the_job():
    with pytest.raises(eia.CriticalError, match="0 records"):
        eia.check_records("RNGWHHD", [], 0)


@pytest.mark.parametrize(
    "records, message",
    [
        ([{"series": "RNGWHHD"}], "no period"),
        ([{"period": "2026-11-17", "series": "RWTC"}], "other series"),
        ([{"period": "2026-11-17", "series": "RNGWHHD"}] * 2, "duplicate periods"),
    ],
)
def test_bad_extract_stops_the_job(records, message):
    with pytest.raises(eia.CriticalError, match=message):
        eia.check_records("RNGWHHD", records, len(records))


def test_missing_key_stops_the_job(monkeypatch, tmp_path):
    monkeypatch.setattr(eia, "REPO_ROOT", tmp_path)
    monkeypatch.delenv("EIA_API_KEY", raising=False)
    with pytest.raises(eia.CriticalError, match="EIA_API_KEY"):
        eia.api_key()

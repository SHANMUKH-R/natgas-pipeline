import importlib.util
import sys
from pathlib import Path

import pytest

_spec = importlib.util.spec_from_file_location(
    "cftc_ingest", Path(__file__).parents[2] / "bronze" / "jobs" / "cftc_ingest.py"
)
cftc = importlib.util.module_from_spec(_spec)
sys.modules["cftc_ingest"] = cftc
_spec.loader.exec_module(cftc)

COLUMNS = ["id", "open_interest_all", "change_in_open_interest_all", "cftc_commodity_code"]
RECORD = {"id": "261117023651F", "open_interest_all": "1630218", "cftc_commodity_code": "023 "}


class FakeResponse:
    def __init__(self, data):
        self._data, self.url, self.content = data, "https://example.test/page", b"[]"

    def raise_for_status(self):
        pass

    def json(self):
        return self._data


class FakeSession:
    """Serves `total` records in pages, like the Socrata API."""

    def __init__(self, total):
        self.total, self.calls = total, []

    def get(self, url, params, timeout):
        self.calls.append(params)
        start, size = params["$offset"], params["$limit"]
        return FakeResponse(
            [{"id": f"r{i:05d}"} for i in range(start, min(start + size, self.total))]
        )


def test_bronze_table_has_every_published_field_once():
    columns = cftc.published_columns(cftc.DDL_FILE.read_text())
    assert len(columns) == 194 == len(set(columns))
    assert columns[0] == "id" and "m_money_positions_long_all" in columns
    assert not set(columns) & set(cftc.LINEAGE_COLUMNS)


def test_values_are_kept_as_published():
    row = cftc.to_row(RECORD, "url", COLUMNS)
    assert row[0] == "url"
    assert row[2:] == ("261117023651F", "1630218", None, "023 ")  # absent -> None, space kept


def test_field_without_a_column_is_critical():
    with pytest.raises(cftc.CriticalError, match="new_field"):
        cftc.to_row({**RECORD, "new_field": "1"}, "url", COLUMNS)


def test_hash_ignores_key_order_but_not_values():
    same = dict(reversed(list(RECORD.items())))
    assert cftc.record_sha(RECORD) == cftc.record_sha(same)
    assert cftc.record_sha(RECORD) != cftc.record_sha({**RECORD, "open_interest_all": "1"})


def test_paging_fetches_every_record_in_id_order():
    session = FakeSession(total=2134)
    fetched = cftc.fetch_all(session, save_dir=None)
    assert len(fetched) == 2134
    assert [c["$offset"] for c in session.calls] == [0, 1000, 2000]
    assert all(c["$order"] == "id" and "023651" in c["$where"] for c in session.calls)


def test_paging_stops_on_an_exact_multiple_of_the_page_size():
    session = FakeSession(total=2000)
    assert len(cftc.fetch_all(session, save_dir=None)) == 2000
    assert [c["$offset"] for c in session.calls] == [0, 1000, 2000]  # last page is empty


def test_count_mismatch_is_critical():
    with pytest.raises(cftc.CriticalError, match="API count"):
        cftc.check_records([{"id": "a"}], expected=2)


def test_duplicate_or_missing_id_is_critical():
    with pytest.raises(cftc.CriticalError, match="duplicate"):
        cftc.check_records([{"id": "a"}, {"id": "a"}], expected=2)
    with pytest.raises(cftc.CriticalError, match="no id"):
        cftc.check_records([{"x": "1"}], expected=1)


def test_non_list_response_is_critical():
    class Bad(FakeSession):
        def get(self, url, params, timeout):
            return FakeResponse({"error": True, "message": "bad query"})

    with pytest.raises(cftc.CriticalError, match="not a list"):
        cftc.fetch_count(Bad(0))

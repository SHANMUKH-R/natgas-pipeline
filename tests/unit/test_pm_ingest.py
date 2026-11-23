import importlib.util
import sys
from collections import Counter
from pathlib import Path

import pytest

JOBS = Path(__file__).parents[2] / "bronze" / "jobs"


def _load(name):
    spec = importlib.util.spec_from_file_location(name, JOBS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


kalshi = _load("kalshi_ingest")
poly = _load("polymarket_ingest")


def test_response_sha_ignores_key_order():
    assert kalshi.response_sha({"a": 1, "b": [2]}) == kalshi.response_sha({"b": [2], "a": 1})
    assert kalshi.response_sha({"a": 1}) != kalshi.response_sha({"a": 2})


def test_require_stops_when_field_missing():
    assert kalshi.require({"events": []}, "events", "u") == []
    with pytest.raises(kalshi.CriticalError):
        kalshi.require({"event": []}, "events", "u")
    with pytest.raises(poly.CriticalError):
        poly.require(["not", "a", "dict"], "history", "u")


def test_candle_url_live_vs_historical_and_end_capped_at_now():
    opened, closed = "2026-06-01T00:00:00Z", "2026-06-30T21:00:00Z"
    live = kalshi.candle_url("T1", False, opened, closed, now=10**10)
    settled = kalshi.candle_url("T1", True, opened, closed, now=10**10)
    assert "/series/KXNATGASMON/markets/T1/candlesticks" in live
    assert "/historical/markets/T1/candlesticks" in settled
    assert f"end_ts={kalshi.to_unix(closed) + kalshi.DAY_SECONDS}" in live  # settlement day
    still_open = kalshi.candle_url("T1", False, opened, closed, now=kalshi.to_unix(opened) + 60)
    assert f"end_ts={kalshi.to_unix(opened) + 60}" in still_open


def test_gas_events_keeps_only_natural_gas():
    page = [{"id": 1, "title": "Natural Gas (NG) Up or Down on May 8?"}, {"id": 2, "title": "Oil"}]
    assert list(poly.gas_events(page)) == ["1"]


def test_yes_token_parses_text_list():
    assert poly.yes_token({"clobTokenIds": '["111", "222"]'}) == "111"
    assert poly.yes_token({"clobTokenIds": None}) is None
    with pytest.raises(poly.CriticalError):
        poly.yes_token({"id": 9, "clobTokenIds": "111,222"})


class FakeCollection:
    def __init__(self, stored):
        self.stored = stored

    def aggregate(self, pipeline):
        return [{"_id": {"endpoint": e, "key": k}, "sha": s} for (e, k), s in self.stored.items()]


def test_new_versions_skips_unchanged_and_keeps_changed():
    old = poly.envelope("prices-history", "tok", "u", 200, {"history": [1]})
    changed = poly.envelope("prices-history", "tok", "u", 200, {"history": [1, 2]})
    brand_new = poly.envelope("prices-history", "tok2", "u2", 200, {"history": []})
    coll = FakeCollection({("prices-history", "tok"): old["response_sha256"]})
    assert poly.new_versions(coll, [old]) == []
    assert poly.new_versions(coll, [changed, brand_new]) == [changed, brand_new]


class FakeSession:
    """Two search pages of natural gas events, then a page with nothing new."""

    def __init__(self):
        self.pages = {
            1: {
                "events": [
                    {
                        "id": 1,
                        "title": "Natural Gas A",
                        "markets": [{"id": 10, "clobTokenIds": '["t10"]'}],
                    }
                ]
            },
            2: {
                "events": [
                    {
                        "id": 2,
                        "title": "Natural Gas B",
                        "markets": [{"id": 20, "clobTokenIds": None}],
                    }
                ]
            },
            3: {"events": [{"id": 1, "title": "Natural Gas A", "markets": []}]},
        }

    def get(self, url, timeout):
        class R:
            status_code = 200

            def __init__(self, body):
                self.body = body

            def raise_for_status(self):
                pass

            def json(self):
                return self.body

        if "public-search" in url:
            return R(self.pages[int(url.rsplit("page=", 1)[1])])
        return R({"history": []})


def test_polymarket_fetch_stops_paging_and_counts_issues(tmp_path, monkeypatch):
    monkeypatch.setattr(poly, "DATA_DIR", tmp_path)
    monkeypatch.setattr(poly, "PAUSE_SECONDS", 0)
    issues = Counter()
    docs = poly.fetch(FakeSession(), None, issues)
    assert len(docs[poly.SEARCH]) == 3  # page 3 adds nothing new, so paging stops there
    assert len(docs[poly.PRICES]) == 1
    assert issues == {"market_without_token": 1, "empty_price_history": 1}

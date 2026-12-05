import datetime as dt
import importlib.util
import sys
from collections import Counter
from pathlib import Path

import pytest

_spec = importlib.util.spec_from_file_location(
    "pm_clean", Path(__file__).parents[2] / "silver" / "jobs" / "pm_clean.py"
)
pm = importlib.util.module_from_spec(_spec)
sys.modules["pm_clean"] = pm
_spec.loader.exec_module(pm)

EVENT = {
    "id": 7,
    "title": "What will Natural Gas (NG) hit Week of November 16 2026?",
    "startDate": "2026-11-13T00:00:00Z",
    "endDate": "2026-11-20T23:00:00Z",
}


def poly_market(**over):
    m = {
        "id": 7025484,
        "question": "Will Natural Gas (NG) hit (HIGH) $3.90 Week of November 16 2026?",
        "outcomes": '["Yes", "No"]',
        "outcomePrices": '["0", "1"]',
        "clobTokenIds": '["t1", "t2"]',
        "volume": "15",
        "closed": True,
        "endDate": "2026-11-20T23:00:00Z",
        "description": "rules",
    }
    m.update(over)
    return m


def test_polymarket_touch_market_parsed_from_question():
    issues = Counter()
    row = pm.polymarket_market(poly_market(), EVENT, issues)
    assert (row["threshold"], row["direction"], row["rule_type"]) == (3.9, "high", "touch")
    assert row["resolved_yes"] is False and row["traded"] is True and row["yes_token_id"] == "t1"
    assert list(row) == list(pm.COLUMNS["pm_market"])  # dict order = table column order


def test_polymarket_up_down_market_has_no_threshold():
    issues = Counter()
    row = pm.polymarket_market(
        poly_market(
            question="Natural Gas (NG) Up or Down on November 20?",
            outcomes='["Up", "Down"]',
            outcomePrices='["1", "0"]',
        ),
        EVENT,
        issues,
    )
    assert (row["threshold"], row["direction"], row["rule_type"], row["resolved_yes"]) == (
        None,
        "up",
        "up_down",
        True,
    )
    assert issues["polymarket_up_down_market"] == 1


def test_polymarket_unparseable_threshold_and_bad_list_are_critical():
    with pytest.raises(pm.CriticalError):
        pm.polymarket_market(poly_market(question="Will gas be expensive?"), EVENT, Counter())
    with pytest.raises(pm.CriticalError):
        pm.polymarket_market(poly_market(clobTokenIds="t1,t2"), EVENT, Counter())


def test_closed_market_without_clean_result_is_null():
    issues = Counter()
    row = pm.polymarket_market(poly_market(outcomePrices='["0.5", "0.5"]'), EVENT, issues)
    assert row["resolved_yes"] is None
    assert issues["polymarket_closed_without_clean_result"] == 1


def test_candle_price_live_historical_and_midpoint():
    assert pm.candle_price({"price": {"close_dollars": "0.7100"}}) == (0.71, "trade_price", None)
    assert pm.candle_price({"price": {"close": "0.42"}}) == (0.42, "trade_price", None)
    mid = pm.candle_price(
        {"price": {"close": None}, "yes_bid": {"close": "0.25"}, "yes_ask": {"close": "0.33"}}
    )
    assert mid[1] == "bid_ask_mid" and mid[0] == pytest.approx(0.29)
    assert mid[2] == pytest.approx(0.08)
    empty = pm.candle_price(
        {"price": {}, "yes_bid": {"close": "0.01"}, "yes_ask": {"close": "0.99"}}
    )
    assert empty == (pytest.approx(0.50), "bid_ask_mid", pytest.approx(0.98))
    assert pm.candle_price({"price": {}}) is None


def test_eastern_date_and_daily_last():
    # 2026-11-21 03:00 UTC is still 2026-11-20 in New York
    ts = int(dt.datetime(2026, 11, 21, 3, tzinfo=dt.UTC).timestamp())
    assert pm.eastern_date(ts) == dt.date(2026, 11, 20)
    day = dt.date(2026, 11, 20)
    assert pm.daily_last([(day, 0.2), (day, 0.4)]) == {day: 0.4}


def test_kalshi_candle_ending_at_midnight_belongs_to_the_previous_day():
    issues = Counter()
    events = [
        {
            "response": {
                "events": [
                    {
                        "event_ticker": "E1",
                        "title": "t",
                        "markets": [
                            {
                                "ticker": "M1",
                                "floor_strike": 3.0,
                                "volume_fp": "1",
                                "status": "active",
                                "open_time": "2026-11-01T00:00:00Z",
                                "close_time": "2026-11-30T22:00:00Z",
                            }
                        ],
                    }
                ]
            }
        }
    ]
    midnight_et = int(dt.datetime(2026, 11, 21, 5, tzinfo=dt.UTC).timestamp())  # 00:00 ET
    candles = [
        {
            "key": "M1",
            "request_url": "u",
            "response": {
                "candlesticks": [{"end_period_ts": midnight_et, "price": {"close_dollars": "0.5"}}]
            },
        }
    ]
    _, _, prices = pm.kalshi_rows(events, [], candles, issues)
    assert prices[0][2] == dt.date(2026, 11, 20)


def test_doc_key_falls_back_for_first_pull_documents():
    assert pm.doc_key({"key": "k", "market": "m", "request_url": "u"}) == "k"
    assert pm.doc_key({"market": "m", "request_url": "u"}) == "m"
    assert pm.doc_key({"request_url": "u"}) == "u"


def test_validate_rejects_duplicates_and_bad_probabilities():
    day = dt.date(2026, 11, 20)
    good = {"pm_event": [], "pm_market": [], "pm_price": [("kalshi", "T", day, 0.5, "trade_price")]}
    pm.validate(good)
    with pytest.raises(pm.CriticalError):
        pm.validate({**good, "pm_price": good["pm_price"] * 2})
    with pytest.raises(pm.CriticalError):
        pm.validate({**good, "pm_price": [("kalshi", "T", day, 1.2, "trade_price")]})


def test_kalshi_rows_uses_historical_and_skips_empty_days():
    issues = Counter()
    events = [
        {
            "response": {
                "events": [
                    {"event_ticker": "E1", "series_ticker": "S", "title": "t", "markets": []}
                ]
            }
        }
    ]
    hist = [
        {
            "fetched_at": 1,
            "response": {
                "markets": [
                    {
                        "event_ticker": "E1",
                        "ticker": "M1",
                        "floor_strike": 3.299,
                        "result": "yes",
                        "volume_fp": "5",
                        "status": "finalized",
                        "open_time": "2026-06-01T00:00:00Z",
                        "close_time": "2026-06-30T21:00:00Z",
                    }
                ]
            },
        }
    ]
    candles = [
        {
            "key": "M1",
            "request_url": "u",
            "response": {
                "candlesticks": [
                    {"end_period_ts": 1781236800, "price": {"close": "0.6"}},
                    {"end_period_ts": 1781323200, "price": {}},
                ]
            },
        }
    ]
    ev, mk, pr = pm.kalshi_rows(events, hist, candles, issues)
    assert len(ev) == 1 and len(mk) == 1 and len(pr) == 1
    assert mk[0][4] == 3.299 and mk[0][9] is True
    assert issues["kalshi_event_markets_from_historical"] == 1
    assert issues["kalshi_day_without_trade_or_quotes"] == 1


def kalshi_market(**over):
    m = {
        "event_ticker": "E1",
        "ticker": "M1",
        "floor_strike": 2.9,
        "result": "yes",
        "volume_fp": "5",
        "status": "finalized",
    }
    return {**m, **over}


def test_kalshi_settlement_value_read_from_market():
    events = [
        {
            "response": {
                "events": [
                    {"event_ticker": "E1", "markets": [kalshi_market(expiration_value="2.9340")]}
                ]
            }
        }
    ]
    _, mk, _ = pm.kalshi_rows(events, [], [], Counter())
    assert mk[0][pm.COLUMNS["pm_market"].index("settlement_value")] == 2.934


def test_kalshi_blank_settlement_value_falls_back_to_historical():
    events = [
        {
            "response": {
                "events": [{"event_ticker": "E1", "markets": [kalshi_market(expiration_value="")]}]
            }
        }
    ]
    hist = [{"fetched_at": 1, "response": {"markets": [kalshi_market(expiration_value="3.012")]}}]
    _, mk, _ = pm.kalshi_rows(events, hist, [], Counter())
    assert mk[0][pm.COLUMNS["pm_market"].index("settlement_value")] == 3.012


def test_open_kalshi_market_has_no_settlement_value():
    events = [
        {
            "response": {
                "events": [
                    {
                        "event_ticker": "E1",
                        "markets": [kalshi_market(result="", status="active", expiration_value="")],
                    }
                ]
            }
        }
    ]
    _, mk, _ = pm.kalshi_rows(events, [], [], Counter())
    assert mk[0][pm.COLUMNS["pm_market"].index("settlement_value")] is None
    assert len(mk[0]) == len(pm.COLUMNS["pm_market"])

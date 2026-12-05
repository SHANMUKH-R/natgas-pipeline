"""SQL-level test of gold/jobs/pm_build_implied_price.sql on a hand-made Kalshi ladder.

Everything lives in pg_temp (this connection's temporary schema), so nothing is written to a
shared schema and nothing needs dropping. Skipped when no database is configured.
"""

import datetime as dt
import os
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[2]
pytestmark = pytest.mark.integration

DAY_ONE = dt.date(2026, 4, 20)  # crosses 0.50 twice on quoted (narrow-spread) midpoints
DAY_TWO = dt.date(2026, 4, 21)  # clean ladder, one crossing between 2.799 and 2.899
DAY_THREE = dt.date(2026, 4, 22)  # DAY_ONE's ladder, but the 0.50-ish points are empty books
LADDERS = {
    DAY_ONE: {1.099: 0.505, 1.199: 0.495, 2.399: 0.505, 2.799: 0.60, 2.899: 0.285},
    DAY_TWO: {1.099: 0.99, 1.199: 0.98, 2.399: 0.90, 2.799: 0.60, 2.899: 0.285},
    DAY_THREE: {1.099: 0.505, 1.199: 0.495, 2.399: 0.505, 2.799: 0.60, 2.899: 0.285},
}
EMPTY_BOOK = {(DAY_THREE, 1.099), (DAY_THREE, 1.199), (DAY_THREE, 2.399)}  # spread 0.98


@pytest.fixture()
def conn():
    psycopg = pytest.importorskip("psycopg")
    from dotenv import load_dotenv

    load_dotenv(ROOT / ".env")
    if not os.environ.get("PGHOST"):
        pytest.skip("no database configured")
    with psycopg.connect(
        host=os.environ["PGHOST"],
        port=os.environ.get("PGPORT", "5432"),
        dbname=os.environ.get("PGDATABASE", "postgres"),
        user=os.environ["PGUSER"],
        password=os.environ["PGPASSWORD"],
        sslmode=os.environ.get("PGSSLMODE", "require"),
    ) as c:
        yield c
        c.rollback()


def ddl(path: str) -> str:
    return (ROOT / path).read_text().replace("silver.", "pg_temp.").replace("gold.", "pg_temp.")


def test_crossings_empty_books_and_contract_flags(conn):
    with conn.cursor() as cur:
        for table in ("pm_event", "pm_market", "pm_price", "stooq_ng_futures_daily"):
            cur.execute(ddl(f"silver/tables/{table}.sql"))
        cur.execute(
            "INSERT INTO pg_temp.pm_event (platform, event_id, title, period_type, period_start,"
            " period_end, closed) VALUES ('kalshi', 'E', 't', 'month', '2026-04-01',"
            " '2026-04-30 21:00+00', TRUE)"
        )
        for strike in LADDERS[DAY_ONE]:
            cur.execute(
                "INSERT INTO pg_temp.pm_market (platform, market_id, event_id, threshold,"
                " direction, rule_type, traded, settlement_value) VALUES"
                " ('kalshi', %s, 'E', %s, 'above', 'close_above', TRUE, 2.757)",
                (f"M{strike}", strike),
            )
        for day, ladder in LADDERS.items():
            for strike, prob in ladder.items():
                spread = 0.98 if (day, strike) in EMPTY_BOOK else 0.04
                cur.execute(
                    "INSERT INTO pg_temp.pm_price (platform, market_id, price_date, prob_yes,"
                    " price_source, bid_ask_spread) VALUES ('kalshi', %s, %s, %s, 'bid_ask_mid',"
                    " %s)",
                    (f"M{strike}", day, prob, spread),
                )
            cur.execute(
                "INSERT INTO pg_temp.stooq_ng_futures_daily (trade_date, close_price,"
                " source_file, bronze_sha256) VALUES (%s, 2.689, 'f.csv', 'sha')",
                (day,),
            )
        cur.execute(ddl("gold/tables/pm_implied_price.sql"))
        cur.execute(ddl("gold/jobs/pm_build_implied_price.sql"))
        cur.execute(
            "SELECT price_date, n_crossings, implied_median, implied_error"
            " FROM pg_temp.pm_implied_price ORDER BY price_date"
        )
        (d1, n1, m1, e1), (d2, n2, m2, e2), (d3, n3, m3, _) = cur.fetchall()
        cur.execute("SELECT DISTINCT expiry_date FROM pg_temp.pm_implied_price")
        expiry = cur.fetchone()[0]
    # quoted midpoints that cross twice: no median
    assert (d1, n1, m1, e1) == (DAY_ONE, 2, None, None)
    # the same ladder with empty-book points left out crosses once
    assert (d3, n3) == (DAY_THREE, 1) and float(m3) == pytest.approx(float(m2), abs=1e-6)
    # April 2026: business days end 28 (Tue), 29, 30, so the May contract expires on the 28th
    assert expiry == dt.date(2026, 4, 28)
    assert (d2, n2) == (DAY_TWO, 1)
    # 2.799 + (0.60 - 0.50) / (0.60 - 0.285) * 0.1
    assert float(m2) == pytest.approx(2.799 + 0.1 / 0.315 * 0.1, abs=1e-6)
    assert float(e2) == pytest.approx(float(m2) - 2.757, abs=1e-6)

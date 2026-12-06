"""Grace: read-only natural gas analysis and report figure."""

from __future__ import annotations

import os
from pathlib import Path

import numpy as np
import pandas as pd

REPO_ROOT = Path(__file__).resolve().parents[1]
FIG_DIR = REPO_ROOT / "analysis" / "figures"
BLUE = "#2a78d6"
ORANGE = "#eb6834"
GRID = "#dddddd"


def connect():
    """Same connection as gold/jobs/weekly_natgas_build.py, with the session set read-only."""
    import psycopg
    from dotenv import load_dotenv

    load_dotenv(REPO_ROOT / ".env")
    return psycopg.connect(
        host=os.environ["PGHOST"],
        port=os.environ.get("PGPORT", "5432"),
        dbname=os.environ.get("PGDATABASE", "postgres"),
        user=os.environ["PGUSER"],
        password=os.environ["PGPASSWORD"],
        sslmode=os.environ.get("PGSSLMODE", "require"),
        options="-c default_transaction_read_only=on",
    )


def query(conn, sql: str) -> pd.DataFrame:
    with conn.cursor() as cur:
        cur.execute(sql)
        cols = [c.name for c in cur.description]
        return pd.DataFrame(cur.fetchall(), columns=cols)


def style_axes(ax) -> None:
    ax.grid(True, color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)


WEEKLY_SQL = """
SELECT week_ending, hdd_7d::float AS hdd, hh_log_return::float AS price_return,
       hh_price::float AS price, hh_week_high::float AS high, hh_week_low::float AS low,
       ng_mm_net_change::float AS net_change, cftc_new_report
FROM gold.weekly_natgas
WHERE week_ending >= '2015-01-01' AND gas_season = 'withdrawal'
  AND hdd_7d IS NOT NULL
ORDER BY week_ending
"""
DAILY_SQL = """
SELECT calendar_day, hh_price::float AS price, hdd::float AS hdd
FROM gold.daily_natgas
WHERE hh_price IS NOT NULL AND (
    calendar_day BETWEEN '2021-02-01' AND '2021-03-05'
    OR calendar_day BETWEEN '2026-01-12' AND '2026-02-13'
)
ORDER BY calendar_day
"""


def main() -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.dates as mdates
    import matplotlib.pyplot as plt

    with connect() as conn:
        weekly = query(conn, WEEKLY_SQL)
        daily = query(conn, DAILY_SQL)
    cutoff = np.percentile(weekly.hdd, 90)
    cold = weekly.hdd >= cutoff
    print(f"Withdrawal weeks: {len(weekly)}; cutoff: {cutoff:.2f}; cold snaps: {cold.sum()}")
    print(weekly.loc[cold, ["week_ending", "hdd"]].to_string(index=False))
    rows = []
    for label, group in [("Cold snap", weekly[cold]), ("Other winter", weekly[~cold])]:
        returns = group.price_return.dropna()
        ranges = (group.high - group.low) / group.price.where(group.price > 0)
        positions = group.loc[group.cftc_new_report.eq(True), "net_change"].dropna()
        rows.append(
            {
                "group": label,
                "n": len(group),
                "median_return": returns.median(),
                "return_IQR": returns.quantile(0.75) - returns.quantile(0.25),
                "median_relative_range": ranges.median(),
                "median_net_change": positions.median(),
                "n_returns": len(returns),
                "n_ranges": ranges.count(),
                "n_positions": len(positions),
            }
        )
    table = pd.DataFrame(rows)
    print(table.round(4).to_string(index=False))
    daily["calendar_day"] = pd.to_datetime(daily.calendar_day)
    plt.rcParams.update({"font.size": 16})
    fig, axes = plt.subplots(2, 2, sharex="col", sharey="row", figsize=(16, 9), dpi=100)
    for i, year in enumerate([2021, 2026]):
        event = daily[daily.calendar_day.dt.year == year]
        print(f"{year}: {len(event)} price days; peak ${event.price.max():.2f}")
        axes[0, i].set_title("February 2021" if year == 2021 else "January 2026")
        for ax, column, color in [(axes[0, i], "price", BLUE), (axes[1, i], "hdd", ORANGE)]:
            ax.plot(event.calendar_day, event[column], color=color, marker="o", linewidth=2)
            style_axes(ax)
        axes[1, i].xaxis.set_major_locator(mdates.WeekdayLocator(interval=1))
        axes[1, i].xaxis.set_major_formatter(mdates.DateFormatter("%b %d"))
    axes[0, 0].set_ylabel("Henry Hub spot ($/MMBtu)")
    axes[1, 0].set_ylabel("Heating degree days")
    cold_range, other_range = table.median_relative_range
    fig.suptitle(
        f"Cold-snap price ranges: {cold_range:.0%} vs {other_range:.0%} in other winter weeks",
        fontsize=22,
    )
    fig.text(
        0.01,
        0.01,
        "Source: gold.daily_natgas and gold.weekly_natgas; only days with a spot price shown.",
        fontsize=14,
        color="#555555",
    )
    fig.tight_layout(rect=(0, 0.04, 1, 0.94))
    fig.savefig(FIG_DIR / "q3_cold_snaps.png")
    plt.close(fig)


if __name__ == "__main__":
    main()

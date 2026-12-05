"""Question 2 event chart: where hedge funds stood going into the January 2026 price spike.

Two panels on one time axis: the Henry Hub daily spot price, and the managed-money net position
in natural gas futures from each weekly CFTC report (plotted on the Tuesday it was counted).
The price has to be daily here (the spike came and went inside two weeks), so this chart reads
the silver tables, not the weekly gold table.

Usage (matplotlib is not a project dependency, so add it for this run only):
    uv run --with matplotlib python analysis/q2_event_chart.py [output.png]
Writes analysis/figures/q2_jan2026_spike.png unless another path is given.
"""

from __future__ import annotations

import os
import sys
from datetime import date, timedelta
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.dates as mdates  # noqa: E402
import matplotlib.pyplot as plt  # noqa: E402
from q2_chart import AXIS, COLORS, DPI, GRID, INK, INK_2, MUTED, SURFACE, column  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[1]
START, END = date(2025, 12, 15), date(2026, 2, 27)
BLUE = COLORS["natural gas"]
BAR_DAYS = 1.7


def read_silver() -> tuple[list[tuple[date, float]], list[tuple[date, int]]]:
    import psycopg
    from dotenv import load_dotenv

    load_dotenv(REPO_ROOT / ".env")
    with psycopg.connect(
        host=os.environ["PGHOST"],
        port=os.environ.get("PGPORT", "5432"),
        dbname=os.environ.get("PGDATABASE", "postgres"),
        user=os.environ["PGUSER"],
        password=os.environ["PGPASSWORD"],
        sslmode=os.environ.get("PGSSLMODE", "require"),
        options="-c default_transaction_read_only=on",
    ) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT price_date, price FROM silver.eia_spot_price_daily "
                "WHERE commodity = 'natural_gas' AND price IS NOT NULL "
                "AND price_date BETWEEN %s AND %s ORDER BY price_date",
                (START, END),
            )
            prices = [(d, float(p)) for d, p in cur]
            cur.execute(
                "SELECT report_date, mm_net FROM silver.cftc_cot_weekly "
                "WHERE commodity = 'natural_gas' AND report_date BETWEEN %s AND %s "
                "ORDER BY report_date",
                (START, END),
            )
            positions = list(cur)
    return prices, positions


def style(ax, y_ticks: list[float], y_labels: list[str]) -> None:
    ax.set_xlim(
        mdates.date2num(START - timedelta(days=3)), mdates.date2num(END + timedelta(days=3))
    )
    for y in y_ticks:
        ax.axhline(y, color=AXIS if y == 0 else GRID, lw=1, zorder=1 if y else 3)
    ax.set_yticks(y_ticks)
    ax.set_yticklabels(y_labels)
    ax.tick_params(axis="both", length=0, labelsize=11, labelcolor=MUTED, pad=8)
    for side in ax.spines.values():
        side.set_visible(False)


def thousands(n: int) -> str:
    return "0" if abs(n) < 500 else f"{n / 1000:+.0f}K".replace("-", "−")


def main() -> int:
    default = Path(__file__).parent / "figures" / "q2_jan2026_spike.png"
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else default
    out.parent.mkdir(parents=True, exist_ok=True)
    prices, positions = read_silver()
    peak_day, peak = max(prices, key=lambda p: p[1])
    before_day, before = max((p for p in prices if p[0] <= peak_day - timedelta(days=7)))
    net = dict(positions)
    earlier, counted_before = sorted(d for d in net if d < peak_day)[-2:]  # last two counts
    flat = min((d for d in net if d > peak_day), key=lambda d: abs(net[d]))
    days_before = (peak_day - counted_before).days

    plt.rcParams["font.family"] = ["Helvetica Neue", "Helvetica", "Arial", "DejaVu Sans"]
    fig = plt.figure(figsize=(12.8, 7.2), dpi=DPI, facecolor=SURFACE)
    top = fig.add_axes((0.07, 0.475, 0.89, 0.27), facecolor=SURFACE)
    low = fig.add_axes((0.07, 0.175, 0.89, 0.2), facecolor=SURFACE, sharex=top)

    # ---- price ----
    style(top, [0, 10, 20, 30], ["$0", "$10", "$20", "$30"])
    top.set_ylim(0, 34)
    top.plot(
        [mdates.date2num(d) for d, _ in prices], [p for _, p in prices],
        color=BLUE, lw=2.2, solid_joinstyle="round", solid_capstyle="round", zorder=4,
    )  # fmt: skip
    top.plot(mdates.date2num(peak_day), peak, "o", ms=9, color=BLUE, mec=SURFACE, mew=2.2, zorder=5)
    top.text(
        mdates.date2num(peak_day) - 1.6, peak, f"${peak:.2f} on {peak_day:%a %b} {peak_day.day}",
        ha="right", va="center", fontsize=12.5, color=INK, weight="bold",
    )  # fmt: skip
    top.plot(
        mdates.date2num(before_day), before, "o", ms=9, color=BLUE, mec=SURFACE, mew=2.2, zorder=5
    )
    top.text(
        mdates.date2num(before_day), before + 2.6, f"${before:.2f} a week earlier",
        ha="center", va="bottom", fontsize=11.5, color=INK_2,
    )  # fmt: skip
    top.tick_params(axis="x", labelbottom=False)

    # ---- positions ----
    style(low, [-100_000, -50_000, 0], ["−100K", "−50K", "0"])
    low.set_ylim(-128_000, 14_000)
    fig.canvas.draw()  # fix the transform before building pixel-space columns
    for day, value in positions:
        x = mdates.date2num(day)
        column(low, x - BAR_DAYS / 2, x + BAR_DAYS / 2, value, BLUE, radius_px=4 * DPI / 100)
    for day in (earlier, counted_before, flat):  # label only the bars the story is about
        low.text(
            mdates.date2num(day), min(net[day], 0) - 5_000, thousands(net[day]),
            ha="center", va="top", fontsize=11.5, color=INK, weight="bold",
        )  # fmt: skip
    low.text(
        mdates.date2num(peak_day) + 2.2, -84_000,
        f"Still {abs(net[counted_before]) / 1000:.0f}K net short\n{days_before} days before the "
        f"peak.\nBack to zero by {flat:%b} {flat.day}.",
        ha="left", va="center", fontsize=12, color=INK_2, linespacing=1.5,
    )  # fmt: skip
    ticks = [
        date(2025, 12, 15),
        date(2026, 1, 1),
        date(2026, 1, 15),
        date(2026, 2, 1),
        date(2026, 2, 15),
    ]
    low.set_xticks([mdates.date2num(d) for d in ticks])
    low.set_xticklabels(["Dec 15\n2025", "Jan 1\n2026", "Jan 15", "Feb 1", "Feb 15"])

    for ax in (top, low):  # one guide through both panels on the peak day
        ax.axvline(mdates.date2num(peak_day), color=AXIS, lw=1, zorder=2)

    fig.text(
        0.07, 0.925, "Hedge funds were betting on lower prices when gas spiked",
        fontsize=25, weight="bold", color=INK, va="center",
    )  # fmt: skip
    fig.text(
        0.07, 0.855,
        "Natural gas, December 2025 to February 2026: daily spot price and hedge-fund net "
        "position in futures",
        fontsize=13.5, color=INK_2, va="center",
    )  # fmt: skip
    fig.text(
        0.07, 0.775, "HENRY HUB SPOT PRICE", fontsize=10.5, weight="bold", color=INK_2, va="center"
    )
    fig.text(0.232, 0.775, "$ per million Btu, daily", fontsize=11.5, color=INK_2, va="center")
    fig.text(
        0.07, 0.405, "HEDGE-FUND NET POSITION", fontsize=10.5, weight="bold", color=INK_2,
        va="center",
    )  # fmt: skip
    fig.text(
        0.262, 0.405,
        "futures contracts, counted each Tuesday. Below zero = more bets on a falling price "
        "than a rising one",
        fontsize=11.5, color=INK_2, va="center",
    )  # fmt: skip
    fig.text(
        0.07, 0.048,
        "Funds = managed money in the CFTC Disaggregated Commitments of Traders report; a "
        "count is normally published that Friday. Price = EIA Henry Hub daily spot.\nPositions are "
        "futures and the price is spot (next-day delivery), so this shows where funds stood, "
        "not what they lost. Source: CFTC, EIA.",
        fontsize=10, color=MUTED, va="center", linespacing=1.5,
    )  # fmt: skip

    fig.savefig(out, dpi=DPI, facecolor=SURFACE)
    print(f"wrote {out}")
    print(f"peak {peak} on {peak_day}; {before} on {before_day}")
    print(f"counts before the peak: {net[earlier]} on {earlier}, {net[counted_before]} on "
          f"{counted_before}; closest to zero after: {net[flat]} on {flat}")  # fmt: skip
    return 0


if __name__ == "__main__":
    sys.exit(main())

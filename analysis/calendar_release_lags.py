"""How out of date the newest public report was each week (silver.calendar_weekly).

For every week:
    lag_cftc    = week_ending - known_cftc_report   (days; normally 10)
    lag_storage = week_ending - known_storage_week  (days; normally 7)
Prints how many weeks sit at the normal lag and lists every week above it, grouped by year,
lists the weeks when no new CFTC positions report became public, then draws lag_cftc over time to
analysis/figures/calendar_release_lags.png.

Read-only: SELECT on silver.calendar_weekly in a read-only transaction.

Usage:
    uv run --with matplotlib python analysis/calendar_release_lags.py
"""

from __future__ import annotations

import os
from collections import defaultdict
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
FIGURE = REPO_ROOT / "analysis" / "figures" / "calendar_release_lags.png"
NORMAL = {"cftc": 10, "storage": 7}
COLOUR = "#2a78d6"
SPIKES = 3
MIN_SPIKE_GAP_DAYS = 120  # two labels must be at least this far apart (one per episode)


def connect():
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


def read_weeks(conn) -> list[tuple]:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT week_ending, known_cftc_report, known_storage_week "
            "FROM silver.calendar_weekly ORDER BY week_ending"
        )
        return cur.fetchall()


def lags(weeks: list[tuple]) -> dict[str, list[tuple]]:
    """(week_ending, lag in days) per source; weeks with nothing known yet are left out."""
    out: dict[str, list[tuple]] = {"cftc": [], "storage": []}
    for week, cftc, storage in weeks:
        if cftc is not None:
            out["cftc"].append((week, (week - cftc).days))
        if storage is not None:
            out["storage"].append((week, (week - storage).days))
    return out


def largest_spikes(series: list[tuple], n: int = SPIKES) -> list[tuple]:
    """The n highest weeks, at most one per episode (labels at least MIN_SPIKE_GAP_DAYS apart)."""
    picked: list[tuple] = []
    for week, lag in sorted(series, key=lambda p: (-p[1], p[0])):
        if all(abs((week - w).days) >= MIN_SPIKE_GAP_DAYS for w, _ in picked):
            picked.append((week, lag))
        if len(picked) == n:
            break
    return picked


def report(name: str, series: list[tuple]) -> None:
    normal = NORMAL[name]
    above = [(w, lag) for w, lag in series if lag > normal]
    print(
        f"\n{name}: {len(series)} weeks, {sum(lag == normal for _, lag in series)} at the "
        f"normal {normal} days, {len(above)} above it, "
        f"{sum(lag < normal for _, lag in series)} below it"
    )
    for year, items in sorted(_by_year(above).items()):
        print(f"  {year} ({len(items)}): " + ", ".join(f"{w} {lag}d" for w, lag in items))


def _by_year(items: list) -> dict[int, list]:
    """Group weeks (or (week, value) pairs) by the year of the week."""
    out: dict[int, list] = defaultdict(list)
    for item in items:
        out[(item[0] if isinstance(item, tuple) else item).year].append(item)
    return out


def chart(series: list[tuple]) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    plt.rcParams.update({"font.size": 14})
    weeks = [w for w, _ in series]
    values = [lag for _, lag in series]
    worst_week, worst = max(series, key=lambda p: p[1])

    fig, ax = plt.subplots(figsize=(16, 9), dpi=100)
    ax.plot(weeks, values, color=COLOUR, linewidth=2)
    for week, lag in largest_spikes(series):
        ax.annotate(
            week.strftime("%b %Y"),
            xy=(week, lag),
            xytext=(0, 10),
            textcoords="offset points",
            ha="center",
            fontsize=14,
            color=COLOUR,
        )
    ax.set_title(
        f"At its worst ({worst_week:%b %Y}) the newest public positions report was "
        f"{worst} days old; normally it is {NORMAL['cftc']}",
        fontsize=18,
        loc="left",
    )
    ax.set_ylabel("Age of newest public CFTC report at Friday close (days)")
    ax.set_ylim(0, worst * 1.15)
    ax.grid(True, color="#dddddd", linewidth=0.8)
    ax.set_axisbelow(True)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    fig.tight_layout()
    FIGURE.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(FIGURE, dpi=100)
    print(f"\nwrote {FIGURE.relative_to(REPO_ROOT)}")


def main() -> int:
    with connect() as conn:
        weeks = read_weeks(conn)
    print(f"silver.calendar_weekly: {len(weeks)} weeks, {weeks[0][0]} to {weeks[-1][0]}")
    series = lags(weeks)
    for name in ("cftc", "storage"):
        report(name, series[name])
    no_new = [cur[0] for prev, cur in zip(weeks, weeks[1:], strict=False) if cur[1] == prev[1]]
    print(f"\nweeks when no new CFTC positions report became public: {len(no_new)}")
    for year, items in sorted(_by_year(no_new).items()):
        print(f"  {year} ({len(items)}): " + ", ".join(str(w) for w in items))
    chart(series["cftc"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Question 4: did Kalshi and Polymarket odds move before prices in 2026, and how accurate?

Owner: Rohan. Reads the prediction-market gold tables (read-only), prints the tables used in
the final report, and writes two charts to analysis/figures/.

    uv run --with matplotlib python analysis/q4_prediction_markets.py

Inputs (see the header comments of the table definitions for each column):
    gold.pm_forecast              gold/tables/pm_forecast.sql
    gold.pm_implied_price         gold/tables/pm_implied_price.sql (its futures_close comes
                                  from silver.stooq_ng_futures_daily)

Sections:
    1. Accuracy: mean Brier score by platform and horizon (traded, not a first point, priced at
       most 2 days before the horizon; quality log PM-19 and PM-20), with the number of markets
       and of events (months) behind each figure. Then Polymarket on the same markets at 1, 3
       and 7 days: most Polymarket markets only have 1- and 3-day rows, so the overall table
       compares different markets across horizons.
    2. Accuracy near the price: the same for Kalshi markets whose strike is within $0.25 of the
       market's own implied median (gold.pm_implied_price, same event and price_date). Far
       strikes are easy to call. The front-month futures close is not used here: 7 and 14 days
       before the close it is the expiring contract, not the one the event settles on (FUT-7;
       settling_contract is FALSE on those rows). Rows with no implied median are left out.
       The near-strike Brier is also printed per event, to show the spread between months.
    3. Calibration: ten bins of prob_yes against the share that resolved Yes, and the
       Polymarket prices sitting at 0.50 in the 0.4-0.5 bin.
    4. Expectation against outcome: Kalshi implied month-end price minus the settlement price.
    5. Lead or lag: daily change in the implied price against the daily change in futures.

The database session is read-only: this script never writes to the shared database.
"""

from __future__ import annotations

import math
import os
from pathlib import Path

import pandas as pd

REPO_ROOT = Path(__file__).resolve().parents[1]
FIG_DIR = REPO_ROOT / "analysis" / "figures"

# Filters named in the quality log: PM-19 (stale prices) and PM-20 (first points, untraded).
MAX_DAYS_STALE = 2
NEAR_STRIKE = 0.25  # dollars between the strike and the market's implied median
HORIZONS = [1, 3, 7, 14]
LAGS = range(-3, 4)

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


# Forecast rows used for accuracy, with the Kalshi event's implied median on the forecast day
# (NULL for Polymarket, and for Kalshi days whose ladder does not cross 0.50 exactly once).
FORECAST_SQL = f"""
SELECT f.platform, f.market_id, f.event_id, f.rule_type, f.direction, f.threshold,
       f.horizon_days, f.price_date, f.prob_yes::float AS prob_yes, f.outcome,
       f.brier::float AS brier, ip.implied_median::float AS implied_median
FROM gold.pm_forecast AS f
LEFT JOIN gold.pm_implied_price AS ip
    ON ip.event_id = f.event_id AND ip.price_date = f.price_date
WHERE f.traded AND NOT f.first_point AND f.days_stale <= {MAX_DAYS_STALE}
"""

IMPLIED_SQL = """
SELECT event_id, price_date, days_to_close, n_crossings,
       implied_median::float AS implied_median, futures_close::float AS futures_close,
       futures_date, roll_window, settlement_value::float AS settlement_value,
       implied_error::float AS implied_error
FROM gold.pm_implied_price
ORDER BY event_id, price_date
"""


def accuracy_table(df: pd.DataFrame) -> pd.DataFrame:
    """Mean Brier and n by platform and horizon. n counts markets, n_events the events
    (months, or Polymarket events) they belong to. base_rate_brier = always guessing the share
    of Yes in that group (lower Brier is better; a forecast should beat this)."""
    rows = []
    for (platform, h), g in df.groupby(["platform", "horizon_days"]):
        share_yes = g["outcome"].mean()
        rows.append(
            {
                "platform": platform,
                "horizon_days": h,
                "n": len(g),
                "n_events": g["event_id"].nunique(),
                "mean_brier": g["brier"].mean(),
                "share_yes": share_yes,
                "base_rate_brier": share_yes * (1 - share_yes),
            }
        )
    return pd.DataFrame(rows)


def calibration_table(df: pd.DataFrame) -> pd.DataFrame:
    """Ten equal-width bins of prob_yes (0-0.1, ..., 0.9-1.0) against the share resolved Yes."""
    bins = pd.cut(df["prob_yes"], bins=[i / 10 for i in range(11)], include_lowest=True)
    out = (
        df.groupby([df["platform"], bins], observed=False)
        .agg(n=("outcome", "size"), mean_prob=("prob_yes", "mean"), share_yes=("outcome", "mean"))
        .reset_index()
    )
    out["bin_mid"] = out["prob_yes"].apply(lambda b: round(b.left + 0.05, 2))
    return out


def daily_changes(imp: pd.DataFrame) -> pd.DataFrame:
    """Day-to-day changes per Kalshi event on futures trading days only.

    A row is kept when price_date is a futures trading day (futures_date = price_date), so a
    weekend never shows a zero futures change. A change is kept only when the previous kept row
    of the same event is the previous trading day in the futures series (no trading day missing
    in between), both days have an implied median, and neither day is in a roll window, where
    the continuous futures series switches contract (FUT-7)."""
    trading_days = sorted(imp["futures_date"].dropna().unique())
    day_index = {d: i for i, d in enumerate(trading_days)}
    t = imp[imp["futures_date"] == imp["price_date"]].copy()
    t["day_i"] = t["price_date"].map(day_index)
    t = t.sort_values(["event_id", "day_i"])
    g = t.groupby("event_id")
    prev_i = g["day_i"].shift(1)
    ok = (
        (t["day_i"] - prev_i == 1)
        & t["implied_median"].notna()
        & g["implied_median"].shift(1).notna()
        & ~t["roll_window"]
        & ~g["roll_window"].shift(1, fill_value=True)
    )
    t["d_implied"] = (t["implied_median"] - g["implied_median"].shift(1)).where(ok)
    t["d_futures"] = (t["futures_close"] - g["futures_close"].shift(1)).where(ok)
    return t[["event_id", "day_i", "price_date", "d_implied", "d_futures"]]


def lead_lag(ch: pd.DataFrame) -> pd.DataFrame:
    """Correlation of the implied-price change on day t with the futures change on day t + lag,
    pooled over events (pairs never cross events). Positive lag: Kalshi moves first."""
    rows = []
    for lag in LAGS:
        right = ch[["event_id", "day_i", "d_futures"]].copy()
        right["day_i"] = right["day_i"] - lag
        m = ch[["event_id", "day_i", "d_implied"]].merge(right, on=["event_id", "day_i"])
        m = m.dropna()
        n = len(m)
        r = m["d_implied"].corr(m["d_futures"]) if n >= 3 else float("nan")
        rows.append({"lag_days": lag, "n": n, "corr": r, "band": 2 / math.sqrt(n) if n else None})
    return pd.DataFrame(rows)


def style_axes(ax) -> None:
    ax.grid(True, color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)


def plot_calibration(cal: pd.DataFrame, path: Path, note: str) -> None:
    """note: the extra source-note line about the Polymarket prices sitting at 0.50."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    plt.rcParams.update({"font.size": 16})
    fig, ax = plt.subplots(figsize=(16, 9), dpi=100)
    ax.plot([0, 1], [0, 1], color="#999999", linewidth=1, label="Perfectly calibrated")
    for platform, color in (("kalshi", BLUE), ("polymarket", ORANGE)):
        c = cal[(cal["platform"] == platform) & (cal["n"] > 0)]
        ax.plot(
            c["bin_mid"],
            c["share_yes"],
            marker="o",
            markersize=9,
            linewidth=2.5,
            color=color,
            label=platform.capitalize(),
        )
        for _, r in c.iterrows():
            ax.annotate(
                f"n={int(r['n'])}",
                (r["bin_mid"], r["share_yes"]),
                textcoords="offset points",
                xytext=(-14, 10) if platform == "kalshi" else (14, -22),
                ha="right" if platform == "kalshi" else "left",
                fontsize=14,
                color=color,
            )
    ax.set_xlim(0, 1)
    ax.set_ylim(-0.05, 1.05)
    ax.set_xticks([i / 10 for i in range(11)])
    ax.set_xlabel("Market's probability of Yes (bins of 10 points)")
    ax.set_ylabel("Share of markets that resolved Yes")
    ax.set_title(calibration_title(cal), fontsize=22, loc="left", pad=16)
    ax.legend(frameon=False, loc="upper left")
    style_axes(ax)
    fig.text(
        0.01,
        0.01,
        "Source: gold.pm_forecast; traded markets, not a first point, priced at "
        "most 2 days before the horizon; 1, 3, 7 and 14 days pooled.\n" + note,
        fontsize=14,
        color="#555555",
        linespacing=1.4,
    )
    fig.tight_layout(rect=(0, 0.06, 1, 1))
    fig.savefig(path)
    plt.close(fig)


def plot_lead_lag(ll: pd.DataFrame, path: Path) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    plt.rcParams.update({"font.size": 16})
    fig, ax = plt.subplots(figsize=(16, 9), dpi=100)
    # the band a correlation of zero would stay inside, about 2 / sqrt(n), drawn per lag
    ax.bar(
        ll["lag_days"],
        2 * ll["band"],
        bottom=-ll["band"],
        width=0.9,
        color="#eeeeee",
        zorder=0,
        label="Grey: inside 2 / √n, no different from zero",
    )
    ax.bar(ll["lag_days"], ll["corr"], color=BLUE, width=0.6, zorder=2)
    for _, r in ll.iterrows():
        ax.annotate(
            f"{r['corr']:.2f}\nn={int(r['n'])}",
            (r["lag_days"], r["corr"]),
            textcoords="offset points",
            xytext=(0, 8 if r["corr"] >= 0 else -44),
            ha="center",
            fontsize=14,
        )
    ax.axhline(0, color="#999999", linewidth=1)
    ax.set_xticks(list(LAGS))
    ax.set_xticklabels(
        [
            f"{abs(k)} day{'s' if abs(k) > 1 else ''}\n{'earlier' if k < 0 else 'later'}"
            if k
            else "Same\nday"
            for k in LAGS
        ]
    )
    ax.set_ylim(-0.4, 1.0)
    ax.set_xlabel(
        "When the futures move happened, relative to the Kalshi move (later = Kalshi moved first)"
    )
    ax.set_ylabel("Correlation of daily changes")
    ax.set_title(lead_lag_title(ll), fontsize=22, loc="left", pad=16)
    ax.legend(frameon=False, loc="upper right")
    style_axes(ax)
    fig.text(
        0.01,
        0.01,
        "Source: gold.pm_implied_price; Kalshi implied month-end price vs "
        "front-month futures close; trading days, roll-window days left out.",
        fontsize=14,
        color="#555555",
    )
    fig.tight_layout(rect=(0, 0.03, 1, 1))
    fig.savefig(path)
    plt.close(fig)


def calibration_title(cal: pd.DataFrame) -> str:
    """The finding, from the two end bins (most forecasts sit there), both platforms together."""

    def share(mid: float) -> float:
        b = cal[cal["bin_mid"] == mid]
        return (b["share_yes"] * b["n"]).sum() / b["n"].sum()

    return (
        f"Odds above 90% came true {share(0.95):.0%} of the time, "
        f"odds below 10% only {share(0.05):.0%}"
    )


def lead_lag_title(ll: pd.DataFrame) -> str:
    """The finding. Kalshi's daily price and the futures close are stamped at different times
    of day, so the data cannot say who moved first within a day: only that there is no lead of
    a day or more."""
    same = ll.loc[ll["lag_days"] == 0, "corr"].iloc[0]
    return f"Kalshi moves with futures on the same day ({same:.2f}), with no lead of a day or more"


def main() -> None:
    pd.set_option("display.width", 140)
    pd.set_option("display.max_columns", 20)
    with connect() as conn:
        fc = query(conn, FORECAST_SQL)
        imp = query(conn, IMPLIED_SQL)

    print(f"Forecast rows after the PM-19/PM-20 filters: {len(fc)}")

    print("\n1. Accuracy: mean Brier score (0 = perfect; lower is better)")
    overall = accuracy_table(fc)
    print(overall.round(3).to_string(index=False))

    poly = fc[fc["platform"] == "polymarket"]
    same_horizons = [1, 3, 7]
    has_all = poly[poly["horizon_days"].isin(same_horizons)].groupby("market_id")["horizon_days"]
    same_markets = has_all.nunique()[lambda n: n == len(same_horizons)].index
    same = poly[poly["market_id"].isin(same_markets) & poly["horizon_days"].isin(same_horizons)]
    same_table = accuracy_table(same).rename(columns={"horizon_days": "horizon", "n": "n_rows"})
    same_table["n_markets"] = same.groupby("horizon_days")["market_id"].nunique().to_numpy()
    print(
        f"\nPolymarket on the same {len(same_markets)} markets at 1, 3 and 7 days "
        f"(of {poly['market_id'].nunique()} Polymarket markets in the table above)"
    )
    print(
        same_table[["horizon", "n_rows", "n_markets", "mean_brier", "base_rate_brier"]]
        .rename(columns={"n_rows": "n"})
        .round(3)
        .to_string(index=False)
    )

    kalshi = fc[fc["platform"] == "kalshi"]
    near = kalshi[
        kalshi["threshold"].notna()
        & kalshi["implied_median"].notna()
        & ((kalshi["threshold"].astype(float) - kalshi["implied_median"]).abs() <= NEAR_STRIKE)
    ]
    kalshi_all = accuracy_table(kalshi)
    kalshi_near = accuracy_table(near)
    side = kalshi_all[["horizon_days", "n", "n_events", "mean_brier"]].merge(
        kalshi_near[["horizon_days", "n", "n_events", "mean_brier", "base_rate_brier"]],
        on="horizon_days",
        how="left",
        suffixes=("_all", "_near"),
    )
    print(
        f"\n2. Kalshi: all strikes vs strike within ${NEAR_STRIKE:.2f} of the market's implied "
        "median"
    )
    print(side.round(3).to_string(index=False))
    per_event = (
        near.groupby(["horizon_days", "event_id"])
        .agg(n=("brier", "size"), mean_brier=("brier", "mean"))
        .reset_index()
    )
    print("\nNear-strike Brier per event (month)")
    print(per_event.round(3).to_string(index=False))

    print("\n3. Calibration (all horizons pooled)")
    cal = calibration_table(fc)
    print(
        cal[["platform", "prob_yes", "n", "mean_prob", "share_yes"]].round(3).to_string(index=False)
    )
    # Kept in the table and chart; the chart's source note says how many sit at exactly 0.50.
    mid = poly[(poly["prob_yes"] > 0.4) & (poly["prob_yes"] <= 0.5)]
    at_half = int((mid["prob_yes"] == 0.5).sum())
    print(
        f"\nPolymarket rows with prob_yes in (0.4, 0.5]: {len(mid)}; exactly 0.50: "
        f"{at_half}; between 0.495 and 0.505: "
        f"{mid['prob_yes'].between(0.495, 0.505).sum()}; share resolved Yes: "
        f"{mid['outcome'].mean():.1%}"
    )

    print("\n4. Kalshi implied month-end price minus settlement price (settled events)")
    settled = imp[imp["settlement_value"].notna()]
    no_median = settled[settled["n_crossings"] != 1]
    print(
        f"Settled events: {settled['event_id'].nunique()}, ladder days: {len(settled)}; "
        f"days with no median because n_crossings != 1: {len(no_median)} "
        f"(all events: {(imp['n_crossings'] != 1).sum()} of {len(imp)})"
    )
    err_rows = []
    for d in HORIZONS[::-1]:
        e = settled.loc[(settled["days_to_close"] == d), "implied_error"].dropna()
        err_rows.append(
            {
                "days_to_close": d,
                "n_events": len(e),
                "median_abs_error": e.abs().median(),
                "mean_error": e.mean(),
            }
        )
    print(pd.DataFrame(err_rows).round(3).to_string(index=False))

    print("\n5. Lead or lag: corr(implied change on day t, futures change on day t + lag)")
    ch = daily_changes(imp)
    ll = lead_lag(ch)
    print(ll.round(3).to_string(index=False))

    FIG_DIR.mkdir(parents=True, exist_ok=True)
    cal_note = (
        f"Polymarket 40-50% bin: {at_half} of its {len(mid)} forecasts sit at exactly 0.50; "
        f"{mid['outcome'].mean():.0%} of the {len(mid)} resolved Yes."
    )
    plot_calibration(cal, FIG_DIR / "q4_calibration.png", cal_note)
    plot_lead_lag(ll, FIG_DIR / "q4_lead_lag.png")
    print(f"\nCharts written to {FIG_DIR.relative_to(REPO_ROOT)}/")


if __name__ == "__main__":
    main()

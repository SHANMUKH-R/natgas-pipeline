"""Question 2: do hedge funds (managed money) lead or follow the price?

Reads gold.weekly_natgas only. One observation per CFTC report (weeks whose row carries a new
report), for natural gas and for WTI crude:

    position change   managed-money net position minus the report before, as % of open interest
    week before       price log return over the report week before this one (Tuesday to Tuesday)
    same days         price log return over the same days the position changed
    next days         price log return over the next report week (before the report is public)
    after public      price log return in the first full week after the report is published
                      (Friday close to Friday close): the only one a reader could trade on

FOLLOW = position change against "week before". LEAD = position change against "next days" and
"after public". Each is reported as a Pearson and a rank (Spearman) correlation with a t value,
for all reports, without the extreme weeks (a price log return beyond +/-0.4, about +49% or
-33%), and for 2015 on.
Two regressions follow. FOLLOW: position change on the week-before and same-days price moves
together, plus the position change of the report before (funds trade in the same direction for
several weeks, which on its own can look like following). LEAD: the return after the report is
public on the position change, the storage surprise and the degree-day anomaly (2015 on, when
both exist).

Usage:
    uv run python analysis/q2_speculation.py

Limits: positions are in futures but the price is the Henry Hub (or Cushing) spot price; a
correlation over the same days cannot say which side moved first within the week.
"""

from __future__ import annotations

import math
import os
import sys
from pathlib import Path

import numpy as np
import pandas as pd

REPO_ROOT = Path(__file__).resolve().parents[1]
EXTREME_LOG_RETURN = 0.4
MARKETS = {
    "natural gas": ("ng", "hh_log_return", "hh_log_return_cftc_window"),
    "WTI crude": ("wti", "wti_log_return", "wti_log_return_cftc_window"),
}
PAIRS = (
    ("follow", "week before", "week_before"),
    ("same", "same days", "same_days"),
    ("lead", "next days", "next_days"),
    ("lead", "after public", "after_public"),
)
COLUMNS = (
    "week_ending, cftc_report_date, cftc_prev_report_date, cftc_new_report, "
    "hh_log_return, wti_log_return, hh_log_return_cftc_window, wti_log_return_cftc_window, "
    "ng_mm_net_change, ng_open_interest, ng_mm_net_pct_oi, "
    "wti_mm_net_change, wti_open_interest, wti_mm_net_pct_oi, "
    "storage_surprise_bcf, hdd_7d_anomaly, cdd_7d_anomaly"
)


def read_gold() -> pd.DataFrame:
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
            cur.execute(f"SELECT {COLUMNS} FROM gold.weekly_natgas ORDER BY week_ending")
            names = [d.name for d in cur.description]
            frame = pd.DataFrame(cur.fetchall(), columns=names)
    dates = {"week_ending", "cftc_report_date", "cftc_prev_report_date"}
    for col in frame.columns:
        if col in dates:
            frame[col] = pd.to_datetime(frame[col])
        elif col != "cftc_new_report":
            frame[col] = pd.to_numeric(frame[col])
    return frame


def report_frame(gold: pd.DataFrame, prefix: str, weekly: str, window: str) -> pd.DataFrame:
    """One row per CFTC report, with the price moves before, during and after it."""
    d = gold[gold["cftc_new_report"].fillna(False).astype(bool)].copy()
    d["position_change"] = 100 * d[f"{prefix}_mm_net_change"] / d[f"{prefix}_open_interest"]
    d["position_level"] = d[f"{prefix}_mm_net_pct_oi"]
    d["same_days"] = d[window]
    d["after_public"] = d[weekly]
    # neighbours only count when they really are the report before / after (catch-up weeks
    # after a shutdown publish several reports at once, and only the newest has a row)
    is_next = d["cftc_prev_report_date"] == d["cftc_report_date"].shift(1)
    d["week_before"] = d[window].shift(1).where(is_next)
    d["next_days"] = d[window].shift(-1).where(is_next.shift(-1, fill_value=False))
    d["position_change_before"] = d["position_change"].shift(1).where(is_next)
    d["extreme"] = d[[weekly, window]].abs().max(axis=1) > EXTREME_LOG_RETURN
    return d


def correlation(d: pd.DataFrame, x: str, y: str) -> dict:
    pair = d[[x, y]].dropna()
    n = len(pair)
    r = pair[x].corr(pair[y])
    rank_r = pair[x].rank().corr(pair[y].rank())
    return {"n": n, "pearson": r, "t": r * math.sqrt((n - 2) / (1 - r * r)), "spearman": rank_r}


def ols_hac(y: np.ndarray, x: np.ndarray, lags: int = 4) -> tuple[np.ndarray, np.ndarray, float]:
    """OLS with Newey-West standard errors. Returns (coefficients, t values, R squared)."""
    x = np.column_stack([np.ones(len(y)), x])
    inv = np.linalg.inv(x.T @ x)
    beta = inv @ x.T @ y
    resid = y - x @ beta
    xe = x * resid[:, None]
    meat = xe.T @ xe
    for lag in range(1, lags + 1):
        gamma = xe[lag:].T @ xe[:-lag]
        meat += (1 - lag / (lags + 1)) * (gamma + gamma.T)
    cov = inv @ meat @ inv
    r2 = 1 - resid @ resid / ((y - y.mean()) @ (y - y.mean()))
    return beta, beta / np.sqrt(np.diag(cov)), r2


def standardise(frame: pd.DataFrame) -> pd.DataFrame:
    return (frame - frame.mean()) / frame.std()


def print_fit(title: str, d: pd.DataFrame, y: str, cols: list[str], unit: str) -> None:
    fit = d[[y, *cols]].dropna()
    beta, t, r2 = ols_hac(fit[y].to_numpy(), standardise(fit[cols]).to_numpy())
    print(f"### {title}")
    print(
        f"n = {len(fit)}, R squared = {r2:.3f}. Coefficients are {unit} per 1 standard "
        "deviation; t values use Newey-West errors (4 lags)."
    )
    print("| term | coefficient | t |")
    print("|---|---|---|")
    for name, b, tv in zip(["intercept", *cols], beta, t, strict=True):
        print(f"| {name} | {b:+.4f} | {tv:+.1f} |")
    print()


def main() -> int:
    gold = read_gold()
    print(f"gold.weekly_natgas: {len(gold)} weeks, {gold['week_ending'].min().date()} to "
          f"{gold['week_ending'].max().date()}\n")  # fmt: skip
    for market, (prefix, weekly, window) in MARKETS.items():
        d = report_frame(gold, prefix, weekly, window)
        samples = {
            "all reports": d,
            "without extreme weeks": d[~d["extreme"]],
            "2015 on": d[d["week_ending"] >= "2015-02-01"],
        }
        print(f"## {market}: position change (% of open interest) against the price move")
        print("| sample | test | price move | n | Pearson | t | Spearman |")
        print("|---|---|---|---|---|---|---|")
        for sample, rows in samples.items():
            for test, label, col in PAIRS:
                c = correlation(rows, "position_change", col)
                print(f"| {sample} | {test} | {label} | {c['n']} | {c['pearson']:+.3f} | "
                      f"{c['t']:+.1f} | {c['spearman']:+.3f} |")  # fmt: skip
        level = correlation(d, "position_level", "after_public")
        print(
            "\nNet position level (% of open interest) against the return after it is public: "
            f"Pearson {level['pearson']:+.3f} (t {level['t']:+.1f}), n {level['n']}\n"
        )

    for market, (prefix, weekly, window) in MARKETS.items():
        d = report_frame(gold, prefix, weekly, window)
        calm = d[~d["extreme"]]
        follow = ["week_before", "same_days", "position_change_before"]
        unit = "% of open interest"
        print_fit(f"{market}: FOLLOW, all reports", d, "position_change", follow, unit)
        print_fit(f"{market}: FOLLOW, without extreme weeks", calm, "position_change", follow, unit)
    d = report_frame(gold, *MARKETS["natural gas"])
    d = d[(d["week_ending"] >= "2015-02-01") & ~d["extreme"]]
    lead = ["position_change", "storage_surprise_bcf", "hdd_7d_anomaly", "cdd_7d_anomaly"]
    print_fit(
        "natural gas: LEAD, return after the report is public, 2015 on, without extreme weeks",
        d,
        "after_public",
        lead,
        "log return",
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())

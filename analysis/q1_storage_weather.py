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


SQL = """
SELECT week_ending, gas_season, storage_surprise_bcf::float AS surprise,
       storage_week_hdd_anomaly::float AS storage_hdd,
       storage_week_cdd_anomaly::float AS storage_cdd,
       hdd_7d_anomaly::float AS hdd, cdd_7d_anomaly::float AS cdd,
       hh_log_return::float AS price_return
FROM gold.weekly_natgas
WHERE week_ending >= '2015-01-01' AND storage_new_report
  AND storage_surprise_bcf IS NOT NULL AND storage_week_hdd_anomaly IS NOT NULL
  AND storage_week_cdd_anomaly IS NOT NULL AND hdd_7d_anomaly IS NOT NULL
  AND cdd_7d_anomaly IS NOT NULL AND hh_log_return IS NOT NULL
  AND gas_season IS NOT NULL
ORDER BY week_ending
"""


def fit(df, target, predictors):
    y = df[target].to_numpy(dtype=float)
    x = np.column_stack((np.ones(len(df)), df[predictors].to_numpy(dtype=float)))
    beta = np.linalg.lstsq(x, y, rcond=None)[0]
    fitted = x @ beta
    residual = y - fitted
    r2 = 1 - np.sum(residual**2) / np.sum((y - y.mean()) ** 2)
    return beta, fitted, residual, r2


def main() -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    with connect() as conn:
        df = query(conn, SQL)
    beta, fitted, residual, weather_r2 = fit(df, "surprise", ["storage_hdd", "storage_cdd"])
    df["adjusted"] = residual
    df["weather_fit"] = fitted
    print(f"Weeks: {len(df)}, {df.week_ending.min()} to {df.week_ending.max()}")
    print(df.gas_season.value_counts().to_string())
    rows = []
    models = [
        ("Raw", ["surprise"]),
        ("Adjusted", ["adjusted"]),
        ("Adjusted + weather", ["adjusted", "hdd", "cdd"]),
    ]
    rows.append(
        {
            "weeks": "All",
            "model": "Storage on weather",
            "season": "All",
            "n": len(df),
            "R2": weather_r2,
            "coefficients": ", ".join(
                f"{name}={value:.6g}"
                for name, value in zip(
                    ["intercept", "storage_hdd", "storage_cdd"], beta, strict=True
                )
            ),
        }
    )
    for label, sample in [("All", df), ("No extremes", df[df.price_return.abs() <= 0.4])]:
        for season in ["All", "withdrawal", "injection"]:
            group = sample if season == "All" else sample[sample.gas_season == season]
            for model, predictors in models:
                coef, _, _, r2 = fit(group, "price_return", predictors)
                rows.append(
                    {
                        "weeks": label,
                        "model": model,
                        "season": season,
                        "n": len(group),
                        "R2": r2,
                        "coefficients": ", ".join(
                            f"{name}={value:.6g}"
                            for name, value in zip(["intercept", *predictors], coef, strict=True)
                        ),
                    }
                )
    print(pd.DataFrame(rows).round(5).to_string(index=False))
    plt.rcParams.update({"font.size": 16})
    fig, axes = plt.subplots(1, 2, figsize=(16, 9), dpi=100)
    for ax, x, y, xlabel, ylabel, color in [
        (
            axes[0],
            "weather_fit",
            "surprise",
            "Weather-predicted surprise (Bcf)",
            "Observed storage surprise (Bcf)",
            BLUE,
        ),
        (
            axes[1],
            "adjusted",
            "price_return",
            "Weather-adjusted surprise (Bcf)",
            "Weekly Henry Hub log return",
            ORANGE,
        ),
    ]:
        _, line, _, r2 = fit(df, y, [x])
        order = np.argsort(df[x].to_numpy())
        ax.scatter(df[x], df[y], color=color, alpha=0.45, s=22)
        ax.plot(df[x].to_numpy()[order], line[order], color=color, linewidth=2.5)
        ax.set(xlabel=xlabel, ylabel=ylabel, title=f"R^2 = {r2:.5f}")
        style_axes(ax)
    _, _, _, combined_r2 = fit(df, "price_return", ["adjusted", "hdd", "cdd"])
    fig.suptitle(
        f"Weather explains {weather_r2:.0%} of storage surprises; price model: {combined_r2:.1%}",
        fontsize=22,
    )
    fig.text(
        0.01,
        0.01,
        "Source: gold.weekly_natgas; new storage reports since 2015; all complete weeks.",
        fontsize=14,
        color="#555555",
    )
    fig.tight_layout(rect=(0, 0.04, 1, 0.94))
    fig.savefig(FIG_DIR / "q1_storage_weather.png")
    plt.close(fig)


if __name__ == "__main__":
    main()

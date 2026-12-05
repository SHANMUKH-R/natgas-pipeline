"""Question 2 chart: do hedge funds move before or after the price?

For natural gas and WTI crude, the correlation between the weekly change in the managed-money
net position (% of open interest) and the price log return k report weeks earlier or later,
k = -4 .. +4. Bars left of zero ask "did the price move first?", bars right of zero ask "did
the funds move first?". Reads gold.weekly_natgas only (through q2_speculation.py).

Usage (matplotlib is not a project dependency, so add it for this run only):
    uv run --with matplotlib python analysis/q2_chart.py [output.png]
Writes analysis/figures/q2_lead_follow.png unless another path is given.
"""

from __future__ import annotations

import math
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import pandas as pd  # noqa: E402
from matplotlib.patches import PathPatch  # noqa: E402
from matplotlib.path import Path as MplPath  # noqa: E402
from matplotlib.transforms import IdentityTransform  # noqa: E402
from q2_speculation import MARKETS, read_gold, report_frame  # noqa: E402

LAGS = range(-4, 5)
SURFACE, INK, INK_2, MUTED, GRID, AXIS = (
    "#fcfcfb",
    "#0b0b0b",
    "#52514e",
    "#898781",
    "#e8e7e2",
    "#c3c2b7",
)
COLORS = {"natural gas": "#2a78d6", "WTI crude": "#eb6834"}
LABELS = {"natural gas": "Natural gas (Henry Hub)", "WTI crude": "WTI crude oil"}
DPI = 150
BAR_WIDTH, BAR_GAP = 0.3, 0.035  # in weeks on the x axis


def lag_correlations(d: pd.DataFrame) -> dict[int, tuple[float, int]]:
    """corr(position change at report t, price move over report week t + k), with n.
    Only chains of consecutive reports are used (a shutdown breaks the chain)."""
    consecutive = d["cftc_prev_report_date"] == d["cftc_report_date"].shift(1)
    chain = (~consecutive).cumsum()
    out = {}
    for k in LAGS:
        moved = d.groupby(chain)["same_days"].shift(-k)
        pair = pd.DataFrame({"x": d["position_change"], "y": moved}).dropna()
        out[k] = (pair["x"].corr(pair["y"]), len(pair))
    return out


def column(ax, x_left: float, x_right: float, height: float, color: str, radius_px: float):
    """A column with a rounded data end and a square end on the zero line."""
    (x0, y0), (x1, y1) = ax.transData.transform([(x_left, 0), (x_right, height)])
    r = min(radius_px, abs(y1 - y0), (x1 - x0) / 2)
    s = 1 if y1 >= y0 else -1
    verts = [
        (x0, y0),
        (x0, y1 - s * r),
        (x0, y1),
        (x0 + r, y1),
        (x1 - r, y1),
        (x1, y1),
        (x1, y1 - s * r),
        (x1, y0),
        (x0, y0),
    ]
    codes = [
        MplPath.MOVETO,
        MplPath.LINETO,
        MplPath.CURVE3,
        MplPath.CURVE3,
        MplPath.LINETO,
        MplPath.CURVE3,
        MplPath.CURVE3,
        MplPath.LINETO,
        MplPath.CLOSEPOLY,
    ]
    ax.add_artist(
        PathPatch(MplPath(verts, codes), fc=color, ec="none", transform=IdentityTransform())
    )


def main() -> int:
    default = Path(__file__).parent / "figures" / "q2_lead_follow.png"
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else default
    out.parent.mkdir(parents=True, exist_ok=True)
    gold = read_gold()
    results = {m: lag_correlations(report_frame(gold, *args)) for m, args in MARKETS.items()}
    n = results["natural gas"][0][1]
    noise = 2 / math.sqrt(n)
    first, last = gold["week_ending"].min().year, gold["week_ending"].max()

    plt.rcParams["font.family"] = ["Helvetica Neue", "Helvetica", "Arial", "DejaVu Sans"]
    fig = plt.figure(figsize=(12.8, 7.2), dpi=DPI, facecolor=SURFACE)
    ax = fig.add_axes((0.07, 0.215, 0.89, 0.435), facecolor=SURFACE)
    ax.set_xlim(-4.6, 4.6)
    ax.set_ylim(-0.12, 0.46)

    # which side moved first: a wash and one label per region
    ax.axvspan(-0.5, 0.5, color="#f1f0ec", lw=0, zorder=0)
    regions = (
        (-2.5, "PRICE MOVED FIRST", "Did funds follow it?"),
        (0, "SAME WEEK", "They move together"),
        (2.5, "FUNDS MOVED FIRST", "Did the price follow?"),
    )
    above = ax.get_xaxis_transform()  # x in weeks, y as a fraction of the plot height
    for x, head, sub in regions:
        ax.text(
            x, 1.15, head, transform=above,
            ha="center", va="center", fontsize=10.5, color=INK_2, weight="bold",
        )  # fmt: skip
        ax.text(x, 1.075, sub, transform=above, ha="center", va="center", fontsize=12, color=INK_2)

    # the range a correlation of zero would stay inside (about +/- 2 / sqrt(n))
    ax.axhspan(-noise, noise, color="#e8e7e2", lw=0, zorder=1)
    ax.text(
        4.55, -noise - 0.012, "inside the grey band = no detectable link",
        ha="right", va="top", fontsize=10, color=MUTED,
    )  # fmt: skip

    for y in (0.1, 0.2, 0.3, 0.4):
        ax.axhline(y, color=GRID, lw=1, zorder=1)
    ax.axhline(0, color=AXIS, lw=1, zorder=3)
    ax.set_yticks([-0.1, 0, 0.1, 0.2, 0.3, 0.4])
    ax.set_yticklabels(["−0.1", "0", "0.1", "0.2", "0.3", "0.4"])
    ax.set_xticks(list(LAGS))
    names = {-1: "1 week\nbefore", 0: "same\nweek", 1: "1 week\nafter"}
    ax.set_xticklabels(
        [names.get(k, f"{abs(k)} weeks\n{'before' if k < 0 else 'after'}") for k in LAGS]
    )
    ax.tick_params(axis="both", length=0, labelsize=11, labelcolor=MUTED, pad=8)
    for side in ax.spines.values():
        side.set_visible(False)
    ax.set_ylabel(
        "Correlation with the fund position change", fontsize=11, color=MUTED, labelpad=10
    )
    ax.set_xlabel(
        "When the price move happened, relative to the change in fund positions",
        fontsize=11, color=MUTED, labelpad=10,
    )  # fmt: skip

    fig.canvas.draw()  # fix the transform before building pixel-space columns
    offsets = {"natural gas": -(BAR_WIDTH + BAR_GAP / 2), "WTI crude": BAR_GAP / 2}
    for market, by_lag in results.items():
        for k, (r, _) in by_lag.items():
            left = k + offsets[market]
            column(ax, left, left + BAR_WIDTH, r, COLORS[market], radius_px=4 * DPI / 100)
            if k in (-1, 0):  # label only the bars the story is about
                ax.text(
                    left + BAR_WIDTH / 2, r + 0.008, f"{r:+.2f}",
                    ha="center", va="bottom", fontsize=11.5, color=INK, weight="bold",
                )  # fmt: skip

    fig.text(
        0.07, 0.925, "Hedge funds move with the price. They do not predict it.",
        fontsize=25, weight="bold", color=INK, va="center",
    )  # fmt: skip
    fig.text(
        0.07, 0.855,
        "How closely the weekly change in hedge-fund net position lines up with the price "
        "move in the weeks before and after it",
        fontsize=13.5, color=INK_2, va="center",
    )  # fmt: skip
    x = 0.07
    for market, color in COLORS.items():
        fig.patches.append(
            plt.Rectangle((x, 0.772), 0.011, 0.02, transform=fig.transFigure, fc=color, ec="none")
        )
        fig.text(x + 0.017, 0.782, LABELS[market], fontsize=12.5, color=INK_2, va="center")
        x += 0.215
    fig.text(
        0.07, 0.042,
        f"{n:,} weekly CFTC reports, {first} to {last:%b %Y}. Funds = managed money; position "
        "change as % of open interest; price = EIA daily spot, log return\nover each Tuesday-to-"
        "Tuesday report week. Same-week correlation cannot say which side moved first. "
        "Source: gold.weekly_natgas (CFTC, EIA).",
        fontsize=10, color=MUTED, va="center", linespacing=1.5,
    )  # fmt: skip

    fig.savefig(out, dpi=DPI, facecolor=SURFACE)
    print(f"wrote {out}")
    for market, by_lag in results.items():
        print(market, " ".join(f"{k:+d}:{r:+.3f}(n={m})" for k, (r, m) in by_lag.items()))
    print(f"noise band +/-{noise:.3f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

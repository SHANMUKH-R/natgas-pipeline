import importlib.util
import sys
from pathlib import Path

_spec = importlib.util.spec_from_file_location(
    "pm_build", Path(__file__).parents[2] / "gold" / "jobs" / "pm_build.py"
)
build = importlib.util.module_from_spec(_spec)
sys.modules["pm_build"] = build
_spec.loader.exec_module(build)


def test_pm_build_can_read_and_write_scratch_schemas():
    sql = (
        "INSERT INTO gold.pm_implied_price "
        "SELECT * FROM silver.stooq_ng_futures_daily, silver.pm_market"
    )
    assert build.for_schema(sql, "gold") == sql  # default: gold from silver, unchanged
    out = build.for_schema(sql, "scratch_x", "scratch_y")
    assert "scratch_x.pm_implied_price" in out
    assert "scratch_y.stooq_ng_futures_daily" in out and "scratch_y.pm_market" in out
    assert "silver." not in out

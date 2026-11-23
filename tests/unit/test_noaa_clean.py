import importlib.util
import sys
from datetime import date
from pathlib import Path

import pytest

_spec = importlib.util.spec_from_file_location(
    "noaa_clean", Path(__file__).parents[2] / "silver" / "jobs" / "noaa_clean.py"
)
clean = importlib.util.module_from_spec(_spec)
sys.modules["noaa_clean"] = clean
_spec.loader.exec_module(clean)


def make_file(product: str, regions: str, weights: str, rows: list[str]) -> list[str]:
    return [
        f"Product: Daily {product} Degree Days",
        f"Regions: CPC::Regions::{regions}",
        f"Weights: {weights}",
        "Region|20210215|20210216",
        *rows,
    ]


STATES_HEAT = make_file("Heating", "StatesCONUS", "Population", ["PA|40|38", "TX|45|-9999"])
STATES_COOL = make_file("Cooling", "StatesCONUS", "Population", ["PA|0|0", "TX|0|M"])
GAS_HEAT = make_file("Heating", "CensusDivisions", "Utility Gas", ["1|50|51", "CONUS|30|31"])


def test_parse_keeps_values_as_text():
    parsed = clean.parse_file(STATES_HEAT)
    assert parsed.weights == "Population"
    assert parsed.dates == ["20210215", "20210216"]
    assert parsed.rows["TX"] == ["45", "-9999"]


@pytest.mark.parametrize(
    "raw, expected",
    [("0", 0), (" 42 ", 42), ("150", 150), ("151", None), ("-9999", None), ("9999", None)]
    + [("M", None), ("", None), ("4.5", None)],
)
def test_missing_codes_and_sentinels_become_null(raw, expected):
    assert clean.to_value(raw) == expected


def test_heating_and_cooling_merge_into_one_row(caplog):
    rows = clean.build_rows(
        {"2021/StatesCONUS.Heating.txt": STATES_HEAT, "2021/StatesCONUS.Cooling.txt": STATES_COOL}
    )
    by_key = {(r[0], r[1], r[2]): r for r in rows}
    pa = by_key[(date(2021, 2, 15), "PA", "population")]
    assert pa[3:5] == (40, 0)
    assert pa[5:] == ("2021/StatesCONUS.Heating.txt", "2021/StatesCONUS.Cooling.txt")
    tx = by_key[(date(2021, 2, 16), "TX", "population")]
    assert tx[3:5] == (None, None)  # -9999 and M -> NULL
    assert "RECOVERABLE" in caplog.text  # NY/CA missing + bad values are logged
    assert len(rows) == 4  # 2 in-scope regions x 2 days


def test_gas_file_gives_us_row_with_gas_weighting():
    rows = clean.build_rows({"2021/UtilityGas.Heating.txt": GAS_HEAT})
    assert rows == [
        (date(2021, 2, 15), "US", "gas", 30, None, "2021/UtilityGas.Heating.txt", None),
        (date(2021, 2, 16), "US", "gas", 31, None, "2021/UtilityGas.Heating.txt", None),
    ]


def test_product_not_matching_file_name_is_critical():
    with pytest.raises(clean.CriticalError):
        clean.build_rows({"2021/StatesCONUS.Cooling.txt": STATES_HEAT})


def test_weights_not_matching_file_name_is_critical():
    with pytest.raises(clean.CriticalError):
        clean.build_rows({"2021/UtilityGas.Heating.txt": STATES_HEAT})


def test_missing_header_is_critical():
    with pytest.raises(clean.CriticalError):
        clean.parse_file(["PA|1|2|3"])


def test_ragged_row_is_critical():
    bad = make_file("Heating", "StatesCONUS", "Population", ["PA|40"])
    with pytest.raises(clean.CriticalError):
        clean.parse_file(bad)

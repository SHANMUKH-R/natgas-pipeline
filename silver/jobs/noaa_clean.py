"""bronze.noaa_degree_days_raw -> silver.noaa_degree_days_daily.

Reads the latest loaded version of each NOAA file from bronze, rebuilds each file from its
lines, unpivots the wide layout (one column per day) to one value per region per day, keeps
US (CONUS), PA, TX, NY, CA, and upserts one row per (date, location, weighting) with hdd/cdd.
Heating vs cooling comes from the file's "Product:" line and the weighting from its
"Weights:" line; both are cross-checked against the file name.

Usage:
    make run JOB=silver/jobs/noaa_clean.py

Critical (job stops, silver is not changed):
    - a file is missing its Product/Regions/Weights lines or its 'Region|YYYYMMDD|...' row
    - a data row has a different number of columns than the date row
    - Product or Weights is not one we know, or does not match the file name
Recoverable (logged as a warning, row still written):
    - an in-scope region is missing from a file
    - a value is not a plain whole number in 0..150 (blank, M, -9999, ...) -> NULL
After loading, all checks in quality/noaa_checks.py run and log their counts.
"""

from __future__ import annotations

import importlib.util
import logging
import os
import re
import sys
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SOURCE = "bronze.noaa_degree_days_raw"
TABLE = "silver.noaa_degree_days_daily"
# NOAA region code -> project location
LOCATIONS = {"CONUS": "US", "PA": "PA", "TX": "TX", "NY": "NY", "CA": "CA"}
# Which in-scope regions each file is expected to have
EXPECTED = {
    "StatesCONUS": ("PA", "TX", "NY", "CA"),
    "Population": ("CONUS",),
    "UtilityGas": ("CONUS",),
}
WEIGHTS = {"Population": "population", "Utility Gas": "gas"}
FILE_WEIGHTS = {"StatesCONUS": "population", "Population": "population", "UtilityGas": "gas"}
MAX_DEGREE_DAYS = 150  # a daily value above this cannot be real (65F - 150 = -85F mean)
VALUE_RE = re.compile(r"^\d+$")

log = logging.getLogger("noaa_clean")


class CriticalError(Exception):
    """A problem that must stop the job."""


@dataclass
class ParsedFile:
    product: str
    regions: str
    weights: str
    dates: list[str]
    rows: dict[str, list[str]]  # region -> values, as published


def parse_file(lines: list[str]) -> ParsedFile:
    """Parse one CPC daily degree-day file from its lines. Values stay as text."""
    lines = [ln.rstrip("\r") for ln in lines if ln.strip()]
    meta: dict[str, str] = {}
    header_idx = None
    for i, line in enumerate(lines):
        if line.startswith("Region|"):
            header_idx = i
            break
        key, sep, val = line.partition(":")
        if sep:
            meta[key.strip().lower()] = val.strip()
    if header_idx is None:
        raise CriticalError("no 'Region|...' header row found")
    for key in ("product", "regions", "weights"):
        if key not in meta:
            raise CriticalError(f"missing header line '{key.title()}:'")

    dates = lines[header_idx].split("|")[1:]
    if not dates or not all(len(d) == 8 and d.isdigit() for d in dates):
        raise CriticalError("date header is not a list of YYYYMMDD values")

    rows: dict[str, list[str]] = {}
    for line in lines[header_idx + 1 :]:
        parts = line.split("|")
        if len(parts) - 1 != len(dates):
            raise CriticalError(
                f"row '{parts[0]}' has {len(parts) - 1} values, expected {len(dates)}"
            )
        rows[parts[0].strip()] = parts[1:]
    return ParsedFile(meta["product"], meta["regions"], meta["weights"], dates, rows)


def file_kind(source_file: str, parsed: ParsedFile) -> tuple[str, str]:
    """Return ('hdd'|'cdd', 'population'|'gas') from the header, checked against the name."""
    stem, product_in_name = Path(source_file).name.split(".")[:2]
    if "Heating" in parsed.product:
        measure = "hdd"
    elif "Cooling" in parsed.product:
        measure = "cdd"
    else:
        raise CriticalError(f"unknown Product '{parsed.product}'")
    if (measure == "hdd") != (product_in_name == "Heating"):
        raise CriticalError(f"Product '{parsed.product}' does not match file name")
    weighting = WEIGHTS.get(parsed.weights)
    if weighting is None:
        raise CriticalError(f"unknown Weights '{parsed.weights}'")
    if FILE_WEIGHTS.get(stem, weighting) != weighting:
        raise CriticalError(f"Weights '{parsed.weights}' does not match file name")
    return measure, weighting


def to_value(raw: str) -> int | None:
    """Plain whole number in range -> int; anything else (missing code, sentinel) -> None."""
    raw = raw.strip()
    if not VALUE_RE.match(raw) or int(raw) > MAX_DEGREE_DAYS:
        return None
    return int(raw)


def file_values(source_file: str, lines: list[str]) -> tuple[str, str, list[tuple]]:
    """(measure, weighting, [(obs_date, location, value_or_None)]) for in-scope regions."""
    try:
        parsed = parse_file(lines)
        measure, weighting = file_kind(source_file, parsed)
    except CriticalError as exc:
        raise CriticalError(f"{source_file}: {exc}") from exc
    stem = Path(source_file).name.split(".")[0]
    out = []
    for region in EXPECTED.get(stem, tuple(LOCATIONS)):
        values = parsed.rows.get(region)
        if values is None:
            log.warning("RECOVERABLE %s: region %s not in file", source_file, region)
            continue
        for day, raw in zip(parsed.dates, values, strict=True):
            value = to_value(raw)
            if value is None:
                log.warning("RECOVERABLE %s: %s %s value %r -> NULL", source_file, region, day, raw)
            obs_date = datetime.strptime(day, "%Y%m%d").date()
            out.append((obs_date, LOCATIONS[region], value))
    return measure, weighting, out


def build_rows(files: dict[str, list[str]]) -> list[tuple]:
    """Merge heating and cooling files into one row per (date, location, weighting)."""
    merged: dict[tuple[date, str, str], dict] = {}
    for source_file in sorted(files):
        measure, weighting, values = file_values(source_file, files[source_file])
        for obs_date, location, value in values:
            row = merged.setdefault((obs_date, location, weighting), {})
            row[measure] = value
            row[f"{measure}_file"] = source_file
    return [
        (d, loc, w, r.get("hdd"), r.get("cdd"), r.get("hdd_file"), r.get("cdd_file"))
        for (d, loc, w), r in sorted(merged.items())
    ]


def read_latest_files(conn) -> dict[str, list[str]]:
    """Lines of the latest loaded version of each bronze file, in file order."""
    with conn.cursor() as cur:
        cur.execute(
            f"""
            WITH latest AS (
                SELECT DISTINCT ON (source_file) source_file, file_sha256, loaded_at
                FROM {SOURCE}
                ORDER BY source_file, loaded_at DESC
            )
            SELECT r.source_file, r.raw_line
            FROM {SOURCE} AS r
            JOIN latest AS l
                ON r.source_file = l.source_file
                AND r.file_sha256 = l.file_sha256
                AND r.loaded_at = l.loaded_at
            ORDER BY r.source_file, r.line_no
            """
        )
        files: dict[str, list[str]] = {}
        for source_file, raw_line in cur:
            files.setdefault(source_file, []).append(raw_line)
    return files


def upsert(conn, rows: list[tuple]) -> None:
    cols = "obs_date, location, weighting, hdd, cdd, hdd_source_file, cdd_source_file"
    with conn.cursor() as cur:
        cur.execute(
            f"CREATE TEMP TABLE noaa_stage (LIKE {TABLE} INCLUDING DEFAULTS) ON COMMIT DROP"
        )
        with cur.copy(f"COPY noaa_stage ({cols}) FROM STDIN") as copy:
            for row in rows:
                copy.write_row(row)
        cur.execute(
            f"""
            INSERT INTO {TABLE} ({cols})
            SELECT {cols} FROM noaa_stage
            ON CONFLICT (obs_date, location, weighting) DO UPDATE SET
                hdd = EXCLUDED.hdd,
                cdd = EXCLUDED.cdd,
                hdd_source_file = EXCLUDED.hdd_source_file,
                cdd_source_file = EXCLUDED.cdd_source_file,
                updated_at = NOW()
            """
        )
    conn.commit()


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
    )


def load_checks():
    """Import quality/noaa_checks.py (the repo is not a package)."""
    spec = importlib.util.spec_from_file_location(
        "noaa_checks", REPO_ROOT / "quality" / "noaa_checks.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    with connect() as conn:
        files = read_latest_files(conn)
        if not files:
            log.error("CRITICAL %s is empty -- run bronze/jobs/noaa_ingest.py first", SOURCE)
            return 1
        try:
            rows = build_rows(files)
        except CriticalError as exc:
            log.error("CRITICAL %s -- job stopped, silver unchanged", exc)
            return 1
        upsert(conn, rows)
        log.info("done: %d rows upserted from %d files", len(rows), len(files))
        return load_checks().run_checks(conn, include_silver=True)


if __name__ == "__main__":
    sys.exit(main())

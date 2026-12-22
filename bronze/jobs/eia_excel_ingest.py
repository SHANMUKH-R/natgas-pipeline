import hashlib
import os
from pathlib import Path

import pandas as pd
import psycopg
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = ROOT / "data" / "eia"
load_dotenv(ROOT / ".env")

DATASETS = {
    "eia_henry_hub_daily": {
        "file": "RNGWHHDd.xls",
        "url": "https://www.eia.gov/dnav/ng/hist/RNGWHHDD.htm",
        "columns": ["date", "price"],
    },
    "eia_storage_weekly": {
        "file": "NG_STOR_WKLY_S1_W.xls",
        "url": "https://www.eia.gov/dnav/ng/ng_stor_wkly_s1_w.htm",
        "columns": [
            "date",
            "lower_48",
            "east",
            "midwest",
            "mountain",
            "pacific",
            "south_central",
            "south_central_salt",
            "south_central_nonsalt",
        ],
    },
}


def read_dataset(config):
    path = DATA_DIR / config["file"]
    df = pd.read_excel(path, sheet_name="Data 1", header=2, engine="xlrd")

    if len(df.columns) != len(config["columns"]):
        raise ValueError(f"Unexpected columns in {path.name}")

    df.columns = config["columns"]

    # Preserve the published values as text, including NULLs.
    for column in df.columns:
        if column == "date":
            df[column] = pd.to_datetime(df[column]).dt.strftime("%Y-%m-%d")
        else:
            df[column] = df[column].map(lambda x: None if pd.isna(x) else str(x))

    return df


def connect():
    return psycopg.connect(
        host=os.environ["PGHOST"],
        port=os.getenv("PGPORT", "5432"),
        dbname=os.getenv("PGDATABASE", "postgres"),
        user=os.environ["PGUSER"],
        password=os.environ["PGPASSWORD"],
        sslmode=os.getenv("PGSSLMODE", "require"),
    )


def ingest_dataset(conn, table, config):
    df = read_dataset(config)
    columns = config["columns"]

    # Check that the table exists before attempting to load.
    with conn.cursor() as cur:
        cur.execute(
            "SELECT to_regclass(%s)",
            (f"bronze.{table}",),
        )
        if cur.fetchone()[0] is None:
            raise RuntimeError(
                f"Table bronze.{table} does not exist. Create it from the reviewed SQL file first."
            )

        cur.execute(f"SELECT record_sha256 FROM bronze.{table}")
        existing = {row[0] for row in cur.fetchall()}

        inserted = 0

        for row in df.itertuples(index=False, name=None):
            raw_values = list(row)
            fingerprint = "|".join("" if value is None else str(value) for value in raw_values)
            digest = hashlib.sha256(fingerprint.encode("utf-8")).hexdigest()

            if digest in existing:
                continue

            placeholders = ", ".join(["%s"] * (len(columns) + 3))
            column_names = ", ".join(columns + ["source_url", "source_file", "record_sha256"])

            cur.execute(
                f"INSERT INTO bronze.{table} ({column_names}) VALUES ({placeholders})",
                raw_values + [config["url"], config["file"], digest],
            )
            existing.add(digest)
            inserted += 1

    print(f"{table}: {inserted} new rows (of {len(df)} source rows)")


def main():
    with connect() as conn:
        for table, config in DATASETS.items():
            ingest_dataset(conn, table, config)
        conn.commit()

    print("EIA ingestion completed successfully!")


if __name__ == "__main__":
    main()

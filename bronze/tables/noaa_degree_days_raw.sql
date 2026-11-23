-- bronze.noaa_degree_days_raw
-- Owner: Sravana. Source: NOAA CPC daily weighted degree days,
-- https://ftp.cpc.ncep.noaa.gov/htdocs/degree_days/weighted/daily_data/<year>/<file>
-- Files (2010 onward): StatesCONUS.Heating/Cooling.txt, Population.Heating/Cooling.txt
-- (population-weighted) and UtilityGas.Heating.txt (gas-weighted, heating only).
--
-- As published: one row per line of each file, verbatim, in file order (line_no from 1).
-- Header lines, every region and every day are kept; nothing is parsed, scoped or rejected.
-- Unpivoting, typing and scoping to US/PA/TX/NY/CA happen in silver.
--
-- Re-runs: each load records the file's sha256. The job skips a file when its latest loaded
-- version has the same hash, so a re-run adds no duplicate rows. A file NOAA has updated
-- (e.g. the current year gaining new days) has a new hash and is loaded again as a new
-- version; silver reads only the latest loaded version of each file.
--
-- Safe to re-run: CREATE ... IF NOT EXISTS only, never DROP.

CREATE TABLE IF NOT EXISTS bronze.noaa_degree_days_raw (
    source_url TEXT,
    source_file TEXT,
    file_sha256 TEXT,
    line_no INTEGER,
    raw_line TEXT,
    loaded_at TIMESTAMPTZ DEFAULT NOW()
);

COMMENT ON TABLE bronze.noaa_degree_days_raw IS
'NOAA CPC daily degree-day files, one row per file line, verbatim. Owner: Sravana.';

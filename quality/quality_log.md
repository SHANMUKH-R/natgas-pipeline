# Data quality log

One entry per issue found. Severity: **critical** = the job stops; **recoverable** = logged, the
job continues. Automated checks live next to this file (`quality/<source>_checks.py`).

## NOAA degree days (Sravana)

Checks: `quality/noaa_checks.py`, run automatically after every bronze and silver load.
Results below are from the first full load on 2026-11-22 (85 files, 2010-01-01 to 2026-11-20).

| ID | Check / issue | Severity | Result | Handling |
|---|---|---|---|---|
| NOAA-1 | Missing-value codes or sentinels (blank, `M`, `-9999`, values above 150) in the in-scope rows | recoverable | 0 of 67,848 in-scope values (0 across all regions) | Re-checked after every load; any future one becomes NULL in silver and is counted here |
| NOAA-2 | File structure: Product/Regions/Weights + `Region\|` header, every row has one value per date | critical | 85 of 85 files pass | A bad file stops the silver job; silver is left unchanged |
| NOAA-3 | Gas-weighted HDD exists only for the US and the 9 census divisions (no states, no CDD) | recoverable (design) | Confirmed in `UtilityGas.Heating.txt`, 2010-2026 | US gets both gas- and population-weighted HDD; PA/TX/NY/CA and all CDD use population weighting. `weighting` column says which |
| NOAA-4 | Current-year files change daily, so each run reloads them as a new version | recoverable | Re-run with no NOAA change: 0 new lines, 85 files skipped | Bronze keeps every version (grows by ~146 lines per day of updates); silver reads only the latest version of each file |
| NOAA-5 | Gaps in the daily series; latest day lags the run date | recoverable | 0 missing days in all 11 series; data ends 2026-11-20 on a 2026-11-22 run | `noaa_date_gaps` check logs any gap; silver row count must equal regions x days in bronze (critical, passes: 67,848 = 67,848) |

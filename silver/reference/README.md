# silver/reference

Small, reviewed lookup files that silver jobs read. Each row names its source.

## cftc_release_overrides.csv

Weeks when CFTC did not publish the Commitments of Traders report on its normal Friday, with the
date CFTC rescheduled it to. `silver/jobs/cftc_clean.py` uses these instead of the Friday rule.

| Column | Meaning |
|---|---|
| `report_date` | the report's "as of" date, as it appears in the data |
| `release_date` | the day CFTC scheduled the report for publication |
| `basis` | `cftc_notice`: CFTC stated this date for this report. `cftc_notice_derived`: CFTC stated only a catch-up pattern (for example "one report each Tuesday and Friday"), so the date is worked out from that pattern and, where the notice gives only a week, set to the end of that week so it is never early |
| `source_url` | the CFTC notice the row comes from |
| `note` | which event, and how the date was read |

These are CFTC's published schedules, not confirmed publication timestamps. To add a row, cite the
CFTC notice. The job stops if a `report_date` here does not exist in the data or a `release_date`
is not after its `report_date`.

## eia_storage_release_overrides.csv

Weeks when EIA did not publish the Weekly Natural Gas Storage Report on its normal Thursday, with
the date EIA scheduled it for. `silver/jobs/eia_clean.py` uses these instead of the Thursday rule.

| Column | Meaning |
|---|---|
| `week_ending` | the storage week, as it appears in the data |
| `release_date` | the day EIA scheduled that week's report for publication |
| `basis` | `eia_schedule`: the date is listed on EIA's holiday release schedule |
| `source_url` | the copy of EIA's schedule page the row was read from: the live page (https://ir.eia.gov/ngs/schedule.html) or, for years the live page no longer lists, the latest archived copy that lists the date |
| `note` | the holiday, the normal Thursday, and any earlier date EIA had announced for the same week |

The schedule page lists planned holiday shifts only. An unplanned delay (a weather closure, a
shutdown) would not be on it and has to be added by hand with its own source. A row for a week
that is not in the data yet is allowed and is used once that week is loaded. The job stops if a
past `week_ending` here does not exist in the data, or a `release_date` is not 1 to 14 days after
its `week_ending`.

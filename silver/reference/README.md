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

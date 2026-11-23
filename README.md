# natgas-pipeline

95-815 Data Engineering · Team 5 (Section B2) · **What really moves natural gas prices?**
Pipeline integrating CFTC trader positions, EIA prices/storage, NOAA degree days and
Kalshi/Polymarket odds into PostgreSQL (Supabase) + MongoDB Atlas.

**Read [rules.md](rules.md) first** — data rules, secrets, naming, and the push workflow.

## Setup (once)

```
git clone git@github.com:SHANMUKH-R/natgas-pipeline.git
cd natgas-pipeline
make setup               # needs uv: https://docs.astral.sh/uv/
make hooks               # git pre-commit hooks: ruff, sqlfluff, secret + large-file guards
cp .env.example .env     # fill in the values Shanmukh sent you privately
```

## Workflow

`main` is protected by a pre-commit hook: work on a branch, push it, open a PR; CI
(`.github/workflows/ci.yml`) runs `make check` + unit tests; Shanmukh reviews and merges.

```
git switch -c cftc-ingest     # <source>-<what>
...commit...
git push -u origin cftc-ingest
gh pr create
```

## Layers

| Schema | Meaning | Course term |
|--------|---------|-------------|
| `bronze` | as published, nothing rejected | raw layer |
| `silver` | typed, deduplicated, cleaned, JSON flattened | cleaned / staging layer |
| `gold` | analysis-ready serving tables (M3) | serving layer |

Raw prediction-market JSON lives in MongoDB Atlas; its flattened copy lands in `silver`.

## Commands

```
make help                                   # list everything
make run JOB=bronze/jobs/cftc_ingest.py     # run one job
make check                                  # format check + lint (before every push)
make test
```

## Owners

| Area | Owner |
|------|-------|
| CFTC positions (natural gas + WTI), database, architecture, merges | Shanmukh |
| EIA | Grace |
| NOAA + shared calendar | Sravana |
| Kalshi / Polymarket + MongoDB, PM | Rohan |
| WTI price | **unassigned** |

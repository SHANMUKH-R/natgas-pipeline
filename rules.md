# rules.md — read this before working in this repo (humans and AI agents)

natgas-pipeline integrates trader positioning, gas storage, weather and prediction-market data
to explain what moves US natural gas prices. These rules keep the pipeline trustworthy as it grows.

## 1. Data rules

- **Never fabricate, simulate or "mock" data into the database.** Only real data fetched from the
  documented sources goes in. Test fixtures live in `tests/`, never in a shared schema.
- **Bronze stays as published.** Nothing is rejected, filtered for quality, or "fixed" at the bronze stage.
  Scoping the extract (e.g. only the NG and WTI contracts) is allowed and must be documented.
  Cleaning, types, keys and constraints happen in silver.
- **Never DROP or TRUNCATE a table you do not own.** The free Supabase tier has **no backups**.
  Recovery = re-running the job from the original source files.
- Original source files (EIA .xls, NOAA text, etc.) live in the **shared Drive folder**, not in git.

## 2. Secrets

- Credentials live only in your local `.env` (git-ignored). Copy `.env.example` → `.env` and fill it in.
- Never put passwords, connection strings or API keys in code, commits, chat, prompts to AI tools,
  or shared docs.

## 3. Layout and naming

```
bronze/tables/      table definitions for the raw layer
bronze/jobs/        ingestion jobs: source -> bronze
silver/tables/      table definitions for the cleaned layer
silver/jobs/        cleaning/transform jobs: bronze -> silver
silver/reference/   small reviewed lookup files a silver job reads (each row cites its source)
gold/tables/        serving tables
gold/jobs/          silver -> gold jobs
quality/            quality log + quality checks
analysis/           read-only analysis scripts, one per question: q<N>_<topic>.py
analysis/figures/   the charts those scripts write (PNG)
tests/unit/         tests for parsing/helper functions
tests/integration/  tests that touch the database
```

- Database objects: `<layer>.<source>_<thing>` — e.g. `bronze.cftc_cot`, `silver.eia_storage_weekly`.
- Job files: `<source>_<action>` inside the layer's `jobs/` folder — e.g. `bronze/jobs/cftc_ingest.py`.
- Table definitions must be **safe to re-run** (running them twice must not destroy data).
- Want to experiment? Use your own scratch schema `scratch_<yourname>`, never the shared layers.

## 4. Before you push

```
make check    # Python format + lint, SQL lint (same as CI)
make test
```

- Work on a branch and open a PR; never commit to `main` (a pre-commit hook blocks it).
- Run `make hooks` once per clone so ruff, sqlfluff and the secret/large-file guards run on every commit.
- Do not bypass hooks with `--no-verify` unless the integrator agrees.

Ownership: CFTC + database/architecture = Shanmukh (integrator, reviews merges) · EIA = Grace ·
NOAA + calendar = Sravana · Kalshi/Polymarket + MongoDB = Rohan.

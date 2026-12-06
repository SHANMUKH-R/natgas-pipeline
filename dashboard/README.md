# dashboard

The project site: overview, architecture, the four questions, data quality and team, in one
page-per-section walkthrough (arrow keys or Page Up / Page Down step through it).

Plain HTML, CSS and JavaScript on the [Sesama UI](https://github.com/joyedz/sesamaui) design
system (MIT), which is copied into `vendor/sesama-ui/` with its licence files so the site has
no install step and no network dependency.

## Where the numbers come from

```
gold tables --(export_snapshot.py, read-only)--> snapshot/snapshot.json --> the pages
```

The pages never talk to the database. `export_snapshot.py` reads the serving tables
(`gold.weekly_natgas`, `gold.daily_natgas`, `gold.pm_forecast`, `gold.pm_implied_price`), plus
row counts per layer and the quality log, and writes one JSON file. The site is as fresh as the
last export, and an export is as fresh as the last load of the gold tables.

## Run it

```
uv run python dashboard/export_snapshot.py        # gold -> snapshot/snapshot.json
python3 -m http.server 8790 --directory dashboard # then open http://localhost:8790
```

It has to be served over http; opening `index.html` as a file will not load the modules.

## Publishing

`.github/workflows/site.yml` runs the export every day (and on changes to this folder) and
pushes the site files to the `site` branch. Point a static host (Vercel or Render) at that
branch with no build command and the repository root as the output folder. The workflow is off
until the repository variable `PUBLISH_SITE` is `true` and the `SITE_PG*` secrets hold a
read-only database login.

## Layout

| Path | What |
|---|---|
| `export_snapshot.py` | Reads the serving tables and the quality log, writes the snapshot |
| `lib/data.mjs` | The one place the site gets its data |
| `lib/plots.mjs` | Line, bar and scatter plots (negative values, long series) |
| `app.mjs` | Shell, sidebar, walkthrough order, keys |
| `pages/` | One module per section |
| `site.css` | Page-level styles only; components come from Sesama UI |

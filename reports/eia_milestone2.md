# Milestone 2 — EIA Data Pipeline

**Data source:** U.S. Energy Information Administration (EIA)

For Milestone 2, I implemented the ingestion of two EIA datasets into our shared PostgreSQL database: Henry Hub daily natural gas spot prices and weekly working gas in underground storage.

The Henry Hub dataset contains 5,733 observations, while the weekly storage dataset contains 881 reporting dates and eight published storage series. Both datasets were loaded into the bronze layer, preserving source values as text and retaining source metadata.

I implemented a Python ingestion script using pandas and psycopg, with SHA-256 fingerprints to prevent repeated ingestion of unchanged records. A second execution inserted zero new records, confirming that the duplicate-prevention logic worked for these datasets.

For initial cleaning, I created the Henry Hub silver table, converting dates to PostgreSQL DATE values and prices to NUMERIC values. The resulting table contains 5,733 observations, including one missing price preserved as NULL.

The shared silver storage table currently contains 881 weekly observations for the Lower 48 region. Additional regional series are available in bronze but have not yet been integrated into silver.

**Next steps:** Expand regional storage coverage, add automated validation checks, and integrate the cleaned EIA series with weather, market-positioning, and prediction-market data.

# Implementation log

Chronological record of what was executed, what failed and how it was repaired. Times are UTC. Environment: Apple M1 Pro (arm64, 10 cores, 32 GB RAM, 191 GiB free at start), macOS 26.6.2.

## 2026-10-10 — Phase 1 (M0–M1)

| Time (UTC) | Step | Outcome |
|---|---|---|
| 16:20 | Workspace inspection | `~/Desktop/CivicLens` existed and was empty; no prior repository. Blueprint (13 docs + 3 JSON records) read in full. |
| 16:22 | Tooling inventory | Anaconda Python 3.11.7 (not used), Oracle JDK 22/25 (unsupported by Spark 4.0 docs' tested matrix → not used), Homebrew, AWS CLI 2.36.31 (**no credentials configured**), no Databricks CLI/config, **no Tableau installed**, Docker present (unused). |
| 16:25 | Source/API reachability | NYC count query OK: **22,749,152** rows (blueprint: 22,737,981 on 2026-10-10 00:48 UTC; source grows daily). Census API data query still redirects to `missing_key.html`. Official ACS table-based summary file `acsdt5y2024-b01003.dat` and `Geos20245YR.txt` are downloadable without a key → bulk route chosen. |
| 16:27 | Environment | `brew install uv openjdk@17` → OpenJDK 17.0.20.1 (arm64). `uv` CPython 3.12.15 venv `.venv`. Hashed lock `requirements.lock` via `uv pip compile --generate-hashes`. Pins: pyspark 4.0.4 (latest 4.0.x), duckdb 1.5.6, pandas 2.3.3 (held < 3 for PySpark 4.0/lifelines compatibility), numpy 2.3.5, pyarrow 26.0.0, lifelines 0.30.3, scipy 1.18.1. |
| 16:29 | Spark smoke test #1 | **FAIL** `PYTHON_VERSION_MISMATCH`: Spark workers resolved Anaconda 3.11. Repair: `civiclens.config.spark_env()` pins `PYSPARK_PYTHON`/`PYSPARK_DRIVER_PYTHON` to the venv interpreter. |
| 16:30 | Spark smoke test #2 | **FAIL** `dst_flags_match_python=False`: naive Python datetimes used for the DST dimension were shifted by the driver's local zone when Spark created the DataFrame. Repair: transitions passed as strings and cast explicitly with `to_timestamp_ntz`; session time zone fixed to UTC. |
| 16:31 | Spark smoke test #3 | **PASS** all 7 checks (invalid/null casts, DST flags = zoneinfo, Parquet round trip count/schema, Spark = DuckDB SQL). Spark startup 2.96 s. Record: `artifacts/env_smoke.json`. |
| 16:40 | M0 freeze | `config/analysis.yaml` + `docs/analysis_plan.md` written before any request-level outcome data was acquired; committed (hash below). |

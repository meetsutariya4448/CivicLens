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
| 16:35 | Source revalidation | 44 business columns, all 11 projection fields present; source rows 22,749,152 (+11,171 vs blueprint); **HEAT 2024 = 264,750 (unchanged)**; status Closed 261,783 / Open 2,967 (unchanged); descriptor query succeeded (timed out in planning): APARTMENT ONLY 90,109, ENTIRE BUILDING 174,641; rowsUpdatedAt 2026-10-10 01:38:17 UTC. Note: metadata `columns` array has 48 entries including 4 system columns. |
| 16:36 | Feasibility sample (3 days incl. both DST days) | 2,780 rows, 3/3 stable; contract passed (no dup/missing IDs, strict timestamp format, expected vocabularies). 58 created times in the 2024-11-03 ambiguous hour; **0 in the 2024-03-10 nonexistent hour** (consistent with NY-local assumption A5). |
| 16:36–16:38 | Main cohort `heat2024_20261010T163633Z` | 264,750 rows, 366/366 day partitions stable, revision unchanged, partition sum = scope count pre & post. 101.9 MB raw JSON / 4.77 MB gz. Cutoff C = 2026-10-09 00:00 NY (update-day midnight < acquisition-day midnight). |
| 16:39 | Recent cohort `recent60_20261010T163856Z` | Created [2026-08-10, 2026-10-09) NY; 11,056 rows; 60/60 stable. |
| 16:40 | Engineering scope measured before download | All-311 created 2024: **3,456,770** rows. Estimated 1.33 GB raw JSON (385 B/row measured on cohort), est. 60–200 MB gz; < 5 GB ceiling; RAM 32 GB adequate → acquisition approved under doc 05 ladder. |
| 16:40–16:45 | Engineering extraction `all311_2024_20261010T163935Z` | **3,456,770 rows**, 366/366 stable, partition sum = scope count pre & post; 1,292,226,208 raw bytes / 99,841,464 gz bytes; 288.7 s. |
| 16:44 | Census bulk acquisition | `acsdt5y2024-b01003.dat` (18,313,708 B, Last-Modified 2026-01-29) + `Geos20245YR.txt` (90,707,242 B); 5 county rows validated (names, FIPS, GEOID, positive estimates). All 5 MOEs = −555555555 (controlled estimate). |
| 16:50 | DuckDB SQL chain 01–06 on main cohort | Full-cohort identity audit (planning gate): 264,750 occurrences, 264,750 distinct keys, 0 rejects/conflicts/redundancies. Vocabulary: 2 descriptors, 3 channels, 5 boroughs, 2 statuses. 58 DST-ambiguous creations quarantined. Partition recon initially flagged 5 zero-row days (bug: empty partitions had no loaded row) → fixed to reconcile empty partitions explicitly. Zero-row days: 2024-04-11..14, 2024-07-13. |
| 17:05 | Outcome-blind addendum frozen | Support/coverage computed from counts/weeks only; both primary contrasts → standardize. Committed before survival estimators were run on real data. |

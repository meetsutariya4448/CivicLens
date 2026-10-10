# Reproducibility guide

Two levels of reproduction exist. **Frozen-input reproduction** (recommended) reruns every analysis from the private frozen files and was verified on 2026-10-10. **Re-acquisition** downloads the live source again; because the source is mutable, a new extraction is a new snapshot and its results may differ.

## 1. Environment

```bash
brew install uv openjdk@17            # JDK 17 for Spark (Apple Silicon: arm64 build)
git clone <this repository> CivicLens && cd CivicLens
uv venv --python 3.12 .venv
VIRTUAL_ENV=.venv uv pip sync requirements.lock      # hashed, exact versions
VIRTUAL_ENV=.venv uv pip install -e . --no-deps      # re-run after every `sync` (sync removes it)
.venv/bin/python -m civiclens.run smoke              # 7 Spark/DuckDB/DST smoke checks must pass
```

Pinned core: Python 3.12.15, PySpark 4.0.4, OpenJDK 17.0.20.1, DuckDB 1.5.6, pandas 2.3.3, numpy 2.3.5, pyarrow 26.0.0, lifelines 0.30.3. `civiclens.config.spark_env()` pins `PYSPARK_PYTHON` to the venv interpreter (otherwise other Python installs can be picked up by Spark workers).

## 2. Frozen-input reproduction (no network)

Copy the private inputs (not in Git): `data/raw/` (gzipped page bytes for each snapshot and the Census files), `artifacts/private/manifests/`, `artifacts/private/cutoff_main.json`. Then:

```bash
.venv/bin/python -m civiclens.run all          # ≈ 3–4 min on an M1 Pro, including the Spark stage
.venv/bin/python -m pytest -q                  # integration tests use the frozen data when present
.venv/bin/python -m civiclens.reproduce <original_repo> <this_repo>   # compare two trees
```

`run all` verifies every page hash against its manifest, rebuilds `source_pages`, runs SQL 01–09, the estimators, the 5,000-draw bootstrap (seed 2027), sensitivities, recent cohort, rates, simulation diagnostics, Tableau exports/workbook and figures, then the Spark engineering stage in a separate process.

**Verified result (final, 2026-10-10, clone of commit `e2d58b7`, new venv from the lock):** 49 output files byte-identical (tables, dashboard data, all 7 figures), 6 equal within floating tolerance (below the 1e-8 absolute / 1e-6 relative tolerances of doc 07), workbook identical after path normalization, Hyper extracts regenerated with cell-for-cell parity, Spark = DuckDB on all 9 engine tables; 263 s; tests in the clone 84 passed, 4 skipped (the private S3/Databricks/inventory/benchmark evidence files were intentionally not copied). An earlier run on commit `e97a6f2` gave 47 byte-identical + 7 within 4.3e-14. Evidence: `artifacts/reproduction_evidence.json`, `reports/tables/reproduction_diff.csv`.

Determinism measures: sorted exports (`ORDER BY ALL`), SHA-256-derived workbook ids, named `SeedSequence` streams, exact integer-millisecond durations, gzip `mtime=0`.

Reproduction attempts and fixes are logged in [implementation_log.md](implementation_log.md): a reused Spark JVM ignored the 12 GB heap (fixed by running Spark stages in fresh processes), nondeterministic export order and a coverage-label bug (fixed).

## 3. Re-acquisition (new snapshot)

```bash
.venv/bin/python -m civiclens.run revalidate                       # metadata, schema, cohort counts
.venv/bin/python -m civiclens.run acquire --cohort sample          # validate before the full download
.venv/bin/python -m civiclens.run acquire --cohort main
```

Then copy the new snapshot's `summary.json` cutoff block to `artifacts/private/cutoff_main.json` (as done in the original run) before the recent cohort and analyses. An optional `NYC_APP_TOKEN` is sent as a header, never in URLs or logs. Census data is fetched from the official table-based summary file by `civiclens.geography.acquire_census()`; `CENSUS_API_KEY` enables an API cross-check.

## 4. Platform steps (need your own accounts)

* **AWS S3** (`civiclens.s3_artifacts.run_roundtrip`): requires explicit approval of `docs/aws_resource_plan.md`; creates and deletes everything in one run.
* **Databricks Free Edition** (`civiclens.databricks_run`): `databricks auth login`, then upload to a managed volume and run `notebooks/databricks_validation.py` as a serverless job (smoke then full).
* **Tableau**: open `dashboard/CivicLens.twb` in Tableau Desktop Public Edition (see `dashboard/README.md`).

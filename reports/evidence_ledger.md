# Evidence ledger

Each claim that may appear in the README, memo, report, resume drafts or interviews, with the artifact that proves it. Status: **validated** = executed, re-checked and reproduced; **executed** = ran once with recorded evidence; **blocked** = needs an external step. Private files (`artifacts/private/…`) contain aggregates and run metadata only, but stay out of public release because they include account/run identifiers.

| ID | Claim | Measured value | Artifact | Method / boundary | Status |
|---|---|---|---|---|---|
| C01 | Acquired the full 2024 HPD HEAT/HOT WATER cohort with reconciled partitions | 264,750 rows; 366/366 day partitions stable; pre = post = acquired | `reports/tables/acquisition_summary.csv`; private manifest | Ordered, reconciled extraction; not an atomic snapshot | validated |
| C02 | Full-cohort identity audit | 264,750 distinct keys; 0 rejects/conflicts/redundancies | `reconciliation_checks.csv`, `qa_rollup.csv` | Exclusive occurrence accounting | validated |
| C03 | Nine SQL designs with grain/cardinality checks | 13 reconciliation checks pass; 0 risk-set violations; join conservation | `sql/01–09`, `tests/test_sql.py` | DuckDB 1.5.6 | validated |
| C04 | Overall recorded closure | F(30) 98.86% (98.18–99.41); RMST30 2.06 d (1.82–2.28); median 1.54 d | `group_metrics.csv` | KM; paired week bootstrap 5,000 draws | validated |
| C05 | Closed-only means answer a different question than RMST30 | Closed-only mean capped at 30 d: 1.74 d (n = 261,728 closures); unrestricted closed-only: 1.77 d; RMST30: 2.06 d (n = 264,692, 2,964 open contribute 30 d) | `group_metrics.csv` | Different estimand; open requests excluded | validated |
| C06 | Bronx − Brooklyn standardized RMST30 | −0.68 d (95% −0.87, −0.51; 97.5% Bonf −0.89, −0.49); raw −0.71 | `comparison_metrics.csv` | Fixed pooled weights, 24/24 cells, 100% coverage; observational | validated |
| C07 | PHONE − ONLINE standardized RMST30 | +0.19 d (95% 0.08, 0.28; 97.5% Bonf 0.06, 0.29); raw +0.42 | `comparison_metrics.csv` | 37/40 cells, coverage ≥ 99.86%; observational | validated |
| C08 | Mature-cohort identities verified | max |KM − empirical| 6.9e-13 over 9 groups | `mature_identity_checks.csv` | No censoring before day 30 | validated |
| C09 | Estimator correctness | lifelines parity ≤ 2.1e-13 (real data); SQL risk sets = Python exactly; 26 known-truth unit tests | `results_main.json`; `tests/test_survival.py` | — | validated |
| C10 | Bootstrap shortcut validated | expanded-row vs sufficient-statistic replicates max |Δ| 4.7e-14 | `results_main.json` | Mature cohort only | validated |
| C11 | Recent-cohort censoring demonstration | KM F(30) 94.2% vs naive 83.8% (n = 11,056; 1,581 censored < 30 d) | `recent_cohort_metrics.csv` | Separate cohort; Greenwood IID only | validated |
| C12 | Synthetic coverage diagnostics | 95%: 93.8% / 92.6%; joint Bonferroni 92.4% / 92.3%; informative-censoring bias +4.2 pp | `simulation_diagnostics.csv` | Synthetic only; below nominal disclosed | validated |
| C13 | ACS rates | Bronx 68.0 … Staten Island 5.8 per 1,000; MOE sentinels preserved | `borough_rates.csv`; Census manifest | Official bulk file; controlled estimates | validated |
| C14 | Local PySpark processed 3.46M requests with exact DuckDB parity | 3,456,770 rows; 9 tables, 0 row differences each way | private `engineering_evidence.json` | Spark 4.0.4 local[8] on one Mac — not a cluster | validated (reproduced) |
| C15 | Honest benchmark | DuckDB 5.96 s vs Spark 35.7 s (W4 warm median); Spark slower on all 4 workloads | `reports/benchmark_report.md`; private `benchmark.json` | Same files, 8 threads, outputs equal first | executed |
| C16 | Real S3 round trip with checksums and least privilege | 848 objects / 125.6 MB; 0 SHA-256 mismatches; denials verified; all resources deleted | `docs/cost_cleanup_ledger.md`; private `s3/roundtrip_*.json` | Approved $1 ceiling; cost estimated ≈ $0.005 (bill pending) | executed |
| C17 | Databricks Free Edition processed the same 3.46M requests into managed Delta | 8 Delta tables; schema enforcement (2 probes); idempotent rebuild; exact parity with local Spark | private `databricks/evidence.json` | Serverless DBR 19.9.x / Spark 4.2.0; S3 → local → volume copy, not direct S3 | executed |
| C18 | Clean reproduction | 49 files byte-identical, 6 within floating tolerance, workbook identical (final, commit e2d58b7) | `artifacts/reproduction_evidence.json`, `reproduction_diff.csv` | New venv from lock, frozen inputs | validated |
| C19 | Test suite | 88 passed, 0 failed, 0 skipped (with private evidence present) | `pytest -q` | 4 layers + platform evidence | validated |
| C20 | Local Tableau workbook with five panels | Opened in Tableau Public 2026.2.3; packaged `.twbx` with 6 Hyper extracts identical to the reviewed CSVs (10,515 rows); full-dashboard preview reviewed | `dashboard/CivicLens.twbx`, `dashboard/previews/dashboard_screen_capture.png`, `artifacts/tableau_twbx_inspection.json` | Local, unpublished; preview is a screen capture (no export in this build) | validated |
| C21 | Privacy of public outputs | 0 issues in 47 public CSVs; no source keys in reports/dashboards | `tests/test_data.py::test_public_outputs…` | Minimization + suppression; not a formal guarantee | validated |

**Personal contribution:** all code, SQL, analysis design execution, tests and documents in this repository were produced for this project (with an AI coding assistant); data are public NYC/Census records.

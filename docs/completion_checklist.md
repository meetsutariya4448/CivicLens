# Completion checklist (gates M0–M10)

Status: **PASS** = executed and verified · **PASS (qualified)** = executed with a disclosed limitation · **WITHHELD** = correctly refused by the frozen protocol · **PENDING** = needs a later action. As of 2026-10-10 no gate is FAIL or BLOCKED.

| Gate | Requirement | Status | Evidence |
|---|---|---|---|
| M0 | Frozen RQs, eligibility, estimands, comparisons, support, uncertainty, privacy, resources before outcomes | PASS | `config/analysis.yaml`, `docs/analysis_plan.md`, freeze commit `a99356d`; outcome-blind addendum commit `d806c63` |
| M0 | Environment smoke tests before pinning (Python 3.12 / JDK 17 / PySpark 4.0.4) | PASS | `artifacts/env_smoke.json` (2 failures repaired before passing) |
| M1 | Metadata/schema/count revalidation | PASS | `artifacts/private/revalidation/`; 44 columns; cohort 264,750 (unchanged); source 22,749,152 (+11,171) |
| M1 | Feasibility sample validated before the full download | PASS | 2,780 rows (3 days incl. both DST days) |
| M1 | Full cohort acquired, reconciled, hashed; mutable-source caveat recorded | PASS | 366/366 stable partitions; `acquisition_summary.csv` |
| M1 | Census denominators with provenance | PASS | Official ACS 2024 5-yr table-based file; 5 rows validated; sentinels preserved |
| M2 | Contracts, uniqueness, vocabulary, duplicate/conflict accounting, DST flags | PASS | `reconciliation_checks.csv`; `tests/test_data.py` |
| M3 | Nine SQL designs with cardinality, anti-join, conservation, spine and denominator checks | PASS | `sql/01–09`; `tests/test_sql.py` |
| M4 | KM, 7/30-day closure, exact RMST30, ties/boundaries, mature identities, comparator | PASS | `group_metrics.csv`, `mature_identity_checks.csv`, `tests/test_survival.py` |
| M4 | Primary standardized contrasts with support/coverage rules | PASS | Both supported (24/24, 37/40 cells; coverage ≥ 99.86%) |
| M4 | Paired week bootstrap: 2,000 dev / 5,000 final, 95% + 97.5% Bonferroni, invalid-replicate rule | PASS | `comparison_metrics.csv`; 0 invalid replicates |
| M4 | Four-week block sensitivity | PASS (qualified) / WITHHELD | Raw intervals reported; standardized block intervals withheld (3.5% / 4.2% invalid > 1%) |
| M4 | Optimized bootstrap validated vs expanded rows and lifelines | PASS | max |Δ| 4.7e-14 |
| M4 | Recent 60-day censoring diagnostic (separate) | PASS (qualified) | Cluster intervals withheld (9 weeks < 20); MOBILE F30 withheld |
| M4 | Simulation diagnostics | PASS (qualified) | 95% coverage 92.6–93.8% (in range, below nominal); joint Bonferroni ≈92% (below nominal, disclosed) |
| M5 | Measurement/unknown-date bounds and dependence sensitivities | PASS | `sens_*.csv` |
| M5 | ACS rates, sentinel handling, channel consistency, unknown geography | PASS | `borough_rates.csv`, `rate_checks.csv`; MOE sensitivity withheld (controlled estimates) |
| M6 | Measured all-311 workload, storage estimate before download | PASS | 3,456,770 rows; estimate logged before acquisition |
| M6 | Local PySpark explicit-schema pipeline, partitioned Parquet, no pandas collection of raw data | PASS | `engineering_evidence.json`; 12 month partitions |
| M6 | Spark vs DuckDB parity before timing; honest benchmark | PASS | 9 tables identical; `reports/benchmark_report.md` (Spark slower) |
| M7 | Real S3 round trip after approval; checksums; permissions; cost; cleanup | PASS | `docs/cost_cleanup_ledger.md`; all resources deleted and verified |
| M7 | S3 actual charge | PENDING | AWS billing lag; check the free Bills page after 2026-10-12 (no paid API per instruction) |
| M7 | Databricks Free: smoke → bounded import, Spark SQL/DataFrame, managed Delta, schema enforcement, idempotency, history, parity | PASS | `artifacts/private/databricks/evidence.json`; full 3.46M rows, exact parity |
| M8 | Tableau: five panels, local workbook, extracts, preview, metric dictionary, export tables, privacy audit | PASS (qualified) | `dashboard/CivicLens.twbx`; preview is a screen capture (no export in Tableau Public 2026.2.3); cosmetic items listed; not published |
| M8 | Figures, technical report, memo, case study, limitations, README | PASS | `reports/`; 7 figures reviewed |
| M9 | Test layers (contracts, SQL, estimators, bootstrap, simulation, platform evidence, idempotency, E2E) | PASS | 88 passed, 0 failed, 0 skipped |
| M9 | Clean reproduction in a new environment from frozen inputs | PASS | Final: 49 byte-identical, 6 within tolerance (commit `e2d58b7`) |
| M9 | Numerical-claim audit | PASS | `claim_audit.csv`: 35/35 |
| M10 | Evidence ledger, 3 resume drafts, 40 answers, 10 hard topics, walkthroughs | PASS | `reports/evidence_ledger.md`, `resume_bullet_drafts.md`, `interview_notes.md` |
| M10 | Actual resume edited | Not authorized; not done | — |
| — | Public publication (GitHub / Tableau Public) | Not authorized; not done | — |

# Deliverables index

Package: `dist/CivicLens_v1.0.zip` (built with `git archive` from the tagged commit; excludes `data/`, `artifacts/private/`, environments and caches). Per-file SHA-256 values are in `dist/SHA256SUMS.txt`.

| Area | Deliverable | Path |
|---|---|---|
| Overview | README with results and platform evidence | `README.md` |
| Findings | Executive memo · Technical report · Case study | `reports/executive_memo.md` · `reports/technical_report.md` · `reports/case_study.md` |
| Plan | Frozen SAP (YAML + prose) incl. outcome-blind addendum | `config/analysis.yaml` · `docs/analysis_plan.md` |
| Data | Data dictionary · Rights, attribution, assumptions | `docs/data_dictionary.md` · `docs/rights_and_assumptions.md` |
| Code | Acquisition, quality, time, cohorts, geography, survival, compare, uncertainty, sensitivity, simulation, Spark, S3, Databricks, Tableau, reporting, audit, run | `src/civiclens/` |
| SQL | Nine analytical designs + engineering aggregates | `sql/01–10` |
| Databricks | Validation notebook (Databricks source format) | `notebooks/databricks_validation.py` |
| Tables | 50+ reviewed aggregate tables | `reports/tables/` |
| Figures | 7 report figures | `reports/figures/` |
| Dashboard | Packaged workbook, workbook XML, Hyper extracts, aggregate CSVs, metric dictionary, preview | `dashboard/` |
| Tests | 88 tests across data/time, SQL, estimators, bootstrap, simulation, platform, pipeline, Tableau | `tests/` |
| Engineering | Benchmark report · AWS plan · Cost & cleanup ledger | `reports/benchmark_report.md` · `docs/aws_resource_plan.md` · `docs/cost_cleanup_ledger.md` |
| Reproduction | Guide · evidence · diff table · lock | `docs/reproducibility.md` · `artifacts/reproduction_evidence.json` · `reports/tables/reproduction_diff.csv` · `requirements.lock` |
| Governance | Implementation log · Deviations (D01–D16) · Completion checklist · Final quality audit | `docs/` |
| Career | Evidence ledger · Resume bullet drafts (not applied) · 40 interview answers + walkthroughs | `reports/evidence_ledger.md` · `reports/resume_bullet_drafts.md` · `reports/interview_notes.md` |

Private (kept locally, never packaged): frozen raw pages and manifests (`data/raw`, `artifacts/private/manifests`), request-level Parquet (`data/processed`), run evidence (`artifacts/private/{results_main,engineering_evidence,benchmark}.json`, `artifacts/private/s3/`, `artifacts/private/databricks/`).

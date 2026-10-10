# Deviations register

Every departure from the blueprint (docs 01–13) or from the frozen SAP v1.0, with reason and consequence. "Blueprint" refers to the planning package; "SAP" to `docs/analysis_plan.md`.

| ID | Date (UTC) | Area | Blueprint / SAP said | What was done | Why | Consequence |
|---|---|---|---|---|---|---|
| D01 | 2026-10-10 | Environment | Python 3.12 / JDK 17 / PySpark 4.0.x | As specified (3.12.15 / 17.0.20.1 / 4.0.4); pandas held at 2.3.3 | pandas 3.x untested with PySpark 4.0 / lifelines | None on results |
| D02 | 2026-10-10 | Census access | Key or verified official bulk data | Official ACS table-based summary file (www2.census.gov), no key | API still requires a key; bulk file is the same official 2024 5-year estimates | Values cross-checkable against the API if a key is supplied later |
| D03 | 2026-10-10 | Time handling | Engines must not choose DST offsets silently | One DST-transition dimension (from tzdata) drives identical SQL arithmetic in DuckDB/Spark/Databricks; zoneinfo is the reference | Avoid engine tz-database drift; found Spark local-zone shift in smoke test | Cross-engine time parity is testable exactly |
| D04 | 2026-10-10 | Frozen config syntax | — | Moved `high_volume_week_rule` out of the `sensitivities` YAML list into `sensitivity_rules` | Frozen file failed to parse (mapping key inside a list); rule text unchanged | Syntax-only; no substantive change. Freeze commit a99356d retains original text |
| D05 | 2026-10-10 | SQL Q1 | Partition reconciliation | Empty (0-row) partitions reconciled by explicit `rows=0` rule | First implementation reported 5 empty days as unreconciled | Correctness fix; no data change |
| D06 | 2026-10-10 | High-volume-week rule | Frozen count-only rule | Applied as frozen although it flags April weeks for seasonal reasons | No post-hoc rule tuning | Sensitivity population differs from a pure "spike" exclusion; disclosed |
| D07 | 2026-10-10 | Recent cohort | SAP §3: withhold recent metrics if support/independence weak | Operational rule fixed before the recent cohort was analysed: report KM F(h)/RMST(h) only if ≥ 50 requests are at risk at h; cluster-bootstrap intervals only with ≥ 20 creation-week clusters, otherwise Greenwood IID reference only | SAP did not give a numeric threshold | Recent cohort (≈9 weeks) gets no cluster-bootstrap interval by construction |
| D08 | 2026-10-10 | Invalid-replicate rule scope | Rule applies to standardized intervals | Initial code also applied the cell-based mask to raw intervals; corrected | Raw estimates use no cells | Raw 4-week block intervals now reported; standardized block intervals withheld (3.5% / 4.2% invalid) |
| D09 | 2026-10-10 | Modules | Compact tree in doc 12 | Added `study.py` (orchestration), `sensitivity.py`, `simulate.py`, `smoke.py` | Keep estimator modules single-purpose | None on results |

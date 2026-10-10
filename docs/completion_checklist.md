# Completion checklist (gates M0–M10)

Status legend: PASS (executed and verified) · FAIL · SKIP (deliberately not run, with reason) · BLOCKED (external dependency) · PENDING (not yet reached).

| Gate | Requirement | Status | Evidence |
|---|---|---|---|
| M0 | Frozen RQs, eligibility, estimands, comparisons, support, uncertainty, privacy, resources before outcomes | PASS | `config/analysis.yaml`, `docs/analysis_plan.md`, freeze commit |
| M0 | Environment smoke tests before pinning | PASS | `artifacts/env_smoke.json` |
| M1 | Metadata/schema/count revalidation | PENDING | |
| M1 | Feasibility sample validated | PENDING | |
| M1 | Full cohort acquired, reconciled, hashed | PENDING | |
| M1 | Census input acquired with provenance | PENDING | |
| M2 | Contracts, uniqueness, vocabulary, duplicate/conflict accounting | PENDING | |
| M3 | Nine SQL designs with cardinality/conservation checks | PENDING | |
| M4 | KM/RMST/comparisons/bootstrap validated | PENDING | |
| M5 | ACS rates with sentinel handling | PENDING | |
| M6 | Local PySpark measured workload + DuckDB parity | PENDING | |
| M7 | Real S3 round trip (approval required) | PENDING | |
| M7 | Databricks Free + managed Delta (account required) | PENDING | |
| M8 | Tableau local workbook + previews (install required) | PENDING | |
| M8 | Report, memo, case study | PENDING | |
| M9 | Test layers, clean reproduction, benchmark | PENDING | |
| M10 | Evidence ledger, bullets, 40 answers, walkthroughs | PENDING | |

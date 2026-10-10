# Final quality audit (2026-10-10)

## Checks run and results

| Check | Result |
|---|---|
| Test suite (`pytest -q`) | **88 passed, 0 failed, 0 skipped** (integration and platform-evidence tests ran against the private evidence) |
| Clean reproduction (fresh clone, new venv, frozen inputs) | 49 byte-identical, 6 within tolerance, workbook identical (path-normalized), engine parity |
| Numerical-claim audit (`civiclens.audit`) | 35/35 headline numbers in README, memo, report and benchmark recomputed from artifacts |
| Privacy scan of public CSVs (47 files) | 0 issues (no forbidden columns, request keys, source timestamps, secrets or 1–10 counts) |
| Request keys in reports/dashboard text | 0 of 264,750 source keys present |
| Packaged Tableau workbook | 6 extracts equal the reviewed CSVs cell-for-cell; 0 keys; 6 local `directory=` paths (remove before publication) |
| Figures | 7 figures visually reviewed; layout issues fixed (caption overlaps, gridlines, clipped labels) |
| SQL contracts | All table keys unique; reconciliation, risk-set, geography and rate checks pass on real and synthetic data |
| Cloud cleanup | S3 bucket, objects, IAM user, key and policy absent (SDK and separate CLI verification) |
| Credentials | None in Git, logs, notebooks, reports or workbook (AWS key held in memory and deleted; Databricks token only in `~/.databrickscfg`) |

## Defects found during the build and fixed

| # | Defect | How found | Fix |
|---|---|---|---|
| 1 | Spark workers used Anaconda Python 3.11 | Smoke test | `PYSPARK_PYTHON` pinned to venv |
| 2 | DST dimension shifted by Spark driver zone | Smoke test | String inputs + explicit `TIMESTAMP_NTZ` |
| 3 | Frozen config YAML syntax error | First load | Syntax-only fix (D04) |
| 4 | Empty partitions flagged unreconciled | Partition recon | Explicit empty-partition rule (D05) |
| 5 | Invalid-replicate mask applied to raw intervals | Result review | Standardized-only (D08) |
| 6 | Month composition derived from creation week | Code review | Per-request NY month |
| 7 | Root user cannot assume IAM roles | AWS plan review | Least-privilege IAM user, in-memory key (D11) |
| 8 | `aws login` provider needed `botocore[crt]`; cleanup crashed on client creation | First S3 attempt (no resources created) | Dependency added; cleanup made failure-safe and tested |
| 9 | Reused Spark JVM ignored 12 GB heap (OOM) | Clean reproduction #1 | Fresh-process Spark stages + guard |
| 10 | Nondeterministic export order; randomized workbook ids | Reproduction diff | `ORDER BY ALL`; deterministic ids (later removed by Tableau repair) |
| 11 | Coverage columns read by row position | Reproduction diff | Explicit group labels |
| 12 | Closed-only comparators computed from capped data | Pre-report number audit | All recorded closures, uncapped D (D12) |
| 13 | Workbook rejected by Tableau (`simple-id`, empty `slices`, missing viewpoints, live CSV) | User opening in Tableau | Repaired in a parallel session and preserved (D15) |

## Known limitations that remain (by design or external)

* Scientific: closure ≠ repair; no reopening history; standardization covers four attributes; week-cluster intervals under-cover modestly in synthetic tests; NY-time assumption.
* Platform: local Spark is single-machine and slower than DuckDB here; Databricks used a bounded copy, not direct S3; S3 actual bill not yet observable.
* Dashboard: preview is a screen capture (no export in this Tableau build); cosmetic items (labels, axis titles, legend); local paths to strip before any publication.
* Source: April 11–14, 2024 zero-request days unexplained.

## Not done (requires separate authorization)

Publishing to GitHub or Tableau Public; editing the actual resume; any paid AWS/Databricks usage or plan upgrade.

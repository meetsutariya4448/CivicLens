# Case study: CivicLens

## The problem

City dashboards often report "average days to close" over closed requests. For a housing agency, that hides the requests that are still open and mixes in case-mix differences between boroughs and intake channels. I wanted to measure recorded closure of NYC heat/hot-water complaints in a way that counts open requests, compares groups fairly, and stays honest about what administrative records can show.

## Approach

1. **Freeze before looking.** Three research questions, eligibility rules, two primary contrasts, support thresholds, bootstrap settings and privacy rules went into `config/analysis.yaml` and a Git commit before any closure time was downloaded. A second, outcome-blind addendum fixed vocabularies and supported cells using counts only.
2. **Acquire like evidence.** 366 day partitions, each with record counts and source-revision checks before and after, plus SHA-256 hashes of the exact response bytes. Only 11 fields; no addresses or coordinates.
3. **One row per request, proven.** Exclusive accounting (raw = rejects + conflicts + duplicates + canonical) and a reason ledger that is never joined additively. DST-aware time rules were shared by DuckDB, Spark and Databricks.
4. **Censoring-aware metrics.** Kaplan–Meier, closure by day 7 and 30, and RMST30. The 2024 cohort is fully mature, so I showed that KM equals the empirical fraction there, and used a separate recent cohort to demonstrate real censoring.
5. **Fair comparisons.** Direct standardization with frozen pooled weights, a paired creation-week bootstrap, Bonferroni intervals for the two primary contrasts, and rules to withhold estimates when support is weak.
6. **Platform evidence, honestly scoped.** Local PySpark on 3.46M records with row-level DuckDB parity; a matched benchmark; a real S3 round trip under a $1 ceiling; Databricks managed Delta on the S3-downloaded copy; a clean reproduction from a fresh environment.

## Findings

* 98.9% of requests were recorded closed within 30 days. RMST30 was 2.06 days; the closed-only mean was 1.74 days with durations capped at 30 (1.77 days unrestricted), a different estimand that leaves out open requests.
* Bronx − Brooklyn: −0.68 days standardized (raw −0.71). Case mix doesn't explain the gap.
* Phone − Online: +0.42 days raw, +0.19 standardized. Mostly case mix.
* Reported-request rates ranged from 5.8 to 68.0 per 1,000 residents. That reflects reporting, not need.
* In the recent cohort, ignoring censoring understated 30-day closure by about 10 points (83.8% vs 94.2%).

## What went wrong and how I caught it

* **Spark ignored a DST lookup table's wall-clock times.** Naive Python datetimes were shifted by the driver's time zone, so every DST time looked "ok". A smoke test caught it; I fixed it with explicit `TIMESTAMP_NTZ` casts.
* **First clean reproduction ran out of memory.** A Spark JVM started earlier had silently kept a 1 GB heap. I fixed it with fresh processes and a guard.
* **Reproduction diffs exposed a real bug.** Dashboard coverage values were read by row position from an unordered table.
* **Number audit before writing caught a wrong comparator.** The closed-only comparator had been computed from horizon-capped data.
* **Blueprint vs AWS reality.** The planned "assume a role" design can't work from root credentials. I switched to a least-privilege IAM user whose key existed only in memory, with independently verified cleanup.

## Honest limits

Closure isn't repair. Current records can't recover reopenings. Standardization covers only four observed attributes. Week-cluster intervals are approximate (≈92–94% coverage in synthetic tests). Local Spark is one machine, and DuckDB was faster. The Databricks run used a copied import, not a live S3 connection.

## Tools

Python 3.12, DuckDB, PySpark 4.0, lifelines, pandas, Matplotlib, pytest, AWS S3 (boto3), Databricks Free Edition with Delta Lake, Tableau Public desktop (local packaged workbook with Hyper extracts; unpublished), Git.

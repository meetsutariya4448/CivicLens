# Interview notes: walkthroughs and answers to the 40 questions

Answers use this project's actual results. Numbers come from `reports/tables/` (see [evidence_ledger.md](evidence_ledger.md)). HARD questions are marked ★ and followed by a worked exercise.

## Walkthroughs

### One minute

"I studied how NYC's housing agency records closure of heat and hot-water complaints, because averages that only include closed requests hide the ones still open. I froze the analysis plan first, then pulled all 264,750 requests from 2024 with reconciled, hashed partitions and verified one row per request with SQL. With Kaplan–Meier and the 30-day restricted mean, recorded closure is fast: 98.9% within 30 days, and RMST30 is 2.06 days. Averaging closed requests only gives 1.74 days capped at 30 days, or 1.77 unrestricted, because it leaves out the open ones. My two pre-chosen comparisons used a fixed case mix and a paired week bootstrap. Bronx requests had 0.68 fewer days without a recorded closure than Brooklyn, and adjustment didn't explain it. Most of the phone-vs-online gap was case mix: 0.42 days raw, 0.19 days adjusted. On the engineering side, 3.46 million 2024 records ran through DuckDB, local PySpark and Databricks Delta with exact parity, plus a verified S3 round trip. Closure here is an administrative marker, not a repair, and the differences aren't causal."

### Five minutes

| Time | Topic | Show |
|---|---|---|
| 0:00–0:45 | Decision and population: hypothetical HPD analyst; HPD HEAT/HOT WATER 2024; requests ≠ incidents; closure ≠ repair | Memo first paragraph |
| 0:45–1:30 | Snapshot and grain: 366 day partitions, pre/post counts, SHA-256; 0 duplicate IDs; 58 DST-ambiguous creations quarantined; Apr 11–14 zero-request gap | `exclusion_flow.csv`, fig 1 |
| 1:30–2:30 | KM/RMST: mature cohort, so KM = empirical (identity verified); RMST30 2.06 vs closed-only 1.74 (capped at 30) / 1.77 (unrestricted) | Fig 2, fig 3 |
| 2:30–3:20 | Comparisons: support 24/24 and 37/40 cells; raw vs standardized; Bonferroni intervals; block sensitivity; synthetic coverage 92–94% | Fig 4 |
| 3:20–4:10 | Engineering: Spark/DuckDB parity on 3.46M rows, honest benchmark (DuckDB 6× faster), S3 round trip with denials, Databricks Delta with schema/idempotency tests, clean reproduction | Benchmark + cost ledger |
| 4:10–5:00 | Recommendation: review closure-recording practice; fix the April gap; get inspection outcomes before talking about repair or equity | Memo recommendations |

### Technical deep dive

1. **A grain-changing join.** `quality_reasons` has one row per (request, reason). One synthetic request has two reasons. Join it directly to requests and that request is counted twice. I aggregate reasons to one row per request first (`request_quality`), and a test asserts that `request_quality` has the same row count as `requests_snapshot`.
2. **Trace one request.** One request created 2024-11-03 01:30 falls in the repeated fall-back hour. `tz_status = ambiguous`, so it gets no UTC instant and is quarantined from durations. It still counts in volume and rates, and it appears in the date-only sensitivity.
3. **Derive RMST.** S(t) is a step function. RMST30 is the sum of S(t_{j−1}) × (t_j − t_{j−1}) over event times up to 30, plus the last segment to 30. With no censoring before 30, that equals mean(min(D, 30)).
4. **Week resampling.** There are 53 Monday-start weeks. Each draw samples weeks with replacement, carries both groups' requests, and keeps the cells and weights fixed. Contrasts are recomputed from week-level sufficient statistics, which I validated against expanded rows to 4.7e-14.
5. **Fixed weights and a sparse cell.** In the channel comparison, three Staten Island Q2/Q3 cells had 20–62 requests in one group, below the 50 minimum. They're excluded; coverage stays above 99.86%, so the contrast is reported, not withheld.
6. **A cross-runtime mismatch.** In the first smoke test, a Spark DST lookup built from naive Python datetimes was shifted by the driver's local zone, so every DST time came back "ok". The fix was string inputs cast explicitly to `TIMESTAMP_NTZ`. Later, Spark (4.0.4 local) and Databricks (4.2.0 Photon) produced identical xxhash64 fingerprints.
7. **A failure I fixed.** The first clean reproduction ran out of Spark memory, because a JVM started by the smoke test ignored the 12 GB heap. Comparing outputs then caught a coverage column read by row position from an unordered table.

## SQL and analytical modeling

**Q01 — What is the grain of your tables?** `source_pages` is one raw occurrence `(snapshot, page, row)`; IDs can repeat there. `requests_snapshot` is one canonical request per `(snapshot, unique_key)`. `analysis_requests` is one eligible request per analysis. Result tables have their own keys, e.g. `comparison_metrics` is `(comparison, estimate type, group, metric)`. Every key is tested for uniqueness in `test_sql.py`. Conflicting IDs (none in 2024) would sit in a separate ledger, never in the canonical table.

**Q02 — Where do CTEs help or hide mistakes?** They name steps (scope, flags, aggregation) so each step's grain is readable. In `03_cohorts.sql`, the `flags` CTE builds an array of reasons that is unnested into the ledger. A CTE doesn't materialize anything or prove correctness, though, so I assert row counts after each step instead of trusting the structure.

**Q03 — How do window functions support deduplication?** `ROW_NUMBER() OVER (PARTITION BY unique_key ORDER BY page_id, row_ordinal)` is used only for IDs whose payload hash is the same across occurrences. The order is provenance position, never closure date. IDs with different payloads are quarantined whole. In 2024 there were no duplicates at all, but the fixture test covers both cases.

**★ Q04 — How could a Census join silently change estimates?** A duplicate county row doubles every matched request. That inflates counts and, if it happens before the survival step, the risk sets and reference weights too. My test inserts a duplicate Bronx row: `census_vintage_geoid_unique` fails and `geo_join_qa` shows rows_post > rows_pre. In production I aggregate numerators to borough level before joining, check that the dimension is unique first, and compare totals before and after the join.
*Exercise:* take 3 requests in the Bronx and 2 identical Bronx county rows. The join yields 6 rows, so the count and "n at risk" double. Python's `validate_census` raises on the duplicate before any rate is computed.

**Q05 — Why can COUNT(*), COUNT(closed_date) and COUNT(DISTINCT key) differ?** `COUNT(col)` skips NULLs and `DISTINCT` collapses repeats. Here: 264,750 rows, 261,783 with a closed date (2,967 Open), and 264,750 distinct keys. Each answers a different question, so `qa_rollup` reports them separately with numerator and denominator.

**Q06 — How do you build a 2024 cohort across timestamps and DST?** Use a half-open range [2024-01-01, 2025-01-01) on NY local floating time, a strict parse, and DST flags from one transition table. UTC is only for elapsed time; weeks, quarters and months use the NY calendar. Ambiguous and nonexistent times get no guessed offset. There were 58 ambiguous, 0 nonexistent.

**Q07 — How do monthly percentages add up?** Use disjoint rows with an explicit UNKNOWN category, one denominator, and no mixing of subtotal rows with detail rows. `volume_composition.csv` is month × borough × channel × descriptor. Small cells are suppressed with complementary suppression, so published sums come out slightly low (e.g. January is 11 short), and that is documented.

**★ Q08 — Why can a Tableau filter make correct RMST wrong?** Filtering precomputed rows doesn't bring back the risk sets, the counts or the fixed weights. Averaging two groups' RMST without weights, or adding up CI endpoints, is not the RMST or the interval of the union. RMST *is* linear in a fixed-weight mixture, and in this mature cohort count-weighted capped means pool correctly, but the interval still needs the paired bootstrap. My workbook only lets you pick complete presets, and `validate_marks()` proves one row per mark.
*Exercise:* Bronx RMST30 1.70 (n = 95,473) and Brooklyn 2.42 (n = 68,371). An unweighted average gives 2.06; the correct count-weighted mature pooling gives (1.70×95,473 + 2.42×68,371)/163,844 ≈ 2.00. Neither has an interval until it's recomputed from the week draws.

## Spark, Delta and cloud execution

**Q09 — What does lazy evaluation change about timing?** Building the DataFrame takes about 0 s; the work happens at the write. I time the write plus a read-back, and Spark session start is timed separately (3.8 s).

**Q10 — Which operations shuffle?** The `groupBy(unique_key)` for key groups, `countDistinct(payload_hash)`, the `row_number` window partitioned by key, the reason aggregation, and the join back to requests. The DST table and borough/Census dimensions are broadcast.

**Q11 — Spark partitions vs Parquet folders?** Task parallelism (32 shuffle partitions, AQE on) is different from storage layout (`partitionBy("created_month")` gives 12 files of ~36 MB). I avoided partitioning by ID or borough, which would create thousands of tiny files.

**Q12 — Why an explicit schema?** It keeps types stable, keeps raw strings intact, and makes parse failures visible as NULL + reason. I read raw pages as `array<map<string,string>>`, so unexpected keys are *detected* (`unexpected_fields`) instead of being silently dropped by a struct schema.

**★ Q13 — How did you compare DuckDB and Spark honestly?** Same 366 Parquet files, same SQL semantics, 8 threads each, outputs checked equal before timing, 1 cold + 3 warm runs, startup recorded separately. DuckDB won everything: full pipeline 5.96 s vs 35.7 s; dimension join 0.033 s vs 2.12 s. Spark's per-task and shuffle overhead dominates on one machine with 3.5M rows. That supports no claim about clusters.
*Exercise:* if I had timed Spark's lazy `transform()` without a write, it would have returned almost instantly, because no data is read until an action runs. Without the read-back I could also have timed a different, unmaterialized object.

**Q14 — What does Delta add beyond Parquet?** A transaction log, atomic commits, schema enforcement and version history. On Databricks, an extra column was rejected with `DELTA_METADATA_MISMATCH`, a bad type with `CAST_INVALID_INPUT`, and `DESCRIBE HISTORY` shows v0 and v1. Delta doesn't make the data correct; my quality rules do that.

**Q15 — Does a Delta version guarantee reproducing past results?** No. VACUUM/retention can remove old files, and the input files and config have to exist too. My reproduction relies on frozen hashed inputs plus the code commit, not on table versions.

**Q16 — What makes a rerun idempotent?** The same frozen input and config give the same logical rows, using overwrite rather than append. On Databricks I rebuilt `request_quality`; v0 `EXCEPT ALL` v1 = 0 rows both ways (3,456,770 rows). The version number changes; the contents don't.

**★ Q17 — What does the Free Edition + S3 route demonstrate?** Three separate actions. (1) A real private S3 round trip: 848 objects, SHA-256 verified, access denials checked, everything deleted. (2) An explicit local copy of the *S3-downloaded* files into a Databricks managed volume, each file hash-checked against the manifests in the notebook. (3) Serverless Spark processing of all 3.46M rows into managed Delta, with exact parity. It does *not* show a direct S3 → Databricks connection or a production lakehouse.
*Exercise:* only these arrows have evidence: NYC API → local files → S3 → local download → volume → Delta. "S3 → Databricks" does not.

**Q18 — How do you prove the S3 work was real?** The bucket name, region and settings read back from AWS. S3-computed FULL_OBJECT SHA-256 values matched the local hashes (848/848), re-downloaded files were re-hashed, and access was denied where expected (403 anonymous; AccessDenied for out-of-prefix and HTTP). The cleanup was verified by a separate CLI call (HeadBucket 404). The bill can only be confirmed after AWS's billing lag.

**Q19 — Why not use ETag as a checksum?** ETag is MD5-like for single-part uploads and composite for multipart, and it isn't a SHA-256. I sent `ChecksumSHA256` on each PUT so S3 validated it server-side, then re-hashed the downloaded bytes myself.

**Q20 — How do you control cost and credentials?** The plan was approved with a $1 ceiling. Script limits: ≤ 2 GB, ≤ 2,000 objects, no overwrites. It ran once and cleanup is in a `finally` block; the key is deleted first, independently. The operator's key lived only in memory. No paid billing APIs. The estimated cost is ≈ $0.005. Budget alerts don't cap spending, so I relied on limits and deletion instead.

## Event-time statistics and comparative inference

**★ Q21 — Which missing closure dates are valid right censoring?** Only coherent nonclosed statuses (Open etc.) with no date, censored at the cutoff. A Closed status with no date, a nonclosed status with a date, a close before creation, an unknown status, or a DST-ambiguous time each have their own quarantine reason. In 2024: 2,964 eligible requests were Open (censored at C); 0 closed-without-date; 0 conflicts.
*Exercise:* for Open + no date → censored at C. For Closed + no date → quarantined (event happened, time unknown) and included in the worst-case bounds. For Open + date → conflict (a reopen? stale status?); quarantined, with sensitivity A/B. For close < create → quarantined, never clamped. None of the historical status can be recovered from the current record.

**Q22 — What does the KM curve estimate here?** The probability that a request does not yet carry a recorded closure marker t days after creation, within this cohort, assuming independent censoring. Overall: S(7) = 1.36%, S(30) = 1.14%.

**Q23 — How are ties and the day-30 boundary handled?** Durations are integer milliseconds, so ties are exact. Events at time t use the full risk set at t, before censorings. A closure at exactly 30 days counts as closed by 30. Hand-worked fixtures check all of this, and lifelines matches to 1e-12.

**★ Q24 — When does RMST30 equal a capped mean, and why does a closed-only mean differ?** When nobody is censored before 30, RMST30 = mean(min(D, 30)) over everyone, with open requests contributing 30, and KM F = the empirical CDF. I verified this to 6.9e-13. Closed-only capped mean = 1.74 vs RMST30 = 2.06: same horizon, different population (the 2,964 open requests are dropped). The unrestricted closed-only mean of 1.77 adds a horizon difference too. In the recent cohort, KM RMST30 is 3.47 vs a closed-only 1.70, which is where censoring really matters.
*Exercise:* three requests closed at 1, 2 and 5 days plus one open → RMST30 = (1+2+5+30)/4 = 9.5; closed-only = 2.67.

**Q25 — What assumptions allow the KM interpretation?** Censoring has to be independent of closure time within each group, and the event has to be measured correctly. Informative censoring breaks it: my synthetic case showed +4.2 pp bias in F(30). Unknown reopenings and lost closure records can't be detected from current data.

**Q26 — Why not just drop unresolved requests?** That conditions on being closed. In the recent cohort, KM F(30) is 94.2% against a naive "all requests in the denominator" figure of 83.8%, and the closed-only mean is 1.70 against RMST30 3.47. Censoring keeps their time at risk without inventing a closure.

**★ Q27 — Why bootstrap creation weeks, and what does that not solve?** Requests created in the same week share weather, staffing and backlog shocks, so I resample the 53 weeks with both groups together. What it doesn't fix: building/landlord dependence across weeks, confounding, reporting selection, or recording bias. With 53 clusters the percentile intervals under-cover a bit (92.6–93.8% in synthetic checks). The 4-week block sensitivity widened the raw intervals by 47–64%.
*Exercise:* draw weeks [3, 3, 17, 40, …]. Week 3 counts twice for both Bronx and Brooklyn, and the contrast is recomputed with the same fixed weights.

**Q28 — Why must raw and standardized differences share the same draws?** Pairing preserves the covariance between groups and methods. Independent draws would break the pairing and inflate the variance. Cells and weights are fixed, so the interval is conditional on the observed reference mix. Invalid replicates: 0 in the final week bootstrap. The block bootstrap was 3.5–4.2% invalid, so its standardized intervals are withheld under the frozen > 1% rule.

**Q29 — Would a Cox model strengthen the project?** Not automatically. A hazard ratio is neither a day-30 probability nor an RMST difference, and it needs a proportional-hazards check. Direct standardization answers the frozen question with fewer assumptions.

**★ Q30 — What if a stratum is missing in one group?** There's no support there, so the cell is excluded, never filled with zeros. Rule: ≥ 50 requests and ≥ 8 weeks in each group-cell plus ≥ 30 days of follow-up; withhold the whole contrast if either group's coverage falls below 80%. Here, 3 Staten Island cells failed and coverage was ≥ 99.86%. No fallback coarsening.
*Exercise:* if Brooklyn had only 40 PHONE-Q3-APARTMENT requests, that cell would drop out, and the Bronx's coverage would fall by that cell's share. If coverage went below 80%, the comparison would be withheld rather than re-binned after seeing results.

**Q31 — How do the two standardizations differ?** Borough uses descriptor × quarter × channel (24 cells); channel uses descriptor × quarter × borough (40 cells, 37 supported). Different reference populations mean the two contrasts aren't on a common scale, and both are adjusted associations.

**Q32 — Why only two primary contrasts?** Both were pre-specified with large support, and two keeps multiplicity manageable: 97.5% Bonferroni intervals for the pair. Other boroughs and MOBILE stay descriptive. In synthetic checks the joint coverage was ≈ 92%, so the family interval is approximate.

## Denominators, communication and limits

**Q33 — Why boroughs → counties instead of ZIPs?** The borough-to-county mapping is exact and matches ACS county denominators. ZIP codes aren't ZCTAs. I verified the 5 GEOIDs and names against the Census geography file.

**★ Q34 — What uncertainty does the ACS MOE add?** In general, a 90% MOE gives a population-only sensitivity (rate at P ± MOE), which is not a full rate CI. Here all five counties carry −555555555, a controlled estimate where a sampling MOE is "not applicable". So I preserved the sentinel, withheld MOE propagation, and labeled it that way instead of dividing by 1.645 or treating it as zero. The 2020–2024 five-year estimate isn't a 2024 headcount either.
*Exercise:* a valid MOE of 10,000 on 1,404,779 would give 67.5–68.5 per 1,000 for the Bronx. With the sentinel, nothing is computed, and the table says "withheld: controlled estimate".

**Q35 — Do lower complaint rates mean less prevalence?** No. Staten Island's 5.8 per 1,000 vs the Bronx's 68.0 can reflect housing stock, tenure, reporting access and repeat calls. There is no independent measure of incidents.

**Q36 — When would a negative binomial count model fit?** With many borough-week (or finer) units, a justified exposure offset, temporal structure and checked overdispersion. Five annual borough totals don't justify a model.

**Q37 — What's a sound recommendation when effects are uncertain?** Report estimates with support and sensitivity, avoid winner labels, and recommend specific audits: closure-recording practice, the April 11–14 gap, and inspection outcomes. Say what evidence would change the decision.

**★ Q38 — Why doesn't a standardized borough gap show discrimination?** It only adjusts for descriptor, quarter and channel. Building age, landlord behaviour, severity, inspection routing, closure-coding practice and reporting selection are all unmeasured, and there's no causal assignment. Closure isn't repair, either.
*Exercise:* draw the chain borough → housing stock → severity → closure; borough → office workflow → recording. None of those paths is blocked by my strata.

**Q39 — How does Tableau Public change the export design?** Anything published is public and downloadable, and hiding a sheet doesn't make it private. So the workbook embeds only allowlisted aggregates (47 CSVs scanned: no keys, timestamps or small cells). It stays local; publishing is a separate decision.

**Q40 — What would make you simplify or reject part of the study?** Unusable dates, unsupported cells, unstable intervals, irreproducible counts or exhausted quotas. Two things I actually withheld: the standardized block-bootstrap intervals (> 1% invalid) and all recent-cohort cluster intervals (9 weeks), plus MOBILE F(30) in the recent cohort (47 at risk).

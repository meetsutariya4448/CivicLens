# CivicLens technical report — recorded HPD heat/hot-water request processing, 2024

**Analysis:** `civiclens_heat2024_v1`, SAP v1.0 (frozen 2026-10-10 before outcomes; outcome-blind addendum frozen before estimation). **Snapshot:** `heat2024_20261010T163633Z`, cutoff C = 2026-10-09 00:00 New York. **Code:** this repository (see `git log`). Every number below is taken from `reports/tables/*.csv` or the private evidence files named in [evidence_ledger.md](evidence_ledger.md).

> Recorded closure is an administrative marker in 311 records, not verified physical repair. Requests are reported contacts, not incidents, households or need. Comparisons are observational associations under an observed case mix, not causal effects.

## 1. Background and decision

A hypothetical HPD operations analyst wants to know which comparable request cohorts deserve investigation and which comparisons should be withheld because case mix, missing timestamps or reporting behaviour would make them misleading. Three questions were frozen in advance:

* **RQ1 — closure-time reliability:** how long until the recorded closure marker, how reliable are 7/30-day and restricted-mean summaries, and what happens to unresolved or ambiguous records?
* **RQ2 — comparability:** do the Bronx−Brooklyn and PHONE−ONLINE differences in RMST30 persist under a fixed observed case mix?
* **RQ3 — denominators:** what do recorded requests per 1,000 ACS residents show, and what can they not show?

## 2. Source, snapshot and cohort

| Item | Value |
|---|---|
| Source | NYC Open Data `erm2-nwe9` (311 Service Requests 2020–present), 44 business columns; 22,749,152 rows at revalidation (22,737,981 in the planning record) |
| Projection | 11 fields; no address, ZIP, BBL, coordinates or free text acquired |
| Main cohort | HPD, `HEAT/HOT WATER`, created [2024-01-01, 2025-01-01) NY: **264,750** requests (unchanged from the planning count) |
| Extraction | 366 day partitions, 2026-10-10 16:36:34–16:38:48 UTC; every partition stable (pre-count = post-count = rows, revision unchanged); 101.9 MB raw JSON, 4.77 MB gzipped, SHA-256 per page |
| Cutoff C | min(NY midnight of acquisition day, NY midnight of `rowsUpdatedAt` = 2026-10-10 01:38:17 UTC) = **2026-10-09 00:00 NY** |
| Recent cohort | Same family created [2026-08-10, 2026-10-09): 11,056 requests (separate diagnostic) |
| Engineering population | All 311 created in 2024: 3,456,770 requests (processing only, not a cross-agency study) |
| Census | ACS 2024 5-year B01003 via the official table-based summary file (the API still requires a key); 5 county rows; every MOE is the controlled-estimate sentinel −555555555 |

**Planning gates resolved.** The full-cohort uniqueness and descriptor queries that timed out during planning were completed on the frozen files: 264,750 occurrences = 264,750 distinct keys; 0 structural rejects, 0 conflicting IDs, 0 identical redundancies. Vocabulary: descriptors `ENTIRE BUILDING` 174,641 / `APARTMENT ONLY` 90,109; channels ONLINE 122,012 / PHONE 93,536 / MOBILE 49,202; five boroughs, no unknown; statuses Closed 261,783 / Open 2,967. A later all-311 extraction (≈3 minutes after the cohort snapshot) contained the same 264,750 HEAT records with identical payloads (0 changed, inserted or removed) — an observed two-extraction comparison, not a status history.

**Exclusion flow** (`exclusion_flow.csv`): 264,750 canonical requests → 58 quarantined because their creation time falls in the ambiguous 01:00–01:59 hour of 2024-11-03 → **264,692 duration-eligible** (99.98%). No creation time fell in the nonexistent 02:00–02:59 hour of 2024-03-10 — consistent with (but not proof of) the New York local-time assumption. No closed-without-date, open-with-date, close-before-create or unknown-status records occurred.

**Data-quality findings.** Four consecutive days (2024-04-11 to 04-14) and 2024-07-13 have zero HEAT/HOT WATER requests in the source, although they were acquired as stable partitions. The April run looks like a recording/publication gap rather than a true absence of complaints; it is flagged, not imputed.

## 3. Design and estimands

Elapsed time is UTC seconds/86,400 after localizing floating timestamps to America/New_York through a shared DST-transition table (identical arithmetic in DuckDB, Spark and Databricks; validated against Python zoneinfo for every record). Events are eligible recorded closures ≤ C; currently Open requests are administratively censored at C. Metrics: Kaplan–Meier S(t), F(7) and F(30) = 1 − S, and RMST30 = ∫₀³⁰ S(t)dt by exact step integration. A larger RMST30 means more time without the recorded closure marker within 30 days.

**Primary contrasts:** standardized RMST30 Bronx − Brooklyn (strata: descriptor × creation quarter × channel) and PHONE − ONLINE (descriptor × quarter × borough). Support required ≥ 50 eligible requests and ≥ 8 creation weeks per group-cell and ≥ 30 days follow-up; reference weights are pooled counts in supported cells, shared by both groups and fixed in every bootstrap draw; a contrast is withheld if either group's coverage is < 80%.

**Support (outcome-blind addendum, frozen before estimation):** Bronx−Brooklyn 24/24 cells supported, coverage 100%/100%. PHONE−ONLINE 37/40 cells supported (three Staten Island cells had too few requests), coverage PHONE 99.86%, ONLINE 99.90%. Both contrasts were therefore standardized, not withheld.

## 4. Statistical methods

* **Mature cohort.** Every eligible 2024 request has ≥ 645.96 days of follow-up, so nobody is censored before day 30. KM F(h) then equals the empirical fraction closed by h and RMST30 equals the mean of min(D, 30), with open requests contributing 30. These identities were verified for all nine reported groups (max discrepancy 6.9e-13); KM is not credited with changing the estimate.
* **Uncertainty.** Paired creation-week cluster bootstrap over the 53 Monday-start NY weeks (the last week has 2 days); seed 2027 with named streams; 2,000 development and **5,000 final** draws; ordinary 95% percentile intervals; separately labeled **97.5% Bonferroni** intervals for the two primary contrasts. The mature sufficient-statistic shortcut (week × group × stratum counts and capped-time sums) was validated against expanded-row KM/lifelines replicates (max difference 4.7e-14) before use.
* **Dependence sensitivity.** Moving-block bootstrap with 4 consecutive calendar weeks.
* **Invalid replicates.** A replicate is invalid for a standardized contrast if a supported cell is empty; > 1% invalid withholds that interval. The final week bootstrap had 0 invalid replicates. The block bootstrap had 3.5% (borough) and 4.2% (channel) invalid replicates — blocks of consecutive weeks often miss the sparse summer cells — so **the standardized block intervals are withheld** under the frozen rule; raw block intervals are reported.
* **Monte Carlo precision.** No interval endpoint was within 2 Monte Carlo SEs of zero, so the predeclared 5,000 appended draws were not needed.
* **Verification.** Hand-worked tie/censor fixtures, all-censored/all-immediate/empty cases, exact boundary at day 30, lifelines parity (≤ 2e-13 on real data), SQL risk sets equal to Python KM inputs exactly.

## 5. Results

### RQ1 — overall recorded closure (264,692 eligible requests)

| Metric | Estimate | 95% paired week bootstrap |
|---|---:|---:|
| Recorded closed by day 7, F(7) | 98.64% | 97.93–99.20% |
| Recorded closed by day 30, F(30) | 98.86% | 98.18–99.41% |
| RMST30 (days without recorded closure, ≤ 30) | 2.06 days | 1.82–2.28 |
| Median time to recorded closure | 1.54 days | — |
| Closed-only mean of min(D, 30) (naive comparator) | 1.74 days | — |

At risk: 264,692 at day 0, 3,608 at day 7, 3,145 at day 14, 3,027 at day 30. The naive closed-only mean (1.74 days) is lower than RMST30 (2.06) because it omits the 2,964 requests still open at the cutoff and caps the 63 requests closed after day 30 — it answers a different question, not a "biased version" of RMST30. The unrestricted closed-only mean (1.77 days) is a third, different estimand. Greenwood IID intervals (shown in `group_metrics.csv`) are much narrower than the week-cluster intervals; they are an IID reference only.

Closure is fast and nearly complete in every group, but the tail differs: the share still without a recorded closure at day 30 is 0.75% in the Bronx, 1.78% in Brooklyn, 1.90% for PHONE and 0.75% for ONLINE. Quarterly estimates show seasonality in recorded processing: RMST30 1.54 (Q1), 1.36 (Q2), 2.40 (Q3) and 2.63 days (Q4).

### RQ2 — primary contrasts

| Contrast (RMST30, days) | Raw | Standardized | 95% interval | 97.5% Bonferroni |
|---|---:|---:|---:|---:|
| **Bronx − Brooklyn** | −0.71 (−0.94, −0.51) | **−0.68** | −0.87 to −0.51 | −0.89 to −0.49 |
| **PHONE − ONLINE** | +0.42 (+0.23, +0.61) | **+0.19** | +0.08 to +0.28 | +0.06 to +0.29 |

* **Bronx − Brooklyn:** Bronx requests had about 0.7 fewer days without a recorded closure in the first 30 days. Standardizing to the pooled descriptor × quarter × channel mix barely changes the estimate (−0.71 → −0.68), so this observed composition does not explain it. Secondary: F(7) +1.28 pp (0.70–1.97), F(30) +0.97 pp (0.46–1.60) standardized.
* **PHONE − ONLINE:** the raw gap (+0.42 days) is cut by more than half after standardizing by descriptor × quarter × borough (+0.19 days). Composition explains a large part of the raw channel difference; a smaller positive association remains. Secondary: F(7) −0.63 pp (−0.97 to −0.24), F(30) −0.64 pp (−0.99 to −0.24).
* **Dependence sensitivity:** raw 4-week block intervals are wider — Bronx − Brooklyn −1.06 to −0.43; PHONE − ONLINE +0.11 to +0.75 — and still exclude zero. Standardized block intervals are withheld (invalid replicates > 1%).

### RQ3 — recorded-request rates (all 264,750 requests; volume eligibility)

| Borough | Requests | ACS 2020–2024 residents | Requests per 1,000 |
|---|---:|---:|---:|
| Bronx | 95,495 | 1,404,779 | 68.0 |
| Manhattan | 60,868 | 1,629,477 | 37.4 |
| Brooklyn | 68,385 | 2,631,580 | 26.0 |
| Queens | 37,151 | 2,323,052 | 16.0 |
| Staten Island | 2,851 | 494,956 | 5.8 |

Citywide 31.2 per 1,000 (264,750 / 8,483,844). Unknown borough: 0. Channel shares: ONLINE 46.1%, PHONE 35.3%, MOBILE 18.6%. Channel rates use the same population once per channel and sum to the ALL rate. **No MOE sensitivity is shown:** all five county estimates are controlled estimates (−555555555), for which a sampling MOE is not applicable; the sentinel was preserved and never divided by 1.645. A roughly twelve-fold range in reported-request rates can reflect housing stock (heat complaints concern residential buildings), tenure, reporting behaviour and repeat reports; this study cannot separate them, and the rate is not a measure of need or service quality.

### Recent 60-day censoring diagnostic (separate cohort, not pooled)

11,056 requests created 2026-08-10 to 2026-10-08; 9 creation weeks; 1,581 censored before day 30. KM F(30) = 94.2% (Greenwood 93.7–94.7%, IID reference only), while the naive "everyone in the denominator" proportion is 83.8% and the complete-30-day-follow-up subset gives 94.0%. KM RMST30 is 3.47 days versus 1.70 days for the closed-only capped mean. This is where censoring handling genuinely matters; in the mature 2024 cohort it does not. With 9 week clusters (< 20), cluster-bootstrap intervals are withheld; MOBILE F(30) is withheld (47 at risk < 50).

## 6. Sensitivity analyses

| Sensitivity | Result |
|---|---|
| Unknown-timing worst-case bounds (58 DST-ambiguous records) | Overall F(30) bounds 98.83–98.86%; RMST30 2.056–2.063; Bronx−Brooklyn raw RMST30 bounds −0.719 to −0.706; PHONE−ONLINE +0.414 to +0.427 |
| Status/date conflicts A/B | Not applicable: 0 conflict records |
| UTC elapsed vs source civil clock | 1,786 durations differ by ±1 hour; RMST30 changes ≤ 0.0001 days |
| Date-only durations incl. DST records | F(30) 98.86% with or without the 58 DST records; RMST30 1.970 vs 1.970 |
| Maturity at 7/30/60/90 days | All 264,692 eligible at every horizon; F(60) = F(90) = 98.87% |
| High-volume weeks excluded (frozen rule; 4 weeks) | Standardized RMST30: Bronx−Brooklyn −0.66; PHONE−ONLINE +0.17 (all weeks: −0.68, +0.19) |
| Week vs 4-week block bootstrap | Raw RMST30-difference intervals widen by 47% (Bronx−Brooklyn) and 64% (PHONE−ONLINE); standardized block intervals withheld |

The frozen high-volume rule flags three April weeks only because the Q2 median is dominated by low summer volume; it was applied as frozen.

**Synthetic validation** (`simulation_diagnostics.csv`, explicitly synthetic): 95% week-bootstrap coverage was 93.8% (independent weeks) and 92.6% (shared week shocks) over 1,000 datasets — inside the predeclared 92–98% diagnostic range but below nominal. **Joint coverage of the two 97.5% Bonferroni intervals was 92.3–92.4%, below the nominal ≥ 95%**, so the primary intervals should be read as approximate and somewhat optimistic. Under deliberately informative censoring, KM F(30) was biased by +4.2 percentage points (vs +0.04 under independent censoring). Worst-case measurement bounds contained the truth in 100% of runs; standardization recovered a raw sign reversal.

## 7. Operational interpretation and recommendations

1. **Recorded closure is fast and nearly complete** (98.9% by day 30). Averages of closed requests alone answer a different question (1.74 days capped at 30, or 1.77 days unrestricted, versus RMST30 of 2.06 days) because open requests vanish from them; dashboards should report RMST30 or F(h) with the open count, not closed-only means.
2. **The Bronx−Brooklyn gap is not explained by descriptor, season or channel mix.** It is worth a targeted review of how and when closures are recorded in each borough (e.g., inspection scheduling and closure-coding practices), not a ranking of borough performance.
3. **Most of the PHONE−ONLINE gap is composition.** A small residual (≈0.2 days) remains; before acting, check whether phone intake creates different follow-up paths.
4. **Fix the data before the dashboard:** investigate the April 11–14, 2024 zero-request run and keep the 58 DST-ambiguous timestamps visible.
5. **Rates are reporting intensity.** Use them for intake planning, not for need or equity claims; a resolution or inspection audit would be needed for those.

## 8. Limitations

Closure ≠ repair; the current mutable records cannot recover first closure or reopening history; requests can duplicate incidents; standardization addresses only descriptor/quarter/channel/borough composition, not severity, building or landlord factors; New York local time is an assumption; week clustering ignores building-level dependence; the bootstrap under-covers somewhat in synthetic checks; ACS is a five-year residential population and its MOEs here are controlled-estimate sentinels; the extraction is ordered and reconciled, not an atomic historical snapshot.

## 9. Engineering and reproducibility

| Platform | What actually ran | Evidence |
|---|---|---|
| Local DuckDB | Nine SQL designs (`sql/01`–`09`) on the frozen cohort; all reconciliation, risk-set, geography-join and rate checks pass | `reconciliation_checks.csv`, `risk_set_checks.csv`, `geo_join_qa.csv`, `rate_checks.csv` |
| Local PySpark 4.0.4 (`local[8]`, 12 GB driver, M1 Pro 32 GB) | Raw-JSON ingest + canonicalization + quality + cohort + aggregates on **3,456,770** all-311 2024 requests; month-partitioned Parquet (12 files, 429 MB) read back | Row-level parity with DuckDB on 9 tables (0 differences each way) |
| Matched benchmark (same files, 8 threads, outputs equal first) | Warm median, full pipeline → Parquet: **DuckDB 5.96 s, Spark 35.7 s**; scan/group 0.05 vs 0.44 s; Spark session start 3.8 s | [benchmark_report.md](benchmark_report.md) — Spark was slower on this single machine |
| Real AWS S3 (approved, $1 ceiling) | 848 objects / 125.6 MB uploaded with S3-validated SHA-256, downloaded and re-hashed (0 mismatches); public, out-of-prefix and plain-HTTP access denied; bucket, objects, key, policy and IAM user deleted and verified absent | `docs/cost_cleanup_ledger.md` |
| Databricks Free Edition (serverless, DBR 19.9.x Photon, Spark 4.2.0) | S3-downloaded files uploaded to a managed volume (smoke 5.4 MB; full 100.4 MB); the same Spark code processed all 3,456,770 rows into 8 managed Delta tables; schema enforcement rejected an extra column and a bad type; idempotent rebuild (0 differing rows); history recorded | Exact fingerprint/aggregate parity with local Spark |
| Tableau Public 2026.2.3 (desktop, local) | Five-panel workbook opened and rendered; packaged `.twbx` with six Hyper extracts equal to the aggregate CSVs (10,515 rows); full-dashboard preview reviewed (screen capture — this build has no image export); not published | `artifacts/tableau_twbx_inspection.json`, `dashboard/previews/` |
| Clean reproduction | Fresh clone + new venv from `requirements.lock` + frozen inputs: 49 outputs byte-identical, 6 within floating tolerance, workbook identical | [reproducibility.md](../docs/reproducibility.md) |

Local Spark is single-machine processing, not a distributed production cluster. The Databricks run used a bounded copied import, not a direct S3 connection.

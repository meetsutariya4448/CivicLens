# CivicLens statistical analysis plan — SAP v1.0 (frozen)

**Frozen:** 2026-10-10 UTC, before any closure duration or comparative outcome was acquired. Machine-readable twin: [`config/analysis.yaml`](../config/analysis.yaml). The freeze commit hash and config SHA-256 are recorded in [implementation_log.md](implementation_log.md). Source: blueprint document 03, made operational here. This is a **retrospective frozen plan, not a blinded preregistration**: planning had already seen aggregate status, channel, borough and month counts (blueprint 02).

## 1. Questions, unit and population

| RQ | Estimand | Boundary |
|---|---|---|
| RQ1 closure-time reliability | KM curve of time to the available recorded closure marker; F(7), F(30), RMST30; unresolved and ambiguous records counted | Recorded closure ≠ physical/permanent resolution |
| RQ2 comparability | Raw vs direct-standardized RMST30 differences: Bronx−Brooklyn, PHONE−ONLINE | Observational association under observed case mix only |
| RQ3 reporting/denominators | Recorded 2024 requests per 1,000 ACS 2024 5-year residents by borough; channel shares; unknown geography | Requests ≠ people/incidents/need |

**Unit:** a unique request ID within the frozen acquired artifact (`dataset_id + snapshot_id + unique_key`). **Main cohort:** agency `HPD`, complaint_type `HEAT/HOT WATER`, source-created in `[2024-01-01 00:00, 2025-01-01 00:00)` New York local time. Filters apply to current acquired records; they do not reconstruct historical status/agency/type at creation.

## 2. Time, cutoff and outcome-observability states

* Raw floating strings are preserved. Under assumption A5 they are interpreted as `America/New_York`. Unambiguous instants → UTC; elapsed time = UTC seconds / 86,400. Weeks/quarters use the NY calendar (Monday-start weeks, identified by start date; 2024-01-01 is a Monday, so the year has 52 full weeks plus the 2-day week starting 2024-12-30).
* Nonexistent (spring-forward) and ambiguous (fall-back) local times are flagged, **excluded from primary duration analysis**, retained in counts, and examined in a date-only sensitivity. No fold or offset is guessed.
* **Cutoff C** = min(NY midnight starting the NY day the acquisition started, NY midnight starting the NY day of metadata `rowsUpdatedAt`). Both originals are recorded. C is an analysis convention, **not** an atomic historical snapshot.

Exclusive routing of each structurally valid, unique, in-scope request (closed statuses = `Closed`; clearly nonclosed = `Open, In Progress, Assigned, Pending, Started`; anything else = unknown):

| State | Treatment | Reason code |
|---|---|---|
| Closed, valid close ≥ create, close ≤ C | Event at recorded duration | — |
| Closed, valid close > C | Censored at C | `closed_after_cutoff` (flag, still eligible) |
| Clearly nonclosed, no close | Censored at C | — |
| Closed, missing/unparseable close | Time-observability quarantine | `closed_missing_close` / `close_unparseable` |
| Nonclosed with valid close | Status/date-conflict quarantine | `status_date_conflict` |
| Close < create | Chronology quarantine (never clamped) | `close_before_create` |
| Created or closed in a DST gap/fold | DST quarantine for durations | `created_dst_*` / `closed_dst_*` |
| Unknown status (incl. null) + no close | Unclassified-observability quarantine | `unknown_status` |
| Missing ID / unusable creation | Structural reject (before canonicalization) | `missing_key` / `created_unparseable` |

For eligible records: D = close − create (days), L = C − create, U = min(D, L) for events (else L), E = 1 for an eligible event ≤ C. Main horizon: T = min(U, 30), E30 = 1{event and D ≤ min(L, 30)}. An event at exactly 30 days counts as closed by 30. At tied times, events enter before censorings. Zero-duration events are retained.

## 3. Mature-cohort honesty

All 2024 requests have ≥ 30 days of follow-up at a 2026 cutoff. When no retained record is censored before 30 days, **KM F(t) for t ≤ 30 equals the empirical proportion closed by t, and RMST30 equals the mean of min(D, 30) with open requests contributing 30**. These identities are tested, not credited to KM. No early censoring is manufactured. A separate **recent cohort** (same family, created in the 60 days before C) demonstrates genuine immature follow-up; it is never pooled into 2024 contrasts or rates. If its support is weak, it is withheld.

## 4. Estimators

* KM: S(t) = Π_{t_j ≤ t}(1 − d_j/n_j). Reported F(7) = 1 − S(7), F(30) = 1 − S(30).
* RMST30 = ∫₀³⁰ S(t) dt by exact step integration (including the final segment to 30). A larger value means more time without the recorded closure marker within 30 days.
* Median: reported as "not reached" if S never drops to ≤ 0.5.
* Closed-only comparator: mean of min(D, 30) among eligible currently closed records (same horizon). The unrestricted closed-only mean is shown separately and labeled as a different estimand.
* Greenwood log-log pointwise intervals: an IID reference only. F bounds = [1 − upper S, 1 − lower S].

## 5. Comparisons and standardization

| Contrast | Groups | Strata | Reference |
|---|---|---|---|
| Primary 1 | BRONX − BROOKLYN | descriptor × creation quarter × channel | Pooled counts of both groups in supported cells |
| Primary 2 | PHONE − ONLINE | descriptor × creation quarter × borough | Pooled counts of both groups in supported cells |

**Support (frozen):** a cell is supported only if each compared group has ≥ 50 eligible requests and ≥ 8 distinct creation weeks in it, plus follow-up through day 30. Weights w_s = pooled count / total pooled supported count. If supported cells cover < 80% of **either** group's eligible requests, the overall standardized contrast is **withheld** (raw summaries remain). No outcome-driven coarsening or fallback.

S_g,std(t) = Σ_s w_s S_g,s(t); RMST_g,std = Σ_s w_s RMST_g,s; F_g,std(h) = 1 − S_g,std(h). Raw and standardized values are shown side by side. Unknown attribute values form a visible stratum level (included only if supported); a request whose comparison-axis label is unknown belongs to neither group. Secondary metrics: raw RMST30 difference and F(7)/F(30) differences. MOBILE and other boroughs are exploratory.

## 6. Uncertainty

* **Paired creation-week cluster bootstrap.** Resample NY creation weeks with replacement; carry all requests in both groups together; fixed supported cells and reference weights; recompute within-cell metrics and differences. Seed 2027 with purpose-specific `SeedSequence` streams; 2,000 development and 5,000 final draws.
* Ordinary 95% percentile intervals (2.5/97.5). For the two primary standardized RMST30 contrasts only: separately labeled **97.5% two-sided Bonferroni percentile intervals** (1.25/98.75) — approximate two-contrast family coverage if the bootstrap is valid; no project-wide error control.
* **Mature sufficient-statistic shortcut:** for the fully mature cohort, week × group × stratum counts, by-7/by-30 closure counts and sums of capped duration are exactly sufficient. Replicates multiply these by week multiplicities. Validated against expanded-row recomputation before use; not used for the immature recent cohort.
* **Invalid replicate:** any supported cell of either group has zero sampled requests. > 1% invalid → withhold that standardized interval; otherwise report the count and a worst-case sensitivity (invalid replicates alternately placed at −∞/+∞).
* **Endpoint stability:** if zero lies within 2 Monte Carlo SEs (10 batch means) of an endpoint, append the predeclared 5,000 draws (stream `append`). Never resample until favorable.
* **Dependence sensitivity:** moving-block bootstrap over the full calendar-week spine using blocks of 4 consecutive calendar weeks (empty weeks stay in the spine, so non-adjacent weeks are never made adjacent).
* No p-values. Uncertainty describes a hypothetical repeat-process framework, not ignorance of observed counts, and does not address recording bias or unreported incidents.

## 7. Measurement and missing-event sensitivities

* Unknown/contradictory event timing: exclusion rates by group; worst-case F(h) bounds: lower = known closures by h / (eligible + unknown-timing), upper = (known closures by h + unknown-timing) / same denominator. RMST30 bounds: unknown-timing mature records contribute 0 (lower) or 30 (upper). These are **measurement bounds, not confidence intervals**.
* Status/date conflicts: (A) as events at the recorded close; (B) as censored at C.
* UTC elapsed vs source-civil-clock duration; date-only durations including DST-flagged records; maturity eligibility at 7/30/60/90; quarterly estimates; four-week block vs week bootstrap; high-volume weeks excluded (weekly count > 2× the median weekly count of its quarter, counts only) as a different-population sensitivity.

## 8. Rates (RQ3)

Rate = 1,000 × valid unique 2024 candidate requests (volume eligibility, **not** duration eligibility) / ACS 2024 5-year `B01003_001E` for the matching county. Channel rates use the same population once per channel; channel shares use total recorded requests. Unknown borough stays a separate count and coverage denominator, never redistributed. No Poisson interval is attached to administrative counts. For a valid numeric MOE: rate at P ± MOE, labeled **90% population-MOE sensitivity**. Sentinels (`-555555555`, `*****`, etc.) are preserved as qualifiers and never enter arithmetic. If population cannot be verified, rates are marked unavailable.

## 9. Not required / not permitted

No Cox, AFT, negative-binomial or predictive model. No causal, resolution, need or inequity claim. No selection of contrasts by effect size. Negative, null and withheld results are valid outcomes.

## 10. Outcome-blind addendum (vocabulary and support)

Completed after the full-cohort contract audit using **only** counts of labels, weeks and support cells — never durations or closure status — and recorded in `config/analysis.yaml: outcome_blind_addendum` and [deviations.md](deviations.md) before any survival estimator runs on real data.

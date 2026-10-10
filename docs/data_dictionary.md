# Data dictionary

Scope: every table produced by the pipeline, with grain, key and privacy class. **Private** tables hold request-level rows and live only under git-ignored `data/` or `artifacts/private/`. **Public** tables are reviewed aggregates in `reports/tables/` and `dashboard/data/`.

## Source fields (NYC 311 `erm2-nwe9`, minimal projection)

| API field | Source type | Canonical column | Handling |
|---|---|---|---|
| `unique_key` | text | `unique_key` | Kept as a string; identity is scoped to `(dataset, snapshot, unique_key)`; never exported |
| `created_date` | floating timestamp | `created_date_raw`, `created_local`, `created_tz_status`, `created_utc_ms` | Strict `YYYY-MM-DDTHH:MM:SS(.fff)` parse; NY localization via DST table; ambiguous/nonexistent → no UTC value |
| `closed_date` | floating timestamp | `closed_date_raw`, `closed_local`, `closed_tz_status`, `closed_utc_ms` | Same; `missing` when absent |
| `agency`, `agency_name` | text | same | Cohort filter `agency = 'HPD'` |
| `complaint_type` (“Problem”) | text | same | Cohort filter `HEAT/HOT WATER` |
| `descriptor` (“Problem Detail”) | text | `descriptor` | Observed 2024 levels: `ENTIRE BUILDING`, `APARTMENT ONLY`; missing → `UNKNOWN` |
| `status` | text | `status`, `status_class` | `Closed` → closed; `Open, In Progress, Assigned, Pending, Started` → nonclosed; anything else → unknown (quarantine) |
| `borough` | text | `borough`, `borough_c` | Five boroughs; anything else → `UNKNOWN` (kept, counted separately) |
| `open_data_channel_type` | text | `channel`, `channel_c` | ONLINE/PHONE/MOBILE; null → `UNKNOWN`; other → `OTHER:<value>` |
| `resolution_action_updated_date` | floating timestamp | `rau_date_raw` | Diagnostic only |

Not acquired: addresses, street names, ZIP, BBL, coordinates, location point, resolution description and the other 33 metadata columns.

## Private tables (DuckDB/Spark/Delta)

| Table | Grain / unique key | Purpose |
|---|---|---|
| `source_pages` | `(snapshot_id, page_id, row_ordinal)` | Every raw occurrence, raw strings, `is_object`, `extra_keys`; built from hash-verified pages |
| `occ` | `(snapshot_id, page_id, row_ordinal)` | Occurrence + `structural_reject_reason` + `payload_hash` (SHA-256 of length-prefixed fields) |
| `structural_rejects` | `(snapshot_id, page_id, row_ordinal)` | `missing_key`, `created_missing`, `created_unparseable`, `unexpected_fields`, `non_object_record` |
| `key_groups` | `unique_key` | Occurrences and distinct payloads per ID |
| `conflict_groups` / `conflict_occurrences` | `unique_key` / `(page_id, row_ordinal)` | IDs with > 1 payload, quarantined whole |
| `identical_redundant` | `(page_id, row_ordinal)` | Extra identical occurrences (counted, then collapsed) |
| `requests_snapshot` | `(snapshot_id, unique_key)` | One canonical request with time normalization, NY date/week/quarter/month |
| `quality_reasons` | `(snapshot_id, unique_key, reason_code)` | Child ledger; `reason_class` ∈ duration_quarantine, geography, attribute, censoring_note, followup_ineligible. Never joined additively |
| `request_quality` | `(snapshot_id, unique_key)` | Exclusive `disposition` (ready / quarantine_duration / ineligible_created_after_cutoff), `primary_reason`, eligibility flags |
| `analysis_requests` | `(analysis_id, unique_key)` | Duration input: `event`, `u_ms`, `followup_ms`, `t30_ms`, `e30`, `t7_ms`, `e7`, group and stratum variables |
| `sensitivity_requests` | `(analysis_id, unique_key)` | In-scope records incl. quarantined; civil-clock and date-only durations |
| `comparison_members` | `(comparison_id, unique_key)` | Membership for each primary comparison with stratum variables |

Reconciliation identities (`reconciliation_checks`): raw = rejects + conflict occurrences + identical redundancies + canonical; keyed groups = canonical + conflict groups; in-scope dispositions sum to in-scope requests.

## Public aggregate tables (`reports/tables/`)

| File | Grain | Notes |
|---|---|---|
| `acquisition_summary.csv` | snapshot | Rows, partitions, bytes, extraction interval (run times, not request times), cutoff |
| `qa_rollup.csv` | `(rule_id, scope_id)` | Raw-occurrence quality counts per creation month and ALL |
| `label_domains.csv` | `(field, label)` | Observed vocabularies |
| `partition_recon` (in `reconciliation_checks`) | partition | Manifest vs loaded rows/pages |
| `exclusion_flow.csv` | `(analysis_id, step)` | Cohort accounting |
| `weekly_volume.csv` | `week_start` | Complete Monday-start spine; NULL = not covered, 0 = confirmed zero |
| `volume_composition.csv` | `(created_month, borough, channel, descriptor)` | Counts 1–10 suppressed with complementary suppression (`suppressed` flag) |
| `group_metrics.csv` | `(axis, group_id)` | n, events, F7/F30/RMST30, Greenwood and week-bootstrap intervals, median, closed-only comparators |
| `risk_table.csv` | `(axis, group_id, day)` | At-risk counts at 0/7/14/30 |
| `km_curves.csv` | `(axis, group_id, time_days)` | Hourly KM grid with Greenwood bands |
| `km_week_bootstrap_bands.csv` | `(axis, group_id, time_days)` | Daily week-bootstrap pointwise bands for F(t) |
| `comparison_cells.csv` | `(comparison_id, group_id, stratum_id)` | Cell metrics (all cells ≥ 20 requests) |
| `cell_support.csv`, `reference_weights.csv`, `comparison_coverage.csv`, `comparison_status.csv` | per comparison × cell / group | Outcome-blind support, frozen weights, coverage, standardize/withhold |
| `comparison_metrics.csv` | `(comparison_id, estimate_type, group, metric)` | Raw/standardized estimates; final/dev/block intervals; Bonferroni for primary |
| `standardized_curves.csv` | `(comparison_id, group_id, time_days)` | Fixed-weight mixture curves |
| `mature_identity_checks.csv` | `(axis, group_id)` | KM vs empirical identities |
| `sens_*.csv` | per sensitivity | Bounds, civil clock, date-only, maturity, quarterly, high-volume weeks, conflict alternatives |
| `recent_cohort_*.csv` | recent cohort | Separate censoring diagnostic |
| `borough_rates.csv` | `(geoid, channel)` incl. ALL | Rates per 1,000; MOE sensitivity withheld (controlled estimates) |
| `citywide_channel_shares.csv`, `rate_geography_coverage.csv` | channel / analysis | Shares; unknown-borough coverage |
| `simulation_diagnostics.csv` | scenario | Synthetic coverage/bias checks |
| `reproduction_diff.csv` | output file | Clean-reproduction comparison |

## Census dimension

`census_county` — grain `(acs_vintage, geoid)`, exactly 5 rows: `estimate_raw`, `moe_raw` (verbatim), `estimate`, `moe_numeric` (NULL when sentinel), `moe_is_sentinel`, `moe_annotation`. `borough_map` — 5 rows, unique on borough and GEOID: BRONX→36005 Bronx County, BROOKLYN→36047 Kings, MANHATTAN→36061 New York, QUEENS→36081 Queens, STATEN ISLAND→36085 Richmond (verified against the Census geography file).

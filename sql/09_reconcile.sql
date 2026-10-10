-- Q9 — Reconciliation of occurrences, unique keys, dispositions and cohort tables (DuckDB).
-- Output: reconciliation_checks (check_id) — lhs/rhs integers; pass = lhs = rhs.
-- Engine-parity comparisons (DuckDB vs Spark vs Databricks) reuse this pattern in
-- civiclens.spark_pipeline / tests with full outer joins on validated keys.

CREATE OR REPLACE TABLE reconciliation_checks AS
WITH n AS (
    SELECT
        (SELECT count(*) FROM occ)                                  AS raw_occurrences,
        (SELECT count(*) FROM structural_rejects)                   AS structural_rejects,
        (SELECT count(*) FROM conflict_occurrences)                 AS conflict_occurrences,
        (SELECT count(*) FROM conflict_groups)                      AS conflict_groups,
        (SELECT count(*) FROM identical_redundant)                  AS identical_redundant,
        (SELECT count(*) FROM requests_snapshot)                    AS canonical,
        (SELECT count(DISTINCT unique_key) FROM occ WHERE structural_reject_reason IS NULL) AS keyed_groups,
        (SELECT count(*) FROM request_quality)                      AS quality_rows,
        (SELECT count(*) FROM request_quality WHERE in_scope)       AS in_scope,
        (SELECT count(*) FROM request_quality WHERE in_scope AND disposition = 'ready') AS in_scope_ready,
        (SELECT count(*) FROM request_quality WHERE in_scope AND disposition = 'quarantine_duration') AS in_scope_quarantine,
        (SELECT count(*) FROM request_quality WHERE in_scope AND disposition = 'ineligible_created_after_cutoff') AS in_scope_after_cutoff,
        (SELECT count(*) FROM analysis_requests)                    AS analysis_rows,
        (SELECT count(DISTINCT unique_key) FROM analysis_requests)  AS analysis_keys,
        (SELECT count(DISTINCT unique_key) FROM requests_snapshot)  AS canonical_keys,
        (SELECT count(*) FROM quality_reasons)                      AS reason_rows,
        (SELECT count(DISTINCT (unique_key, reason_code)) FROM quality_reasons) AS reason_keys,
        (SELECT count(*) FROM partition_recon WHERE reconciled)     AS partitions_reconciled,
        (SELECT count(*) FROM partition_recon)                      AS partitions_total,
        (SELECT count(*) FROM analysis_requests WHERE u_ms < 0)     AS negative_durations,
        (SELECT count(*) FROM analysis_requests WHERE event AND u_ms > followup_ms) AS events_beyond_cutoff,
        (SELECT count(*) FROM rq_base WHERE in_scope AND (created_local < getvariable('cohort_from_local')
                                                          OR created_local >= getvariable('cohort_to_local'))) AS out_of_window,
        (SELECT sum(n) FROM exclusion_flow WHERE step_order IN (2, 3, 100)) AS flow_parts,
        (SELECT n FROM exclusion_flow WHERE step_order = 1)         AS flow_total
)
SELECT * FROM (VALUES
    ('occurrence_identity: raw = rejects + conflict_occ + redundant + canonical',
        (SELECT raw_occurrences FROM n), (SELECT structural_rejects + conflict_occurrences + identical_redundant + canonical FROM n)),
    ('unique_key_identity: keyed groups = canonical + conflict groups',
        (SELECT keyed_groups FROM n), (SELECT canonical + conflict_groups FROM n)),
    ('requests_snapshot unique on key', (SELECT canonical FROM n), (SELECT canonical_keys FROM n)),
    ('request_quality one row per canonical request', (SELECT quality_rows FROM n), (SELECT canonical FROM n)),
    ('in-scope dispositions sum', (SELECT in_scope FROM n),
        (SELECT in_scope_ready + in_scope_quarantine + in_scope_after_cutoff FROM n)),
    ('analysis_requests = in-scope ready', (SELECT analysis_rows FROM n), (SELECT in_scope_ready FROM n)),
    ('analysis_requests unique on key', (SELECT analysis_rows FROM n), (SELECT analysis_keys FROM n)),
    ('quality_reasons unique on (key, reason)', (SELECT reason_rows FROM n), (SELECT reason_keys FROM n)),
    ('all partitions reconciled to manifest', (SELECT partitions_reconciled FROM n), (SELECT partitions_total FROM n)),
    ('no negative eligible durations', (SELECT negative_durations FROM n), 0),
    ('no event beyond cutoff', (SELECT events_beyond_cutoff FROM n), 0),
    ('in-scope creation inside window', (SELECT out_of_window FROM n), 0),
    ('exclusion flow conserves requests', (SELECT flow_parts FROM n), (SELECT flow_total FROM n))
) t(check_id, lhs, rhs);

CREATE OR REPLACE TABLE reconciliation_checks AS
SELECT *, lhs = rhs AS pass FROM reconciliation_checks;

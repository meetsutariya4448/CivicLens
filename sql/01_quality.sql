-- Q1 — Source profile and reconciliation (DuckDB).
-- Input : source_pages view  — grain (snapshot_id, page_id, row_ordinal); IDs may repeat.
--         manifest_partitions — grain (partition_id).
-- Output: qa_rollup          — grain (snapshot_id, rule_id, scope_id), unique.
--         partition_recon    — grain (partition_id), unique.
-- Counts raw occurrences, never DISTINCT-repaired. COUNT(DISTINCT unique_key)
-- ignores NULL, so missing keys are counted separately.

CREATE OR REPLACE TABLE src_profile AS
SELECT
    snapshot_id,
    partition_id,
    page_id,
    row_ordinal,
    unique_key,
    status,
    borough,
    open_data_channel_type,
    descriptor,
    extra_keys,
    is_object,
    created_date IS NOT NULL
        AND regexp_full_match(created_date, '\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d{1,3})?')
        AND try_cast(replace(created_date, 'T', ' ') AS TIMESTAMP) IS NOT NULL      AS created_ok,
    closed_date IS NOT NULL                                                          AS closed_present,
    closed_date IS NOT NULL
        AND regexp_full_match(closed_date, '\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d{1,3})?')
        AND try_cast(replace(closed_date, 'T', ' ') AS TIMESTAMP) IS NOT NULL       AS closed_ok,
    strftime(try_cast(replace(created_date, 'T', ' ') AS TIMESTAMP), '%Y-%m')       AS created_month,
    try_cast(replace(closed_date, 'T', ' ') AS TIMESTAMP)
        < try_cast(replace(created_date, 'T', ' ') AS TIMESTAMP)                    AS close_before_create_clock
FROM source_pages;

-- Wide conditional aggregation per scope (each month and ALL), then unpivot to
-- one row per (rule_id, scope_id). The ALL row is a distinct scope, not a sum to mix with months.
CREATE OR REPLACE TABLE qa_wide AS
WITH scoped AS (
    SELECT *, coalesce(created_month, 'UNPARSEABLE') AS scope_id FROM src_profile
    UNION ALL
    SELECT *, 'ALL' AS scope_id FROM src_profile
)
SELECT
    any_value(snapshot_id)                                                 AS snapshot_id,
    scope_id,
    count(*)                                                               AS occurrences,
    count(*) FILTER (WHERE unique_key IS NULL OR trim(unique_key) = '')    AS missing_key,
    count(DISTINCT unique_key)                                             AS distinct_nonnull_keys,
    count(*) FILTER (WHERE NOT created_ok)                                 AS created_unusable,
    count(*) FILTER (WHERE NOT closed_present)                             AS closed_missing,
    count(*) FILTER (WHERE closed_present AND NOT closed_ok)               AS closed_unparseable,
    count(*) FILTER (WHERE status = 'Closed' AND NOT closed_present)       AS closed_status_without_close,
    count(*) FILTER (WHERE status <> 'Closed' AND closed_present)          AS nonclosed_status_with_close,
    count(*) FILTER (WHERE status IS NULL)                                 AS status_missing,
    count(*) FILTER (WHERE close_before_create_clock)                      AS close_before_create_source_clock,
    count(*) FILTER (WHERE borough IS NULL OR borough IN ('Unspecified', 'UNSPECIFIED', ''))
                                                                           AS borough_unknown,
    count(*) FILTER (WHERE open_data_channel_type IS NULL)                 AS channel_missing,
    count(*) FILTER (WHERE descriptor IS NULL)                             AS descriptor_missing,
    count(*) FILTER (WHERE extra_keys IS NOT NULL OR NOT is_object)        AS structural_schema_issue
FROM scoped
GROUP BY scope_id;

CREATE OR REPLACE TABLE qa_rollup AS
SELECT snapshot_id, rule_id, scope_id, numerator, w.occurrences AS denominator,
       numerator::DOUBLE / NULLIF(w.occurrences, 0) AS rate
FROM (
    UNPIVOT (SELECT * FROM qa_wide)
    ON missing_key, distinct_nonnull_keys, created_unusable, closed_missing, closed_unparseable,
       closed_status_without_close, nonclosed_status_with_close, status_missing,
       close_before_create_source_clock, borough_unknown, channel_missing, descriptor_missing,
       structural_schema_issue
    INTO NAME rule_id VALUE numerator
) u
JOIN qa_wide w USING (snapshot_id, scope_id);   -- qa_wide is unique on scope_id

-- Label-domain audit (versioned vocabulary review; new labels trigger review).
CREATE OR REPLACE TABLE label_domains AS
SELECT 'status' AS field, coalesce(status, '<NULL>') AS label, count(*) AS occurrences
FROM src_profile GROUP BY ALL
UNION ALL
SELECT 'open_data_channel_type', coalesce(open_data_channel_type, '<NULL>'), count(*) FROM src_profile GROUP BY ALL
UNION ALL
SELECT 'borough', coalesce(borough, '<NULL>'), count(*) FROM src_profile GROUP BY ALL
UNION ALL
SELECT 'descriptor', coalesce(descriptor, '<NULL>'), count(*) FROM src_profile GROUP BY ALL;

-- Partition reconciliation against the acquisition manifest (full outer join on the key).
-- Zero-row partitions are acquired-and-empty (confirmed zero for the live source), not missing.
CREATE OR REPLACE TABLE partition_recon AS
WITH loaded AS (
    SELECT partition_id, count(*) AS rows_loaded, count(DISTINCT page_id) AS pages_loaded
    FROM source_pages GROUP BY partition_id
)
SELECT coalesce(m.partition_id, l.partition_id) AS partition_id,
       m.status, m.rows AS rows_manifest, coalesce(l.rows_loaded, 0) AS rows_loaded,
       m.pages_nonempty AS pages_manifest_nonempty, coalesce(l.pages_loaded, 0) AS pages_loaded,
       m.rows = 0                                                         AS empty_partition,
       (m.partition_id IS NOT NULL AND m.status = 'stable'
        AND m.rows = coalesce(l.rows_loaded, 0)
        AND m.pages_nonempty = coalesce(l.pages_loaded, 0))               AS reconciled
FROM manifest_partitions m
FULL OUTER JOIN loaded l ON m.partition_id = l.partition_id;

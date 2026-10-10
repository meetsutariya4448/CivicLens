-- Q4 — Creation-cohort reporting and case mix (DuckDB).
-- Input : rq_base, request_quality, analysis_requests, manifest_partitions.
-- Output: cohort_counts (analysis_id, created_week_start, created_quarter, borough, channel, descriptor)
--         weekly_volume (analysis_id, week_start) — complete calendar-week spine
-- "Created in week" is not "closed in week" and not a historical backlog. Missing weeks
-- (no acquired coverage) are distinguished from confirmed zero-volume weeks.

CREATE OR REPLACE TABLE cohort_counts AS
SELECT
    getvariable('analysis_id')                                           AS analysis_id,
    b.created_week_start, b.created_quarter,
    b.borough_c AS borough, b.channel_c AS channel, b.descriptor_c AS descriptor,
    count(*)                                                             AS n_candidates,
    count(*) FILTER (WHERE q.disposition = 'ready')                      AS n_duration_eligible,
    count(*) FILTER (WHERE q.disposition = 'quarantine_duration')        AS n_unknown_timing,
    count(*) FILTER (WHERE q.disposition = 'ineligible_created_after_cutoff') AS n_after_cutoff,
    count(*) FILTER (WHERE b.status_class = 'closed')                    AS n_current_closed,
    count(*) FILTER (WHERE b.status_class = 'nonclosed')                 AS n_current_nonclosed
FROM rq_base b
JOIN request_quality q ON q.unique_key = b.unique_key                    -- 1:1
WHERE b.in_scope
GROUP BY ALL;

CREATE OR REPLACE TABLE weekly_volume AS
WITH spine AS (
    SELECT CAST(w AS DATE) AS week_start
    FROM generate_series(
        CAST(date_trunc('week', getvariable('cohort_from_local')) AS TIMESTAMP),
        CAST(getvariable('cohort_to_local') AS TIMESTAMP) - INTERVAL 1 DAY,
        INTERVAL 7 DAY) t(w)
),
days AS (   -- every cohort day and whether its partition was acquired and stable
    SELECT CAST(d AS DATE) AS day,
           CAST(date_trunc('week', d) AS DATE) AS week_start
    FROM generate_series(getvariable('cohort_from_local'),
                         getvariable('cohort_to_local') - INTERVAL 1 DAY, INTERVAL 1 DAY) t(d)
),
cov AS (
    SELECT d.week_start,
           count(*) AS cohort_days,
           count(*) FILTER (WHERE m.status = 'stable') AS stable_days
    FROM days d
    LEFT JOIN manifest_partitions m ON m.partition_id = strftime(d.day, '%Y-%m-%d')   -- m unique on partition_id
    GROUP BY d.week_start
),
vol AS (
    SELECT created_week_start AS week_start, sum(n_candidates) AS n, sum(n_duration_eligible) AS n_eligible
    FROM cohort_counts GROUP BY 1
)
SELECT
    getvariable('analysis_id')                                AS analysis_id,
    s.week_start,
    c.cohort_days,
    c.stable_days = c.cohort_days                             AS coverage_confirmed,
    CASE WHEN c.stable_days = c.cohort_days THEN coalesce(v.n, 0) END          AS n_candidates,
    CASE WHEN c.stable_days = c.cohort_days THEN coalesce(v.n_eligible, 0) END AS n_duration_eligible,
    sum(coalesce(v.n, 0)) OVER (ORDER BY s.week_start ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW)
                                                               AS cumulative_candidates,
    coalesce(v.n, 0) - lag(coalesce(v.n, 0)) OVER (ORDER BY s.week_start)   AS change_vs_prior_week,
    (coalesce(v.n, 0) - lag(coalesce(v.n, 0)) OVER (ORDER BY s.week_start))::DOUBLE
        / NULLIF(lag(coalesce(v.n, 0)) OVER (ORDER BY s.week_start), 0)     AS pct_change_vs_prior_week
FROM spine s
LEFT JOIN cov c ON c.week_start = s.week_start                 -- cov unique on week_start
LEFT JOIN vol v ON v.week_start = s.week_start;                -- vol unique on week_start

-- Q7 — Event ties and risk-set arithmetic (DuckDB).
-- Input : analysis_requests (analysis_id, unique_key) — t30_ms / e30 (exact integer milliseconds).
-- Output: survival_step_counts (analysis_id, axis, group_id, stratum_id, time_ms) — unique.
-- Risk immediately before t = requests with T >= t (cumulative sum from the longest time).
-- Ties: events and censorings at the same t share the pre-t risk set; events are processed first,
-- so censorings at t do not reduce n_at_risk for events at t. KM itself is computed in Python
-- (no SQL logarithms); this table independently verifies its inputs.

CREATE OR REPLACE TABLE survival_step_counts AS
WITH g AS (
    SELECT 'ALL' AS axis, 'ALL' AS group_id, t30_ms, e30 FROM analysis_requests
    UNION ALL SELECT 'borough', borough, t30_ms, e30 FROM analysis_requests
    UNION ALL SELECT 'channel', channel, t30_ms, e30 FROM analysis_requests
),
steps AS (
    SELECT axis, group_id, t30_ms AS time_ms,
           count(*) FILTER (WHERE e30)     AS n_events,
           count(*) FILTER (WHERE NOT e30) AS n_censored
    FROM g GROUP BY ALL
)
SELECT
    getvariable('analysis_id') AS analysis_id, axis, group_id, 'ALL' AS stratum_id, time_ms,
    n_events, n_censored,
    sum(n_events + n_censored) OVER (PARTITION BY axis, group_id)                         AS n_group,
    sum(n_events + n_censored) OVER (PARTITION BY axis, group_id ORDER BY time_ms DESC
                                     ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW)    AS n_at_risk
FROM steps;

CREATE OR REPLACE TABLE risk_set_checks AS
WITH o AS (
    SELECT *, lag(n_at_risk) OVER (PARTITION BY axis, group_id ORDER BY time_ms) AS prev_risk,
              lag(n_events + n_censored) OVER (PARTITION BY axis, group_id ORDER BY time_ms) AS prev_departures,
              row_number() OVER (PARTITION BY axis, group_id ORDER BY time_ms) AS rn
    FROM survival_step_counts
)
SELECT 'first_risk_equals_group_size' AS check_id, count(*) FILTER (WHERE rn = 1 AND n_at_risk <> n_group) AS violations FROM o
UNION ALL SELECT 'risk_nonnegative', count(*) FILTER (WHERE n_at_risk < 0) FROM o
UNION ALL SELECT 'departures_le_risk', count(*) FILTER (WHERE n_events + n_censored > n_at_risk) FROM o
UNION ALL SELECT 'risk_decreases_by_departures', count(*) FILTER (WHERE rn > 1 AND n_at_risk <> prev_risk - prev_departures) FROM o
UNION ALL SELECT 'times_within_horizon', count(*) FILTER (WHERE time_ms < 0 OR time_ms > 30 * 86400000::BIGINT) FROM o
UNION ALL SELECT 'key_unique', count(*) - count(DISTINCT (axis, group_id, stratum_id, time_ms)) FROM o;

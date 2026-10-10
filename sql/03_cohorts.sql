-- Q3 — Quality routing, scientific cohort and duration input (DuckDB).
-- Input : requests_snapshot (snapshot_id, unique_key).
-- Output: quality_reasons   (snapshot_id, unique_key, reason_code) — child table; never joined additively
--         request_quality   (snapshot_id, unique_key)              — exclusive disposition + per-estimand flags
--         analysis_requests (analysis_id, unique_key)              — eligible duration input
--         sensitivity_requests (analysis_id, unique_key)           — in-scope records incl. quarantined, for sensitivities
--         exclusion_flow    (analysis_id, step_order)              — stepwise cohort accounting
-- Durations come only from validated UTC instants (ms integers); never clamped; no DATEDIFF(day) as elapsed time.
-- Variables: analysis_id, cohort_agency, cohort_complaint, cohort_from_local, cohort_to_local,
--            cutoff_local, cutoff_utc_ms, closed_statuses, nonclosed_statuses, borough_values, channel_values.

CREATE OR REPLACE TABLE rq_base AS
SELECT
    r.*,
    CASE WHEN list_contains(getvariable('closed_statuses'), r.status)    THEN 'closed'
         WHEN list_contains(getvariable('nonclosed_statuses'), r.status) THEN 'nonclosed'
         ELSE 'unknown' END                                               AS status_class,
    (r.agency = getvariable('cohort_agency')
     AND r.complaint_type = getvariable('cohort_complaint')
     AND r.created_local >= getvariable('cohort_from_local')
     AND r.created_local <  getvariable('cohort_to_local'))              AS in_scope,
    CASE WHEN list_contains(getvariable('borough_values'), r.borough) THEN r.borough
         ELSE 'UNKNOWN' END                                               AS borough_c,
    CASE WHEN list_contains(getvariable('channel_values'), r.channel) THEN r.channel
         WHEN r.channel IS NULL THEN 'UNKNOWN'
         ELSE 'OTHER:' || r.channel END                                   AS channel_c,
    coalesce(nullif(trim(r.descriptor), ''), 'UNKNOWN')                   AS descriptor_c
FROM requests_snapshot r;

CREATE OR REPLACE TABLE quality_reasons AS
WITH flags AS (
    SELECT snapshot_id, unique_key,
        [
          CASE WHEN created_local >= getvariable('cutoff_local')          THEN 'created_after_cutoff' END,
          CASE WHEN status_class = 'unknown'                              THEN 'unknown_status' END,
          CASE WHEN status_class = 'closed' AND closed_date_raw IS NULL   THEN 'closed_missing_close' END,
          CASE WHEN closed_date_raw IS NOT NULL AND closed_local IS NULL  THEN 'close_unparseable' END,
          CASE WHEN status_class = 'nonclosed' AND closed_local IS NOT NULL THEN 'status_date_conflict' END,
          CASE WHEN coalesce(closed_utc_ms < created_utc_ms, closed_local < created_local)
                                                                          THEN 'close_before_create' END,
          CASE WHEN created_tz_status = 'nonexistent'                     THEN 'created_dst_nonexistent' END,
          CASE WHEN created_tz_status = 'ambiguous'                       THEN 'created_dst_ambiguous' END,
          CASE WHEN created_tz_status = 'no_dst_rule'                     THEN 'created_no_dst_rule' END,
          CASE WHEN closed_tz_status = 'nonexistent'                      THEN 'closed_dst_nonexistent' END,
          CASE WHEN closed_tz_status = 'ambiguous'                        THEN 'closed_dst_ambiguous' END,
          CASE WHEN closed_tz_status = 'no_dst_rule'                      THEN 'closed_no_dst_rule' END,
          CASE WHEN closed_utc_ms > getvariable('cutoff_utc_ms')          THEN 'closed_after_cutoff' END,
          CASE WHEN borough_c = 'UNKNOWN'                                 THEN 'borough_unknown' END,
          CASE WHEN channel_c = 'UNKNOWN'                                 THEN 'channel_missing' END,
          CASE WHEN channel_c LIKE 'OTHER:%'                              THEN 'channel_unexpected' END,
          CASE WHEN descriptor_c = 'UNKNOWN'                              THEN 'descriptor_missing' END
        ] AS reasons
    FROM rq_base
)
SELECT snapshot_id, unique_key, reason_code,
       CASE WHEN reason_code IN ('borough_unknown')                       THEN 'geography'
            WHEN reason_code IN ('channel_missing', 'channel_unexpected', 'descriptor_missing') THEN 'attribute'
            WHEN reason_code = 'closed_after_cutoff'                      THEN 'censoring_note'
            WHEN reason_code = 'created_after_cutoff'                     THEN 'followup_ineligible'
            ELSE 'duration_quarantine' END                                AS reason_class
FROM (SELECT snapshot_id, unique_key, unnest(list_filter(reasons, x -> x IS NOT NULL)) AS reason_code FROM flags);

-- Aggregate the child table to one row per request BEFORE joining (no row multiplication).
CREATE OR REPLACE TABLE request_quality AS
WITH agg AS (
    SELECT unique_key,
           count(*)                                                        AS n_reasons,
           bool_or(reason_class = 'duration_quarantine')                   AS any_duration_quarantine,
           bool_or(reason_code = 'created_after_cutoff')                   AS created_after_cutoff,
           bool_or(reason_code = 'closed_after_cutoff')                    AS closed_after_cutoff,
           arg_min(reason_code, CASE reason_code
                WHEN 'created_after_cutoff'   THEN 1  WHEN 'unknown_status'        THEN 2
                WHEN 'closed_missing_close'   THEN 3  WHEN 'close_unparseable'     THEN 4
                WHEN 'status_date_conflict'   THEN 5  WHEN 'close_before_create'   THEN 6
                WHEN 'created_dst_nonexistent' THEN 7 WHEN 'created_dst_ambiguous' THEN 8
                WHEN 'created_no_dst_rule'    THEN 9  WHEN 'closed_dst_nonexistent' THEN 10
                WHEN 'closed_dst_ambiguous'   THEN 11 WHEN 'closed_no_dst_rule'    THEN 12
                ELSE 99 END)                                               AS top_reason
    FROM quality_reasons
    GROUP BY unique_key
)
SELECT
    b.snapshot_id, b.unique_key, b.in_scope, b.status_class,
    coalesce(a.n_reasons, 0)                                               AS n_reasons,
    CASE WHEN coalesce(a.created_after_cutoff, FALSE)    THEN 'ineligible_created_after_cutoff'
         WHEN coalesce(a.any_duration_quarantine, FALSE) THEN 'quarantine_duration'
         ELSE 'ready' END                                                  AS disposition,
    CASE WHEN coalesce(a.created_after_cutoff, FALSE) OR coalesce(a.any_duration_quarantine, FALSE)
         THEN a.top_reason END                                             AS primary_reason,
    coalesce(a.closed_after_cutoff, FALSE)                                 AS closed_after_cutoff,
    TRUE                                                                   AS eligible_volume,
    b.borough_c <> 'UNKNOWN'                                               AS eligible_geography
FROM rq_base b
LEFT JOIN agg a ON a.unique_key = b.unique_key;                            -- agg unique on unique_key

CREATE OR REPLACE TABLE analysis_requests AS
SELECT
    getvariable('analysis_id')                                             AS analysis_id,
    b.unique_key,
    b.borough_c                                                            AS borough,
    b.channel_c                                                            AS channel,
    b.descriptor_c                                                         AS descriptor,
    b.created_week_start,
    b.created_quarter,
    b.created_month,
    b.created_ny_date,
    q.closed_after_cutoff,
    (b.status_class = 'closed' AND b.closed_utc_ms <= getvariable('cutoff_utc_ms'))      AS event,
    getvariable('cutoff_utc_ms') - b.created_utc_ms                                    AS followup_ms,
    CASE WHEN b.status_class = 'closed' AND b.closed_utc_ms <= getvariable('cutoff_utc_ms')
         THEN b.closed_utc_ms - b.created_utc_ms
         ELSE getvariable('cutoff_utc_ms') - b.created_utc_ms END                      AS u_ms,
    CASE WHEN b.status_class = 'closed' AND b.closed_utc_ms <= getvariable('cutoff_utc_ms')
         THEN 'event'
         WHEN b.status_class = 'closed' THEN 'censored_closed_after_cutoff'
         ELSE 'censored_open' END                                                     AS observation_type,
    b.status_class
FROM rq_base b
JOIN request_quality q ON q.unique_key = b.unique_key                    -- 1:1 on unique_key
WHERE b.in_scope AND q.disposition = 'ready';

-- Derived horizon columns (days as DOUBLE = ms / 86,400,000; events at exactly h count by h).
CREATE OR REPLACE TABLE analysis_requests AS
SELECT *,
    u_ms / 86400000.0                                            AS u_days,
    followup_ms / 86400000.0                                     AS followup_days,
    least(u_ms, 30 * 86400000::BIGINT)                           AS t30_ms,
    event AND u_ms <= 30 * 86400000::BIGINT                      AS e30,
    least(u_ms, 7 * 86400000::BIGINT)                            AS t7_ms,
    event AND u_ms <= 7 * 86400000::BIGINT                       AS e7
FROM analysis_requests;

-- In-scope records with civil-clock information, including quarantined ones (sensitivities only).
CREATE OR REPLACE TABLE sensitivity_requests AS
SELECT
    getvariable('analysis_id')                                   AS analysis_id,
    b.unique_key, b.borough_c AS borough, b.channel_c AS channel, b.descriptor_c AS descriptor,
    b.created_week_start, b.created_quarter, b.created_month, b.status_class,
    q.disposition, q.primary_reason,
    b.created_tz_status, b.closed_tz_status,
    b.created_utc_ms, b.closed_utc_ms,
    epoch_ms(b.closed_local) - epoch_ms(b.created_local)         AS civil_ms,
    datediff('day', b.created_ny_date, b.closed_ny_date)         AS date_only_days,
    epoch_ms(getvariable('cutoff_local')) - epoch_ms(b.created_local) AS civil_followup_ms,
    datediff('day', b.created_ny_date, CAST(getvariable('cutoff_local') AS DATE)) AS date_only_followup_days,
    b.closed_local IS NOT NULL                                   AS has_close,
    b.closed_local <= getvariable('cutoff_local')                AS close_le_cutoff_civil
FROM rq_base b
JOIN request_quality q ON q.unique_key = b.unique_key
WHERE b.in_scope;

CREATE OR REPLACE TABLE exclusion_flow AS
WITH s AS (
    SELECT q.disposition, q.primary_reason
    FROM request_quality q WHERE q.in_scope
)
SELECT getvariable('analysis_id') AS analysis_id, * FROM (
    SELECT 1 AS step_order, 'canonical requests in scope' AS step, count(*) AS n FROM s
    UNION ALL
    SELECT 2, 'ineligible: created after cutoff', count(*) FILTER (WHERE disposition = 'ineligible_created_after_cutoff') FROM s
    UNION ALL
    SELECT 3, 'quarantined for duration: ' || primary_reason, count(*) FROM s
        WHERE disposition = 'quarantine_duration' GROUP BY primary_reason
    UNION ALL
    SELECT 100, 'eligible for duration analysis', count(*) FILTER (WHERE disposition = 'ready') FROM s
);

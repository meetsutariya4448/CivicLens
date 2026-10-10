-- Q6 — Common-support composition and standardization weights (DuckDB).
-- Outcome-blind: uses only counts, creation weeks and follow-up length — never closure status/duration.
-- Input : analysis_requests (analysis_id, unique_key); comparison_defs (comparison_id).
-- Output: comparison_members   (comparison_id, unique_key)
--         group_stratum_support (analysis_id, comparison_id, group_id, stratum_id)
--         cell_support          (analysis_id, comparison_id, stratum_id)
--         reference_weights     (analysis_id, comparison_id, stratum_id)  — supported cells only; sum to 1
--         comparison_coverage   (analysis_id, comparison_id, group_id)
--         comparison_status     (analysis_id, comparison_id)
-- Variables: min_requests, min_weeks, min_coverage, require_followup_days.
-- Missing cells are never filled with zero closure; unsupported cells are retained with counts.

CREATE OR REPLACE TABLE comparison_members AS
SELECT
    d.comparison_id,
    a.unique_key,
    CASE d.axis WHEN 'borough' THEN a.borough ELSE a.channel END          AS group_id,
    a.descriptor                                                          AS s_descriptor,
    a.created_quarter                                                     AS s_quarter,
    CASE d.axis WHEN 'borough' THEN a.channel ELSE a.borough END          AS s_third,
    CASE d.axis WHEN 'borough' THEN 'channel' ELSE 'borough' END          AS s_third_name,
    a.created_week_start,
    a.followup_ms
FROM analysis_requests a
JOIN comparison_defs d
  ON (CASE d.axis WHEN 'borough' THEN a.borough ELSE a.channel END) IN (d.group_a, d.group_b);

CREATE OR REPLACE TABLE group_stratum_support AS
SELECT
    getvariable('analysis_id')                                           AS analysis_id,
    comparison_id, group_id,
    enc(s_descriptor) || '|' || enc(s_quarter) || '|' || enc(s_third)    AS stratum_id,
    s_descriptor, s_quarter, s_third, s_third_name,
    count(*)                                                             AS n_requests,
    count(DISTINCT created_week_start)                                   AS n_weeks,
    min(followup_ms) / 86400000.0                                        AS min_followup_days
FROM comparison_members
GROUP BY ALL;

CREATE OR REPLACE TABLE cell_support AS
WITH cells AS (
    SELECT DISTINCT g.comparison_id, g.stratum_id, g.s_descriptor, g.s_quarter, g.s_third, g.s_third_name
    FROM group_stratum_support g
),
pairs AS (
    SELECT c.*, d.group_a, d.group_b,
           coalesce(ga.n_requests, 0) AS n_a, coalesce(gb.n_requests, 0) AS n_b,
           coalesce(ga.n_weeks, 0)    AS weeks_a, coalesce(gb.n_weeks, 0) AS weeks_b,
           least(coalesce(ga.min_followup_days, 0), coalesce(gb.min_followup_days, 0)) AS min_followup_days
    FROM cells c
    JOIN comparison_defs d USING (comparison_id)                                           -- unique on id
    LEFT JOIN group_stratum_support ga ON ga.comparison_id = c.comparison_id AND ga.stratum_id = c.stratum_id AND ga.group_id = d.group_a
    LEFT JOIN group_stratum_support gb ON gb.comparison_id = c.comparison_id AND gb.stratum_id = c.stratum_id AND gb.group_id = d.group_b
)
SELECT getvariable('analysis_id') AS analysis_id, *,
       (n_a >= getvariable('min_requests') AND n_b >= getvariable('min_requests')
        AND weeks_a >= getvariable('min_weeks') AND weeks_b >= getvariable('min_weeks')
        AND min_followup_days >= getvariable('require_followup_days'))  AS supported,
       CASE WHEN n_a = 0 OR n_b = 0 THEN 'absent_in_one_group'
            WHEN n_a < getvariable('min_requests') OR n_b < getvariable('min_requests') THEN 'too_few_requests'
            WHEN weeks_a < getvariable('min_weeks') OR weeks_b < getvariable('min_weeks') THEN 'too_few_weeks'
            WHEN min_followup_days < getvariable('require_followup_days') THEN 'insufficient_followup'
            ELSE 'supported' END                                         AS support_reason
FROM pairs;

CREATE OR REPLACE TABLE reference_weights AS
SELECT analysis_id, comparison_id, stratum_id, s_descriptor, s_quarter, s_third, s_third_name,
       n_a, n_b, n_a + n_b AS n_pooled,
       (n_a + n_b)::DOUBLE / sum(n_a + n_b) OVER (PARTITION BY comparison_id) AS weight
FROM cell_support
WHERE supported;

CREATE OR REPLACE TABLE comparison_coverage AS
SELECT getvariable('analysis_id') AS analysis_id, g.comparison_id, g.group_id,
       sum(g.n_requests)                                                  AS n_eligible,
       sum(g.n_requests) FILTER (WHERE c.supported)                       AS n_retained,
       coalesce(sum(g.n_requests) FILTER (WHERE c.supported), 0)::DOUBLE / sum(g.n_requests) AS coverage
FROM group_stratum_support g
JOIN cell_support c ON c.comparison_id = g.comparison_id AND c.stratum_id = g.stratum_id   -- 1 cell row per stratum
GROUP BY ALL;

CREATE OR REPLACE TABLE comparison_status AS
SELECT getvariable('analysis_id') AS analysis_id, comparison_id,
       min(coverage)                                                      AS min_group_coverage,
       CASE WHEN min(coverage) >= getvariable('min_coverage') THEN 'standardize' ELSE 'withhold' END AS status,
       (SELECT count(*) FROM reference_weights r WHERE r.comparison_id = cc.comparison_id) AS n_supported_cells,
       (SELECT count(*) FROM cell_support s WHERE s.comparison_id = cc.comparison_id)     AS n_cells
FROM comparison_coverage cc
GROUP BY comparison_id;

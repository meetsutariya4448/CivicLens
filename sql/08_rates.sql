-- Q8 — Annual observed-request rates and channel sensitivity (DuckDB).
-- Input : rq_base/request_quality (volume eligibility, NOT duration eligibility); borough_map; census_county.
-- Output: borough_rates (analysis_id, geoid, channel) — includes a distinct ALL row; never sum ALL with components
--         citywide_channel_shares (analysis_id, channel)
--         rate_geography_coverage (analysis_id) — unknown geography kept as a separate count
--         rate_checks (check_id)
-- Population is joined once per (geoid, channel) row and never summed across rows.
-- Sentinel MOEs (e.g. -555555555 controlled estimate) never enter arithmetic.

CREATE OR REPLACE TABLE rate_numerators AS
SELECT b.borough_c AS borough, b.channel_c AS channel, count(*) AS n_requests
FROM rq_base b
JOIN request_quality q ON q.unique_key = b.unique_key
WHERE b.in_scope AND q.eligible_volume
GROUP BY ALL;

CREATE OR REPLACE TABLE borough_rates AS
WITH per_channel AS (
    SELECT borough, channel, n_requests FROM rate_numerators WHERE borough <> 'UNKNOWN'
    UNION ALL
    SELECT borough, 'ALL', sum(n_requests) FROM rate_numerators WHERE borough <> 'UNKNOWN' GROUP BY borough
)
SELECT
    getvariable('analysis_id')                                     AS analysis_id,
    m.geoid, p.borough, m.county, p.channel, p.n_requests,
    c.acs_vintage, c.estimate                                      AS population,
    c.moe_raw, c.moe_is_sentinel, c.moe_annotation,
    1000.0 * p.n_requests / c.estimate                             AS rate_per_1000,
    CASE WHEN NOT c.moe_is_sentinel AND c.moe_numeric IS NOT NULL AND c.estimate - c.moe_numeric > 0
         THEN 1000.0 * p.n_requests / (c.estimate + c.moe_numeric) END AS rate_moe_low,
    CASE WHEN NOT c.moe_is_sentinel AND c.moe_numeric IS NOT NULL AND c.estimate - c.moe_numeric > 0
         THEN 1000.0 * p.n_requests / (c.estimate - c.moe_numeric) END AS rate_moe_high,
    CASE WHEN c.moe_is_sentinel THEN 'withheld: ' || c.moe_annotation
         WHEN c.moe_numeric IS NULL THEN 'withheld: MOE unavailable'
         ELSE '90% population-MOE sensitivity' END                AS moe_sensitivity_status,
    p.n_requests::DOUBLE / sum(p.n_requests) FILTER (WHERE p.channel <> 'ALL') OVER (PARTITION BY p.borough)
                                                                   AS channel_share_within_borough
FROM per_channel p
JOIN borough_map m ON m.borough = p.borough                                     -- unique on borough
LEFT JOIN census_county c ON c.geoid = m.geoid AND c.acs_vintage = getvariable('acs_vintage');

UPDATE borough_rates SET channel_share_within_borough = 1.0 WHERE channel = 'ALL';

CREATE OR REPLACE TABLE citywide_channel_shares AS
SELECT getvariable('analysis_id') AS analysis_id, channel, sum(n_requests) AS n_requests,
       sum(n_requests)::DOUBLE / (SELECT sum(n_requests) FROM rate_numerators) AS share_of_all_recorded
FROM rate_numerators GROUP BY channel;

CREATE OR REPLACE TABLE rate_geography_coverage AS
SELECT getvariable('analysis_id') AS analysis_id,
       sum(n_requests)                                               AS n_all,
       coalesce(sum(n_requests) FILTER (WHERE borough = 'UNKNOWN'), 0) AS n_unknown_borough,
       coalesce(sum(n_requests) FILTER (WHERE borough = 'UNKNOWN'), 0)::DOUBLE / sum(n_requests) AS unknown_share,
       (SELECT sum(estimate) FROM census_county WHERE acs_vintage = getvariable('acs_vintage')) AS citywide_population
FROM rate_numerators;

CREATE OR REPLACE TABLE rate_checks AS
SELECT 'channel_numerators_sum_to_all' AS check_id,
       count(*) FILTER (WHERE s.sum_components <> a.n_requests) AS violations
FROM (SELECT borough, sum(n_requests) AS sum_components FROM borough_rates WHERE channel <> 'ALL' GROUP BY borough) s
JOIN (SELECT borough, n_requests FROM borough_rates WHERE channel = 'ALL') a USING (borough)
UNION ALL
SELECT 'population_constant_across_channels', count(*) FROM (
    SELECT borough FROM borough_rates GROUP BY borough HAVING count(DISTINCT population) <> 1)
UNION ALL
SELECT 'rates_key_unique', count(*) - count(DISTINCT (geoid, channel)) FROM borough_rates
UNION ALL
SELECT 'known_plus_unknown_equals_all',
       CASE WHEN (SELECT sum(n_requests) FROM borough_rates WHERE channel = 'ALL') + (SELECT n_unknown_borough FROM rate_geography_coverage)
                 = (SELECT n_all FROM rate_geography_coverage) THEN 0 ELSE 1 END
UNION ALL
SELECT 'positive_population', count(*) FILTER (WHERE population IS NULL OR population <= 0) FROM borough_rates;

-- Q5 — Census dimension validation and safe geography join (DuckDB).
-- Input : borough_map (borough) — 5 rows; census_county (acs_vintage, geoid) — 5 rows;
--         rq_base / request_quality for numerators.
-- Output: geo_dim_checks (check_id); borough_numerator_geo (borough) at original numerator grain;
--         geo_join_qa (check_id).
-- Audit uniqueness BEFORE joining; anti-join for missing/unexpected keys; left joins keep
-- unknown geography visible. DISTINCT is never used to repair a multiplied join.

CREATE OR REPLACE TABLE geo_dim_checks AS
SELECT 'borough_map_rows' AS check_id, count(*)::BIGINT AS value, count(*) = 5 AS pass FROM borough_map
UNION ALL SELECT 'borough_map_borough_unique', count(*) - count(DISTINCT borough), count(*) = count(DISTINCT borough) FROM borough_map
UNION ALL SELECT 'borough_map_geoid_unique', count(*) - count(DISTINCT geoid), count(*) = count(DISTINCT geoid) FROM borough_map
UNION ALL SELECT 'census_rows_for_vintage', count(*), count(*) = 5 FROM census_county WHERE acs_vintage = getvariable('acs_vintage')
UNION ALL SELECT 'census_vintage_geoid_unique', count(*) - count(DISTINCT (acs_vintage, geoid)),
                 count(*) = count(DISTINCT (acs_vintage, geoid)) FROM census_county
UNION ALL SELECT 'map_geoids_missing_in_census', count(*), count(*) = 0
          FROM borough_map m ANTI JOIN census_county c ON c.geoid = m.geoid AND c.acs_vintage = getvariable('acs_vintage')
UNION ALL SELECT 'census_geoids_unexpected', count(*), count(*) = 0
          FROM census_county c ANTI JOIN borough_map m ON m.geoid = c.geoid
UNION ALL SELECT 'census_positive_estimates', count(*) FILTER (WHERE estimate > 0), count(*) FILTER (WHERE estimate > 0) = 5
          FROM census_county WHERE acs_vintage = getvariable('acs_vintage')
UNION ALL SELECT 'census_state_county_consistent', count(*), count(*) = 5
          FROM census_county c JOIN borough_map m ON m.geoid = c.geoid
          WHERE c.state_fips = m.state_fips AND c.county_fips = m.county_fips AND starts_with(c.name, m.county);

-- Numerator at borough grain BEFORE the join (one row per borough incl. UNKNOWN).
CREATE OR REPLACE TABLE borough_numerator AS
SELECT b.borough_c AS borough, count(*) AS n_requests
FROM rq_base b
JOIN request_quality q ON q.unique_key = b.unique_key
WHERE b.in_scope AND q.eligible_volume
GROUP BY 1;

CREATE OR REPLACE TABLE borough_numerator_geo AS
SELECT n.borough, n.n_requests, m.geoid, m.county, c.acs_vintage, c.name AS census_name,
       c.estimate AS population, c.estimate_raw, c.moe_raw, c.moe_numeric, c.moe_is_sentinel, c.moe_annotation
FROM borough_numerator n
LEFT JOIN borough_map m ON m.borough = n.borough                                  -- many-to-one, audited unique
LEFT JOIN census_county c ON c.geoid = m.geoid AND c.acs_vintage = getvariable('acs_vintage');  -- audited unique

CREATE OR REPLACE TABLE geo_join_qa AS
SELECT 'rows_pre' AS check_id, (SELECT count(*) FROM borough_numerator)::BIGINT AS value
UNION ALL SELECT 'rows_post', count(*) FROM borough_numerator_geo
UNION ALL SELECT 'numerator_pre', (SELECT sum(n_requests) FROM borough_numerator) FROM (SELECT 1)
UNION ALL SELECT 'numerator_post', sum(n_requests) FROM borough_numerator_geo
UNION ALL SELECT 'unmatched_rows', count(*) FILTER (WHERE geoid IS NULL) FROM borough_numerator_geo
UNION ALL SELECT 'unmatched_requests', coalesce(sum(n_requests) FILTER (WHERE geoid IS NULL), 0) FROM borough_numerator_geo
UNION ALL SELECT 'matched_without_population', count(*) FILTER (WHERE geoid IS NOT NULL AND population IS NULL) FROM borough_numerator_geo;

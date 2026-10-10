-- Engineering aggregates for the all-311 2024 processing population (DuckDB twin of the Spark job).
-- NOT a cross-agency closure study: counts/QA only (doc 05 workload ladder).
-- Requires: requests_snapshot, rq_base, request_quality, quality_reasons, borough_map, census_county.
-- Grains: eng_agency_month (agency, created_month, status_class); eng_reason_counts (reason_code);
--         eng_borough_channel (borough, channel); eng_dst_counts (field, tz_status).

CREATE OR REPLACE TABLE eng_agency_month AS
SELECT b.agency, b.created_month, b.status_class,
       count(*)                                                       AS n_requests,
       count(*) FILTER (WHERE q.disposition = 'ready')                AS n_ready,
       count(*) FILTER (WHERE q.disposition = 'quarantine_duration')  AS n_quarantine
FROM rq_base b
JOIN request_quality q ON q.unique_key = b.unique_key               -- 1:1
GROUP BY ALL;

CREATE OR REPLACE TABLE eng_reason_counts AS
SELECT reason_code, reason_class, count(*) AS n
FROM quality_reasons GROUP BY ALL;

-- Many-to-one dimension join at request grain (population repeated; never summed).
CREATE OR REPLACE TABLE eng_borough_channel AS
WITH j AS (
    SELECT b.borough_c AS borough, b.channel_c AS channel, m.geoid, c.estimate AS population
    FROM rq_base b
    LEFT JOIN borough_map m ON m.borough = b.borough_c                        -- unique on borough
    LEFT JOIN census_county c ON c.geoid = m.geoid AND c.acs_vintage = 'acs5_2024'
)
SELECT borough, channel, geoid, count(*) AS n_requests, any_value(population) AS population
FROM j GROUP BY ALL;

CREATE OR REPLACE TABLE eng_dst_counts AS
SELECT 'created' AS field, created_tz_status AS tz_status, count(*) AS n FROM requests_snapshot GROUP BY ALL
UNION ALL
SELECT 'closed', closed_tz_status, count(*) FROM requests_snapshot GROUP BY ALL;

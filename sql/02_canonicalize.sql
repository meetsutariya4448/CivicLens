-- Q2 — Deterministic identity audit, deduplication and time normalization (DuckDB).
-- Input : source_pages (snapshot_id, page_id, row_ordinal); dst_dim (year).
-- Output: occ                  (snapshot_id, page_id, row_ordinal)   — every raw occurrence + disposition
--         structural_rejects   (snapshot_id, page_id, row_ordinal)
--         key_groups           (unique_key)
--         conflict_groups      (snapshot_id, unique_key)              — one conflicting ID
--         conflict_occurrences (snapshot_id, page_id, row_ordinal)   — its raw occurrences
--         identical_redundant  (snapshot_id, page_id, row_ordinal)
--         requests_snapshot    (snapshot_id, unique_key)              — one canonical request
-- Exclusive accounting: N_raw = rejects + conflict occurrences + identical redundant + canonical.
-- A conflicting ID is never resolved by choosing Closed / latest / shortest; it is quarantined whole.

-- Collision-safe field encoding: 'S<len>:<value>' or 'N' for NULL (same in Spark).
CREATE OR REPLACE MACRO enc(x) AS coalesce('S' || length(x)::VARCHAR || ':' || x, 'N');

CREATE OR REPLACE MACRO strict_ts(x) AS
    CASE WHEN x IS NOT NULL
              AND regexp_full_match(x, '\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d{1,3})?')
         THEN try_cast(replace(x, 'T', ' ') AS TIMESTAMP) END;

-- New York localization through the shared DST dimension (no engine tz database, no guessed fold).
CREATE OR REPLACE MACRO tz_status(lt, ds, de) AS
    CASE WHEN lt IS NULL THEN 'unparseable'
         WHEN ds IS NULL THEN 'no_dst_rule'
         WHEN lt >= ds AND lt < ds + INTERVAL 1 HOUR THEN 'nonexistent'
         WHEN lt >= de - INTERVAL 1 HOUR AND lt < de THEN 'ambiguous'
         ELSE 'ok' END;

CREATE OR REPLACE MACRO utc_ms(lt, ds, de) AS
    CASE WHEN tz_status(lt, ds, de) = 'ok'
         THEN epoch_ms(lt)
              + (CASE WHEN lt >= ds + INTERVAL 1 HOUR AND lt < de - INTERVAL 1 HOUR THEN 4 ELSE 5 END)
                * 3600000::BIGINT
    END;

CREATE OR REPLACE TABLE occ AS
SELECT
    s.*,
    CASE
        WHEN NOT s.is_object                                  THEN 'non_object_record'
        WHEN s.extra_keys IS NOT NULL                         THEN 'unexpected_fields'
        WHEN s.unique_key IS NULL OR trim(s.unique_key) = ''  THEN 'missing_key'
        WHEN s.created_date IS NULL                           THEN 'created_missing'
        WHEN strict_ts(s.created_date) IS NULL                THEN 'created_unparseable'
    END AS structural_reject_reason,
    sha256(concat_ws('|', enc(s.unique_key), enc(s.created_date), enc(s.closed_date), enc(s.agency),
                     enc(s.agency_name), enc(s.complaint_type), enc(s.descriptor), enc(s.status),
                     enc(s.borough), enc(s.open_data_channel_type),
                     enc(s.resolution_action_updated_date))) AS payload_hash
FROM source_pages s;

CREATE OR REPLACE TABLE structural_rejects AS
SELECT snapshot_id, partition_id, page_id, row_ordinal, structural_reject_reason
FROM occ WHERE structural_reject_reason IS NOT NULL;

CREATE OR REPLACE TABLE key_groups AS
SELECT unique_key,
       count(*)                     AS n_occurrences,
       count(DISTINCT payload_hash) AS n_payloads
FROM occ
WHERE structural_reject_reason IS NULL
GROUP BY unique_key;

CREATE OR REPLACE TABLE conflict_groups AS
SELECT getvariable('snapshot_id') AS snapshot_id, unique_key, n_occurrences, n_payloads
FROM key_groups WHERE n_payloads > 1;

CREATE OR REPLACE TABLE conflict_occurrences AS
SELECT o.snapshot_id, o.page_id, o.row_ordinal, o.unique_key, o.payload_hash
FROM occ o
JOIN conflict_groups g ON g.unique_key = o.unique_key          -- g unique on unique_key
WHERE o.structural_reject_reason IS NULL;

-- One payload per ID: rank identical occurrences by provenance position only.
CREATE OR REPLACE TABLE occ_ranked AS
SELECT o.*, g.n_occurrences,
       row_number() OVER (PARTITION BY o.unique_key ORDER BY o.page_id, o.row_ordinal) AS occ_rank
FROM occ o
JOIN key_groups g ON g.unique_key = o.unique_key               -- g unique on unique_key
WHERE o.structural_reject_reason IS NULL AND g.n_payloads = 1;

CREATE OR REPLACE TABLE identical_redundant AS
SELECT snapshot_id, page_id, row_ordinal, unique_key
FROM occ_ranked WHERE occ_rank > 1;

CREATE OR REPLACE TABLE requests_snapshot AS
WITH c AS (
    SELECT *, strict_ts(created_date) AS created_local, strict_ts(closed_date) AS closed_local,
           strict_ts(resolution_action_updated_date) AS rau_local
    FROM occ_ranked WHERE occ_rank = 1
)
SELECT
    c.snapshot_id,
    c.unique_key,
    c.page_id,
    c.row_ordinal,
    c.n_occurrences                         AS n_identical_occurrences,
    c.payload_hash,
    c.created_date                          AS created_date_raw,
    c.closed_date                           AS closed_date_raw,
    c.resolution_action_updated_date        AS rau_date_raw,
    c.agency,
    c.agency_name,
    c.complaint_type,
    c.descriptor,
    c.status,
    c.borough,
    c.open_data_channel_type                AS channel,
    c.created_local,
    tz_status(c.created_local, dc.dst_start_local, dc.dst_end_local)   AS created_tz_status,
    utc_ms(c.created_local, dc.dst_start_local, dc.dst_end_local)      AS created_utc_ms,
    c.closed_local,
    CASE WHEN c.closed_date IS NULL THEN 'missing'
         ELSE tz_status(c.closed_local, dx.dst_start_local, dx.dst_end_local) END AS closed_tz_status,
    utc_ms(c.closed_local, dx.dst_start_local, dx.dst_end_local)       AS closed_utc_ms,
    c.rau_local,
    CAST(c.created_local AS DATE)                                      AS created_ny_date,
    CAST(date_trunc('week', c.created_local) AS DATE)                  AS created_week_start,
    year(c.created_local)::VARCHAR || 'Q' || quarter(c.created_local)::VARCHAR AS created_quarter,
    strftime(c.created_local, '%Y-%m')                                 AS created_month,
    CAST(c.closed_local AS DATE)                                       AS closed_ny_date
FROM c
LEFT JOIN dst_dim dc ON dc.year = year(c.created_local)                -- dst_dim unique on year
LEFT JOIN dst_dim dx ON dx.year = year(c.closed_local);

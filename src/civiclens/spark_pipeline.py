"""Local PySpark pipeline for the all-311 calendar-2024 engineering workload (M6).

Two stages, both explicit-schema and DataFrame/Spark-SQL only (no RDD, no
SparkContext tricks, no cache/checkpoint), so the transformation code is
portable to Databricks serverless (Spark Connect):

* ``ingest_raw``  — raw gzipped JSON page files → ``source_pages`` with exact
  ``row_ordinal`` via whole-file text + ``from_json(array<map<string,string>>)``
  + ``posexplode``; unexpected keys are detected, not dropped.
* ``transform``   — ``source_pages`` → canonical requests (dedup/conflict
  ledger), New York localization through the DST dimension, quality reasons,
  exclusive dispositions, the HPD HEAT/HOT WATER 2024 cohort and engineering
  aggregates; partitioned Parquet by creation month.

The logic mirrors sql/02, 03 and 10 (DuckDB); parity is verified row-for-row.
Local mode on one Mac is not a distributed production cluster.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

from civiclens.time import dst_transition_rows

# NOTE: civiclens.config (PyYAML, local paths) is imported lazily inside local-only helpers so
# that ingest_raw/transform can run unchanged on Databricks serverless with an explicit cfg.

RAW_FIELDS = ["unique_key", "created_date", "closed_date", "agency", "agency_name", "complaint_type",
              "descriptor", "status", "borough", "open_data_channel_type",
              "resolution_action_updated_date"]
TS_RE = r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d{1,3})?$"


def get_spark(app: str = "civiclens", master: str | None = None, driver_memory: str | None = None,
              shuffle_partitions: int | None = None):
    from pyspark.sql import SparkSession
    from civiclens.config import load_config, spark_env
    spark_env()
    res = load_config()["resources"]
    want_mem = driver_memory or res["spark_driver_memory"]
    active = SparkSession.getActiveSession()
    if active is not None:
        have = active.sparkContext.getConf().get("spark.driver.memory", "1g")
        if have != want_mem:
            # The JVM heap is fixed at launch; reusing a JVM started elsewhere silently ignores
            # spark.driver.memory (reproduction finding 2026-10-10: OOM in the combined `all` stage).
            raise RuntimeError(f"active Spark JVM has driver memory {have}, need {want_mem}; "
                               "run this stage in a fresh process")
    spark = (SparkSession.builder.master(master or res["spark_master"]).appName(app)
            .config("spark.driver.memory", driver_memory or res["spark_driver_memory"])
            .config("spark.sql.session.timeZone", "UTC")
            .config("spark.sql.ansi.enabled", "true")
            .config("spark.sql.shuffle.partitions", str(shuffle_partitions or res["spark_shuffle_partitions"]))
            .config("spark.sql.adaptive.enabled", "true")
            .config("spark.ui.showConsoleProgress", "false")
            .getOrCreate())
    have = spark.sparkContext.getConf().get("spark.driver.memory", "1g")
    if have != want_mem:
        spark.stop()
        raise RuntimeError(f"Spark JVM started with driver memory {have}, need {want_mem}; use a fresh process")
    return spark


def source_schema():
    from pyspark.sql import types as T
    return T.StructType(
        [T.StructField("snapshot_id", T.StringType()), T.StructField("partition_id", T.StringType()),
         T.StructField("page_id", T.StringType()), T.StructField("row_ordinal", T.IntegerType()),
         T.StructField("is_object", T.BooleanType()), T.StructField("extra_keys", T.StringType())]
        + [T.StructField(f, T.StringType()) for f in RAW_FIELDS])


def ingest_raw(spark, snapshot_id: str, manifest: dict, raw_root: str | None = None):
    """Raw page files listed in the manifest → source_pages DataFrame (explicit schema).

    ``raw_root`` is the directory containing ``<snapshot_id>/<partition>/page_*.json.gz``
    (local data/raw or a Unity Catalog volume path). File identity comes from the
    ``_metadata.file_path`` column (``input_file_name()`` is unsupported in Unity Catalog).
    """
    from pyspark.sql import functions as F, types as T
    if raw_root is None:
        from civiclens.config import DATA_RAW
        raw_root = str(DATA_RAW)
    files = [f"{raw_root.rstrip('/')}/{pg['file']}" for p in manifest["partitions"] for pg in p["pages"]]
    raw = spark.read.text(files, wholetext=True).select("value", F.col("_metadata.file_path").alias("path"))
    arr = F.from_json("value", T.ArrayType(T.MapType(T.StringType(), T.StringType())))
    ex = raw.select("path", F.posexplode(arr).alias("row_ordinal", "m"))
    # page path .../<snapshot>/<partition_id>/page_0000.json.gz → page_id "<partition_id>/p0000"
    part = F.regexp_extract("path", r"/([^/]+)/page_(\d{4})\.json\.gz$", 1)
    pno = F.regexp_extract("path", r"/([^/]+)/page_(\d{4})\.json\.gz$", 2)
    extra = F.array_sort(F.array_except(F.map_keys("m"), F.array(*[F.lit(f) for f in RAW_FIELDS])))
    extra_json = F.when(F.size(extra) > 0, F.concat(
        F.lit("["), F.concat_ws(", ", F.transform(extra, lambda x: F.concat(F.lit('"'), x, F.lit('"')))), F.lit("]")))
    out = ex.select(
        F.lit(snapshot_id).alias("snapshot_id"), part.alias("partition_id"),
        F.concat(part, F.lit("/p"), pno).alias("page_id"), F.col("row_ordinal").cast("int"),
        F.col("m").isNotNull().alias("is_object"), extra_json.alias("extra_keys"),
        *[F.col("m").getItem(f).alias(f) for f in RAW_FIELDS])
    return out


def _enc(c):
    from pyspark.sql import functions as F
    return F.coalesce(F.concat(F.lit("S"), F.length(c).cast("string"), F.lit(":"), c), F.lit("N"))


def strict_ts(colname: str):
    from pyspark.sql import functions as F
    c = F.col(colname)
    return F.when(c.isNotNull() & c.rlike(TS_RE),
                  F.expr(f"try_cast(replace({colname}, 'T', ' ') AS timestamp_ntz)"))


def tz_cols(spark, df, lt: str, prefix: str):
    """Join the DST dimension by local year and derive <prefix>_tz_status / <prefix>_utc_ms."""
    from pyspark.sql import functions as F
    dims = spark.createDataFrame([(r["year"], r["dst_start_local"], r["dst_end_local"])
                                  for r in dst_transition_rows(2019, 2027)],
                                 "year INT, ds STRING, de STRING")
    dims = dims.select(F.col("year").alias(f"{prefix}_yr"),
                       F.to_timestamp_ntz("ds").alias(f"{prefix}_ds"), F.to_timestamp_ntz("de").alias(f"{prefix}_de"))
    df = df.join(F.broadcast(dims), F.year(F.col(lt)) == F.col(f"{prefix}_yr"), "left")
    t, ds, de = F.col(lt), F.col(f"{prefix}_ds"), F.col(f"{prefix}_de")
    one = F.expr("INTERVAL 1 HOUR")
    status = (F.when(t.isNull(), "unparseable").when(ds.isNull(), "no_dst_rule")
              .when((t >= ds) & (t < ds + one), "nonexistent")
              .when((t >= de - one) & (t < de), "ambiguous").otherwise("ok"))
    local_ms = F.unix_micros(t.cast("timestamp")) / F.lit(1000)
    offset = F.when((t >= ds + one) & (t < de - one), F.lit(4)).otherwise(F.lit(5))
    utc = F.when(status == "ok", (local_ms + offset * F.lit(3600000)).cast("bigint"))
    return df.withColumn(f"{prefix}_tz_status", status).withColumn(f"{prefix}_utc_ms", utc) \
             .drop(f"{prefix}_yr", f"{prefix}_ds", f"{prefix}_de")


def transform(spark, src, cutoff_local: str, cutoff_utc_ms: int, cfg: dict | None = None) -> dict:
    """source_pages → canonical/quality/cohort DataFrames (lazy)."""
    from pyspark.sql import Window, functions as F
    if cfg is None:
        from civiclens.config import load_config
        cfg = load_config()
    closed = cfg["status_vocabulary"]["closed"]
    nonclosed = cfg["status_vocabulary"]["clearly_nonclosed"]
    boroughs = [b["borough"] for b in cfg["geography"]["borough_map"]]
    channels = ["ONLINE", "PHONE", "MOBILE"]
    m = cfg["cohorts"]["main"]

    rej = (F.when(~F.col("is_object"), "non_object_record")
           .when(F.col("extra_keys").isNotNull(), "unexpected_fields")
           .when(F.col("unique_key").isNull() | (F.trim("unique_key") == ""), "missing_key")
           .when(F.col("created_date").isNull(), "created_missing")
           .when(strict_ts("created_date").isNull(), "created_unparseable"))
    occ = src.withColumn("structural_reject_reason", rej).withColumn(
        "payload_hash", F.sha2(F.concat_ws("|", *[_enc(F.col(f)) for f in RAW_FIELDS]), 256))
    ok = occ.filter(F.col("structural_reject_reason").isNull())
    key_groups = ok.groupBy("unique_key").agg(F.count("*").alias("n_occurrences"),
                                              F.countDistinct("payload_hash").alias("n_payloads"))
    conflict_groups = key_groups.filter("n_payloads > 1")
    w = Window.partitionBy("unique_key").orderBy("page_id", "row_ordinal")
    ranked = ok.join(key_groups.filter("n_payloads = 1"), "unique_key").withColumn("occ_rank", F.row_number().over(w))
    canon = ranked.filter("occ_rank = 1")
    canon = (canon.withColumn("created_local", strict_ts("created_date"))
             .withColumn("closed_local", strict_ts("closed_date")))
    canon = tz_cols(spark, canon, "created_local", "created")
    canon = tz_cols(spark, canon, "closed_local", "closed")
    canon = canon.withColumn("closed_tz_status", F.when(F.col("closed_date").isNull(), "missing")
                             .otherwise(F.col("closed_tz_status")))
    req = canon.select(
        "snapshot_id", "unique_key", "page_id", "row_ordinal",
        F.col("n_occurrences").alias("n_identical_occurrences"), "payload_hash",
        F.col("created_date").alias("created_date_raw"), F.col("closed_date").alias("closed_date_raw"),
        F.col("resolution_action_updated_date").alias("rau_date_raw"),
        "agency", "agency_name", "complaint_type", "descriptor", "status", "borough",
        F.col("open_data_channel_type").alias("channel"),
        "created_local", "created_tz_status", "created_utc_ms", "closed_local", "closed_tz_status", "closed_utc_ms",
        F.col("created_local").cast("date").alias("created_ny_date"),
        F.date_trunc("week", "created_local").cast("date").alias("created_week_start"),
        F.concat(F.year("created_local").cast("string"), F.lit("Q"), F.quarter("created_local").cast("string")).alias("created_quarter"),
        F.date_format("created_local", "yyyy-MM").alias("created_month"),
        F.col("closed_local").cast("date").alias("closed_ny_date"))

    c_local = F.lit(cutoff_local.replace("T", " ")).cast("timestamp_ntz")
    base = (req
            .withColumn("status_class", F.when(F.col("status").isin(closed), "closed")
                        .when(F.col("status").isin(nonclosed), "nonclosed").otherwise("unknown"))
            .withColumn("in_scope", F.coalesce(
                (F.col("agency") == m["agency"]) & (F.col("complaint_type") == m["complaint_type"])
                & (F.col("created_local") >= F.lit(m["created_from_local"].replace("T", " ")).cast("timestamp_ntz"))
                & (F.col("created_local") < F.lit(m["created_to_local"].replace("T", " ")).cast("timestamp_ntz")),
                F.lit(False)))
            .withColumn("borough_c", F.when(F.col("borough").isin(boroughs), F.col("borough")).otherwise("UNKNOWN"))
            .withColumn("channel_c", F.when(F.col("channel").isin(channels), F.col("channel"))
                        .when(F.col("channel").isNull(), "UNKNOWN")
                        .otherwise(F.concat(F.lit("OTHER:"), F.col("channel"))))
            .withColumn("descriptor_c", F.coalesce(F.when(F.trim("descriptor") != "", F.col("descriptor")),
                                                   F.lit("UNKNOWN"))))
    cut_ms = F.lit(cutoff_utc_ms).cast("bigint")
    reasons = F.array(
        F.when(F.col("created_local") >= c_local, "created_after_cutoff"),
        F.when(F.col("status_class") == "unknown", "unknown_status"),
        F.when((F.col("status_class") == "closed") & F.col("closed_date_raw").isNull(), "closed_missing_close"),
        F.when(F.col("closed_date_raw").isNotNull() & F.col("closed_local").isNull(), "close_unparseable"),
        F.when((F.col("status_class") == "nonclosed") & F.col("closed_local").isNotNull(), "status_date_conflict"),
        F.when(F.coalesce(F.col("closed_utc_ms") < F.col("created_utc_ms"),
                          F.col("closed_local") < F.col("created_local")), "close_before_create"),
        F.when(F.col("created_tz_status") == "nonexistent", "created_dst_nonexistent"),
        F.when(F.col("created_tz_status") == "ambiguous", "created_dst_ambiguous"),
        F.when(F.col("created_tz_status") == "no_dst_rule", "created_no_dst_rule"),
        F.when(F.col("closed_tz_status") == "nonexistent", "closed_dst_nonexistent"),
        F.when(F.col("closed_tz_status") == "ambiguous", "closed_dst_ambiguous"),
        F.when(F.col("closed_tz_status") == "no_dst_rule", "closed_no_dst_rule"),
        F.when(F.col("closed_utc_ms") > cut_ms, "closed_after_cutoff"),
        F.when(F.col("borough_c") == "UNKNOWN", "borough_unknown"),
        F.when(F.col("channel_c") == "UNKNOWN", "channel_missing"),
        F.when(F.col("channel_c").startswith("OTHER:"), "channel_unexpected"),
        F.when(F.col("descriptor_c") == "UNKNOWN", "descriptor_missing"))
    qr = (base.select("snapshot_id", "unique_key", F.explode(F.filter(reasons, lambda x: x.isNotNull())).alias("reason_code"))
          .withColumn("reason_class",
                      F.when(F.col("reason_code") == "borough_unknown", "geography")
                      .when(F.col("reason_code").isin("channel_missing", "channel_unexpected", "descriptor_missing"), "attribute")
                      .when(F.col("reason_code") == "closed_after_cutoff", "censoring_note")
                      .when(F.col("reason_code") == "created_after_cutoff", "followup_ineligible")
                      .otherwise("duration_quarantine")))
    prio = F.create_map(*[x for i, r in enumerate(
        ["created_after_cutoff", "unknown_status", "closed_missing_close", "close_unparseable", "status_date_conflict",
         "close_before_create", "created_dst_nonexistent", "created_dst_ambiguous", "created_no_dst_rule",
         "closed_dst_nonexistent", "closed_dst_ambiguous", "closed_no_dst_rule"], 1) for x in (F.lit(r), F.lit(i))])
    agg = qr.groupBy("unique_key").agg(
        F.count("*").alias("n_reasons"),
        F.max((F.col("reason_class") == "duration_quarantine").cast("int")).alias("any_dq"),
        F.max((F.col("reason_code") == "created_after_cutoff").cast("int")).alias("cac"),
        F.max((F.col("reason_code") == "closed_after_cutoff").cast("int")).alias("clac"),
        F.min_by("reason_code", F.coalesce(prio[F.col("reason_code")], F.lit(99))).alias("top_reason"))
    rq = (base.join(agg, "unique_key", "left")
          .select("snapshot_id", "unique_key", "in_scope", "status_class",
                  F.coalesce("n_reasons", F.lit(0)).cast("bigint").alias("n_reasons"),
                  F.when(F.coalesce("cac", F.lit(0)) == 1, "ineligible_created_after_cutoff")
                  .when(F.coalesce("any_dq", F.lit(0)) == 1, "quarantine_duration").otherwise("ready").alias("disposition"),
                  F.when((F.coalesce("cac", F.lit(0)) == 1) | (F.coalesce("any_dq", F.lit(0)) == 1), F.col("top_reason")).alias("primary_reason"),
                  (F.coalesce("clac", F.lit(0)) == 1).alias("closed_after_cutoff"),
                  F.lit(True).alias("eligible_volume"),
                  (F.col("borough_c") != "UNKNOWN").alias("eligible_geography")))
    ev = (F.col("status_class") == "closed") & (F.col("closed_utc_ms") <= cut_ms)
    ar = (base.join(rq.select("unique_key", "disposition", "closed_after_cutoff"), "unique_key")
          .filter(F.col("in_scope") & (F.col("disposition") == "ready"))
          .select(F.lit(cfg["analysis_id"]).alias("analysis_id"), "unique_key",
                  F.col("borough_c").alias("borough"), F.col("channel_c").alias("channel"),
                  F.col("descriptor_c").alias("descriptor"), "created_week_start", "created_quarter",
                  "created_month", "created_ny_date", "closed_after_cutoff", ev.alias("event"),
                  (cut_ms - F.col("created_utc_ms")).alias("followup_ms"),
                  F.when(ev, F.col("closed_utc_ms") - F.col("created_utc_ms"))
                  .otherwise(cut_ms - F.col("created_utc_ms")).alias("u_ms"),
                  F.when(ev, "event").when(F.col("status_class") == "closed", "censored_closed_after_cutoff")
                  .otherwise("censored_open").alias("observation_type"), "status_class"))
    H30, H7 = 30 * 86400000, 7 * 86400000
    ar = (ar.withColumn("u_days", F.col("u_ms") / 86400000.0).withColumn("followup_days", F.col("followup_ms") / 86400000.0)
          .withColumn("t30_ms", F.least("u_ms", F.lit(H30).cast("bigint")))
          .withColumn("e30", F.col("event") & (F.col("u_ms") <= H30))
          .withColumn("t7_ms", F.least("u_ms", F.lit(H7).cast("bigint")))
          .withColumn("e7", F.col("event") & (F.col("u_ms") <= H7)))
    return {"occ": occ, "key_groups": key_groups, "conflict_groups": conflict_groups,
            "requests_snapshot": req, "rq_base": base, "quality_reasons": qr, "request_quality": rq,
            "analysis_requests": ar}


def engineering_aggregates(spark, t: dict, borough_map_pdf, census_pdf) -> dict:
    from pyspark.sql import functions as F
    base, rq, qr, req = t["rq_base"], t["request_quality"], t["quality_reasons"], t["requests_snapshot"]
    agency_month = (base.join(rq.select("unique_key", "disposition"), "unique_key")
                    .groupBy("agency", "created_month", "status_class")
                    .agg(F.count("*").alias("n_requests"),
                         F.count(F.when(F.col("disposition") == "ready", 1)).alias("n_ready"),
                         F.count(F.when(F.col("disposition") == "quarantine_duration", 1)).alias("n_quarantine")))
    reasons = qr.groupBy("reason_code", "reason_class").agg(F.count("*").alias("n"))
    bmap = spark.createDataFrame(borough_map_pdf[["borough", "geoid"]])
    cen = spark.createDataFrame(census_pdf[["geoid", "acs_vintage", "estimate"]].astype({"estimate": "int64"}))
    assert bmap.count() == bmap.select("borough").distinct().count()          # dimension uniqueness first
    j = (base.select(F.col("borough_c").alias("borough"), F.col("channel_c").alias("channel"))
         .join(F.broadcast(bmap), "borough", "left")
         .join(F.broadcast(cen.filter("acs_vintage = 'acs5_2024'")), "geoid", "left"))
    borough_channel = j.groupBy("borough", "channel", "geoid").agg(
        F.count("*").alias("n_requests"), F.first("estimate", ignorenulls=True).alias("population"))
    dst = (req.groupBy(F.lit("created").alias("field"), F.col("created_tz_status").alias("tz_status")).agg(F.count("*").alias("n"))
           .unionByName(req.groupBy(F.lit("closed").alias("field"), F.col("closed_tz_status").alias("tz_status")).agg(F.count("*").alias("n"))))
    return {"eng_agency_month": agency_month, "eng_reason_counts": reasons,
            "eng_borough_channel": borough_channel, "eng_dst_counts": dst}


# ---------------------------------------------------------------------------------------------
# Orchestration: Spark run, DuckDB twin, parity and snapshot revision comparison
# ---------------------------------------------------------------------------------------------
PARITY_TABLES = {
    "requests_snapshot": ["unique_key", "page_id", "row_ordinal", "n_identical_occurrences", "payload_hash",
                          "agency", "complaint_type", "descriptor", "status", "borough", "channel",
                          "created_local", "created_tz_status", "created_utc_ms", "closed_local",
                          "closed_tz_status", "closed_utc_ms", "created_ny_date", "created_week_start",
                          "created_quarter", "created_month"],
    "request_quality": ["unique_key", "in_scope", "status_class", "n_reasons", "disposition", "primary_reason",
                        "closed_after_cutoff", "eligible_geography"],
    "quality_reasons": ["unique_key", "reason_code", "reason_class"],
    "analysis_requests": ["unique_key", "borough", "channel", "descriptor", "created_week_start", "created_quarter",
                          "event", "followup_ms", "u_ms", "t30_ms", "e30", "t7_ms", "e7", "observation_type"],
    "eng_agency_month": ["agency", "created_month", "status_class", "n_requests", "n_ready", "n_quarantine"],
    "eng_reason_counts": ["reason_code", "reason_class", "n"],
    "eng_borough_channel": ["borough", "channel", "geoid", "n_requests", "population"],
    "eng_dst_counts": ["field", "tz_status", "n"],
}


def dir_bytes(p: Path) -> tuple[int, int]:
    files = [f for f in p.rglob("*.parquet")]
    return len(files), sum(f.stat().st_size for f in files)


def run_spark_job(snapshot_id: str, out_dir: Path, cutoff_local: str, cutoff_utc_ms: int,
                  master: str | None = None) -> dict:
    """Full Spark run: ingest parity copy + transform + partitioned writes + read-back."""
    import resource
    from pyspark.sql import functions as F
    from civiclens.config import load_config
    from civiclens.geography import borough_map_df, load_census_county
    from civiclens.quality import load_manifest, source_pages_dir
    rec: dict = {"snapshot_id": snapshot_id}
    t0 = time.perf_counter()
    spark = get_spark("civiclens-engineering", master=master)
    rec["spark_startup_s"] = round(time.perf_counter() - t0, 2)
    rec["spark_version"] = spark.version
    rec["spark_conf"] = {k: spark.conf.get(k) for k in
                         ["spark.master", "spark.driver.memory", "spark.sql.shuffle.partitions",
                          "spark.sql.session.timeZone", "spark.sql.ansi.enabled", "spark.sql.adaptive.enabled"]}
    man = load_manifest(snapshot_id)
    # 1) ingest raw JSON → source_pages (parity copy)
    t = time.perf_counter()
    sp = ingest_raw(spark, snapshot_id, man)
    sp.write.mode("overwrite").parquet(str(out_dir / "spark_source_pages"))
    n_ing = spark.read.schema(source_schema()).parquet(str(out_dir / "spark_source_pages")).count()
    rec["ingest"] = {"seconds": round(time.perf_counter() - t, 2), "rows_read_back": n_ing,
                     "input_raw_files": sum(len(p["pages"]) for p in man["partitions"]),
                     "input_raw_bytes_gz": man["file_bytes"], "input_raw_bytes_json": man["raw_bytes"]}
    # 2) transform from the Python-built source_pages (identical input to DuckDB)
    t = time.perf_counter()
    src = spark.read.schema(source_schema()).parquet(str(source_pages_dir(snapshot_id)))
    tr = transform(spark, src, cutoff_local, cutoff_utc_ms, load_config())
    eng = engineering_aggregates(spark, tr, borough_map_df(), load_census_county())
    (tr["requests_snapshot"].repartition("created_month").write.mode("overwrite")
     .partitionBy("created_month").parquet(str(out_dir / "requests_snapshot")))
    for name in ("request_quality", "quality_reasons"):
        tr[name].repartition(8).write.mode("overwrite").parquet(str(out_dir / name))
    tr["analysis_requests"].coalesce(1).write.mode("overwrite").parquet(str(out_dir / "analysis_requests"))
    for name, df in eng.items():
        df.coalesce(1).write.mode("overwrite").parquet(str(out_dir / name))
    rec["transform_write_s"] = round(time.perf_counter() - t, 2)
    # 3) read back what was written (materialization proof)
    back = {}
    for name in ["requests_snapshot", "request_quality", "quality_reasons", "analysis_requests", *eng]:
        n_files, n_bytes = dir_bytes(out_dir / name)
        back[name] = {"rows": spark.read.parquet(str(out_dir / name)).count(), "files": n_files, "bytes": n_bytes}
    rec["outputs"] = back
    parts = (spark.read.parquet(str(out_dir / "requests_snapshot")).groupBy("created_month").count()
             .orderBy("created_month").toPandas())
    rec["requests_partitions"] = parts.to_dict("records")
    rec["occurrence_identity"] = {
        "raw": src.count(),
        "structural_rejects": tr["occ"].filter(F.col("structural_reject_reason").isNotNull()).count(),
        "conflict_groups": tr["conflict_groups"].count(),
        "canonical": back["requests_snapshot"]["rows"],
    }
    plan_path = out_dir / "explain_request_quality.txt"
    plan_path.write_text(tr["request_quality"]._jdf.queryExecution().toString()
                         if hasattr(tr["request_quality"], "_jdf") else "")
    spark.stop()
    rec["total_s"] = round(time.perf_counter() - t0, 2)
    rec["children_max_rss_mb"] = round(resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss / 2**20, 1)
    return rec


def run_duckdb_twin(snapshot_id: str, out_dir: Path, spec) -> dict:
    """Same transformations in DuckDB SQL files on the same source_pages; export parity tables."""
    from civiclens.cohorts import make_runner
    t = time.perf_counter()
    r = make_runner(spec)
    for f in ["01_quality.sql", "02_canonicalize.sql", "03_cohorts.sql", "10_engineering_aggregates.sql"]:
        r.run_file(f)
    rec = {"seconds": round(time.perf_counter() - t, 2), "timings": dict(r.timings)}
    out_dir.mkdir(parents=True, exist_ok=True)
    for name in PARITY_TABLES:
        p = out_dir / f"{name}.parquet"
        r.con.execute(f"COPY {name} TO '{p}' (FORMAT PARQUET)")
    rec["requests_snapshot_rows"] = r.scalar("SELECT count(*) FROM requests_snapshot")
    rec["occ_rows"] = r.scalar("SELECT count(*) FROM occ")
    rec["partition_recon_ok"] = r.scalar("SELECT count(*) FILTER (WHERE reconciled) = count(*) FROM partition_recon")
    return rec


def parity(spark_dir: Path, duck_dir: Path, python_source: Path) -> dict:
    """Row-level semantic equality via EXCEPT ALL in both directions (DuckDB as the oracle)."""
    import duckdb
    con = duckdb.connect()
    out = {}
    for name, cols in PARITY_TABLES.items():
        sel = ", ".join(cols)
        a = f"SELECT {sel} FROM read_parquet('{spark_dir / name}/**/*.parquet', hive_partitioning=true)"
        b = f"SELECT {sel} FROM read_parquet('{duck_dir / name}.parquet')"
        n_a = con.execute(f"SELECT count(*) FROM ({a})").fetchone()[0]
        n_b = con.execute(f"SELECT count(*) FROM ({b})").fetchone()[0]
        a_not_b = con.execute(f"SELECT count(*) FROM ({a} EXCEPT ALL {b})").fetchone()[0]
        b_not_a = con.execute(f"SELECT count(*) FROM ({b} EXCEPT ALL {a})").fetchone()[0]
        out[name] = {"spark_rows": n_a, "duckdb_rows": n_b, "spark_not_duckdb": a_not_b,
                     "duckdb_not_spark": b_not_a, "identical": n_a == n_b and a_not_b == 0 and b_not_a == 0}
    cols = ", ".join(["snapshot_id", "partition_id", "page_id", "row_ordinal", "is_object", "extra_keys"] + RAW_FIELDS)
    a = f"SELECT {cols} FROM read_parquet('{spark_dir / 'spark_source_pages'}/*.parquet')"
    b = f"SELECT {cols} FROM read_parquet('{python_source}/*.parquet')"
    out["source_pages_spark_ingest_vs_python_loader"] = {
        "spark_rows": con.execute(f"SELECT count(*) FROM ({a})").fetchone()[0],
        "python_rows": con.execute(f"SELECT count(*) FROM ({b})").fetchone()[0],
        "spark_not_python": con.execute(f"SELECT count(*) FROM ({a} EXCEPT ALL {b})").fetchone()[0],
        "python_not_spark": con.execute(f"SELECT count(*) FROM ({b} EXCEPT ALL {a})").fetchone()[0]}
    s = out["source_pages_spark_ingest_vs_python_loader"]
    s["identical"] = s["spark_rows"] == s["python_rows"] and s["spark_not_python"] == 0 and s["python_not_spark"] == 0
    out["all_identical"] = all(v["identical"] for v in out.values() if isinstance(v, dict))
    return out


def revision_comparison(all311_requests: Path, heat_snapshot_requests: Path) -> dict:
    """Observed two-snapshot differences for the HEAT 2024 subset (not a status history)."""
    import duckdb
    con = duckdb.connect()
    a = (f"SELECT unique_key, payload_hash, status, closed_local FROM read_parquet('{all311_requests}/**/*.parquet', "
         "hive_partitioning=true) WHERE agency='HPD' AND complaint_type='HEAT/HOT WATER' "
         "AND created_local >= TIMESTAMP '2024-01-01' AND created_local < TIMESTAMP '2025-01-01'")
    b = f"SELECT unique_key, payload_hash, status, closed_local FROM read_parquet('{heat_snapshot_requests}')"
    q = f"""WITH a AS ({a}), b AS ({b})
    SELECT
      count(*) FILTER (WHERE a.unique_key IS NOT NULL AND b.unique_key IS NOT NULL AND a.payload_hash = b.payload_hash) AS unchanged,
      count(*) FILTER (WHERE a.unique_key IS NOT NULL AND b.unique_key IS NOT NULL AND a.payload_hash <> b.payload_hash) AS changed,
      count(*) FILTER (WHERE a.unique_key IS NOT NULL AND b.unique_key IS NULL) AS only_in_later_all311,
      count(*) FILTER (WHERE a.unique_key IS NULL AND b.unique_key IS NOT NULL) AS only_in_heat_snapshot,
      count(*) FILTER (WHERE a.status IS DISTINCT FROM b.status AND a.unique_key IS NOT NULL AND b.unique_key IS NOT NULL) AS status_changed
    FROM a FULL OUTER JOIN b USING (unique_key)"""
    df = con.execute(q).df()
    return {k: int(v) for k, v in df.iloc[0].items()}


# ---------------------------------------------------------------------------------------------
# Matched benchmark (doc 05 "Honest benchmark"): identical frozen files and semantics.
# ---------------------------------------------------------------------------------------------
class RssSampler:
    """Samples a process's RSS (KB) via `ps` in a background thread."""

    def __init__(self, pid: int, interval: float = 0.2):
        import threading
        self.pid, self.interval, self.peak_kb = pid, interval, 0
        self._stop = threading.Event()
        self._t = threading.Thread(target=self._run, daemon=True)

    def _run(self):
        import subprocess
        while not self._stop.is_set():
            out = subprocess.run(["ps", "-o", "rss=", "-p", str(self.pid)], capture_output=True, text=True).stdout.strip()
            if out:
                self.peak_kb = max(self.peak_kb, int(out))
            self._stop.wait(self.interval)

    def __enter__(self):
        self._t.start()
        return self

    def __exit__(self, *exc):
        self._stop.set()
        self._t.join()


BENCH_SQL = {
    "W1_scan_filter_group": ("SELECT agency, substr(created_date, 1, 7) AS month, count(*) AS n FROM src "
                             "WHERE created_date IS NOT NULL AND agency IS NOT NULL GROUP BY 1, 2"),
    "W2_key_validation": ("SELECT count(*) AS n_rows, count(DISTINCT unique_key) AS n_keys, "
                          "count(*) - count(unique_key) AS n_null_keys FROM src"),
    "W3_dimension_join": ("SELECT m.borough, m.geoid, count(*) AS n, max(c.estimate) AS population FROM src s "
                          "JOIN bmap m ON m.borough = s.borough JOIN census c ON c.geoid = m.geoid GROUP BY 1, 2"),
}


def run_benchmark(snapshot_id: str, out_dir: Path, spec, warm_runs: int = 3, threads: int = 8) -> dict:
    import resource
    import statistics
    import duckdb
    import pandas as pd
    from civiclens.cohorts import make_runner
    from civiclens.geography import borough_map_df, load_census_county
    from civiclens.quality import source_pages_dir
    src_glob = str(source_pages_dir(snapshot_id) / "*.parquet")
    bmap, census = borough_map_df()[["borough", "geoid"]], load_census_county()[["geoid", "estimate"]]
    census = census.astype({"estimate": "int64"})
    res = {"threads": threads, "warm_runs": warm_runs,
           "cache_note": "OS page cache warm for all runs (files read earlier; no privileged cache purge). "
                         "'cold' = first run in a fresh engine session."}

    def summarize_runs(xs):
        return {"cold_s": round(xs[0], 3), "warm_median_s": round(statistics.median(xs[1:]), 3),
                "warm_min_s": round(min(xs[1:]), 3), "warm_max_s": round(max(xs[1:]), 3), "runs_s": [round(x, 3) for x in xs]}

    # ---------------- DuckDB ----------------
    t = time.perf_counter()
    con = duckdb.connect()
    con.execute(f"SET threads = {threads}")
    con.execute(f"CREATE VIEW src AS SELECT * FROM read_parquet('{src_glob}')")
    con.register("bmap", bmap)
    con.register("census", census)
    duck_start = time.perf_counter() - t
    duck, duck_results = {}, {}
    for w, q in BENCH_SQL.items():
        xs = []
        for i in range(warm_runs + 1):
            t = time.perf_counter()
            df = con.execute(q).df()
            xs.append(time.perf_counter() - t)
        duck[w] = summarize_runs(xs)
        duck_results[w] = df
    xs = []
    for i in range(warm_runs + 1):
        d = out_dir / f"duck_w4_{i}"
        d.mkdir(parents=True, exist_ok=True)
        t = time.perf_counter()
        r = make_runner(spec, threads=threads)
        r.run_file("02_canonicalize.sql")
        r.run_file("03_cohorts.sql")
        for name in ("requests_snapshot", "request_quality", "quality_reasons"):
            r.con.execute(f"COPY {name} TO '{d / name}.parquet' (FORMAT PARQUET)")
        xs.append(time.perf_counter() - t)
        w4_rows = r.scalar("SELECT count(*) FROM requests_snapshot")
        r.con.close()
    duck["W4_full_canonical_pipeline_to_parquet"] = summarize_runs(xs)
    res["duckdb"] = {"version": duckdb.__version__, "session_start_s": round(duck_start, 3), "workloads": duck,
                     "process_peak_rss_mb": round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 2**20, 1),
                     "w4_rows": w4_rows}

    # ---------------- Spark ----------------
    t = time.perf_counter()
    spark = get_spark("civiclens-benchmark", master=f"local[{threads}]")
    sp_start = time.perf_counter() - t
    jvm_pid = spark.sparkContext._jvm.ProcessHandle.current().pid()
    spark.read.schema(source_schema()).parquet(src_glob.rsplit("/", 1)[0]).createOrReplaceTempView("src")
    spark.createDataFrame(bmap).createOrReplaceTempView("bmap")
    spark.createDataFrame(census).createOrReplaceTempView("census")
    sp, sp_results = {}, {}
    with RssSampler(jvm_pid) as rss:
        for w, q in BENCH_SQL.items():
            xs = []
            for i in range(warm_runs + 1):
                t = time.perf_counter()
                df = spark.sql(q).toPandas()
                xs.append(time.perf_counter() - t)
            sp[w] = summarize_runs(xs)
            sp_results[w] = df
        xs = []
        src = spark.table("src")
        for i in range(warm_runs + 1):
            d = out_dir / f"spark_w4_{i}"
            t = time.perf_counter()
            tr = transform(spark, src, spec.cutoff_local, spec.cutoff_utc_ms)
            for name in ("requests_snapshot", "request_quality", "quality_reasons"):
                tr[name].write.mode("overwrite").parquet(str(d / name))
            xs.append(time.perf_counter() - t)
        sp["W4_full_canonical_pipeline_to_parquet"] = summarize_runs(xs)
        w4_rows_spark = spark.read.parquet(str(out_dir / "spark_w4_0" / "requests_snapshot")).count()
    res["spark"] = {"version": spark.version, "session_start_s": round(sp_start, 3), "workloads": sp,
                    "jvm_peak_rss_mb": round(rss.peak_kb / 1024, 1), "driver_memory": spark.conf.get("spark.driver.memory"),
                    "shuffle_partitions": spark.conf.get("spark.sql.shuffle.partitions"), "w4_rows": w4_rows_spark}
    spark.stop()

    # ---------------- correctness before speed ----------------
    eq = {}
    for w in BENCH_SQL:
        a = duck_results[w].sort_values(list(duck_results[w].columns)).reset_index(drop=True)
        b = sp_results[w][a.columns].sort_values(list(a.columns)).reset_index(drop=True)
        try:
            pd.testing.assert_frame_equal(a, b, check_dtype=False)
            eq[w] = True
        except AssertionError:
            eq[w] = False
    eq["W4_full_canonical_pipeline_to_parquet"] = (res["duckdb"]["w4_rows"] == res["spark"]["w4_rows"]
                                                   == 3456770 if "all311" in snapshot_id else None)
    res["results_equal"] = eq
    return res


FINGERPRINT_COLUMNS = {
    "requests_snapshot": PARITY_TABLES["requests_snapshot"],
    "request_quality": PARITY_TABLES["request_quality"],
    "quality_reasons": PARITY_TABLES["quality_reasons"],
    "analysis_requests": PARITY_TABLES["analysis_requests"],
}


def fingerprints(dfs: dict) -> dict:
    """Order-independent exact fingerprints: row count + sum of xxhash64 over canonical columns
    (as DECIMAL to avoid ANSI overflow) + integer sums of key measures. Identical Spark code runs
    locally and on Databricks, so equality is an exact cross-runtime content check."""
    from pyspark.sql import functions as F
    out = {}
    for name, cols in FINGERPRINT_COLUMNS.items():
        if name not in dfs:
            continue
        df = dfs[name]
        h = F.xxhash64(*[F.col(c).cast("string") for c in cols]).cast("decimal(38,0)")
        aggs = [F.count("*").alias("rows"), F.sum(h).cast("string").alias("xxhash64_sum")]
        if name == "analysis_requests":
            aggs += [F.sum("u_ms").cast("string").alias("sum_u_ms"), F.sum("t30_ms").cast("string").alias("sum_t30_ms"),
                     F.sum(F.col("e30").cast("int")).alias("sum_e30"), F.sum(F.col("e7").cast("int")).alias("sum_e7")]
        out[name] = df.agg(*aggs).toPandas().iloc[0].to_dict()
        out[name] = {k: (int(v) if hasattr(v, "item") else v) for k, v in out[name].items()}
    return out

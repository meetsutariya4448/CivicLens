# Databricks notebook source
# MAGIC %md
# MAGIC # CivicLens — Databricks Free Edition validation (Architecture A)
# MAGIC
# MAGIC Bounded, checksum-identified files were copied **S3 → local Mac (SHA-256 verified) → this managed volume**.
# MAGIC There is no direct Free Edition → personal S3 connection. This notebook:
# MAGIC 1. verifies input identity against the acquisition manifests (SHA-256 of every file),
# MAGIC 2. runs the *same* `civiclens.spark_pipeline` ingest/transform code as local Spark (Spark Connect / DataFrame API only),
# MAGIC 3. writes **managed Delta tables**, tests schema enforcement, idempotent rebuild and table history,
# MAGIC 4. exports exact parity fingerprints for comparison with the local DuckDB/Spark results.
# MAGIC
# MAGIC No RDD, SparkContext, cache, persist or checkpoint APIs are used (serverless restrictions).

# COMMAND ----------

dbutils.widgets.text("catalog", "workspace")
dbutils.widgets.text("schema", "civiclens")
dbutils.widgets.text("volume", "civiclens_inputs")
dbutils.widgets.text("snapshot_id", "")
dbutils.widgets.text("mode", "smoke")          # smoke | full
dbutils.widgets.text("code_dir", "")           # workspace folder containing the civiclens package
CATALOG, SCHEMA, VOLUME = dbutils.widgets.get("catalog"), dbutils.widgets.get("schema"), dbutils.widgets.get("volume")
SNAP, MODE, CODE_DIR = dbutils.widgets.get("snapshot_id"), dbutils.widgets.get("mode"), dbutils.widgets.get("code_dir")
VOL = f"/Volumes/{CATALOG}/{SCHEMA}/{VOLUME}/civiclens"
TPFX = f"{CATALOG}.{SCHEMA}.{MODE}_"
print(VOL, SNAP, MODE, TPFX)

# COMMAND ----------

import gzip, hashlib, json, sys, time
sys.path.insert(0, CODE_DIR)
from civiclens import spark_pipeline as sp

t_start = time.time()
summary = {"snapshot_id": SNAP, "mode": MODE, "volume_path": VOL, "table_prefix": TPFX}
try:
    summary["runtime_current_version"] = spark.sql("SELECT current_version() AS v").collect()[0]["v"].asDict()
except Exception as e:  # serverless may restrict some functions
    summary["runtime_current_version"] = f"unavailable: {type(e).__name__}"
summary["spark_version"] = spark.version

# COMMAND ----------

# 1) Input identity: every listed file's bytes must match the acquisition manifest.
manifest = json.load(open(f"{VOL}/manifests/{SNAP}/manifest.json"))
cfg = json.load(open(f"{VOL}/config/analysis.json"))
cut = json.load(open(f"{VOL}/config/cutoff_main.json"))
upload = json.load(open(f"{VOL}/upload_manifest.json"))
bad, n_files, n_bytes = [], 0, 0
for part in manifest["partitions"]:
    for pg in part["pages"]:
        b = open(f"{VOL}/raw/{pg['file']}", "rb").read()
        n_files += 1
        n_bytes += len(b)
        if hashlib.sha256(b).hexdigest() != pg["file_sha256"] or hashlib.sha256(gzip.decompress(b)).hexdigest() != pg["raw_sha256"]:
            bad.append(pg["page_id"])
summary["input_identity"] = {"files": n_files, "bytes": n_bytes, "hash_mismatches": len(bad),
                             "manifest_rows": manifest["rows_acquired"], "upload_manifest_files": len(upload["files"])}
assert not bad, bad[:5]

# COMMAND ----------

# 2) Same ingest + transform code as local Spark.
t = time.time()
src = sp.ingest_raw(spark, SNAP, manifest, raw_root=f"{VOL}/raw")
from datetime import datetime
cutoff_utc_ms = int(datetime.fromisoformat(cut["cutoff_utc"]).timestamp() * 1000)
tr = sp.transform(spark, src, cut["cutoff_ny_local"], cutoff_utc_ms, cfg)
import pandas as pd
bmap = pd.DataFrame(cfg["geography"]["borough_map"])
census = pd.read_parquet(f"{VOL}/census/census_county.parquet")
eng = sp.engineering_aggregates(spark, tr, bmap, census)

# 3) Managed Delta tables (overwrite = deterministic rebuild of the same frozen input).
spark.sql(f"CREATE SCHEMA IF NOT EXISTS {CATALOG}.{SCHEMA}")
tables = {"requests_snapshot": tr["requests_snapshot"], "request_quality": tr["request_quality"],
          "quality_reasons": tr["quality_reasons"], "analysis_requests": tr["analysis_requests"], **eng}
for name, df in tables.items():
    df.write.format("delta").mode("overwrite").option("overwriteSchema", "true").saveAsTable(TPFX + name)
summary["write_seconds"] = round(time.time() - t, 1)
summary["table_rows"] = {n: spark.table(TPFX + n).count() for n in tables}

# COMMAND ----------

# 4a) Schema enforcement, two separate probes (no automatic schema merge is enabled):
#   (i)  an extra column with otherwise valid types must be rejected as a schema mismatch;
#   (ii) a type-incompatible value must be rejected by store-assignment casting.
from pyspark.sql import functions as F
before = spark.table(TPFX + "request_quality").count()
probes = {}
extra = spark.table(TPFX + "request_quality").limit(1).withColumn("unexpected_column", F.lit(1))
badtype = spark.table(TPFX + "request_quality").limit(1).withColumn("n_reasons", F.lit("not-a-number"))
for label, df in [("extra_column", extra), ("incompatible_type", badtype)]:
    try:
        df.write.format("delta").mode("append").saveAsTable(TPFX + "request_quality")
        probes[label] = {"rejected": False}
    except Exception as e:
        msg = str(e)
        probes[label] = {"rejected": True, "error_class": type(e).__name__,
                         "error_code": msg.split("]")[0].lstrip("[") if msg.startswith("[") else msg[:60],
                         "message": msg[:240]}
after = spark.table(TPFX + "request_quality").count()
summary["schema_enforcement"] = {"probes": probes, "rows_before": before, "rows_after": after,
                                 "rejected": all(p["rejected"] for p in probes.values()) and before == after}

# COMMAND ----------

# 4b) Idempotent rebuild: same input → same logical contents (new version, identical rows).
v1 = spark.sql(f"DESCRIBE HISTORY {TPFX}request_quality").agg(F.max("version")).collect()[0][0]
tr["request_quality"].write.format("delta").mode("overwrite").saveAsTable(TPFX + "request_quality")
v2 = spark.sql(f"DESCRIBE HISTORY {TPFX}request_quality").agg(F.max("version")).collect()[0][0]
a = spark.sql(f"SELECT * FROM {TPFX}request_quality VERSION AS OF {v1}")
b = spark.sql(f"SELECT * FROM {TPFX}request_quality VERSION AS OF {v2}")
summary["idempotency"] = {"version_before": int(v1), "version_after": int(v2),
                          "rows_v1": a.count(), "rows_v2": b.count(),
                          "v1_except_all_v2": a.exceptAll(b).count(), "v2_except_all_v1": b.exceptAll(a).count()}
hist = spark.sql(f"DESCRIBE HISTORY {TPFX}request_quality").select("version", "timestamp", "operation").toPandas()
summary["history_request_quality"] = [{"version": int(r.version), "timestamp": str(r.timestamp), "operation": r.operation}
                                      for r in hist.itertuples()]
summary["table_format"] = {n: spark.sql(f"DESCRIBE DETAIL {TPFX}{n}").select("format").collect()[0][0] for n in tables}

# COMMAND ----------

# 5) Parity fingerprints (same function as local Spark) + engineering aggregates for exact comparison.
summary["fingerprints"] = sp.fingerprints({n: spark.table(TPFX + n) for n in sp.FINGERPRINT_COLUMNS})
out = f"{VOL}/results/{MODE}_{SNAP}"
dbutils.fs.mkdirs(out)
for n in eng:
    spark.table(TPFX + n).toPandas().to_csv(f"{out}/{n}.csv", index=False)
summary["total_seconds"] = round(time.time() - t_start, 1)
open(f"{out}/summary.json", "w").write(json.dumps(summary, indent=1, default=str))
print(json.dumps(summary, indent=1, default=str))

# COMMAND ----------

dbutils.notebook.exit(json.dumps(summary, default=str))

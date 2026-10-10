"""Environment smoke tests required by blueprint doc 06 before pinning versions.

Checks: Java/Python versions, tiny Spark DataFrame write/read, nullable and
invalid-value casts, time-zone/DST fixtures, Parquet round trip and a SQL
result comparison against DuckDB. Writes a JSON record; raises on failure.
"""
from __future__ import annotations

import json
import os
import platform
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

from civiclens.config import PROJECT_ROOT, spark_env


def run_smoke(out_path: Path | None = None) -> dict:
    spark_env()
    import duckdb
    import pyspark
    from pyspark.sql import SparkSession, functions as F, types as T

    from civiclens.time import dst_transition_rows, localize_ny

    rec: dict = {
        "started_utc": datetime.now(timezone.utc).isoformat(),
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "machine": platform.machine(),
        "pyspark": pyspark.__version__,
        "duckdb": duckdb.__version__,
        "java_home": os.environ["JAVA_HOME"],
        "checks": {},
    }
    jv = subprocess.run([os.path.join(os.environ["JAVA_HOME"], "bin", "java"), "-version"],
                        capture_output=True, text=True)
    rec["java_version"] = jv.stderr.splitlines()[0]

    t0 = time.perf_counter()
    spark = (SparkSession.builder.master("local[2]").appName("civiclens-smoke")
             .config("spark.sql.session.timeZone", "UTC")
             .config("spark.sql.ansi.enabled", "true")
             .config("spark.ui.enabled", "false")
             .getOrCreate())
    rec["spark_startup_s"] = round(time.perf_counter() - t0, 3)
    rec["spark_version"] = spark.version
    checks = rec["checks"]

    schema = T.StructType([
        T.StructField("unique_key", T.StringType(), True),
        T.StructField("created_date", T.StringType(), True),
        T.StructField("n", T.StringType(), True),
    ])
    rows = [
        ("0001", "2024-03-10T01:59:59.000", "5"),
        ("0002", "2024-03-10T02:30:00.000", "x"),   # nonexistent local time; invalid int
        ("0003", "2024-11-03T01:30:00.000", None),  # ambiguous local time; null int
        ("0004", "2024-11-03T02:00:00.000", "7"),
        ("0005", "2024-02-29T23:59:59.000", "1"),   # leap day
        ("0006", "not-a-date", "2"),
    ]
    df = spark.createDataFrame(rows, schema)
    parsed = df.select(
        "unique_key",
        F.try_to_timestamp("created_date", F.lit("yyyy-MM-dd'T'HH:mm:ss.SSS")).alias("ts"),
        F.expr("try_cast(n AS INT)").alias("n_int"),
    )
    got = {r.unique_key: (r.ts, r.n_int) for r in parsed.collect()}
    checks["invalid_cast_is_null"] = got["0002"][1] is None and got["0006"][0] is None
    checks["null_cast_is_null"] = got["0003"][1] is None
    checks["valid_cast"] = got["0001"][1] == 5

    # DST arithmetic through the shared transition dimension vs Python zoneinfo.
    trans = (spark.createDataFrame(dst_transition_rows(2024, 2024))
             .withColumn("dst_start_local", F.to_timestamp_ntz("dst_start_local"))
             .withColumn("dst_end_local", F.to_timestamp_ntz("dst_end_local")))
    local = df.select("unique_key",
                      F.try_to_timestamp("created_date", F.lit("yyyy-MM-dd'T'HH:mm:ss.SSS")).cast("timestamp_ntz").alias("lt"))
    j = local.crossJoin(trans).select(
        "unique_key",
        F.when(F.col("lt").isNull(), F.lit("unparseable"))
         .when((F.col("lt") >= F.col("dst_start_local")) & (F.col("lt") < F.col("dst_start_local") + F.expr("INTERVAL 1 HOUR")), F.lit("nonexistent"))
         .when((F.col("lt") >= F.col("dst_end_local") - F.expr("INTERVAL 1 HOUR")) & (F.col("lt") < F.col("dst_end_local")), F.lit("ambiguous"))
         .otherwise(F.lit("ok")).alias("tz_status"))
    spark_tz = {r.unique_key: r.tz_status for r in j.collect()}
    py_tz = {k: localize_ny(v)[1] for k, v, _ in rows}
    checks["dst_flags_match_python"] = spark_tz == py_tz
    rec["dst_fixture"] = spark_tz

    with tempfile.TemporaryDirectory() as d:
        p = str(Path(d) / "smoke.parquet")
        parsed.write.mode("overwrite").parquet(p)
        back = spark.read.parquet(p)
        checks["parquet_roundtrip_count"] = back.count() == len(rows)
        checks["parquet_roundtrip_schema"] = [f.name for f in back.schema] == ["unique_key", "ts", "n_int"]
        spark_sum = back.groupBy().agg(F.sum("n_int").alias("s"), F.count("ts").alias("c")).collect()[0]
        con = duckdb.connect()
        duck = con.execute(f"SELECT sum(n_int), count(ts) FROM read_parquet('{p}/*.parquet')").fetchone()
        checks["spark_duckdb_sql_parity"] = (spark_sum.s, spark_sum.c) == duck
        rec["sql_compare"] = {"spark": [spark_sum.s, spark_sum.c], "duckdb": list(duck)}

    spark.stop()
    rec["finished_utc"] = datetime.now(timezone.utc).isoformat()
    rec["passed"] = all(checks.values())
    out_path = out_path or PROJECT_ROOT / "artifacts" / "env_smoke.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(rec, indent=2, default=str))
    if not rec["passed"]:
        raise RuntimeError(f"smoke test failed: {checks}")
    return rec


if __name__ == "__main__":
    print(json.dumps(run_smoke(), indent=2, default=str))

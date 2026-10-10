"""Architecture A bridge: S3-downloaded, SHA-256-verified files → Databricks managed volume → serverless job.

Uses the user's Databricks CLI/SDK profile (DATABRICKS_CONFIG_PROFILE=CIVICLENS); no token is read,
printed or stored by this module. Free Edition only: no paid compute, no cluster creation
(the job task omits cluster settings, so it runs on serverless compute).
"""
from __future__ import annotations

import hashlib
import io
import json
import time
from datetime import datetime, timezone
from pathlib import Path

import yaml

from civiclens.config import DATA_PROCESSED, PRIVATE, PROJECT_ROOT

CATALOG, SCHEMA, VOLUME = "workspace", "civiclens", "civiclens_inputs"
VOL = f"/Volumes/{CATALOG}/{SCHEMA}/{VOLUME}/civiclens"


def client(profile: str = "CIVICLENS"):
    from databricks.sdk import WorkspaceClient
    return WorkspaceClient(profile=profile)


def latest_s3_download() -> Path:
    d = sorted((DATA_PROCESSED / "s3_roundtrip").iterdir())[-1]
    return d / "civiclens" / "v1"


def stage_files(snapshot_ids: list[str]) -> list[dict]:
    """Select files from the S3-downloaded copy (not the original local files)."""
    src = latest_s3_download()
    inv = json.loads((PRIVATE / "s3" / "inventory.json").read_text())
    expected = {i["key"].split("civiclens/v1/", 1)[1]: i["sha256"] for i in inv["items"]}
    files = []

    def add(rel_src: str, rel_dst: str, derived_from: str | None = None, data: bytes | None = None):
        b = data if data is not None else (src / rel_src).read_bytes()
        h = hashlib.sha256(b).hexdigest()
        if data is None and expected.get(rel_src) != h:
            raise ValueError(f"S3-downloaded file hash mismatch: {rel_src}")
        files.append({"dst": rel_dst, "bytes": len(b), "sha256": h, "source": "s3_download" if data is None else "derived",
                      "derived_from": derived_from, "_data": b})
    for snap in snapshot_ids:
        man = json.loads((src / "manifests" / snap / "manifest.json").read_bytes())
        add(f"manifests/{snap}/manifest.json", f"manifests/{snap}/manifest.json")
        for part in man["partitions"]:
            for pg in part["pages"]:
                add(f"raw/{pg['file']}", f"raw/{pg['file']}")
    add("census/census_county.parquet", "census/census_county.parquet")
    add("config/cutoff_main.json", "config/cutoff_main.json")
    cfg = yaml.safe_load((src / "config" / "analysis.yaml").read_bytes())
    add("config/analysis.yaml", "config/analysis.yaml")
    add(None, "config/analysis.json", derived_from="config/analysis.yaml (S3 copy) via yaml→json",
        data=json.dumps(cfg, default=str).encode())
    return files


def ensure_volume(w) -> dict:
    out = {}
    try:
        w.schemas.create(name=SCHEMA, catalog_name=CATALOG, comment="CivicLens bounded validation (Free Edition)")
        out["schema"] = "created"
    except Exception as e:
        out["schema"] = "exists" if "already exists" in str(e).lower() else f"error: {str(e)[:120]}"
    from databricks.sdk.service.catalog import VolumeType
    try:
        w.volumes.create(catalog_name=CATALOG, schema_name=SCHEMA, name=VOLUME, volume_type=VolumeType.MANAGED)
        out["volume"] = "created (MANAGED)"
    except Exception as e:
        out["volume"] = "exists" if "already exists" in str(e).lower() else f"error: {str(e)[:120]}"
    return out


def upload(w, files: list[dict], label: str) -> dict:
    t = time.perf_counter()
    for f in files:
        w.files.upload(f"{VOL}/{f['dst']}", io.BytesIO(f["_data"]), overwrite=True)
    manifest = {"label": label, "uploaded_utc": datetime.now(timezone.utc).isoformat(),
                "files": [{k: v for k, v in f.items() if k != "_data"} for f in files]}
    w.files.upload(f"{VOL}/upload_manifest.json", io.BytesIO(json.dumps(manifest, indent=1).encode()), overwrite=True)
    return {"files": len(files), "bytes": sum(f["bytes"] for f in files),
            "seconds": round(time.perf_counter() - t, 1), "manifest": manifest}


def upload_code(w) -> str:
    """Upload the portable modules and the notebook into the user's workspace folder."""
    from databricks.sdk.service.workspace import ImportFormat, Language
    me = w.current_user.me().user_name
    base = f"/Workspace/Users/{me}/civiclens"
    w.workspace.mkdirs(f"{base}/code/civiclens")
    for name in ("__init__.py", "time.py", "spark_pipeline.py"):
        content = (PROJECT_ROOT / "src" / "civiclens" / name).read_bytes()
        w.workspace.upload(f"{base}/code/civiclens/{name}", io.BytesIO(content), format=ImportFormat.AUTO,
                           overwrite=True)
    nb = (PROJECT_ROOT / "notebooks" / "databricks_validation.py").read_bytes()
    w.workspace.upload(f"{base}/databricks_validation", io.BytesIO(nb), format=ImportFormat.SOURCE,
                       language=Language.PYTHON, overwrite=True)
    return base


def run_notebook(w, base: str, snapshot_id: str, mode: str, timeout_min: int = 60) -> dict:
    from databricks.sdk.service import jobs
    t = time.perf_counter()
    run = w.jobs.submit(run_name=f"civiclens-{mode}-{snapshot_id}", tasks=[jobs.SubmitTask(
        task_key="validate",
        notebook_task=jobs.NotebookTask(notebook_path=f"{base}/databricks_validation", base_parameters={
            "catalog": CATALOG, "schema": SCHEMA, "volume": VOLUME, "snapshot_id": snapshot_id,
            "mode": mode, "code_dir": f"{base}/code"}))]).result(timeout=__import__("datetime").timedelta(minutes=timeout_min))
    task = run.tasks[0]
    out = w.jobs.get_run_output(task.run_id)
    rec = {"job_run_id": run.run_id, "task_run_id": task.run_id, "run_page_url_present": bool(run.run_page_url),
           "life_cycle_state": str(run.state.life_cycle_state), "result_state": str(run.state.result_state),
           "start_time_ms": run.start_time, "end_time_ms": run.end_time,
           "execution_duration_ms": task.execution_duration, "wall_seconds_client": round(time.perf_counter() - t, 1),
           "notebook_exit": out.notebook_output.result if out.notebook_output else None,
           "error": out.error}
    return rec


def local_reference(snapshot_id: str) -> dict:
    """Same ingest/transform/fingerprint code on local Spark 4.0.4 over the original local files."""
    import pandas as pd
    from civiclens import spark_pipeline as sp
    from civiclens.cohorts import spec_main
    from civiclens.config import load_config
    from civiclens.geography import borough_map_df, load_census_county
    from civiclens.quality import load_manifest
    heat = sorted(p.name for p in (PRIVATE / "manifests").iterdir() if p.name.startswith("heat2024_"))[-1]
    spec = spec_main(heat)
    spark = sp.get_spark("civiclens-dbx-reference")
    tr = sp.transform(spark, sp.ingest_raw(spark, snapshot_id, load_manifest(snapshot_id)),
                      spec.cutoff_local, spec.cutoff_utc_ms, load_config())
    fp = sp.fingerprints({n: tr[n] for n in sp.FINGERPRINT_COLUMNS})
    eng = sp.engineering_aggregates(spark, tr, borough_map_df(), load_census_county())
    eng_pdf = {n: df.toPandas() for n, df in eng.items()}
    spark.stop()
    return {"fingerprints": fp, "eng": eng_pdf}


def compare(dbx_summary: dict, dbx_eng: dict, local: dict) -> dict:
    import pandas as pd
    out = {"fingerprints": {}, "aggregates": {}}
    for n, v in local["fingerprints"].items():
        d = dbx_summary["fingerprints"].get(n, {})
        out["fingerprints"][n] = {"equal": {k: str(d.get(k)) for k in v} == {k: str(x) for k, x in v.items()},
                                  "local_rows": v["rows"], "databricks_rows": d.get("rows")}
    for n, l in local["eng"].items():
        r = dbx_eng[n]
        cols = list(l.columns)
        a = l.astype(str).sort_values(cols).reset_index(drop=True)
        b = r[cols].astype(str).replace({"nan": "None"}).sort_values(cols).reset_index(drop=True)
        a = a.replace({"nan": "None", "<NA>": "None"})
        out["aggregates"][n] = {"rows_local": len(a), "rows_databricks": len(b), "equal": a.equals(b)}
    out["all_equal"] = all(v["equal"] for v in out["fingerprints"].values()) and \
        all(v["equal"] for v in out["aggregates"].values())
    return out


def download_results(w, mode: str, snapshot_id: str) -> dict:
    import pandas as pd
    base = f"{VOL}/results/{mode}_{snapshot_id}"
    eng = {}
    for n in ("eng_agency_month", "eng_reason_counts", "eng_borough_channel", "eng_dst_counts"):
        eng[n] = pd.read_csv(io.BytesIO(w.files.download(f"{base}/{n}.csv").contents.read()), dtype=str, keep_default_na=False)
        eng[n] = eng[n].replace({"": "None"})
    summary = json.loads(w.files.download(f"{base}/summary.json").contents.read())
    return {"summary": summary, "eng": eng}

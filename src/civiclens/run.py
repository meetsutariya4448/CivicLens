"""Logged stage boundaries: ``python -m civiclens.run <stage> [options]``."""
from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from civiclens.config import PRIVATE, PROJECT_ROOT, TABLES, config_sha256, load_config


def _log_stage(stage: str, payload: dict) -> None:
    log = PRIVATE / "run_log.jsonl"
    log.parent.mkdir(parents=True, exist_ok=True)
    rec = {"stage": stage, "utc": datetime.now(timezone.utc).isoformat(),
           "config_sha256": config_sha256(), **payload}
    with open(log, "a") as f:
        f.write(json.dumps(rec, default=str) + "\n")


def stage_revalidate(args) -> dict:
    """Revalidate metadata, schema and aggregate cohort counts (blueprint M1.6)."""
    from civiclens.acquire import SodaClient, cohort_base_where, sha256_bytes, window_where
    cfg = load_config()
    c = SodaClient(cfg)
    meta, res = c.metadata()
    out_dir = PRIVATE / "revalidation"
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    (out_dir / f"metadata_{stamp}.json").write_bytes(res.body)
    cols = [(col["fieldName"], col["dataTypeName"]) for col in meta["columns"]
            if not col["fieldName"].startswith(":")]
    base = cohort_base_where("main", cfg)
    m = cfg["cohorts"]["main"]
    cohort = window_where(base, m["created_from_local"], m["created_to_local"])
    q = {}
    total, r = c.count("1=1")
    q["source_rows"] = {"n": total, "sha256": sha256_bytes(r.body), "utc": r.retrieved_utc}
    n, r = c.count(cohort)
    q["heat2024_rows"] = {"n": n, "sha256": sha256_bytes(r.body), "utc": r.retrieved_utc}
    for name, sel, grp in [
        ("status", "status, count(*) as n, count(closed_date) as close_present", "status"),
        ("channel", "open_data_channel_type, count(*) as n", "open_data_channel_type"),
        ("borough", "borough, count(*) as n", "borough"),
        ("descriptor", "descriptor, count(*) as n", "descriptor"),
    ]:
        try:
            r = c.get(c.query_url({"$select": sel, "$where": cohort, "$group": grp, "$limit": 1000}))
            q[name] = {"rows": json.loads(r.body), "sha256": sha256_bytes(r.body), "utc": r.retrieved_utc}
        except Exception as e:  # timeouts were observed in planning
            q[name] = {"error": str(e)[:300]}
    hist = cfg["source"]["historical_verification"]
    expected_fields = set(cfg["acquisition"]["fields"])
    present = {f for f, _ in cols}
    rec = {
        "retrieved_utc": res.retrieved_utc,
        "metadata_sha256": sha256_bytes(res.body),
        "name": meta.get("name"),
        "rowsUpdatedAt": meta.get("rowsUpdatedAt"),
        "rowsUpdatedAt_utc": datetime.fromtimestamp(meta["rowsUpdatedAt"], tz=timezone.utc).isoformat()
        if meta.get("rowsUpdatedAt") else None,
        "viewLastModified": meta.get("viewLastModified"),
        "attribution": meta.get("attribution"),
        "licenseId": meta.get("licenseId"),
        "business_columns": len(cols),
        "column_types": dict(cols),
        "projection_fields_present": sorted(expected_fields & present),
        "projection_fields_missing": sorted(expected_fields - present),
        "queries": q,
        "historical_comparison": {
            "source_rows_then": hist["source_rows"], "source_rows_now": total,
            "source_rows_delta": total - hist["source_rows"],
            "heat2024_then": hist["heat2024_rows"], "heat2024_now": n,
            "heat2024_delta": n - hist["heat2024_rows"],
            "business_columns_then": hist["business_columns"],
        },
    }
    path = out_dir / f"revalidation_{stamp}.json"
    path.write_text(json.dumps(rec, indent=1, default=str))
    _log_stage("revalidate", {"file": str(path)})
    print(json.dumps({k: v for k, v in rec.items() if k != "column_types"}, indent=1, default=str))
    return rec


def stage_acquire(args) -> dict:
    from civiclens.acquire import (Acquirer, cohort_base_where, compute_cutoff, day_partitions,
                                   window_where, SodaClient)
    cfg = load_config()
    cohort = args.cohort
    base = cohort_base_where(cohort, cfg)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    extra = {"config_sha256": config_sha256(), "analysis_plan_version": cfg["analysis_plan_version"]}
    if cohort == "sample":
        days = [date.fromisoformat(d) for d in cfg["acquisition"]["feasibility_sample_days"]]
        parts = [(d.isoformat(), day_partitions(base, d, d + timedelta(days=1))[0][1]) for d in days]
        scope = "(" + ") OR (".join(w for _, w in parts) + ")"
        snap = f"sample_{stamp}"
    elif cohort in ("main", "engineering"):
        key = "main" if cohort == "main" else "engineering"
        m = cfg["cohorts"][key]
        first = date.fromisoformat(m["created_from_local"][:10])
        last = date.fromisoformat(m["created_to_local"][:10])
        parts = day_partitions(base, first, last)
        scope = window_where(base, m["created_from_local"], m["created_to_local"])
        snap = f"{'heat2024' if cohort == 'main' else 'all311_2024'}_{stamp}"
    elif cohort == "recent":
        cut = json.loads(Path(args.cutoff_file).read_text())
        c_local = datetime.fromisoformat(cut["cutoff_ny_local"])
        lo = c_local - timedelta(days=cfg["cohorts"]["recent"]["days_before_cutoff"])
        parts = day_partitions(base, lo.date(), c_local.date())
        scope = window_where(base, lo.isoformat(), c_local.isoformat())
        snap = f"recent60_{stamp}"
        extra["cutoff_source"] = cut
    else:
        raise SystemExit(f"unknown cohort {cohort}")
    if args.limit_partitions:
        parts = parts[: args.limit_partitions]
    acq_start = datetime.now(timezone.utc)
    meta, _ = SodaClient(cfg).metadata()
    extra["cutoff"] = compute_cutoff(acq_start, meta.get("rowsUpdatedAt"))
    a = Acquirer(snap, cohort, cfg)
    t0 = time.perf_counter()
    man = a.run(parts, scope, workers=args.workers, extra=extra)
    man_summary = {k: v for k, v in man.items() if k != "partitions"}
    man_summary["wall_seconds"] = round(time.perf_counter() - t0, 1)
    (a.manifest_dir / "summary.json").write_text(json.dumps(man_summary, indent=1, default=str))
    _log_stage("acquire", {"snapshot_id": snap, "rows": man["rows_acquired"],
                           "unstable": man["partitions_unstable"]})
    print(json.dumps(man_summary, indent=1, default=str))
    return man


def main(argv=None):
    p = argparse.ArgumentParser(prog="civiclens.run")
    sub = p.add_subparsers(dest="stage", required=True)
    sub.add_parser("smoke")
    sub.add_parser("revalidate")
    a = sub.add_parser("acquire")
    a.add_argument("--cohort", required=True, choices=["sample", "main", "recent", "engineering"])
    a.add_argument("--workers", type=int, default=4)
    a.add_argument("--limit-partitions", type=int, default=None)
    a.add_argument("--cutoff-file", default=None)
    sub.add_parser("engineering")
    al = sub.add_parser("all")
    al.add_argument("--skip-engineering", action="store_true")
    args = p.parse_args(argv)
    if args.stage == "smoke":
        from civiclens.smoke import run_smoke
        run_smoke()
    elif args.stage == "revalidate":
        stage_revalidate(args)
    elif args.stage == "acquire":
        stage_acquire(args)
    elif args.stage == "engineering":
        stage_engineering(args)
    elif args.stage == "all":
        stage_all(args)



def stage_engineering(args) -> dict:
    """M6: measured local Spark workload + DuckDB twin + parity + snapshot revision comparison."""
    import platform
    from civiclens.cohorts import make_runner, spec_main
    from civiclens.config import DATA_PROCESSED
    from civiclens.quality import load_manifest, source_pages_dir
    from civiclens.spark_pipeline import parity, revision_comparison, run_duckdb_twin, run_spark_job
    snap = sorted(p.name for p in (PRIVATE / "manifests").iterdir() if p.name.startswith("all311_2024_"))[-1]
    heat = sorted(p.name for p in (PRIVATE / "manifests").iterdir() if p.name.startswith("heat2024_"))[-1]
    spec = spec_main(heat)
    spec.snapshot_id = snap
    base = DATA_PROCESSED / snap
    man = load_manifest(snap)
    sp = json.loads((source_pages_dir(snap) / "_SUCCESS.json").read_text())
    ev = {"snapshot_id": snap, "machine": {"platform": platform.platform(), "cpu": "Apple M1 Pro (10 cores)",
                                           "ram_gb": 32},
          "input": {"rows": man["rows_acquired"], "partitions": man["partitions_total"],
                    "raw_json_bytes": man["raw_bytes"], "raw_gz_bytes": man["file_bytes"],
                    "source_pages_parquet_files": sp["files"], "source_pages_parquet_bytes": sp["bytes"]}}
    ev["spark"] = run_spark_job(snap, base / "spark", spec.cutoff_local, spec.cutoff_utc_ms)
    ev["duckdb"] = run_duckdb_twin(snap, base / "duckdb", spec)
    ev["parity"] = parity(base / "spark", base / "duckdb", source_pages_dir(snap))
    hr = make_runner(spec_main(heat))
    hr.run_file("02_canonicalize.sql")
    hp = DATA_PROCESSED / heat / "requests_snapshot.parquet"
    hr.con.execute(f"COPY requests_snapshot TO '{hp}' (FORMAT PARQUET)")
    ev["revision_comparison_heat2024_subset"] = revision_comparison(base / "spark" / "requests_snapshot", hp)
    ev["revision_comparison_note"] = ("Observed differences between two ordered extractions ~3 minutes apart "
                                      "(heat2024 vs all311 HEAT subset); not a reconstructed status history.")
    (PRIVATE / "engineering_evidence.json").write_text(json.dumps(ev, indent=1, default=str))
    _log_stage("engineering", {"snapshot_id": snap, "all_identical": ev["parity"]["all_identical"]})
    print(json.dumps({k: ev[k] for k in ["input", "parity", "revision_comparison_heat2024_subset"]}, indent=1, default=str))
    print(json.dumps({k: ev["spark"][k] for k in ["spark_startup_s", "ingest", "transform_write_s", "outputs",
                                                   "occurrence_identity", "total_s", "children_max_rss_mb"]}, indent=1))
    print(json.dumps(ev["duckdb"], indent=1, default=str))
    return ev



def stage_all(args) -> dict:
    """Regenerate every analysis output from the frozen inputs (no network access)."""
    from civiclens.quality import build_source_pages
    from civiclens.reporting import build_figures, build_tableau_exports
    from civiclens.simulate import run_all
    from civiclens.study import export_public_tables, run_main_study, run_recent_study, run_sensitivities
    from civiclens.tableau import write_twb
    from civiclens.config import TABLES
    t0 = time.perf_counter()
    log = {}
    import subprocess
    # Spark stages run in their own processes so each JVM gets its configured heap.
    log["smoke"] = subprocess.run([sys.executable, "-m", "civiclens.run", "smoke"], check=True).returncode == 0
    for p in sorted((PRIVATE / "manifests").iterdir()):
        if (p / "manifest.json").exists():
            build_source_pages(p.name)
    r = run_main_study()
    log["main"] = {"checks": r["pipeline_checks"], "runtime_s": r["runtime_s"]}
    log["sensitivities"] = run_sensitivities()
    log["recent"] = run_recent_study()["n"]
    from civiclens.cohorts import load_table, spec_main
    snap = sorted(x.name for x in (PRIVATE / "manifests").iterdir() if x.name.startswith("heat2024_"))[-1]
    spec = spec_main(snap)
    for n in ("borough_rates", "citywide_channel_shares", "rate_geography_coverage"):
        load_table(spec, n, private=False).to_csv(TABLES / f"{n}.csv", index=False)
    log["public_tables"] = export_public_tables()
    run_all().to_csv(TABLES / "simulation_diagnostics.csv", index=False)
    log["tableau_exports"] = build_tableau_exports()
    log["twb"] = write_twb()["marks"]
    log["figures"] = len(build_figures())
    if not args.skip_engineering:
        subprocess.run([sys.executable, "-m", "civiclens.run", "engineering"], check=True)
        log["engineering_all_identical"] = json.loads((PRIVATE / "engineering_evidence.json").read_text())["parity"]["all_identical"]
    log["seconds"] = round(time.perf_counter() - t0, 1)
    _log_stage("all", log)
    print(json.dumps(log, indent=1, default=str))
    return log


if __name__ == "__main__":
    main()

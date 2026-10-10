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
    args = p.parse_args(argv)
    if args.stage == "smoke":
        from civiclens.smoke import run_smoke
        run_smoke()
    elif args.stage == "revalidate":
        stage_revalidate(args)
    elif args.stage == "acquire":
        stage_acquire(args)


if __name__ == "__main__":
    main()

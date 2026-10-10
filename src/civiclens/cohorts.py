"""Run the DuckDB SQL chain for one snapshot/cohort and persist private tables.

Stages are split so the outcome-blind support audit (01–06) can be reviewed and
frozen before outcome-dependent tables (07 risk sets, Python estimators) are
inspected (SAP §10).
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd

from civiclens.config import DATA_PROCESSED, PRIVATE, load_config
from civiclens.geography import borough_map_df, load_census_county
from civiclens.quality import SqlRunner, build_source_pages, load_manifest, status_sets

OUTCOME_BLIND_FILES = ["01_quality.sql", "02_canonicalize.sql", "03_cohorts.sql",
                       "04_case_mix.sql", "05_geography.sql", "06_reference.sql"]
OUTCOME_FILES = ["07_risk_sets.sql", "08_rates.sql", "09_reconcile.sql"]

PRIVATE_EXPORTS = ["analysis_requests", "sensitivity_requests", "request_quality", "quality_reasons",
                   "comparison_members"]
AGGREGATE_EXPORTS = ["qa_rollup", "label_domains", "partition_recon", "exclusion_flow", "cohort_counts",
                     "weekly_volume", "geo_dim_checks", "borough_numerator_geo", "geo_join_qa",
                     "group_stratum_support", "cell_support", "reference_weights", "comparison_coverage",
                     "comparison_status", "survival_step_counts", "risk_set_checks", "borough_rates",
                     "citywide_channel_shares", "rate_geography_coverage", "rate_checks",
                     "reconciliation_checks", "conflict_groups", "structural_rejects"]


@dataclass
class CohortSpec:
    analysis_id: str
    snapshot_id: str
    from_local: str
    to_local: str
    cutoff_local: str
    cutoff_utc_ms: int


def cutoff_for(snapshot_id: str) -> tuple[str, int]:
    """Return the frozen common cutoff C (NY local ISO, UTC epoch ms) recorded at main acquisition."""
    cut = json.loads((PRIVATE / "cutoff_main.json").read_text())
    c_utc = datetime.fromisoformat(cut["cutoff_utc"])
    return cut["cutoff_ny_local"], int(c_utc.timestamp() * 1000)


def spec_main(snapshot_id: str) -> CohortSpec:
    cfg = load_config()
    m = cfg["cohorts"]["main"]
    cl, cms = cutoff_for(snapshot_id)
    return CohortSpec(cfg["analysis_id"], snapshot_id, m["created_from_local"], m["created_to_local"], cl, cms)


def spec_recent(snapshot_id: str) -> CohortSpec:
    cfg = load_config()
    cl, cms = cutoff_for(snapshot_id)
    lo = datetime.fromisoformat(cl) - timedelta(days=cfg["cohorts"]["recent"]["days_before_cutoff"])
    return CohortSpec(cfg["analysis_id"] + "_recent60", snapshot_id, lo.isoformat(), cl, cl, cms)


def analysis_dir(spec: CohortSpec) -> Path:
    return DATA_PROCESSED / spec.snapshot_id / spec.analysis_id


def make_runner(spec: CohortSpec, db_path: Path | str = ":memory:", threads: int | None = None) -> SqlRunner:
    cfg = load_config()
    closed, nonclosed = status_sets(cfg)
    build_source_pages(spec.snapshot_id)
    r = SqlRunner(db_path, threads=threads)
    r.register_dst()
    r.register_source(spec.snapshot_id)
    r.register_manifest(spec.snapshot_id)
    sup = cfg["comparisons"]["support"]
    r.set_vars(
        snapshot_id=spec.snapshot_id, analysis_id=spec.analysis_id,
        cohort_agency=cfg["cohorts"]["main"]["agency"],
        cohort_complaint=cfg["cohorts"]["main"]["complaint_type"],
        cutoff_utc_ms=spec.cutoff_utc_ms,
        closed_statuses=closed, nonclosed_statuses=nonclosed,
        borough_values=[b["borough"] for b in cfg["geography"]["borough_map"]],
        channel_values=["ONLINE", "PHONE", "MOBILE"],
        min_requests=sup["min_requests_per_group_cell"], min_weeks=sup["min_creation_weeks_per_group_cell"],
        min_coverage=float(sup["min_coverage_each_group"]),
        require_followup_days=float(sup["require_followup_through_days"]),
        acs_vintage="acs5_2024",
    )
    # TIMESTAMP-typed variables
    for k, v in {"cohort_from_local": spec.from_local, "cohort_to_local": spec.to_local,
                 "cutoff_local": spec.cutoff_local}.items():
        r.con.execute(f"SET VARIABLE {k} = CAST(? AS TIMESTAMP)", [v.replace("T", " ")])
    comps = pd.DataFrame([{k: c[k] for k in ("id", "axis", "group_a", "group_b")}
                          for c in cfg["comparisons"]["primary"]]).rename(columns={"id": "comparison_id"})
    r.con.register("comparison_defs_df", comps)
    r.con.execute("CREATE OR REPLACE TABLE comparison_defs AS SELECT * FROM comparison_defs_df")
    r.con.register("borough_map_df", borough_map_df(cfg))
    r.con.execute("CREATE OR REPLACE TABLE borough_map AS SELECT * FROM borough_map_df")
    r.con.register("census_df", load_census_county())
    r.con.execute("CREATE OR REPLACE TABLE census_county AS SELECT * FROM census_df")
    return r


def run_chain(spec: CohortSpec, files: list[str], runner: SqlRunner | None = None) -> SqlRunner:
    r = runner or make_runner(spec)
    for f in files:
        r.run_file(f)
    return r


def export(spec: CohortSpec, r: SqlRunner, tables: list[str], private: bool) -> dict:
    out = analysis_dir(spec) / ("private" if private else "aggregates")
    out.mkdir(parents=True, exist_ok=True)
    written = {}
    for t in tables:
        exists = r.scalar("SELECT count(*) FROM information_schema.tables WHERE table_name = ?", [t])
        if not exists:
            continue
        p = out / f"{t}.parquet"
        # ORDER BY ALL: parallel GROUP BY output order is not deterministic; sorted exports are byte-stable
        r.con.execute(f"COPY (SELECT * FROM {t} ORDER BY ALL) TO '{p}' (FORMAT PARQUET)")
        written[t] = str(p)
    return written


def load_table(spec: CohortSpec, name: str, private: bool = True) -> pd.DataFrame:
    return pd.read_parquet(analysis_dir(spec) / ("private" if private else "aggregates") / f"{name}.parquet")

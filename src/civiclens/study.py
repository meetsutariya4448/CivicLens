"""Main scientific study orchestration (M3–M5): SQL chain → estimators → aggregate tables.

Everything written to ``reports/tables`` is an aggregate that passes the privacy
scan; request-level frames stay under ``data/processed``.
"""
from __future__ import annotations

import json
import math
import time
from datetime import datetime, timezone

import numpy as np
import pandas as pd
from lifelines import KaplanMeierFitter
from lifelines.utils import restricted_mean_survival_time

from civiclens.cohorts import (AGGREGATE_EXPORTS, OUTCOME_BLIND_FILES, OUTCOME_FILES, PRIVATE_EXPORTS,
                               analysis_dir, export, run_chain, spec_main)
from civiclens.compare import (METRICS, cell_metrics_km, member_frame, metrics_from_suff, raw_group,
                               standardized, standardized_curve, suff_stats)
from civiclens.config import PRIVATE, TABLES, config_sha256, load_config
from civiclens.survival import (MS_PER_DAY, curve_frame, km_table, mature_identity_check, rmst,
                                summarize, survival_at)
from civiclens.uncertainty import (SuffTensor, contrast_replicates, expanded_replicate,
                                   multiplicities_block, multiplicities_iid, percentile_interval,
                                   rng_for, summarize_interval)

GROUP_AXES = {"ALL": None, "borough": "borough", "channel": "channel"}


def _now():
    return datetime.now(timezone.utc).isoformat()


def assert_checks(r) -> dict:
    out = {}
    rc = r.df("SELECT * FROM reconciliation_checks")
    out["reconciliation_failed"] = rc.loc[~rc["pass"], "check_id"].tolist()
    rs = r.df("SELECT * FROM risk_set_checks")
    out["risk_set_violations"] = int(rs["violations"].sum())
    if r.scalar("SELECT count(*) FROM information_schema.tables WHERE table_name = 'rate_checks'"):
        out["rate_violations"] = int(r.df("SELECT * FROM rate_checks")["violations"].sum())
        g = r.df("SELECT * FROM geo_dim_checks")
        out["geo_dim_failed"] = g.loc[~g["pass"], "check_id"].tolist()
        q = r.df("SELECT * FROM geo_join_qa").set_index("check_id")["value"]
        out["geo_join_conserved"] = bool(q["rows_pre"] == q["rows_post"] and q["numerator_pre"] == q["numerator_post"])
    bad = (out["reconciliation_failed"] or out["risk_set_violations"] or out.get("rate_violations")
           or out.get("geo_dim_failed") or out.get("geo_join_conserved") is False)
    if bad:
        raise AssertionError(f"pipeline checks failed: {out}")
    return out


def risk_table(t_ms, e, times=(0, 7, 14, 30)) -> list[dict]:
    km = km_table(t_ms, e)
    rows = []
    for h in times:
        idx = np.searchsorted(km.time, h, side="left")
        at_risk = int(km.n_at_risk[idx]) if idx < km.n_at_risk.size else 0
        ev = int(np.sum(e & (t_ms <= h * MS_PER_DAY)))
        cen = int(np.sum(~e & (t_ms <= h * MS_PER_DAY)))
        rows.append({"day": h, "n_at_risk": at_risk, "cum_events": ev, "cum_censored": cen})
    return rows


def sql_python_risk_parity(steps: pd.DataFrame, ar: pd.DataFrame) -> dict:
    """Python KM inputs must equal SQL survival_step_counts for every group/time."""
    worst = 0
    for (axis, gid), sub in steps.groupby(["axis", "group_id"]):
        d = ar if axis == "ALL" else ar[ar[axis] == gid]
        km = km_table(d["t30_ms"].to_numpy(np.int64), d["e30"].to_numpy(bool))
        s = sub.sort_values("time_ms")
        if len(s) != km.time.size:
            return {"pass": False, "group": (axis, gid), "reason": "time count differs"}
        diffs = (np.abs(s["n_at_risk"].to_numpy() - km.n_at_risk).max(),
                 np.abs(s["n_events"].to_numpy() - km.d).max(),
                 np.abs(s["n_censored"].to_numpy() - km.c).max(),
                 np.abs(s["time_ms"].to_numpy() / MS_PER_DAY - km.time).max())
        worst = max(worst, max(diffs))
    return {"pass": worst == 0, "max_abs_diff": float(worst), "groups": int(steps.groupby(["axis", "group_id"]).ngroups)}


def week_curve_tensor(ar: pd.DataFrame, weeks: list, axis: str, groups: list[str], grid_days: np.ndarray):
    """(W, G, len(grid)+1): n and events-by-t counts per week for mature-cohort curve bands."""
    widx = {w: i for i, w in enumerate(weeks)}
    X = np.zeros((len(weeks), len(groups), len(grid_days) + 1))
    for gi, g in enumerate(groups):
        d = ar if axis == "ALL" else ar[ar[axis] == g]
        wi = d["created_week_start"].map(widx).to_numpy()
        np.add.at(X[:, gi, 0], wi, 1.0)
        t = d["t30_ms"].to_numpy()
        e = d["e30"].to_numpy(bool)
        for k, h in enumerate(grid_days):
            np.add.at(X[:, gi, k + 1], wi, (e & (t <= h * MS_PER_DAY)).astype(float))
    return X


def run_main_study(final_draws: int | None = None, dev_draws: int | None = None) -> dict:
    cfg = load_config()
    unc = cfg["uncertainty"]
    final_draws = final_draws or unc["final_draws"]
    dev_draws = dev_draws or unc["development_draws"]
    snap = sorted(p.name for p in (PRIVATE / "manifests").iterdir() if p.name.startswith("heat2024_"))[-1]
    spec = spec_main(snap)
    t0 = time.perf_counter()
    r = run_chain(spec, OUTCOME_BLIND_FILES + OUTCOME_FILES)
    checks = assert_checks(r)
    export(spec, r, PRIVATE_EXPORTS, private=True)
    export(spec, r, AGGREGATE_EXPORTS, private=False)
    timings = dict(r.timings)
    ar = r.df("SELECT * FROM analysis_requests")
    weeks = [w for w in r.df("SELECT week_start FROM weekly_volume ORDER BY week_start")["week_start"]]
    ar["created_week_start"] = pd.to_datetime(ar["created_week_start"])
    weeks = list(pd.to_datetime(pd.Series(weeks)))
    res: dict = {"analysis_id": spec.analysis_id, "snapshot_id": snap, "cutoff_ny_local": spec.cutoff_local,
                 "config_sha256": config_sha256(), "generated_utc": _now(), "pipeline_checks": checks,
                 "sql_timings_s": timings, "weeks": len(weeks)}

    # --- SQL vs Python risk-set parity and lifelines parity --------------------------------
    steps = r.df("SELECT * FROM survival_step_counts")
    res["sql_python_risk_parity"] = sql_python_risk_parity(steps, ar)
    kmf = KaplanMeierFitter().fit(ar["t30_ms"] / MS_PER_DAY, ar["e30"])
    km_all = km_table(ar["t30_ms"].to_numpy(np.int64), ar["e30"].to_numpy(bool))
    res["lifelines_parity"] = {
        "F7_abs_diff": abs((1 - survival_at(km_all, 7)) - (1 - float(kmf.survival_function_at_times(7).iloc[0]))),
        "F30_abs_diff": abs((1 - survival_at(km_all, 30)) - (1 - float(kmf.survival_function_at_times(30).iloc[0]))),
        "RMST30_abs_diff": abs(rmst(km_all, 30) - restricted_mean_survival_time(kmf, t=30)),
    }

    # --- overall and group summaries (raw) ---------------------------------------------------
    group_rows, identity_rows, risk_rows = [], [], []
    for axis in ("ALL", "borough", "channel"):
        groups = ["ALL"] if axis == "ALL" else sorted(ar[axis].unique())
        for g in groups:
            d = ar if axis == "ALL" else ar[ar[axis] == g]
            t, e = d["t30_ms"].to_numpy(np.int64), d["e30"].to_numpy(bool)
            s = summarize(t, e)
            # SAP §7: closed-only comparators use ALL eligible recorded closures (event at any time ≤ C);
            # capped = mean min(D, 30); unrestricted = mean D (a different estimand).
            ev = d["event"].to_numpy(bool)
            u = d["u_ms"].to_numpy(np.int64)
            s["closed_only_n"] = int(ev.sum())
            s["closed_after_day30_n"] = int(np.sum(ev & (u > 30 * MS_PER_DAY)))
            s["closed_only_mean_capped_h"] = float(np.minimum(u[ev], 30 * MS_PER_DAY).mean() / MS_PER_DAY)
            s["closed_only_mean_unrestricted"] = float(u[ev].mean() / MS_PER_DAY)
            s.update({"axis": axis, "group_id": g, "creation_weeks": int(d["created_week_start"].nunique())})
            group_rows.append(s)
            idt = mature_identity_check(d["u_ms"].to_numpy(np.int64), d["event"].to_numpy(bool))
            identity_rows.append({"axis": axis, "group_id": g, **idt})
            for rr in risk_table(t, e):
                risk_rows.append({"axis": axis, "group_id": g, **rr})
    groups_df = pd.DataFrame(group_rows)
    identities = pd.DataFrame(identity_rows)
    res["mature_identity_all_hold"] = bool(identities["identity_holds"].all())

    # --- primary comparisons ----------------------------------------------------------------
    members = r.df("SELECT * FROM comparison_members")
    members["created_week_start"] = pd.to_datetime(members["created_week_start"])
    weights_all = r.df("SELECT * FROM reference_weights")
    status = r.df("SELECT * FROM comparison_status").set_index("comparison_id")
    comp_rows, interval_rows, cell_rows, curve_rows = [], [], [], []
    validations = {}
    M_dev = multiplicities_iid(rng_for("development"), len(weeks), dev_draws)
    M_fin = multiplicities_iid(rng_for("final"), len(weeks), final_draws)
    M_blk = multiplicities_block(rng_for("block4"), len(weeks), final_draws, unc["block_sensitivity_weeks"])
    M_app = multiplicities_iid(rng_for("append"), len(weeks), unc["append_draws"])
    appended_used = {}
    grid = np.round(np.arange(0, 30 + 1e-9, 1 / 24), 6)
    for comp in cfg["comparisons"]["primary"]:
        cid, ga, gb = comp["id"], comp["group_a"], comp["group_b"]
        mem = member_frame(members[members["comparison_id"] == cid].drop(columns=["followup_ms"]), ar)
        w = weights_all[weights_all["comparison_id"] == cid][["stratum_id", "weight"]]
        st = status.loc[cid, "status"]
        ss_cell = suff_stats(mem, ["group_id", "stratum_id"])
        mets = metrics_from_suff(ss_cell["n"], ss_cell["e7"], ss_cell["e30"], ss_cell["sum_t30_days"])
        cells = ss_cell.assign(**mets)
        km_cells = cell_metrics_km(mem, ["group_id", "stratum_id"])
        chk = cells.merge(km_cells, on=["group_id", "stratum_id"], suffixes=("_suff", "_km"))
        validations[cid] = {"cell_suff_vs_km_max_abs_diff": float(max(
            (chk[f"{m}_suff"] - chk[f"{m}_km"]).abs().max() for m in METRICS)),
            "cells": int(len(chk)), "min_cell_followup_days": float(ss_cell["min_followup_ms"].min() / MS_PER_DAY)}
        for _, cr in cells.iterrows():
            cell_rows.append({"comparison_id": cid, "group_id": cr["group_id"], "stratum_id": cr["stratum_id"],
                              "n": int(cr["n"]), "F7": cr["F7"], "F30": cr["F30"], "RMST30": cr["RMST30"],
                              "supported": cr["stratum_id"] in set(w["stratum_id"])})
        point_std = standardized(cells, w, ga, gb) if st == "standardize" else None
        point_raw = {g: raw_group(mem, g) for g in (ga, gb)}
        ss_week = suff_stats(mem, ["created_week_start", "group_id", "stratum_id"])
        tensor = SuffTensor(ss_week, weeks, ["group_id", "stratum_id"])
        # point estimates from the tensor equal the direct ones (identity check)
        pt = contrast_replicates(tensor, np.ones((1, len(weeks)), dtype=np.int32), w, ga, gb)
        validations[cid]["tensor_point_vs_direct_max_abs_diff"] = float(max(
            abs(pt[("std", "diff", m)][0] - point_std[("diff", m)]) for m in METRICS)) if point_std else None
        # expanded-row validation on real data (3 replicates of the final stream)
        ex_diffs = []
        reps_fin = contrast_replicates(tensor, M_fin, w, ga, gb)
        for b in range(3):
            ex = expanded_replicate(mem, weeks, M_fin[b])
            kc = cell_metrics_km(ex, ["group_id", "stratum_id"])
            stdx = standardized(kc, w, ga, gb)
            for g in (ga, gb):
                kmfx = KaplanMeierFitter().fit(ex.loc[ex.group_id == g, "t30_ms"] / MS_PER_DAY, ex.loc[ex.group_id == g, "e30"])
                ex_diffs.append(abs(restricted_mean_survival_time(kmfx, t=30) - reps_fin[("raw", g, "RMST30")][b]))
            for m in METRICS:
                ex_diffs.append(abs(stdx[("diff", m)] - reps_fin[("std", "diff", m)][b]))
        validations[cid]["expanded_row_vs_suff_max_abs_diff"] = float(max(ex_diffs))
        reps_dev = contrast_replicates(tensor, M_dev, w, ga, gb)
        reps_blk = contrast_replicates(tensor, M_blk, w, ga, gb)
        reps_app = contrast_replicates(tensor, M_app, w, ga, gb)
        for kind in ("raw", "std"):
            if kind == "std" and point_std is None:
                comp_rows.append({"comparison_id": cid, "estimate_type": "standardized", "status": "withheld: coverage < 80%"})
                continue
            for m in METRICS:
                for who in (ga, gb, "diff"):
                    if kind == "std":
                        est = point_std[(who, m)]
                    else:
                        est = (point_raw[ga][m] - point_raw[gb][m]) if who == "diff" else point_raw[who][m]
                    row = {"comparison_id": cid, "estimate_type": "standardized" if kind == "std" else "raw",
                           "group": who, "metric": m, "estimate": est}
                    for label, reps, lvl in [("final95", reps_fin, 0.95), ("dev95", reps_dev, 0.95),
                                             ("block4_95", reps_blk, 0.95)]:
                        # The invalid-replicate rule concerns supported cells, so it applies to
                        # standardized estimates only; raw group/difference estimates use no cells.
                        inv = reps["invalid"] if kind == "std" else np.zeros_like(reps["invalid"])
                        rec = summarize_interval(reps[(kind, who, m)], inv, lvl)
                        row[f"{label}_lo"], row[f"{label}_hi"] = rec["lo"], rec["hi"]
                        row[f"{label}_status"] = rec["status"]
                        row[f"{label}_invalid"] = rec["invalid_replicates"]
                        if label == "final95":
                            row["final95_mcse_lo"], row["final95_mcse_hi"] = rec.get("mcse_lo"), rec.get("mcse_hi")
                            row["final95_zero_near_endpoint"] = rec.get("zero_within_2mcse_of_endpoint")
                    primary = kind == "std" and who == "diff" and m == "RMST30"
                    if primary:
                        rec = summarize_interval(reps_fin[(kind, who, m)], reps_fin["invalid"], unc["bonferroni_level"])
                        row["bonf975_lo"], row["bonf975_hi"], row["bonf975_status"] = rec["lo"], rec["hi"], rec["status"]
                        row["bonf975_zero_near_endpoint"] = rec.get("zero_within_2mcse_of_endpoint")
                        need_append = bool(row["final95_zero_near_endpoint"] or rec.get("zero_within_2mcse_of_endpoint"))
                        appended_used[cid] = need_append
                        if need_append:
                            allx = np.concatenate([reps_fin[(kind, who, m)], reps_app[(kind, who, m)]])
                            allinv = np.concatenate([reps_fin["invalid"], reps_app["invalid"]])
                            r95 = summarize_interval(allx, allinv, 0.95)
                            rb = summarize_interval(allx, allinv, unc["bonferroni_level"])
                            row.update({"appended10k_95_lo": r95["lo"], "appended10k_95_hi": r95["hi"],
                                        "appended10k_bonf_lo": rb["lo"], "appended10k_bonf_hi": rb["hi"]})
                    row["primary_contrast"] = primary
                    interval_rows.append(row)
        # standardized and raw curves (hourly grid) for the two compared groups
        if point_std:
            for g in (ga, gb):
                S = standardized_curve(mem, w, g, grid)
                for tt, sv in zip(grid, S):
                    curve_rows.append({"comparison_id": cid, "curve": "standardized", "group_id": g,
                                       "time_days": float(tt), "survival": float(sv)})
    res["validations"] = validations
    res["appended_draws_used"] = appended_used

    # --- descriptive curves + week-bootstrap pointwise bands ---------------------------------
    daily = np.arange(0, 31, 1.0)
    curves = []
    band_rows = []
    for axis in ("ALL", "borough", "channel"):
        groups = ["ALL"] if axis == "ALL" else sorted(ar[axis].unique())
        X = week_curve_tensor(ar, weeks, axis, groups, daily)
        T = np.einsum("bw,wgk->bgk", M_fin.astype(float), X)
        with np.errstate(invalid="ignore", divide="ignore"):
            F = T[:, :, 1:] / T[:, :, :1]
        for gi, g in enumerate(groups):
            d = ar if axis == "ALL" else ar[ar[axis] == g]
            cf = curve_frame(d["t30_ms"].to_numpy(np.int64), d["e30"].to_numpy(bool), grid_step_days=1 / 24)
            cf.insert(0, "group_id", g)
            cf.insert(0, "axis", axis)
            curves.append(cf)
            for k, h in enumerate(daily):
                lo, hi = percentile_interval(F[:, gi, k], 0.95)
                band_rows.append({"axis": axis, "group_id": g, "time_days": h,
                                  "F_point": float(X[:, gi, k + 1].sum() / X[:, gi, 0].sum()),
                                  "F_week_boot_lo": lo, "F_week_boot_hi": hi})
    curves_df = pd.concat(curves, ignore_index=True)
    bands_df = pd.DataFrame(band_rows)

    # --- descriptive group intervals (week bootstrap, 95% pointwise) --------------------------
    for gr in group_rows:
        axis, g = gr["axis"], gr["group_id"]
        d = ar if axis == "ALL" else ar[ar[axis] == g]
        widx = {wk: i for i, wk in enumerate(weeks)}
        wi = d["created_week_start"].map(widx).to_numpy()
        Xg = np.zeros((len(weeks), 4))
        np.add.at(Xg[:, 0], wi, 1)
        np.add.at(Xg[:, 1], wi, d["e7"].to_numpy(float))
        np.add.at(Xg[:, 2], wi, d["e30"].to_numpy(float))
        np.add.at(Xg[:, 3], wi, d["t30_ms"].to_numpy(float) / MS_PER_DAY)
        T = M_fin.astype(float) @ Xg
        for j, m in [(1, "F7"), (2, "F30"), (3, "RMST30")]:
            lo, hi = percentile_interval(T[:, j] / T[:, 0], 0.95)
            gr[f"{m}_week_boot_lo"], gr[f"{m}_week_boot_hi"] = lo, hi
    groups_df = pd.DataFrame(group_rows)

    # --- write tables -------------------------------------------------------------------------
    TABLES.mkdir(parents=True, exist_ok=True)
    groups_df.to_csv(TABLES / "group_metrics.csv", index=False)
    identities.to_csv(TABLES / "mature_identity_checks.csv", index=False)
    pd.DataFrame(risk_rows).to_csv(TABLES / "risk_table.csv", index=False)
    pd.DataFrame(interval_rows).to_csv(TABLES / "comparison_metrics.csv", index=False)
    pd.DataFrame(cell_rows).to_csv(TABLES / "comparison_cells.csv", index=False)
    pd.DataFrame(curve_rows).to_csv(TABLES / "standardized_curves.csv", index=False)
    curves_df.to_csv(TABLES / "km_curves.csv", index=False)
    bands_df.to_csv(TABLES / "km_week_bootstrap_bands.csv", index=False)
    res["bootstrap"] = {"seed": unc["seed"], "development_draws": dev_draws, "final_draws": final_draws,
                        "block_draws": final_draws, "block_weeks": unc["block_sensitivity_weeks"],
                        "append_draws": unc["append_draws"], "clusters": len(weeks),
                        "method": "percentile, numpy linear interpolation"}
    res["runtime_s"] = round(time.perf_counter() - t0, 1)
    (PRIVATE / "results_main.json").write_text(json.dumps(res, indent=1, default=str))
    return res


def run_sensitivities() -> dict:
    from civiclens import sensitivity as sv
    from civiclens.cohorts import load_table
    cfg = load_config()
    snap = sorted(p.name for p in (PRIVATE / "manifests").iterdir() if p.name.startswith("heat2024_"))[-1]
    spec = spec_main(snap)
    ar = load_table(spec, "analysis_requests")
    ar["created_week_start"] = pd.to_datetime(ar["created_week_start"])
    sens = load_table(spec, "sensitivity_requests")
    members = load_table(spec, "comparison_members")
    weights = load_table(spec, "reference_weights", private=False)
    b = sv.unknown_timing_bounds(ar, sens)
    out = {
        "sens_unknown_timing_bounds": b,
        "sens_contrast_bounds": sv.contrast_bounds(b, cfg),
        "sens_civil_vs_utc": sv.civil_vs_utc(ar, sens),
        "sens_date_only": sv.date_only(sens, spec.cutoff_local),
        "sens_maturity": sv.maturity(ar),
        "sens_quarterly": sv.quarterly(ar),
        "sens_high_volume_weeks": sv.exclude_weeks(ar, members, weights,
                                                   cfg["outcome_blind_addendum"]["high_volume_weeks_by_frozen_rule"]),
        "sens_conflict_alternatives": sv.conflict_alternatives(sens),
    }
    for k, df in out.items():
        df.to_csv(TABLES / f"{k}.csv", index=False)
    return {k: len(v) for k, v in out.items()}


def run_recent_study() -> dict:
    from civiclens.cohorts import spec_recent
    snap = sorted(p.name for p in (PRIVATE / "manifests").iterdir() if p.name.startswith("recent60_"))[-1]
    spec = spec_recent(snap)
    r = run_chain(spec, ["01_quality.sql", "02_canonicalize.sql", "03_cohorts.sql", "04_case_mix.sql",
                         "07_risk_sets.sql", "09_reconcile.sql"])
    rc = r.df("SELECT * FROM reconciliation_checks")
    if not rc["pass"].all():
        raise AssertionError(rc[~rc["pass"]])
    export(spec, r, ["analysis_requests", "request_quality"], private=True)
    export(spec, r, ["exclusion_flow", "weekly_volume", "reconciliation_checks", "label_domains", "qa_rollup"],
           private=False)
    ar = r.df("SELECT * FROM analysis_requests")
    weeks = int(ar["created_week_start"].nunique())
    rows, risk_rows, curves = [], [], []
    for axis in ("ALL", "channel"):
        groups = ["ALL"] if axis == "ALL" else sorted(ar[axis].unique())
        for g in groups:
            d = ar if axis == "ALL" else ar[ar[axis] == g]
            u = d["u_ms"].to_numpy(np.int64)
            e = d["event"].to_numpy(bool)
            km = km_table(u, e)
            s = summarize(np.minimum(u, 30 * MS_PER_DAY), e & (u <= 30 * MS_PER_DAY))
            row = {"axis": axis, "group_id": g, "n": len(d), "creation_weeks": weeks,
                   "events_total": int(e.sum()), "open_or_censored": int((~e).sum()),
                   "censored_before_7": int(np.sum(~e & (u < 7 * MS_PER_DAY))),
                   "censored_before_30": int(np.sum(~e & (u < 30 * MS_PER_DAY))),
                   "min_followup_days": float(d["followup_ms"].min() / MS_PER_DAY),
                   "max_followup_days": float(d["followup_ms"].max() / MS_PER_DAY)}
            for h in (7, 30):
                idx = np.searchsorted(km.time, h, side="left")
                at_risk = int(km.n_at_risk[idx]) if idx < km.n_at_risk.size else 0
                ok = at_risk >= 50
                row[f"n_at_risk_{h}"] = at_risk
                row[f"F{h}_km"] = (1 - survival_at(km, h)) if ok else None
                row[f"F{h}_greenwood_lo"] = s[f"F{h}_greenwood_lo"] if ok else None
                row[f"F{h}_greenwood_hi"] = s[f"F{h}_greenwood_hi"] if ok else None
                row[f"F{h}_status"] = "reported" if ok else "withheld: < 50 at risk"
                row[f"F{h}_naive_all_denominator"] = float(np.mean(e & (u <= h * MS_PER_DAY)))
                full = d["followup_ms"] >= h * MS_PER_DAY
                row[f"F{h}_complete_followup_subset"] = float(np.mean((e & (u <= h * MS_PER_DAY))[full.to_numpy()])) if full.any() else None
                row[f"n_complete_followup_{h}"] = int(full.sum())
            row["RMST30_km"] = rmst(km, 30) if row["n_at_risk_30"] >= 50 else None
            row["closed_only_mean_capped30"] = float(np.minimum(u[e], 30 * MS_PER_DAY).mean() / MS_PER_DAY)
            row["closed_only_mean_unrestricted"] = float(u[e].mean() / MS_PER_DAY)
            row["bootstrap_interval"] = "withheld: < 20 creation-week clusters" if weeks < 20 else "eligible"
            rows.append(row)
            for rr in risk_table(np.minimum(u, 30 * MS_PER_DAY), e & (u <= 30 * MS_PER_DAY)):
                risk_rows.append({"axis": axis, "group_id": g, **rr})
            if axis == "ALL":
                cf = curve_frame(np.minimum(u, 30 * MS_PER_DAY), e & (u <= 30 * MS_PER_DAY), grid_step_days=1 / 24)
                cf.insert(0, "group_id", g)
                curves.append(cf)
    pd.DataFrame(rows).to_csv(TABLES / "recent_cohort_metrics.csv", index=False)
    pd.DataFrame(risk_rows).to_csv(TABLES / "recent_cohort_risk_table.csv", index=False)
    pd.concat(curves).to_csv(TABLES / "recent_cohort_curve.csv", index=False)
    flow = r.df("SELECT * FROM exclusion_flow ORDER BY step_order")
    flow.to_csv(TABLES / "recent_cohort_exclusion_flow.csv", index=False)
    return {"snapshot_id": snap, "analysis_id": spec.analysis_id, "window": [spec.from_local, spec.to_local],
            "n": len(ar), "weeks": weeks, "rows": rows}


def suppress(df: pd.DataFrame, count_col: str, group_cols: list[str], min_cell: int) -> pd.DataFrame:
    """Primary (1..min_cell-1) plus complementary suppression within each margin group."""
    d = df.copy()
    d["suppressed"] = (d[count_col] > 0) & (d[count_col] < min_cell)
    for _, idx in d.groupby(group_cols).groups.items():
        sub = d.loc[idx]
        if sub["suppressed"].sum() == 1 and len(sub) > 1:
            cand = sub[~sub["suppressed"]].sort_values(count_col).index[0]
            d.loc[cand, "suppressed"] = True
    d[count_col] = d[count_col].where(~d["suppressed"])
    return d


def export_public_tables() -> list[str]:
    from civiclens.cohorts import load_table
    cfg = load_config()
    snap = sorted(p.name for p in (PRIVATE / "manifests").iterdir() if p.name.startswith("heat2024_"))[-1]
    spec = spec_main(snap)
    agg = lambda n: load_table(spec, n, private=False)  # noqa: E731
    written = []
    for n in ["weekly_volume", "exclusion_flow", "qa_rollup", "label_domains", "reference_weights",
              "cell_support", "comparison_coverage", "comparison_status", "reconciliation_checks",
              "geo_dim_checks", "geo_join_qa", "rate_checks", "risk_set_checks"]:
        agg(n).to_csv(TABLES / f"{n}.csv", index=False)
        written.append(n)
    # Month composition from each request's own NY creation month (all in-scope requests,
    # including quarantined ones; volume eligibility, not duration eligibility).
    sens = load_table(spec, "sensitivity_requests")
    mc = sens.groupby(["created_month", "borough", "channel", "descriptor"], as_index=False).size()
    mc = mc.rename(columns={"size": "n"})
    sup = suppress(mc, "n", ["created_month", "borough"], cfg["privacy"]["public_min_cell"])
    sup.to_csv(TABLES / "volume_composition.csv", index=False)
    written.append("volume_composition")
    # acquisition summary (snapshot-level, no request rows)
    rows = []
    for p in sorted((PRIVATE / "manifests").iterdir()):
        s = p / "summary.json"
        if s.exists():
            m = json.loads(s.read_text())
            rows.append({"snapshot_id": m["snapshot_id"], "cohort": m["cohort"],
                         "extraction_start_utc": m["extraction_interval_utc"][0],
                         "extraction_end_utc": m["extraction_interval_utc"][1],
                         "rows_acquired": m["rows_acquired"], "scope_count_before": m["scope_count_before"],
                         "scope_count_after": m["scope_count_after"], "partitions": m["partitions_total"],
                         "partitions_stable": m["partitions_stable"], "raw_bytes": m["raw_bytes"],
                         "gzip_bytes": m["file_bytes"], "rowsUpdatedAt_before": m["metadata_before"]["rowsUpdatedAt"],
                         "rowsUpdatedAt_after": m["metadata_after"]["rowsUpdatedAt"],
                         "cutoff_ny_local": m["cutoff"]["cutoff_ny_local"], "wall_seconds": m.get("wall_seconds")})
    pd.DataFrame(rows).to_csv(TABLES / "acquisition_summary.csv", index=False)
    written.append("acquisition_summary")
    return written

"""Frozen measurement, time-definition and population sensitivities (SAP §7).

Each function returns an aggregate DataFrame. Bounds are worst-case measurement
bounds, not confidence intervals.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from civiclens.compare import METRICS, member_frame, metrics_from_suff, standardized, suff_stats
from civiclens.config import load_config
from civiclens.survival import MS_PER_DAY, km_table, rmst, summarize, survival_at

H = 30 * MS_PER_DAY


def _groups(df: pd.DataFrame):
    yield "ALL", "ALL", df
    for axis in ("borough", "channel"):
        for g, sub in df.groupby(axis):
            yield axis, g, sub


def unknown_timing_bounds(ar: pd.DataFrame, sens: pd.DataFrame) -> pd.DataFrame:
    """Worst-case F7/F30/RMST30 bounds adding unknown-timing records to the denominator."""
    unk = sens[sens["disposition"] == "quarantine_duration"]
    rows = []
    for axis, g, sub in _groups(ar):
        u = unk if axis == "ALL" else unk[unk[axis] == g]
        n, k = len(sub), len(u)
        N = n + k
        e7 = int(sub["e7"].sum())
        e30 = int(sub["e30"].sum())
        st = sub["t30_ms"].sum() / MS_PER_DAY
        rows.append({"axis": axis, "group_id": g, "n_eligible": n, "n_unknown_timing": k,
                     "unknown_share": k / N if N else np.nan,
                     "F7_point": e7 / n, "F7_lower": e7 / N, "F7_upper": (e7 + k) / N,
                     "F30_point": e30 / n, "F30_lower": e30 / N, "F30_upper": (e30 + k) / N,
                     "RMST30_point": st / n, "RMST30_lower": st / N, "RMST30_upper": (st + 30 * k) / N,
                     "unknown_reasons": ";".join(sorted(u["primary_reason"].dropna().unique()))})
    return pd.DataFrame(rows)


def contrast_bounds(bounds: pd.DataFrame, cfg: dict) -> pd.DataFrame:
    rows = []
    b = bounds.set_index(["axis", "group_id"])
    for comp in cfg["comparisons"]["primary"]:
        a, c = b.loc[(comp["axis"], comp["group_a"])], b.loc[(comp["axis"], comp["group_b"])]
        for m in METRICS:
            rows.append({"comparison_id": comp["id"], "metric": m, "raw_point": a[f"{m}_point"] - c[f"{m}_point"],
                         "bound_lo": a[f"{m}_lower"] - c[f"{m}_upper"], "bound_hi": a[f"{m}_upper"] - c[f"{m}_lower"]})
    return pd.DataFrame(rows)


def _metrics(t_ms, e) -> dict:
    s = summarize(np.asarray(t_ms, dtype=np.int64), np.asarray(e, dtype=bool))
    return {"n": s["n"], "F7": s.get("F7"), "F30": s.get("F30"), "RMST30": s.get("RMST30")}


def civil_vs_utc(ar: pd.DataFrame, sens: pd.DataFrame) -> pd.DataFrame:
    """Same eligible records; durations on the source civil clock instead of UTC."""
    s = sens.set_index("unique_key")
    d = ar.join(s[["civil_ms", "civil_followup_ms"]], on="unique_key")
    civil_u = np.where(d["event"], d["civil_ms"], d["civil_followup_ms"]).astype(np.int64)
    d["t30_civil"] = np.minimum(civil_u, H)
    d["e30_civil"] = d["event"] & (civil_u <= H)
    rows = []
    for axis, g, sub in _groups(d):
        a = _metrics(sub["t30_ms"], sub["e30"])
        b = _metrics(sub["t30_civil"], sub["e30_civil"])
        rows.append({"axis": axis, "group_id": g, "n": a["n"],
                     "n_duration_differs": int((sub["t30_ms"] != sub["t30_civil"]).sum()),
                     **{f"{m}_utc": a[m] for m in METRICS}, **{f"{m}_civil": b[m] for m in METRICS},
                     **{f"{m}_diff": b[m] - a[m] for m in METRICS}})
    return pd.DataFrame(rows)


def date_only(sens: pd.DataFrame, cutoff_local: str) -> pd.DataFrame:
    """Integer civil-date durations, with and without DST-flagged records (SAP §2, §7)."""
    coherent = sens[sens["disposition"].isin(["ready"]) |
                    (sens["primary_reason"].isin(["created_dst_ambiguous", "created_dst_nonexistent",
                                                  "closed_dst_ambiguous", "closed_dst_nonexistent"]))].copy()
    ev = (coherent["status_class"] == "closed") & coherent["close_le_cutoff_civil"].fillna(False)
    u_days = np.where(ev, coherent["date_only_days"], coherent["date_only_followup_days"]).astype(np.int64)
    coherent["t_ms"] = np.minimum(u_days * MS_PER_DAY, H)
    coherent["e"] = ev & (u_days <= 30)
    coherent["dst_flagged"] = coherent["disposition"] != "ready"
    rows = []
    for label, sub in [("date_only_excluding_dst", coherent[~coherent["dst_flagged"]]),
                       ("date_only_including_dst", coherent)]:
        for axis, g, ss in _groups(sub):
            m = _metrics(ss["t_ms"], ss["e"])
            rows.append({"variant": label, "axis": axis, "group_id": g, **m,
                         "n_dst_flagged": int(ss["dst_flagged"].sum())})
    return pd.DataFrame(rows)


def maturity(ar: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for h in load_config()["event_rules"]["diagnostic_horizons_days"]:
        elig = ar[ar["followup_ms"] >= h * MS_PER_DAY]
        km = km_table(elig["u_ms"].to_numpy(np.int64), elig["event"].to_numpy(bool))
        rows.append({"horizon_days": h, "n_with_followup_ge_h": len(elig), "n_total": len(ar),
                     "F_h_km": 1 - survival_at(km, h),
                     "F_h_empirical": float((elig["event"] & (elig["u_ms"] <= h * MS_PER_DAY)).mean()),
                     "RMST_h": rmst(km, h)})
    return pd.DataFrame(rows)


def quarterly(ar: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for q, sub in ar.groupby("created_quarter"):
        for axis, g, ss in _groups(sub):
            rows.append({"created_quarter": q, "axis": axis, "group_id": g, **_metrics(ss["t30_ms"], ss["e30"])})
    return pd.DataFrame(rows)


def exclude_weeks(ar: pd.DataFrame, members: pd.DataFrame, weights: pd.DataFrame, weeks: list[str]) -> pd.DataFrame:
    """Point estimates excluding high-volume weeks (different population), frozen weights."""
    cfg = load_config()
    wk = pd.to_datetime(pd.Series(weeks))
    keep = ar[~ar["created_week_start"].isin(wk)]
    rows = []
    for comp in cfg["comparisons"]["primary"]:
        cid, ga, gb = comp["id"], comp["group_a"], comp["group_b"]
        for label, data in [("all_weeks", ar), ("excluding_high_volume_weeks", keep)]:
            mem = members[members["comparison_id"] == cid]
            mem = mem[mem["unique_key"].isin(data["unique_key"])]
            mem = member_frame(mem.drop(columns=["followup_ms"]), data)
            ss = suff_stats(mem, ["group_id", "stratum_id"])
            cells = ss.assign(**metrics_from_suff(ss["n"], ss["e7"], ss["e30"], ss["sum_t30_days"]))
            w = weights[weights["comparison_id"] == cid][["stratum_id", "weight"]]
            try:
                std = standardized(cells, w, ga, gb)
                stds = {m: std[("diff", m)] for m in METRICS}
                status = "ok"
            except ValueError as e:
                stds, status = {m: np.nan for m in METRICS}, f"unavailable: {e}"
            raw = {g: _metrics(mem.loc[mem.group_id == g, "t30_ms"], mem.loc[mem.group_id == g, "e30"]) for g in (ga, gb)}
            for m in METRICS:
                rows.append({"comparison_id": cid, "population": label, "metric": m,
                             "n_a": raw[ga]["n"], "n_b": raw[gb]["n"],
                             "raw_diff": raw[ga][m] - raw[gb][m], "standardized_diff": stds[m], "status": status})
    return pd.DataFrame(rows)


def conflict_alternatives(sens: pd.DataFrame) -> pd.DataFrame:
    n = int((sens["primary_reason"] == "status_date_conflict").sum())
    return pd.DataFrame([{"sensitivity": "A: conflicts as events at recorded close", "n_conflict_records": n,
                          "status": "not applicable: 0 status/date conflicts in cohort" if n == 0 else "computed"},
                         {"sensitivity": "B: conflicts censored at cutoff", "n_conflict_records": n,
                          "status": "not applicable: 0 status/date conflicts in cohort" if n == 0 else "computed"}])

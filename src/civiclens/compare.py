"""Raw and direct-standardized group comparisons (SAP §5).

Standardized metric for group g: sum_s w_s * metric_{g,s} with the frozen pooled
reference weights shared by both groups (never each group's own mix).
RMST is linear in the survival mixture, so RMST_std = sum_s w_s RMST_{g,s}.

For the fully mature 2024 cohort (no censoring before day 30 in any cell),
cell metrics are exact functions of sufficient statistics:
F7 = e7/n, F30 = e30/n, RMST30 = sum(min(T,30))/n. `cell_metrics_km` computes the
same quantities with the KM estimator so the identity is verified on real data.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from civiclens.survival import MS_PER_DAY, km_table, rmst, summarize, survival_at

METRICS = ["F7", "F30", "RMST30"]


def member_frame(members: pd.DataFrame, analysis: pd.DataFrame) -> pd.DataFrame:
    """comparison_members ⋈ analysis_requests on unique_key (1:1 per comparison)."""
    cols = ["unique_key", "t30_ms", "e30", "e7", "t7_ms", "u_ms", "event", "followup_ms"]
    m = members.merge(analysis[cols], on="unique_key", how="left", validate="many_to_one")
    if m["t30_ms"].isna().any():
        raise ValueError("comparison member without analysis row")
    m["stratum_id"] = (m["s_descriptor"].map(_enc) + "|" + m["s_quarter"].map(_enc) + "|" + m["s_third"].map(_enc))
    return m


def _enc(x) -> str:
    return "N" if x is None or (isinstance(x, float) and np.isnan(x)) else f"S{len(x)}:{x}"


def suff_stats(df: pd.DataFrame, keys: list[str]) -> pd.DataFrame:
    g = df.groupby(keys, observed=True, sort=True)
    out = g.agg(n=("t30_ms", "size"), e7=("e7", "sum"), e30=("e30", "sum"),
                sum_t30_days=("t30_ms", lambda s: s.sum() / MS_PER_DAY),
                min_followup_ms=("followup_ms", "min")).reset_index()
    return out


def metrics_from_suff(n, e7, e30, sum_t30):
    n = np.asarray(n, dtype=float)
    with np.errstate(divide="ignore", invalid="ignore"):
        return {"F7": e7 / n, "F30": e30 / n, "RMST30": sum_t30 / n}


def cell_metrics_km(df: pd.DataFrame, keys: list[str]) -> pd.DataFrame:
    rows = []
    for k, sub in df.groupby(keys, observed=True, sort=True):
        km = km_table(sub["t30_ms"].to_numpy(np.int64), sub["e30"].to_numpy(bool))
        rows.append({**dict(zip(keys, k if isinstance(k, tuple) else (k,))),
                     "F7": 1 - survival_at(km, 7.0), "F30": 1 - survival_at(km, 30.0),
                     "RMST30": rmst(km, 30.0), "n": km.n})
    return pd.DataFrame(rows)


def standardized(cells: pd.DataFrame, weights: pd.DataFrame, group_a: str, group_b: str) -> dict:
    """cells: (group_id, stratum_id, F7, F30, RMST30, n). weights: (stratum_id, weight)."""
    w = weights.set_index("stratum_id")["weight"]
    if not np.isclose(w.sum(), 1.0, atol=1e-12) or (w < 0).any():
        raise ValueError("reference weights must be nonnegative and sum to 1")
    out = {}
    for g in (group_a, group_b):
        c = cells[cells["group_id"] == g].set_index("stratum_id").reindex(w.index)
        if c["n"].isna().any() or (c["n"] <= 0).any():
            raise ValueError(f"supported cell missing for {g}; cannot standardize")
        for m in METRICS:
            out[(g, m)] = float((c[m] * w).sum())
    for m in METRICS:
        out[("diff", m)] = out[(group_a, m)] - out[(group_b, m)]
    return out


def raw_group(df: pd.DataFrame, group: str) -> dict:
    sub = df[df["group_id"] == group]
    return summarize(sub["t30_ms"].to_numpy(np.int64), sub["e30"].to_numpy(bool))


def standardized_curve(df: pd.DataFrame, weights: pd.DataFrame, group: str, grid: np.ndarray) -> np.ndarray:
    """S_g,std(t) = sum_s w_s S_g,s(t) on a time grid (days)."""
    w = weights.set_index("stratum_id")["weight"]
    S = np.zeros_like(grid, dtype=float)
    for sid, ws in w.items():
        sub = df[(df["group_id"] == group) & (df["stratum_id"] == sid)]
        km = km_table(sub["t30_ms"].to_numpy(np.int64), sub["e30"].to_numpy(bool))
        S += ws * np.array([survival_at(km, t) for t in grid])
    return S

"""Kaplan–Meier, horizon closure probabilities and exact restricted mean time.

Conventions (SAP §2/§4):
* Durations are exact integers (milliseconds) so ties are exact; outputs are days.
* At a tied time, all requests with T >= t are at risk; events are processed
  before censorings, so censorings at t never shrink the event risk set at t.
* S is right-continuous: S(t) includes events at t. F(h) = 1 - S(h), so an event
  at exactly h counts as closed by h.
* RMST(tau) = integral_0^tau S(u) du by exact step integration (no grid).
* An empty group returns an explicit unavailable result, never S = 1 or 0.
"""
from __future__ import annotations

from dataclasses import dataclass, asdict

import numpy as np
import pandas as pd
from scipy.stats import norm

MS_PER_DAY = 86_400_000


@dataclass
class KMTable:
    time: np.ndarray        # distinct times (days), ascending
    n_at_risk: np.ndarray   # risk set just before each time
    d: np.ndarray           # events at time
    c: np.ndarray           # censorings at time
    S: np.ndarray           # survival just after time (right-continuous)
    gw_sum: np.ndarray      # cumulative Greenwood sum  sum d/(n(n-d))
    n: int

    def to_frame(self) -> pd.DataFrame:
        return pd.DataFrame({"time_days": self.time, "n_at_risk": self.n_at_risk, "events": self.d,
                             "censored": self.c, "survival": self.S})


def km_table(durations, events, unit_per_day: float = MS_PER_DAY) -> KMTable:
    t = np.asarray(durations)
    e = np.asarray(events, dtype=bool)
    if t.shape != e.shape:
        raise ValueError("durations/events shape mismatch")
    if t.size and np.nanmin(t) < 0:
        raise ValueError("negative durations are never clamped; quarantine them upstream")
    if t.size == 0:
        z = np.array([], dtype=float)
        return KMTable(z, z, z, z, z, z, 0)
    uniq, inv = np.unique(t, return_inverse=True)
    d = np.bincount(inv, weights=e.astype(float)).astype(np.int64)
    tot = np.bincount(inv).astype(np.int64)
    c = tot - d
    n_at_risk = np.cumsum(tot[::-1])[::-1]
    with np.errstate(divide="ignore", invalid="ignore"):
        factor = 1.0 - d / n_at_risk
        S = np.cumprod(factor)
        gw_terms = np.where((d > 0) & (n_at_risk > d), d / (n_at_risk * (n_at_risk - d)), 0.0)
        gw_terms = np.where((d > 0) & (n_at_risk == d), np.inf, gw_terms)
    return KMTable(uniq / unit_per_day, n_at_risk, d, c, S, np.cumsum(gw_terms), int(t.size))


def survival_at(km: KMTable, t_days: float) -> float:
    if km.n == 0:
        return float("nan")
    idx = np.searchsorted(km.time, t_days, side="right") - 1
    return 1.0 if idx < 0 else float(km.S[idx])


def rmst(km: KMTable, tau_days: float) -> float:
    """Exact area under the right-continuous KM step function on [0, tau]."""
    if km.n == 0:
        return float("nan")
    knots = km.time[km.time < tau_days]
    s_vals = km.S[km.time < tau_days]
    left = np.concatenate([[0.0], knots])
    right = np.concatenate([knots, [tau_days]])
    level = np.concatenate([[1.0], s_vals])
    widths = np.clip(right - np.maximum(left, 0.0), 0.0, None)
    # A knot at exactly 0 has zero width before it; its level applies from 0.
    return float(np.sum(level * widths))


def median_time(km: KMTable) -> float | None:
    if km.n == 0:
        return None
    hit = np.nonzero(km.S <= 0.5)[0]
    return float(km.time[hit[0]]) if hit.size else None


def greenwood_loglog(km: KMTable, t_days: float, level: float = 0.95) -> tuple[float, float]:
    """Pointwise log-log CI for S(t) (IID reference only). Returns (lower_S, upper_S)."""
    if km.n == 0:
        return float("nan"), float("nan")
    idx = np.searchsorted(km.time, t_days, side="right") - 1
    if idx < 0:
        return 1.0, 1.0
    s = km.S[idx]
    v = km.gw_sum[idx]
    if s <= 0.0 or not np.isfinite(v):
        return 0.0, 0.0 if s <= 0 else float("nan")
    if s >= 1.0:
        return 1.0, 1.0
    z = norm.ppf(0.5 + level / 2)
    se = np.sqrt(v) / abs(np.log(s))
    lo = s ** np.exp(z * se)
    hi = s ** np.exp(-z * se)
    return float(lo), float(hi)


def summarize(durations_ms, events, horizon_days: float = 30.0, h_short: float = 7.0,
              level: float = 0.95) -> dict:
    """Primary metrics for one group. F bounds are [1 - upper S, 1 - lower S]."""
    t = np.asarray(durations_ms, dtype=np.int64)
    e = np.asarray(events, dtype=bool)
    km = km_table(t, e)
    out: dict = {"n": int(t.size), "events_total": int(e.sum()), "censored_total": int((~e).sum())}
    if km.n == 0:
        out.update({"status": "unavailable: empty group"})
        return out
    tau_ms = horizon_days * MS_PER_DAY
    out["events_by_h"] = int(np.sum(e & (t <= tau_ms)))
    out["censored_before_h"] = int(np.sum(~e & (t < tau_ms)))
    for h in (h_short, horizon_days):
        S = survival_at(km, h)
        lo, hi = greenwood_loglog(km, h, level)
        out[f"F{int(h)}"] = 1.0 - S
        out[f"F{int(h)}_greenwood_lo"] = 1.0 - hi
        out[f"F{int(h)}_greenwood_hi"] = 1.0 - lo
        idx = np.searchsorted(km.time, h, side="left")
        out[f"n_at_risk_{int(h)}"] = int(km.n_at_risk[idx]) if idx < km.n_at_risk.size else 0
    out[f"RMST{int(horizon_days)}"] = rmst(km, horizon_days)
    med = median_time(km)
    out["median_days"] = med
    out["median_status"] = "reached" if med is not None else "not reached"
    # Closed-only comparators over the records passed in. Callers with horizon-capped inputs must
    # recompute these from uncapped durations (see study.run_main_study); SAP §7.
    closed = e
    capped = np.minimum(t[closed], tau_ms) / MS_PER_DAY
    out["closed_only_mean_capped_h"] = float(capped.mean()) if capped.size else float("nan")
    out["closed_only_mean_unrestricted"] = float((t[closed] / MS_PER_DAY).mean()) if closed.any() else float("nan")
    out["status"] = "ok"
    return out


def mature_identity_check(durations_ms, events, horizon_days: float = 30.0, h_short: float = 7.0,
                          tol: float = 1e-12) -> dict:
    """KM F(h) = empirical fraction closed by h and RMST = mean capped time when
    no record is censored before the horizon (SAP §3)."""
    t = np.asarray(durations_ms, dtype=np.int64)
    e = np.asarray(events, dtype=bool)
    tau = horizon_days * MS_PER_DAY
    early_censor = int(np.sum(~e & (t < tau)))
    km = km_table(t, e)
    res = {"censored_before_horizon": early_censor, "applicable": early_censor == 0}
    for h in (h_short, horizon_days):
        km_f = 1.0 - survival_at(km, h)
        emp = float(np.mean(e & (t <= h * MS_PER_DAY)))
        res[f"F{int(h)}_km"], res[f"F{int(h)}_empirical"] = km_f, emp
        res[f"F{int(h)}_abs_diff"] = abs(km_f - emp)
    r = rmst(km, horizon_days)
    capped = float(np.mean(np.minimum(t, tau)) / MS_PER_DAY)
    res.update({"RMST_km": r, "mean_capped": capped, "RMST_abs_diff": abs(r - capped)})
    res["identity_holds"] = res["applicable"] and max(res["F7_abs_diff"], res["F30_abs_diff"],
                                                      res["RMST_abs_diff"]) <= tol * max(1.0, horizon_days)
    return res


def curve_frame(durations_ms, events, horizon_days: float = 30.0, level: float = 0.95,
                grid_step_days: float | None = None) -> pd.DataFrame:
    """KM curve through the horizon with pointwise Greenwood bands; optional regular grid."""
    km = km_table(np.asarray(durations_ms, dtype=np.int64), np.asarray(events, dtype=bool))
    if km.n == 0:
        return pd.DataFrame()
    if grid_step_days:
        times = np.round(np.arange(0.0, horizon_days + 1e-9, grid_step_days), 6)
    else:
        times = np.concatenate([[0.0], km.time[km.time <= horizon_days], [horizon_days]])
        times = np.unique(times)
    rows = []
    for t in times:
        s = survival_at(km, t)
        lo, hi = greenwood_loglog(km, t, level)
        idx = np.searchsorted(km.time, t, side="left")
        rows.append({"time_days": float(t), "survival": s, "survival_lo": lo, "survival_hi": hi,
                     "n_at_risk": int(km.n_at_risk[idx]) if idx < km.n_at_risk.size else 0})
    return pd.DataFrame(rows)


def as_dict(km: KMTable) -> dict:
    return asdict(km)

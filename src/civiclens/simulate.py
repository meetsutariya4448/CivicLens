"""T5 — synthetic known-truth diagnostics (explicitly synthetic; never NYC findings).

Scenarios
---------
* ``iid``          — independent weeks, two groups × two strata, mature cohort.
* ``week_shocks``  — shared lognormal week shocks on closure rates (clustered).
* Both: Monte Carlo coverage of the paired week-bootstrap 95% interval for the
  standardized RMST30 difference, and joint coverage of the two-contrast 97.5%
  Bonferroni intervals (target diagnostic range 92–98%; MC SE ≈ 0.7 pp at 1,000 reps).
* ``informative_censoring`` — deliberately broken assumption: slow requests are
  censored early in an immature cohort; KM F30 bias is reported (expected to fail).
* ``missing_event_dates`` — closure timestamps missing for a subset; checks that
  the worst-case bounds always contain the truth.
* ``composition`` — raw contrast reverses sign; standardized recovers the truth.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from civiclens.survival import MS_PER_DAY, km_table, survival_at
from civiclens.uncertainty import multiplicities_iid, percentile_interval, rng_for

W = 53
TAU = 30.0
# cell design: (group, stratum) -> (mean count per week, base exponential mean days)
DESIGN = {("A", "s1"): (60, 2.0), ("A", "s2"): (30, 4.0), ("B", "s1"): (40, 1.5), ("B", "s2"): (50, 3.5)}
CELLS = list(DESIGN)
WEIGHTS = {"s1": 0.5, "s2": 0.5}


def rmst_exp(mean_days: float, tau: float = TAU) -> float:
    lam = 1.0 / mean_days
    return (1 - np.exp(-lam * tau)) / lam


def truth_std_diff(shock_sd: float, rng: np.random.Generator, n_mc: int = 400_000) -> float:
    """E over week shocks of the reference-weighted RMST30 difference (count-weighted within cell)."""
    z = rng.normal(0, shock_sd, n_mc) - shock_sd ** 2 / 2 if shock_sd > 0 else np.zeros(1)
    out = 0.0
    for (g, s), (_, m) in DESIGN.items():
        val = float(np.mean(rmst_exp(m * np.exp(z))))
        out += (1 if g == "A" else -1) * WEIGHTS[s] * val
    return out


def simulate_suff(rng: np.random.Generator, shock_sd: float) -> np.ndarray:
    """(4, W, K): n, e7, e30, sum min(T,30) per week × cell (mature, no censoring before 30)."""
    X = np.zeros((4, W, len(CELLS)))
    shocks = rng.normal(0, shock_sd, W) - shock_sd ** 2 / 2 if shock_sd > 0 else np.zeros(W)
    for k, c in enumerate(CELLS):
        mu, m = DESIGN[c]
        n = rng.poisson(mu, W)
        for w in range(W):
            t = rng.exponential(m * np.exp(shocks[w]), n[w])
            X[0, w, k] = n[w]
            X[1, w, k] = np.sum(t <= 7)
            X[2, w, k] = np.sum(t <= 30)
            X[3, w, k] = np.sum(np.minimum(t, 30))
    return X


def std_diff_from_totals(T: np.ndarray) -> np.ndarray:
    n, _, _, st = T
    rm = st / n
    out = 0.0
    for k, (g, s) in enumerate(CELLS):
        out = out + (1 if g == "A" else -1) * WEIGHTS[s] * rm[..., k]
    return out


def coverage_study(scenario: str, reps: int = 1000, B: int = 500) -> dict:
    shock_sd = 0.0 if scenario == "iid" else 0.35
    rng = rng_for("simulation")
    truth = truth_std_diff(shock_sd, np.random.default_rng(99))
    # second contrast: same data, metric F30-based difference (for joint Bonferroni coverage)
    cover95 = cover_bonf_joint = 0
    widths = []
    for _ in range(reps):
        X = simulate_suff(rng, shock_sd)
        M = multiplicities_iid(rng, W, B)
        T = np.einsum("bw,jwk->jbk", M.astype(float), X)
        if (T[0] == 0).any():
            continue
        d = std_diff_from_totals(T)
        lo, hi = percentile_interval(d, 0.95)
        cover95 += lo <= truth <= hi
        widths.append(hi - lo)
        # contrast 2: group A s1 minus group B s1 RMST (truth known in closed form after shock averaging)
        d2 = T[3, :, 0] / T[0, :, 0] - T[3, :, 2] / T[0, :, 2]
        t2 = truth_cell_diff(shock_sd)
        l1, h1 = percentile_interval(d, 0.975)
        l2, h2 = percentile_interval(d2, 0.975)
        cover_bonf_joint += (l1 <= truth <= h1) and (l2 <= t2 <= h2)
    return {"scenario": scenario, "reps": reps, "draws_per_rep": B, "truth_std_rmst_diff": truth,
            "coverage_95": cover95 / reps, "joint_coverage_two_contrast_bonferroni_975": cover_bonf_joint / reps,
            "mc_se_95": float(np.sqrt(0.95 * 0.05 / reps)), "mean_interval_width": float(np.mean(widths)),
            "diagnostic_range": "0.92-0.98",
            "pass_95": 0.92 <= cover95 / reps <= 0.98}


def truth_cell_diff(shock_sd: float) -> float:
    rng = np.random.default_rng(98)
    z = rng.normal(0, shock_sd, 400_000) - shock_sd ** 2 / 2 if shock_sd > 0 else np.zeros(1)
    return float(np.mean(rmst_exp(DESIGN[("A", "s1")][1] * np.exp(z))) - np.mean(rmst_exp(DESIGN[("B", "s1")][1] * np.exp(z))))


def informative_censoring(reps: int = 200, n: int = 2000) -> dict:
    """Immature cohort; slow closers are preferentially censored. KM F30 should be biased."""
    rng = rng_for("simulation")
    mean_days = 15.0   # slow synthetic process so that F30 is far from 1 and bias is visible
    true_f30 = 1 - np.exp(-30 / mean_days)
    est_ind, est_inf = [], []
    for _ in range(reps):
        t = rng.exponential(mean_days, n)
        # independent censoring: uniform follow-up 5..60 days
        c_ind = rng.uniform(5, 60, n)
        # informative: requests with t > 20 days get short follow-up (2..20 days) with probability 0.6
        c_inf = np.where((t > 20) & (rng.random(n) < 0.6), rng.uniform(2, 20, n), rng.uniform(5, 60, n))
        for c, sink in ((c_ind, est_ind), (c_inf, est_inf)):
            u = np.minimum(t, c)
            e = t <= c
            km = km_table((u * MS_PER_DAY).astype(np.int64), e)
            sink.append(1 - survival_at(km, 30))
    return {"scenario": "informative_censoring", "reps": reps, "true_F30": true_f30,
            "km_F30_mean_independent_censoring": float(np.mean(est_ind)),
            "bias_independent": float(np.mean(est_ind) - true_f30),
            "km_F30_mean_informative_censoring": float(np.mean(est_inf)),
            "bias_informative": float(np.mean(est_inf) - true_f30),
            "interpretation": "KM unbiased under independent censoring; biased upward when slow requests are censored early (assumption A4 failure)."}


def missing_event_dates(reps: int = 500, n: int = 3000, miss_frac: float = 0.02) -> dict:
    """Closure times missing for a random-or-informative subset; bounds must contain the truth."""
    rng = rng_for("simulation")
    contained = 0
    for _ in range(reps):
        t = rng.exponential(3.0, n)
        # informative missingness: slower requests more likely to lose their close date
        p = miss_frac * (1 + 3 * (t > 7))
        miss = rng.random(n) < p
        truth = float(np.mean(t <= 30))
        known = ~miss
        k = miss.sum()
        lower = np.sum((t <= 30) & known) / n
        upper = (np.sum((t <= 30) & known) + k) / n
        contained += lower <= truth <= upper
    return {"scenario": "missing_event_dates", "reps": reps, "bound_containment_rate": contained / reps,
            "pass": contained == reps}


def composition(n: int = 20000) -> dict:
    rng = rng_for("simulation")
    # A slower than B within each stratum by +1 day mean; A concentrated in the fast stratum.
    rows = []
    for g, mix, add in (("A", 0.9, 1.0), ("B", 0.1, 0.0)):
        s = np.where(rng.random(n) < mix, "fast", "slow")
        t = np.minimum(rng.exponential(np.where(s == "fast", 2.0, 12.0) + add), 30)
        rows.append(pd.DataFrame({"g": g, "s": s, "t": t}))
    df = pd.concat(rows)
    raw = df.groupby("g")["t"].mean()
    cell = df.groupby(["g", "s"])["t"].mean()
    std = {g: 0.5 * cell[(g, "fast")] + 0.5 * cell[(g, "slow")] for g in ("A", "B")}
    return {"scenario": "composition", "raw_diff_A_minus_B": float(raw["A"] - raw["B"]),
            "standardized_diff_A_minus_B": float(std["A"] - std["B"]),
            "raw_sign_reversed": bool(raw["A"] - raw["B"] < 0 < std["A"] - std["B"])}


def run_all(reps: int = 1000, B: int = 500) -> pd.DataFrame:
    rows = [coverage_study("iid", reps, B), coverage_study("week_shocks", reps, B),
            informative_censoring(), missing_event_dates(), composition()]
    return pd.DataFrame(rows)

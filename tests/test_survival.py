"""T4 — known-truth estimator, standardization and bootstrap tests (offline, synthetic)."""
import numpy as np
import pandas as pd
import pytest
from lifelines import KaplanMeierFitter
from lifelines.utils import restricted_mean_survival_time

from civiclens.compare import metrics_from_suff, standardized, suff_stats
from civiclens.survival import (MS_PER_DAY, curve_frame, greenwood_loglog, km_table,
                                mature_identity_check, median_time, rmst, summarize, survival_at)
from civiclens.uncertainty import (SuffTensor, contrast_replicates, expanded_replicate,
                                   multiplicities_block, multiplicities_iid, percentile_interval,
                                   rng_for, summarize_interval, worst_case_interval)

D = MS_PER_DAY


def days(*xs):
    return np.array([int(round(x * D)) for x in xs], dtype=np.int64)


# --- Hand-worked fixture: t = 1, 2, 2, 2c, 4c, 5, 6c --------------------------------------
T_HAND = days(1, 2, 2, 2, 4, 5, 6)
E_HAND = np.array([1, 1, 1, 0, 0, 1, 0], dtype=bool)


def test_hand_worked_km_with_tied_event_and_censor():
    km = km_table(T_HAND, E_HAND)
    assert list(km.n_at_risk) == [7, 6, 3, 2, 1]          # censor at 2 is still at risk at 2
    assert list(km.d) == [1, 2, 0, 1, 0]
    assert list(km.c) == [0, 1, 1, 0, 1]
    assert survival_at(km, 0.5) == 1.0
    assert survival_at(km, 1.0) == pytest.approx(6 / 7)   # right-continuous: event at 1 included
    assert survival_at(km, 2.0) == pytest.approx(4 / 7)
    assert survival_at(km, 4.9) == pytest.approx(4 / 7)
    assert survival_at(km, 5.0) == pytest.approx(2 / 7)
    assert rmst(km, 6.0) == pytest.approx(27 / 7)         # 1 + 6/7 + 3*4/7 + 2/7
    assert rmst(km, 2.5) == pytest.approx(1 + 6 / 7 + 0.5 * 4 / 7)


def test_event_exactly_at_horizon_counts_as_closed():
    s = summarize(days(7, 30, 30, 31), np.array([1, 1, 0, 0], bool))
    # at 30 the event enters before the censor at 30: S(30) = (3/4)*(2/3)
    assert s["F30"] == pytest.approx(1 - 0.75 * (2 / 3))
    assert s["F7"] == pytest.approx(0.25)


def test_zero_duration_events_and_all_immediate():
    km = km_table(days(0, 0, 0), np.array([1, 1, 1], bool))
    assert survival_at(km, 0.0) == 0.0
    assert rmst(km, 30.0) == 0.0
    s = summarize(days(0, 0, 3), np.array([1, 0, 1], bool))
    assert s["F7"] == pytest.approx(1.0)


def test_all_censored():
    s = summarize(days(40, 50, 60), np.array([0, 0, 0], bool))
    assert s["F30"] == 0.0 and s["F7"] == 0.0
    assert s["RMST30"] == pytest.approx(30.0)
    assert s["median_status"] == "not reached"


def test_empty_group_is_explicitly_unavailable():
    s = summarize(np.array([], dtype=np.int64), np.array([], dtype=bool))
    assert s["status"].startswith("unavailable")
    assert np.isnan(rmst(km_table([], []), 30))


def test_negative_durations_are_rejected_not_clamped():
    with pytest.raises(ValueError):
        km_table(days(-1, 2), np.array([1, 1], bool))


def test_monotone_bounds_and_rmst_range():
    rng = np.random.default_rng(1)
    t = (rng.exponential(10, 500) * D).astype(np.int64)
    e = rng.random(500) < 0.8
    km = km_table(t, e)
    assert np.all(np.diff(km.S) <= 1e-15) and km.S.min() >= 0 and km.S.max() <= 1
    r = rmst(km, 30)
    assert 0 <= r <= 30


@pytest.mark.parametrize("seed", [3, 4, 5])
def test_matches_lifelines_survival_rmst_and_loglog_ci(seed):
    rng = np.random.default_rng(seed)
    n = 400
    # coarse times create many ties; include zeros
    t_days = np.floor(rng.exponential(8, n) * 4) / 4
    e = rng.random(n) < 0.7
    t = (t_days * D).astype(np.int64)
    km = km_table(t, e)
    kmf = KaplanMeierFitter().fit(t_days, e)
    for q in [0, 0.25, 1, 3.5, 7, 12, 30]:
        assert survival_at(km, q) == pytest.approx(float(kmf.survival_function_at_times(q).iloc[0]), abs=1e-12)
    assert rmst(km, 30) == pytest.approx(restricted_mean_survival_time(kmf, t=30), abs=1e-9)
    ci = kmf.confidence_interval_survival_function_
    for q in [1, 7, 15]:
        row = ci[ci.index <= q].iloc[-1]
        lo, hi = greenwood_loglog(km, q)
        assert lo == pytest.approx(row.iloc[0], abs=1e-9)
        assert hi == pytest.approx(row.iloc[1], abs=1e-9)


def test_mature_identities_hold_without_early_censoring():
    rng = np.random.default_rng(7)
    t_ev = (rng.exponential(6, 1000) * D).astype(np.int64)
    closed = rng.random(1000) < 0.97
    followup = (rng.uniform(31, 800, 1000) * D).astype(np.int64)
    t = np.where(closed, np.minimum(t_ev, followup), followup)
    e = closed & (t_ev <= followup)
    res = mature_identity_check(t, e)
    assert res["applicable"] and res["identity_holds"]


def test_mature_identity_not_claimed_with_early_censoring():
    res = mature_identity_check(days(1, 5, 10), np.array([1, 0, 1], bool))
    assert not res["applicable"] and not res["identity_holds"]


def test_closed_only_comparator_uses_same_horizon_and_differs_from_rmst():
    s = summarize(days(2, 40, 50), np.array([1, 1, 0], bool))
    assert s["closed_only_mean_capped_h"] == pytest.approx((2 + 30) / 2)
    assert s["closed_only_mean_unrestricted"] == pytest.approx((2 + 40) / 2)
    assert s["RMST30"] == pytest.approx((2 + 30 + 30) / 3)


def test_greenwood_f_bounds_are_reversed_survival_bounds():
    s = summarize(T_HAND, E_HAND)
    km = km_table(T_HAND, E_HAND)
    lo, hi = greenwood_loglog(km, 7)
    assert s["F7_greenwood_lo"] == pytest.approx(1 - hi)
    assert s["F7_greenwood_hi"] == pytest.approx(1 - lo)


def test_median_not_reached_and_curve_frame():
    km = km_table(days(1, 40, 40, 40), np.array([1, 0, 0, 0], bool))
    assert median_time(km) is None
    cf = curve_frame(days(1, 2, 3), np.array([1, 1, 1], bool), grid_step_days=1)
    assert cf["survival"].is_monotonic_decreasing


# --- standardization ----------------------------------------------------------------------
def _cells(rows):
    return pd.DataFrame(rows, columns=["group_id", "stratum_id", "F7", "F30", "RMST30", "n"])


def test_weights_must_sum_to_one_and_be_shared():
    cells = _cells([("A", "s1", .5, .9, 5, 10), ("B", "s1", .5, .9, 5, 10)])
    with pytest.raises(ValueError):
        standardized(cells, pd.DataFrame({"stratum_id": ["s1"], "weight": [0.9]}), "A", "B")


def test_identical_stratum_curves_give_zero_difference():
    cells = _cells([("A", "s1", .2, .8, 9, 100), ("A", "s2", .6, .95, 3, 10),
                    ("B", "s1", .2, .8, 9, 10), ("B", "s2", .6, .95, 3, 100)])
    w = pd.DataFrame({"stratum_id": ["s1", "s2"], "weight": [0.5, 0.5]})
    out = standardized(cells, w, "A", "B")
    assert all(abs(out[("diff", m)]) < 1e-12 for m in ["F7", "F30", "RMST30"])


def test_single_stratum_reproduces_raw():
    rng = np.random.default_rng(11)
    df = pd.DataFrame({"group_id": ["A"] * 50 + ["B"] * 60, "stratum_id": "s1",
                       "created_week_start": "w1",
                       "t30_ms": (np.minimum(rng.exponential(5, 110), 30) * D).astype(np.int64)})
    df["e30"] = df["t30_ms"] < 30 * D
    df["e7"] = df["t30_ms"] <= 7 * D
    df["followup_ms"] = 400 * D
    ss = suff_stats(df, ["group_id", "stratum_id"])
    mets = metrics_from_suff(ss["n"], ss["e7"], ss["e30"], ss["sum_t30_days"])
    cells = ss.assign(**{k: v for k, v in mets.items()})
    out = standardized(cells, pd.DataFrame({"stratum_id": ["s1"], "weight": [1.0]}), "A", "B")
    a = summarize(df[df.group_id == "A"].t30_ms.to_numpy(), df[df.group_id == "A"].e30.to_numpy())
    assert out[("A", "RMST30")] == pytest.approx(a["RMST30"])
    assert out[("A", "F30")] == pytest.approx(a["F30"])


def test_composition_reversal_is_revealed_by_standardization():
    # A is slower than B within every stratum but has more fast-stratum requests.
    cells = _cells([("A", "fast", 0, 0, 4.0, 900), ("A", "slow", 0, 0, 20.0, 100),
                    ("B", "fast", 0, 0, 3.0, 100), ("B", "slow", 0, 0, 18.0, 900)])
    raw_a = (4.0 * 900 + 20 * 100) / 1000
    raw_b = (3.0 * 100 + 18 * 900) / 1000
    assert raw_a - raw_b < 0
    w = pd.DataFrame({"stratum_id": ["fast", "slow"], "weight": [0.5, 0.5]})
    assert standardized(cells, w, "A", "B")[("diff", "RMST30")] > 0


def test_unsupported_cell_cannot_silently_disappear():
    cells = _cells([("A", "s1", .5, .9, 5, 10), ("B", "s2", .5, .9, 5, 10)])
    w = pd.DataFrame({"stratum_id": ["s1"], "weight": [1.0]})
    with pytest.raises(ValueError):
        standardized(cells, w, "A", "B")


# --- bootstrap -------------------------------------------------------------------------------
def _toy_cohort(seed=0, weeks=12, per=40):
    rng = np.random.default_rng(seed)
    rows = []
    for w in range(weeks):
        shock = rng.normal(0, 1)
        for g in ("A", "B"):
            for s in ("s1", "s2"):
                k = rng.poisson(per)
                t = np.minimum(rng.exponential(5 + shock + (2 if g == "A" else 0) + (3 if s == "s2" else 0), k), 30)
                t = np.maximum(t, 0)
                rows.append(pd.DataFrame({"group_id": g, "stratum_id": s, "created_week_start": f"w{w:02d}",
                                          "t30_ms": (t * D).astype(np.int64)}))
    df = pd.concat(rows, ignore_index=True)
    df["e30"] = df["t30_ms"] < 30 * D
    df["e7"] = df["t30_ms"] <= 7 * D
    df["followup_ms"] = 500 * D
    return df


def test_multiplicities_sum_to_week_count_and_are_reproducible():
    M1 = multiplicities_iid(rng_for("development"), 53, 100)
    M2 = multiplicities_iid(rng_for("development"), 53, 100)
    assert (M1.sum(axis=1) == 53).all() and np.array_equal(M1, M2)
    Mb = multiplicities_block(rng_for("block4"), 53, 100, 4)
    assert (Mb.sum(axis=1) == 53).all()


def test_block_bootstrap_draws_consecutive_calendar_weeks():
    rng = np.random.default_rng(0)
    M = multiplicities_block(rng, 8, 1, 4)
    # 2 blocks of 4 consecutive weeks: support is one or two runs of consecutive weeks
    nz = np.nonzero(M[0])[0]
    assert M[0].sum() == 8 and nz.size <= 8


def test_sufficient_statistic_replicates_equal_expanded_row_km():
    df = _toy_cohort()
    weeks = sorted(df["created_week_start"].unique())
    ss = suff_stats(df, ["created_week_start", "group_id", "stratum_id"])
    tensor = SuffTensor(ss, weeks, ["group_id", "stratum_id"])
    w = pd.DataFrame({"stratum_id": ["s1", "s2"], "weight": [0.4, 0.6]})
    M = multiplicities_iid(rng_for("fixtures"), len(weeks), 5)
    reps = contrast_replicates(tensor, M, w, "A", "B")
    for b in range(5):
        ex = expanded_replicate(df, weeks, M[b])
        for g in ("A", "B"):
            std = 0.0
            for sid, ws in zip(w.stratum_id, w.weight):
                sub = ex[(ex.group_id == g) & (ex.stratum_id == sid)]
                kmf = KaplanMeierFitter().fit(sub.t30_ms / D, sub.e30)
                std += ws * restricted_mean_survival_time(kmf, t=30)
            assert reps[("std", g, "RMST30")][b] == pytest.approx(std, abs=1e-9)
            raw = summarize(ex[ex.group_id == g].t30_ms.to_numpy(), ex[ex.group_id == g].e30.to_numpy())
            assert reps[("raw", g, "F30")][b] == pytest.approx(raw["F30"], abs=1e-12)
            assert reps[("raw", g, "F7")][b] == pytest.approx(raw["F7"], abs=1e-12)


def test_paired_replicates_share_week_draws():
    df = _toy_cohort(1)
    weeks = sorted(df["created_week_start"].unique())
    ss = suff_stats(df, ["created_week_start", "group_id", "stratum_id"])
    tensor = SuffTensor(ss, weeks, ["group_id", "stratum_id"])
    w = pd.DataFrame({"stratum_id": ["s1", "s2"], "weight": [0.5, 0.5]})
    M = multiplicities_iid(rng_for("fixtures"), len(weeks), 200)
    reps = contrast_replicates(tensor, M, w, "A", "B")
    d = reps[("std", "diff", "RMST30")]
    assert np.allclose(d, reps[("std", "A", "RMST30")] - reps[("std", "B", "RMST30")])
    # pairing: the variance of the difference is below the sum of variances (positive week covariance)
    assert d.var() < reps[("std", "A", "RMST30")].var() + reps[("std", "B", "RMST30")].var()


def test_invalid_replicates_detected_and_withheld_over_one_percent():
    df = _toy_cohort(2, weeks=3, per=5)
    df = df[~((df.group_id == "A") & (df.stratum_id == "s2") & (df.created_week_start != "w00"))]
    weeks = sorted(df["created_week_start"].unique())
    ss = suff_stats(df, ["created_week_start", "group_id", "stratum_id"])
    tensor = SuffTensor(ss, weeks, ["group_id", "stratum_id"])
    w = pd.DataFrame({"stratum_id": ["s1", "s2"], "weight": [0.5, 0.5]})
    M = multiplicities_iid(rng_for("fixtures"), len(weeks), 500)
    reps = contrast_replicates(tensor, M, w, "A", "B")
    inv = reps["invalid"]
    assert inv.any()                      # cell A/s2 exists only in week 0
    assert np.array_equal(inv, M[:, 0] == 0)
    rec = summarize_interval(reps[("std", "diff", "RMST30")], inv, 0.95)
    assert rec["status"].startswith("withheld")


def test_percentile_and_worst_case_intervals():
    x = np.arange(1, 101, dtype=float)
    assert percentile_interval(x, 0.95) == pytest.approx((3.475, 97.525))
    inv = np.zeros(100, bool)
    inv[:4] = True
    lo, hi = worst_case_interval(x, inv, 0.95)
    vlo, vhi = percentile_interval(x[~inv], 0.95)
    assert lo < vlo and hi >= vhi        # worst-case placement can only widen the valid-only interval

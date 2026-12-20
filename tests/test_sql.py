"""T3 — SQL grain, cardinality and analytical correctness (real sql/*.sql on synthetic fixtures)."""
import numpy as np
import pandas as pd
import pytest

from civiclens.cohorts import OUTCOME_BLIND_FILES, run_chain
from civiclens.geography import validate_census, borough_map_df
from civiclens.survival import km_table

from test_data import spec_for


@pytest.fixture
def full(fixture_project):
    return run_chain(spec_for(fixture_project["snapshot_id"]), OUTCOME_BLIND_FILES + ["07_risk_sets.sql",
                                                                                       "08_rates.sql", "09_reconcile.sql"])


def test_every_table_is_unique_on_its_declared_key(full):
    keys = {"requests_snapshot": "unique_key", "request_quality": "unique_key", "analysis_requests": "unique_key",
            "quality_reasons": "unique_key, reason_code", "conflict_groups": "unique_key",
            "structural_rejects": "page_id, row_ordinal", "occ": "page_id, row_ordinal",
            "cohort_counts": "created_week_start, created_quarter, borough, channel, descriptor",
            "weekly_volume": "week_start", "borough_rates": "geoid, channel",
            "survival_step_counts": "axis, group_id, stratum_id, time_ms", "label_domains": "field, label",
            "qa_rollup": "rule_id, scope_id", "partition_recon": "partition_id",
            "group_stratum_support": "comparison_id, group_id, stratum_id", "cell_support": "comparison_id, stratum_id"}
    for t, k in keys.items():
        assert full.scalar(f"SELECT count(*) - count(DISTINCT ({k})) FROM {t}") == 0, t


def test_reason_ledger_does_not_multiply_request_rows(full):
    multi = full.scalar("SELECT count(*) FROM (SELECT unique_key FROM quality_reasons GROUP BY 1 HAVING count(*) > 1)")
    assert multi >= 1                                         # at least one request has several reasons
    assert full.scalar("SELECT count(*) FROM request_quality") == full.scalar("SELECT count(*) FROM requests_snapshot")
    assert full.scalar("SELECT count(*) FROM quality_reasons") > full.scalar(
        "SELECT count(*) FROM request_quality WHERE n_reasons > 0")


def test_duplicate_census_row_is_detected_before_rates(fixture_project):
    from civiclens.cohorts import make_runner
    r = make_runner(spec_for(fixture_project["snapshot_id"]))
    for f in ["01_quality.sql", "02_canonicalize.sql", "03_cohorts.sql"]:
        r.run_file(f)
    r.con.execute("INSERT INTO census_county SELECT * FROM census_county WHERE geoid = '36005'")
    r.run_file("05_geography.sql")
    g = r.df("SELECT * FROM geo_dim_checks").set_index("check_id")
    assert not g.loc["census_vintage_geoid_unique", "pass"]
    q = r.df("SELECT * FROM geo_join_qa").set_index("check_id")["value"]
    assert q["rows_post"] > q["rows_pre"]                     # the multiplication is visible, not hidden
    with pytest.raises(ValueError):
        df = r.df("SELECT * FROM census_county")
        validate_census(df, borough_map_df())


def test_geography_join_conserves_numerator_and_keeps_unknown(full):
    q = full.df("SELECT * FROM geo_join_qa").set_index("check_id")["value"]
    assert q["rows_pre"] == q["rows_post"] and q["numerator_pre"] == q["numerator_post"]
    assert q["unmatched_requests"] == 2                      # 'Unspecified' borough stays visible
    assert full.df("SELECT * FROM geo_dim_checks")["pass"].all()


def test_rates_channels_sum_to_all_and_population_is_not_summed(full):
    assert full.df("SELECT * FROM rate_checks")["violations"].sum() == 0
    br = full.df("SELECT * FROM borough_rates")
    for b, sub in br.groupby("borough"):
        assert sub.loc[sub.channel != "ALL", "n_requests"].sum() == sub.loc[sub.channel == "ALL", "n_requests"].iloc[0]
        assert sub["population"].nunique() == 1
    assert (br["moe_sensitivity_status"].str.startswith("withheld")).all()   # all fixture MOEs use the controlled-estimate sentinel


def test_calendar_spine_distinguishes_missing_from_zero(full):
    w = full.df("SELECT * FROM weekly_volume")
    assert len(w) == 53                                       # every Monday-start week of 2024
    assert w.loc[~w.coverage_confirmed, "n_candidates"].isna().all()   # unacquired weeks are missing, not 0
    assert (w.loc[w.coverage_confirmed, "n_candidates"] >= 0).all()


def test_risk_sets_match_python_km_and_checks_pass(full):
    assert full.df("SELECT * FROM risk_set_checks")["violations"].sum() == 0
    s = full.df("SELECT * FROM survival_step_counts WHERE axis = 'ALL' ORDER BY time_ms")
    a = full.df("SELECT t30_ms, e30 FROM analysis_requests")
    km = km_table(a.t30_ms.to_numpy(np.int64), a.e30.to_numpy(bool))
    assert list(s.n_at_risk) == list(km.n_at_risk) and list(s.n_events) == list(km.d)


def test_unsupported_cells_withhold_standardization(full):
    st = full.df("SELECT * FROM comparison_status")
    assert set(st["status"]) <= {"withhold"}
    assert full.scalar("SELECT count(*) FROM reference_weights") == 0
    cs = full.df("SELECT * FROM cell_support")
    assert (~cs["supported"]).all() and cs["support_reason"].notna().all()


def test_reference_weights_sum_to_one_on_real_data():
    from civiclens.config import TABLES
    p = TABLES / "reference_weights.csv"
    if not p.exists():
        pytest.skip("real aggregates not built")
    w = pd.read_csv(p)
    for cid, sub in w.groupby("comparison_id"):
        assert abs(sub["weight"].sum() - 1) < 1e-12 and (sub["weight"] > 0).all()
        assert (sub["n_a"] >= 50).all() and (sub["n_b"] >= 50).all()
    cs = pd.read_csv(TABLES / "cell_support.csv")
    sup = cs[cs.supported]
    assert (sup.weeks_a >= 8).all() and (sup.weeks_b >= 8).all() and (sup.min_followup_days >= 30).all()

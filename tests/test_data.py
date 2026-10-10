"""T1/T2 — data/time contract, routing, idempotency and privacy tests (synthetic fixtures)."""
import gzip
import json
from pathlib import Path

import pandas as pd
import pytest

from civiclens.cohorts import CohortSpec, OUTCOME_BLIND_FILES, run_chain, make_runner
from civiclens.time import dst_transition_rows, localize_ny

CUT_LOCAL, CUT_MS = "2026-10-09T00:00:00", 1791518400000


def spec_for(snap):
    return CohortSpec("test_analysis", snap, "2024-01-01T00:00:00", "2025-01-01T00:00:00", CUT_LOCAL, CUT_MS)


@pytest.fixture
def chain(fixture_project):
    r = run_chain(spec_for(fixture_project["snapshot_id"]), OUTCOME_BLIND_FILES + ["07_risk_sets.sql",
                                                                                     "08_rates.sql", "09_reconcile.sql"])
    return r


# ---- time --------------------------------------------------------------------------------
@pytest.mark.parametrize("raw,status", [
    ("2024-03-10T01:59:59.000", "ok"), ("2024-03-10T02:00:00.000", "nonexistent"),
    ("2024-03-10T02:59:59.999", "nonexistent"), ("2024-03-10T03:00:00.000", "ok"),
    ("2024-11-03T00:59:59.000", "ok"), ("2024-11-03T01:00:00.000", "ambiguous"),
    ("2024-11-03T01:59:59.000", "ambiguous"), ("2024-11-03T02:00:00.000", "ok"),
    ("2024-02-29T12:00:00.000", "ok"), ("2024-02-30T12:00:00.000", "unparseable"),
    ("2024-01-01T00:00:00Z", "unparseable"), ("2024-01-01", "unparseable"), (None, "missing")])
def test_localize_ny_status(raw, status):
    assert localize_ny(raw)[1] == status


def test_ny_vs_utc_date_boundary():
    # 23:30 NY on Dec 31 is already Jan 1 in UTC; grouping must use the NY calendar date.
    epoch, st = localize_ny("2024-12-31T23:30:00.000")
    assert st == "ok"
    import datetime as dt
    assert dt.datetime.fromtimestamp(epoch, dt.timezone.utc).date() == dt.date(2025, 1, 1)


def test_dst_dimension_matches_tzdata_for_all_years():
    for r in dst_transition_rows(2019, 2027):
        assert localize_ny(r["dst_start_local"].replace(" ", "T"))[1] == "nonexistent"
        end = pd.Timestamp(r["dst_end_local"]) - pd.Timedelta(minutes=30)
        assert localize_ny(end.strftime("%Y-%m-%dT%H:%M:%S"))[1] == "ambiguous"


def test_sql_time_normalization_equals_zoneinfo(chain):
    df = chain.df("SELECT created_date_raw, created_tz_status, created_utc_ms, closed_date_raw, closed_tz_status, "
                  "closed_utc_ms FROM requests_snapshot")
    for _, r in df.iterrows():
        e, st = localize_ny(r.created_date_raw)
        assert st == r.created_tz_status
        assert (e is None and pd.isna(r.created_utc_ms)) or int(e * 1000) == r.created_utc_ms
        if r.closed_date_raw is not None:
            e2, st2 = localize_ny(r.closed_date_raw)
            assert st2 == r.closed_tz_status
            assert (e2 is None and pd.isna(r.closed_utc_ms)) or int(e2 * 1000) == r.closed_utc_ms


# ---- routing / identity ------------------------------------------------------------------
def test_occurrence_and_unique_key_identities(chain):
    rc = chain.df("SELECT * FROM reconciliation_checks")
    assert rc["pass"].all(), rc[~rc["pass"]]
    n = {t: chain.scalar(f"SELECT count(*) FROM {t}") for t in
         ["occ", "structural_rejects", "conflict_occurrences", "conflict_groups", "identical_redundant", "requests_snapshot"]}
    assert n == {"occ": 23, "structural_rejects": 3, "conflict_occurrences": 2, "conflict_groups": 1,
                 "identical_redundant": 1, "requests_snapshot": 17}


def test_structural_reject_reasons(chain):
    got = dict(chain.con.execute("SELECT structural_reject_reason, count(*) FROM structural_rejects GROUP BY 1").fetchall())
    assert got == {"missing_key": 1, "created_unparseable": 1, "unexpected_fields": 1}


def test_conflicting_id_is_quarantined_not_resolved(chain):
    assert chain.scalar("SELECT count(*) FROM requests_snapshot WHERE unique_key = '00000009'") == 0
    assert chain.scalar("SELECT n_payloads FROM conflict_groups WHERE unique_key = '00000009'") == 2


def test_dispositions_and_reasons(chain):
    q = chain.df("SELECT unique_key, disposition, primary_reason FROM request_quality WHERE in_scope").set_index("unique_key")
    expect = {"00000002": "created_dst_nonexistent", "00000003": "close_before_create",
              "00000004": "closed_missing_close", "00000005": "status_date_conflict", "00000007": "unknown_status",
              "00000020": "created_dst_ambiguous", "00000021": "closed_dst_ambiguous",
              "00000026": "created_dst_ambiguous"}
    for k, reason in expect.items():
        assert q.loc[k, "disposition"] == "quarantine_duration" and q.loc[k, "primary_reason"] == reason
    ready = set(q[q.disposition == "ready"].index)
    assert ready == {"00000001", "00000006", "00000008", "00000011", "00000013", "00000022", "00000023", "00000024"}
    assert "00000025" not in q.index           # other agency is out of scope


def test_missing_borough_keeps_overall_duration_eligibility(chain):
    q = chain.df("SELECT * FROM request_quality WHERE unique_key = '00000011'").iloc[0]
    assert q.disposition == "ready" and not q.eligible_geography


def test_closed_missing_close_is_not_censored(chain):
    assert chain.scalar("SELECT count(*) FROM analysis_requests WHERE unique_key = '00000004'") == 0


def test_durations_ties_boundaries_and_censoring(chain):
    a = chain.df("SELECT * FROM analysis_requests").set_index("unique_key")
    assert a.loc["00000001", "u_ms"] == 2 * 3600_000 + 1000          # UTC elapsed across the DST gap
    assert a.loc["00000013", "u_ms"] == 0 and a.loc["00000013", "event"]
    assert a.loc["00000022", "u_ms"] == 30 * 86400_000 and a.loc["00000022", "e30"]   # exactly 30 days closed by 30
    assert a.loc["00000023", "u_ms"] == 2000                          # leap-day boundary
    assert not a.loc["00000024", "event"] and a.loc["00000024", "observation_type"] == "censored_closed_after_cutoff"
    assert a.loc["00000024", "u_ms"] == a.loc["00000024", "followup_ms"]
    assert not a.loc["00000006", "event"] and a.loc["00000006", "observation_type"] == "censored_open"
    assert (a["u_ms"] >= 0).all()


def test_reprocessing_is_idempotent_and_page_order_independent(fixture_project, tmp_path):
    from conftest import FIXTURE_ROWS, write_snapshot
    import civiclens.quality as q
    r1 = run_chain(spec_for(fixture_project["snapshot_id"]), ["01_quality.sql", "02_canonicalize.sql", "03_cohorts.sql"])
    r2 = run_chain(spec_for(fixture_project["snapshot_id"]), ["01_quality.sql", "02_canonicalize.sql", "03_cohorts.sql"])
    cols = "unique_key, payload_hash, created_utc_ms, closed_utc_ms, created_tz_status, closed_tz_status"
    a = r1.df(f"SELECT {cols} FROM requests_snapshot ORDER BY unique_key")
    pd.testing.assert_frame_equal(a, r2.df(f"SELECT {cols} FROM requests_snapshot ORDER BY unique_key"))
    rev = {k: list(reversed(v)) for k, v in FIXTURE_ROWS.items()}
    snap2 = "fixture_reversed_20240101T000000Z"
    write_snapshot(fixture_project["root"], snap2, rev)
    r3 = run_chain(spec_for(snap2), ["01_quality.sql", "02_canonicalize.sql", "03_cohorts.sql"])
    pd.testing.assert_frame_equal(a, r3.df(f"SELECT {cols} FROM requests_snapshot ORDER BY unique_key"))
    for t in ("analysis_requests",):
        x = r1.df(f"SELECT * EXCLUDE (analysis_id) FROM {t} ORDER BY unique_key")
        y = r3.df(f"SELECT * EXCLUDE (analysis_id) FROM {t} ORDER BY unique_key")
        pd.testing.assert_frame_equal(x, y)


def test_different_ids_with_identical_fields_stay_separate(fixture_project):
    from conftest import rec, write_snapshot
    snap = "fixture_twins_20240101T000000Z"
    write_snapshot(fixture_project["root"], snap, {"2024-01-05": [
        rec("10000001", "2024-01-05T10:00:00.000", "2024-01-05T11:00:00.000"),
        rec("10000002", "2024-01-05T10:00:00.000", "2024-01-05T11:00:00.000")]})
    r = run_chain(spec_for(snap), ["01_quality.sql", "02_canonicalize.sql"])
    assert r.scalar("SELECT count(*) FROM requests_snapshot") == 2


def test_tampered_page_fails_manifest_hash(fixture_project):
    import civiclens.quality as q
    snap = fixture_project["snapshot_id"]
    fp = fixture_project["root"] / "data" / "raw" / snap / "2024-03-10" / "page_0000.json.gz"
    data = json.loads(gzip.decompress(fp.read_bytes()))
    data[0]["status"] = "Open"
    fp.write_bytes(gzip.compress(json.dumps(data).encode()))
    with pytest.raises(Exception, match="hash mismatch"):
        q.build_source_pages(snap, force=True)


# ---- privacy (real outputs; integration) ---------------------------------------------------
@pytest.mark.integration
def test_public_outputs_contain_no_request_keys_or_forbidden_fields():
    from civiclens.config import DATA_PROCESSED, PRIVATE, PROJECT_ROOT, TABLES
    from civiclens.reporting import privacy_scan
    snaps = sorted(p.name for p in (PRIVATE / "manifests").iterdir() if p.name.startswith("heat2024_")) \
        if (PRIVATE / "manifests").exists() else []
    if not snaps:
        pytest.skip("frozen private data not present")
    keys = set(pd.read_parquet(DATA_PROCESSED / snaps[-1] / "source_pages", columns=["unique_key"])["unique_key"])
    files = sorted(TABLES.glob("*.csv")) + sorted((PROJECT_ROOT / "dashboard" / "data").glob("*.csv"))
    files += sorted((PROJECT_ROOT / "reports").glob("*.md"))
    import re
    for f in files:
        tokens = set(re.findall(r"\b\d{8}\b", f.read_text(errors="ignore")))
        assert not (tokens & keys), f"request key found in {f.name}"
    assert privacy_scan([f for f in files if f.suffix == ".csv"])["pass"]

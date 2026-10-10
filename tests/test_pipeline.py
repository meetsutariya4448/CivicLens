"""T1 acquisition/provenance with a fake HTTP session, T5 simulation and end-to-end integration checks."""
import json

import numpy as np
import pandas as pd
import pytest
import requests

from civiclens.acquire import Acquirer, SodaClient, compute_cutoff, redact


class FakeResp:
    def __init__(self, status=200, body=b"[]", headers=None):
        self.status_code, self.content, self.headers = status, body, headers or {}
        self.text = body.decode(errors="ignore")


class FakeSession:
    """Routes SoQL calls: metadata, count(*) and ordered data pages; can inject failures."""

    def __init__(self, rows, revisions=None, fail_plan=None, dup_boundary=False):
        self.rows, self.revisions = rows, list(revisions or [100])
        self.fail_plan = list(fail_plan or [])
        self.dup_boundary = dup_boundary
        self.headers, self.calls = {}, []

    def get(self, url, timeout):
        self.calls.append(url)
        if self.fail_plan:
            f = self.fail_plan.pop(0)
            if f == "timeout":
                raise requests.Timeout()
            if f is not None:
                return FakeResp(f, b"err", {"Retry-After": "0"})
        if "api/views" in url:
            rev = self.revisions.pop(0) if len(self.revisions) > 1 else self.revisions[0]
            return FakeResp(200, json.dumps({"rowsUpdatedAt": rev, "columns": []}).encode())
        if "count" in url:
            return FakeResp(200, json.dumps([{"n": str(len(self.rows))}]).encode())
        from urllib.parse import parse_qs, urlparse
        q = parse_qs(urlparse(url).query)
        off, lim = int(q["$offset"][0]), int(q["$limit"][0])
        if self.dup_boundary and off > 0:
            off -= 1                                  # simulate a record shifting across a page boundary
        return FakeResp(200, json.dumps(self.rows[off:off + lim]).encode())


def cfg(page_size=2):
    from civiclens.config import load_config
    c = json.loads(json.dumps(load_config()))
    c["acquisition"].update({"page_size": page_size, "max_retries": 3, "backoff_base_seconds": 0,
                             "max_backoff_seconds": 0, "unstable_partition_retries": 1})
    return c


ROWS = [{"unique_key": f"{i:08d}", "created_date": f"2024-01-01T00:00:0{i}.000"} for i in range(5)]


def acq(tmp_path, session, c=None):
    c = c or cfg()
    cl = SodaClient(c, session=session)
    cl.sleep = lambda s: None
    return Acquirer("t_snap", "main", c, client=cl, raw_root=tmp_path / "raw", manifest_root=tmp_path / "man")


def test_paginated_partition_is_stable_and_hashed(tmp_path):
    a = acq(tmp_path, FakeSession(ROWS))
    p = a.acquire_partition("2024-01-01", "x")
    assert p["status"] == "stable" and p["rows"] == 5 and len(p["pages"]) == 3
    assert all(len(pg["raw_sha256"]) == 64 for pg in p["pages"])


def test_retry_after_429_and_5xx_then_success(tmp_path):
    s = FakeSession(ROWS, fail_plan=[429, 503, "timeout"])
    a = acq(tmp_path, s)
    p = a.acquire_partition("2024-01-01", "x")
    assert p["status"] == "stable" and p["rows"] == 5


def test_retries_exhausted_raise(tmp_path):
    from civiclens.acquire import AcquisitionError
    a = acq(tmp_path, FakeSession(ROWS, fail_plan=[500] * 10))
    with pytest.raises(AcquisitionError):
        a.acquire_partition("2024-01-01", "x")


def test_revision_change_marks_partition_unstable_and_saves_nothing(tmp_path):
    a = acq(tmp_path, FakeSession(ROWS, revisions=[1, 2, 3, 4, 5, 6]))
    p = a.acquire_partition("2024-01-01", "x")
    assert p["status"] == "unstable" and p["pages"] == []
    assert not (tmp_path / "raw" / "t_snap" / "2024-01-01").exists()


def test_repeated_record_across_pages_is_detected(tmp_path):
    a = acq(tmp_path, FakeSession(ROWS, dup_boundary=True))
    p = a.acquire_partition("2024-01-01", "x")
    assert p["status"] == "unstable"
    assert not p["attempts"][0]["page_boundary_ok"]


def test_empty_partition_is_stable_with_zero_rows(tmp_path):
    a = acq(tmp_path, FakeSession([]))
    p = a.acquire_partition("2024-04-11", "x")
    assert p["status"] == "stable" and p["rows"] == 0 and len(p["pages"]) == 1


def test_tokens_are_redacted_and_app_token_is_a_header(monkeypatch):
    assert "SECRET" not in redact("https://x/y?key=SECRET&a=1")
    assert "SECRET" not in redact("https://x/y?$$app_token=SECRET")
    monkeypatch.setenv("NYC_APP_TOKEN", "TOK")
    s = FakeSession(ROWS)
    SodaClient(cfg(), session=s)
    assert s.headers.get("X-App-Token") == "TOK"


def test_cutoff_rule_uses_earlier_midnight_and_fallback():
    from datetime import datetime, timezone
    c = compute_cutoff(datetime(2026, 10, 10, 16, 36, tzinfo=timezone.utc), 1791596297)
    assert c["cutoff_ny_local"] == "2026-10-09T00:00:00"
    f = compute_cutoff(datetime(2026, 10, 10, 16, 36, tzinfo=timezone.utc), None)
    assert f["cutoff_ny_local"] == "2026-10-10T00:00:00" and f["rule_applied"].startswith("fallback")


# ---- T5 simulation -----------------------------------------------------------------------
def test_simulation_small_run_is_deterministic_and_bounds_hold():
    from civiclens import simulate
    a = simulate.missing_event_dates(reps=50)
    b = simulate.missing_event_dates(reps=50)
    assert a == b and a["pass"]
    assert simulate.composition(4000)["raw_sign_reversed"]


@pytest.mark.integration
def test_recorded_simulation_diagnostics_within_predeclared_range():
    from civiclens.config import TABLES
    p = TABLES / "simulation_diagnostics.csv"
    if not p.exists():
        pytest.skip("simulation not run")
    d = pd.read_csv(p).set_index("scenario")
    for sc in ("iid", "week_shocks"):
        assert 0.92 <= d.loc[sc, "coverage_95"] <= 0.98
    assert d.loc["informative_censoring", "bias_informative"] > 10 * abs(d.loc["informative_censoring", "bias_independent"])


# ---- integration: frozen inputs and recorded results ---------------------------------------
@pytest.mark.integration
def test_frozen_main_snapshot_hashes_verify():
    from civiclens.config import PRIVATE, DATA_RAW
    from civiclens.acquire import load_pages
    snaps = sorted(p.name for p in (PRIVATE / "manifests").iterdir() if p.name.startswith("heat2024_")) \
        if (PRIVATE / "manifests").exists() else []
    if not snaps:
        pytest.skip("frozen private data not present")
    man = json.loads((PRIVATE / "manifests" / snaps[-1] / "manifest.json").read_text())
    n = sum(1 for _ in load_pages(DATA_RAW / snaps[-1], man, verify=True))
    assert n == man["rows_acquired"] == 264750


@pytest.mark.integration
def test_recorded_results_reconcile_with_tables():
    from civiclens.config import PRIVATE, TABLES
    p = PRIVATE / "results_main.json"
    if not p.exists():
        pytest.skip("study not run")
    r = json.loads(p.read_text())
    assert r["pipeline_checks"]["reconciliation_failed"] == [] and r["sql_python_risk_parity"]["pass"]
    assert r["mature_identity_all_hold"]
    for v in r["validations"].values():
        assert v["cell_suff_vs_km_max_abs_diff"] < 1e-10 and v["expanded_row_vs_suff_max_abs_diff"] < 1e-10
    g = pd.read_csv(TABLES / "group_metrics.csv").set_index(["axis", "group_id"])
    assert g.loc[("ALL", "ALL"), "n"] == 264692
    c = pd.read_csv(TABLES / "comparison_metrics.csv")
    prim = c[c.primary_contrast]
    assert len(prim) == 2 and prim["bonf975_lo"].notna().all()
    assert ((prim["bonf975_lo"] <= prim["final95_lo"]) & (prim["bonf975_hi"] >= prim["final95_hi"])).all()


@pytest.mark.integration
def test_numerical_claims_match_artifacts():
    from civiclens.config import PRIVATE
    if not (PRIVATE / "benchmark.json").exists():
        pytest.skip("private evidence not present")
    from civiclens.audit import run_audit
    d = run_audit()
    assert d["pass"].all(), d[~d["pass"]][["doc", "quoted_text"]].to_dict("records")

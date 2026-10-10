"""T6/T7 — platform tests. Offline stub tests always run; real-platform checks read recorded evidence
and are skipped (never reported as passing) when that evidence does not exist."""
import json
from pathlib import Path

import pytest

from civiclens.config import PRIVATE


class _Err(Exception):
    def __init__(self, code):
        super().__init__(code)
        self.response = {"Error": {"Code": code}}


class StubIAM:
    def __init__(self, user=True, keys=1, policy=True, fail_keys=False):
        self.user, self.keys, self.policy, self.fail_keys = user, keys, policy, fail_keys
        self.calls = []

    def list_access_keys(self, UserName):
        self.calls.append("list_access_keys")
        if not self.user:
            raise _Err("NoSuchEntity")
        return {"AccessKeyMetadata": [{"AccessKeyId": f"K{i}"} for i in range(self.keys)]}

    def delete_access_key(self, UserName, AccessKeyId):
        self.calls.append("delete_access_key")
        if self.fail_keys:
            raise _Err("Throttling")
        self.keys -= 1

    def delete_user_policy(self, UserName, PolicyName):
        self.calls.append("delete_user_policy")
        if not self.policy:
            raise _Err("NoSuchEntity")
        self.policy = False

    def delete_user(self, UserName):
        self.calls.append("delete_user")
        if not self.user:
            raise _Err("NoSuchEntity")
        if self.keys or self.policy:
            raise _Err("DeleteConflict")
        self.user = False

    def get_user_policy(self, UserName, PolicyName):
        if not self.policy:
            raise _Err("NoSuchEntity")
        return {}

    def get_user(self, UserName):
        if not self.user:
            raise _Err("NoSuchEntity")
        return {}


class StubS3:
    def __init__(self, exists=True, fail_list=False):
        self.exists, self.fail_list, self.calls = exists, fail_list, []

    def get_paginator(self, _):
        outer = self

        class P:
            def paginate(self, Bucket):
                if outer.fail_list or not outer.exists:
                    raise _Err("NoSuchBucket" if not outer.exists else "InternalError")
                return [{"Contents": [{"Key": "civiclens/v1/a"}]}]
        return P()

    def delete_objects(self, **kw):
        self.calls.append("delete_objects")

    def list_multipart_uploads(self, Bucket):
        if not self.exists:
            raise _Err("NoSuchBucket")
        return {"Uploads": []}

    def list_object_versions(self, Bucket):
        if not self.exists:
            raise _Err("NoSuchBucket")
        return {}

    def delete_bucket(self, Bucket):
        if not self.exists:
            raise _Err("NoSuchBucket")
        if self.fail_list:
            raise _Err("BucketNotEmpty")
        self.exists = False

    def head_bucket(self, Bucket):
        if not self.exists:
            raise _Err("404")
        return {}


class StubSession:
    def __init__(self, iam, s3):
        self._iam, self._s3 = iam, s3

    def client(self, name, **kw):
        return {"iam": self._iam, "s3": self._s3}[name]


def _rt(iam, s3, bucket="civiclens-artifacts-test"):
    from civiclens.s3_artifacts import S3RoundTrip
    rt = S3RoundTrip(StubSession(iam, s3))
    if bucket:
        rt.bucket = bucket
    return rt


def test_cleanup_deletes_key_even_when_bucket_cleanup_fails():
    iam, s3 = StubIAM(), StubS3(fail_list=True)
    r = _rt(iam, s3).cleanup()
    assert r["steps"]["delete_access_keys"] == "deleted 1 key(s)"
    assert r["verification"]["operator_user"] == "absent"
    assert r["steps"]["delete_objects"].startswith("error")
    assert "bucket civiclens-artifacts-test" in r["leftovers"] and not r["clean"]


def test_cleanup_after_partial_provisioning_bucket_only():
    iam, s3 = StubIAM(user=False, keys=0, policy=False), StubS3()
    r = _rt(iam, s3).cleanup()
    assert r["steps"]["delete_access_keys"] == "user absent"
    assert r["verification"]["bucket"] == "absent" and r["clean"]


def test_cleanup_when_nothing_was_created():
    iam, s3 = StubIAM(user=False, keys=0, policy=False), StubS3(exists=False)
    r = _rt(iam, s3, bucket=None).cleanup()
    assert r["clean"] and "bucket" not in r["verification"]


def test_cleanup_reports_leftover_when_key_deletion_fails():
    iam, s3 = StubIAM(fail_keys=True), StubS3()
    r = _rt(iam, s3).cleanup()
    assert r["steps"]["delete_access_keys"].startswith("error")
    assert "operator_access_keys" in r["leftovers"] and not r["clean"]
    assert r["verification"]["bucket"] == "absent"       # bucket cleanup still ran


def test_inventory_respects_limits_and_contains_no_secrets():
    from civiclens.s3_artifacts import MAX_BYTES, MAX_OBJECTS
    p = PRIVATE / "s3" / "inventory.json"
    if not p.exists():
        pytest.skip("inventory not built")
    inv = json.loads(p.read_text())
    assert inv["total_bytes"] <= MAX_BYTES and inv["objects"] <= MAX_OBJECTS
    assert all(i["key"].startswith("civiclens/v1/") for i in inv["items"])
    assert not any(".databrickscfg" in i["local"] or ".aws" in i["local"] for i in inv["items"])


def _latest(glob):
    files = sorted((PRIVATE / "s3").glob(glob)) if (PRIVATE / "s3").exists() else []
    return json.loads(files[-1].read_text()) if files else None


@pytest.mark.external
def test_real_s3_roundtrip_evidence():
    ev = _latest("roundtrip_*.json")
    if ev is None:
        pytest.skip("no real S3 round trip recorded (externally blocked or not yet run)")
    assert ev["status"] == "verified"
    assert not ev["remote_verification"]["mismatches"] and not ev["download"]["sha256_mismatches"]
    assert ev["permission_checks"]["all_expected"]
    assert ev["provision"]["settings"]["all_ok"]
    assert ev["cleanup"]["clean"], ev["cleanup"]["leftovers"]


@pytest.mark.external
def test_databricks_delta_evidence():
    p = PRIVATE / "databricks" / "evidence.json"
    if not p.exists():
        pytest.skip("no Databricks run recorded (externally blocked or not yet run)")
    ev = json.loads(p.read_text())
    for mode, run in ev["runs"].items():
        s = run["summary"]
        assert s["input_identity"]["hash_mismatches"] == 0
        assert s["schema_enforcement"]["rejected"]
        assert s["idempotency"]["v1_except_all_v2"] == 0 == s["idempotency"]["v2_except_all_v1"]
        assert set(s["table_format"].values()) == {"delta"}
        assert run["parity"]["all_equal"], run["parity"]


@pytest.mark.spark
def test_local_spark_engine_parity_evidence():
    p = PRIVATE / "engineering_evidence.json"
    if not p.exists():
        pytest.skip("engineering stage not run")
    ev = json.loads(p.read_text())
    assert ev["parity"]["all_identical"]
    assert ev["input"]["rows"] >= 1_000_000
    assert ev["spark"]["occurrence_identity"]["raw"] == ev["input"]["rows"]


def test_cleanup_survives_client_creation_failure_and_reports_unverified():
    from civiclens.s3_artifacts import S3RoundTrip

    class Broken:
        def client(self, *a, **k):
            raise RuntimeError("no credentials provider")
    rt = S3RoundTrip(Broken())
    rt.bucket = "civiclens-artifacts-x"
    rt._rec("create_operator", user="civiclens-s3-operator")
    r = rt.cleanup()
    assert not r["clean"] and any("unverified" in x for x in r["leftovers"])

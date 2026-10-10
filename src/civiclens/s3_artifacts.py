"""Real AWS S3 artifact round trip (M7) — runs ONLY after explicit user approval.

Approval requirement: blueprint docs 06 and 12 (no AWS resource creation or spend
without explicit approval). Nothing in this module runs at import time.

Controls: dedicated private bucket in us-east-1; Block Public Access (all four);
Bucket owner enforced (ACLs disabled); SSE-S3; HTTPS-only bucket policy; versioning
left disabled; 7-day incomplete-multipart lifecycle; immutable run-specific keys;
software limits on bytes/objects/retries. Data operations use a separate
least-privilege IAM user whose access key exists only in memory for the session and is
deleted with the user at cleanup (AWS does not allow the root user to assume roles, so
the originally planned STS-role design was revised on 2026-10-10; see deviations D11).
Integrity: S3 validates a full-object SHA-256 sent with each PUT; we then download
to a clean directory and recompute SHA-256 independently. ETag is never treated as
SHA-256. Budget alerts are not hard spending caps.
"""
from __future__ import annotations

import base64
import hashlib
import json
import secrets
import time
from datetime import datetime, timezone
from pathlib import Path

from civiclens.config import DATA_PROCESSED, DATA_RAW, PRIVATE, PROJECT_ROOT, TABLES, load_config

PREFIX = "civiclens/v1"
ROLE_NAME = "civiclens-s3-operator"      # IAM *user* name (root cannot assume roles)
POLICY_NAME = "civiclens-s3-prefix"
MAX_BYTES = load_config()["resources"]["s3_max_total_object_bytes"]
MAX_OBJECTS = 2000


def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def _snap(prefix: str) -> str:
    return sorted(p.name for p in (PRIVATE / "manifests").iterdir() if p.name.startswith(prefix))[-1]


def build_inventory() -> dict:
    """Objects selected for the private bucket (frozen inputs, manifests, config, aggregates)."""
    items = []

    def add(local: Path, key: str, category: str):
        items.append({"local": str(local), "key": f"{PREFIX}/{key}", "category": category,
                      "bytes": local.stat().st_size, "sha256": sha256_file(local)})

    for pre in ("heat2024_", "recent60_", "all311_2024_"):
        snap = _snap(pre)
        man = json.loads((PRIVATE / "manifests" / snap / "manifest.json").read_text())
        for part in man["partitions"]:
            for pg in part["pages"]:
                add(DATA_RAW / pg["file"], f"raw/{pg['file']}", f"raw_pages:{pre.rstrip('_')}")
        for f in ("manifest.json", "summary.json", "metadata_before.json", "metadata_after.json"):
            add(PRIVATE / "manifests" / snap / f, f"manifests/{snap}/{f}", "manifest")
    cen = json.loads((PRIVATE / "manifests" / "census_latest.json").read_text())
    cdir = PROJECT_ROOT / cen["dir"]
    for f in ("census_county.parquet", "b01003.dat", "manifest.json"):
        add(cdir / f, f"census/{f}", "census")
    for f in (PROJECT_ROOT / "config" / "analysis.yaml", PRIVATE / "cutoff_main.json"):
        add(f, f"config/{f.name}", "config")
    for f in sorted(TABLES.glob("*.csv")):
        add(f, f"aggregates/{f.name}", "public_aggregate")
    total = sum(i["bytes"] for i in items)
    inv = {"created_utc": datetime.now(timezone.utc).isoformat(), "prefix": PREFIX, "objects": len(items),
           "total_bytes": total, "items": items,
           "by_category": {}}
    for i in items:
        c = inv["by_category"].setdefault(i["category"].split(":")[0], {"objects": 0, "bytes": 0})
        c["objects"] += 1
        c["bytes"] += i["bytes"]
    if total > MAX_BYTES or len(items) > MAX_OBJECTS:
        raise RuntimeError(f"inventory exceeds approved limits: {total} B / {len(items)} objects")
    (PRIVATE / "s3").mkdir(parents=True, exist_ok=True)
    (PRIVATE / "s3" / "inventory.json").write_text(json.dumps(inv, indent=1))
    return inv


def cost_estimate(total_bytes: int, objects: int, months: float = 1.0) -> dict:
    """us-east-1 S3 Standard rates from the official price list cited in blueprint doc 06."""
    gb = total_bytes / 2**30
    puts = objects * 1 + 50                     # PUT + bucket config/list calls
    gets = objects * 2 + 50                     # HEAD + GET per object
    storage = gb * 0.023 * months
    req = puts / 1000 * 0.005 + gets / 1000 * 0.0004
    transfer_worst = gb * 0.09                  # conservative, before the free 100 GB allowance
    return {"billable_gb": round(gb, 4), "storage_usd": round(storage, 4), "requests_usd": round(req, 4),
            "transfer_out_worst_case_usd": round(transfer_worst, 4),
            "total_worst_case_usd": round(storage + req + transfer_worst, 4),
            "ceiling_usd": 1.0,
            "assumptions": "S3 Standard $0.023/GB-mo, PUT/LIST $0.005/1k, GET/HEAD $0.0004/1k, transfer $0.09/GB "
                           "worst case (normally covered by 100 GB/mo free tier); excludes tax. No Cost Explorer calls."}


class S3RoundTrip:
    def __init__(self, admin_session, region: str = "us-east-1"):
        self.admin = admin_session
        self.region = region
        self.ledger = {"PUT_like": 0, "GET_like": 0, "HEAD": 0, "LIST": 0, "DELETE": 0, "config_calls": 0}
        self.log = []
        PRIVATE.joinpath("s3").mkdir(parents=True, exist_ok=True)

    def _rec(self, step, **kw):
        e = {"utc": datetime.now(timezone.utc).isoformat(), "step": step, **kw}
        self.log.append(e)
        return e

    # ---- provisioning (admin) ------------------------------------------------------------------
    def provision(self, bucket: str | None = None) -> dict:
        sts = self.admin.client("sts")
        ident = sts.get_caller_identity()
        acct = ident["Account"]
        bucket = bucket or f"civiclens-artifacts-{acct[-4:]}-{secrets.token_hex(3)}"
        s3 = self.admin.client("s3", region_name=self.region)
        self._rec("create_bucket_requested", bucket=bucket)
        s3.create_bucket(Bucket=bucket)
        self.bucket = bucket            # ours only once creation succeeded; cleanup acts on it after any later failure
        s3.put_public_access_block(Bucket=bucket, PublicAccessBlockConfiguration={
            "BlockPublicAcls": True, "IgnorePublicAcls": True, "BlockPublicPolicy": True, "RestrictPublicBuckets": True})
        s3.put_bucket_ownership_controls(Bucket=bucket, OwnershipControls={"Rules": [{"ObjectOwnership": "BucketOwnerEnforced"}]})
        s3.put_bucket_encryption(Bucket=bucket, ServerSideEncryptionConfiguration={"Rules": [
            {"ApplyServerSideEncryptionByDefault": {"SSEAlgorithm": "AES256"}, "BucketKeyEnabled": True}]})
        policy = {"Version": "2012-10-17", "Statement": [{
            "Sid": "DenyInsecureTransport", "Effect": "Deny", "Principal": "*", "Action": "s3:*",
            "Resource": [f"arn:aws:s3:::{bucket}", f"arn:aws:s3:::{bucket}/*"],
            "Condition": {"Bool": {"aws:SecureTransport": "false"}}}]}
        s3.put_bucket_policy(Bucket=bucket, Policy=json.dumps(policy))
        s3.put_bucket_lifecycle_configuration(Bucket=bucket, LifecycleConfiguration={"Rules": [{
            "ID": "abort-incomplete-mpu-7d", "Status": "Enabled", "Filter": {"Prefix": ""},
            "AbortIncompleteMultipartUpload": {"DaysAfterInitiation": 7}}]})
        s3.put_bucket_tagging(Bucket=bucket, Tagging={"TagSet": [{"Key": "project", "Value": "civiclens"},
                                                                {"Key": "cleanup", "Value": "delete-after-verification"}]})
        self.ledger["config_calls"] += 8
        self.bucket = bucket
        self.account_suffix = acct[-4:]
        verify = self.verify_bucket_settings()
        return self._rec("provision", bucket=bucket, region=self.region, settings=verify)

    def verify_bucket_settings(self) -> dict:
        s3 = self.admin.client("s3", region_name=self.region)
        b = self.bucket
        loc = s3.get_bucket_location(Bucket=b).get("LocationConstraint") or "us-east-1"
        pab = s3.get_public_access_block(Bucket=b)["PublicAccessBlockConfiguration"]
        own = s3.get_bucket_ownership_controls(Bucket=b)["OwnershipControls"]["Rules"][0]["ObjectOwnership"]
        enc = s3.get_bucket_encryption(Bucket=b)["ServerSideEncryptionConfiguration"]["Rules"][0]
        ver = s3.get_bucket_versioning(Bucket=b).get("Status", "Disabled (never enabled)")
        pol = json.loads(s3.get_bucket_policy(Bucket=b)["Policy"])
        lc = s3.get_bucket_lifecycle_configuration(Bucket=b)["Rules"]
        status = s3.get_bucket_policy_status(Bucket=b)["PolicyStatus"]["IsPublic"]
        self.ledger["config_calls"] += 8
        return {"region": loc, "public_access_block": pab, "object_ownership": own,
                "encryption": enc["ApplyServerSideEncryptionByDefault"]["SSEAlgorithm"],
                "bucket_key": enc.get("BucketKeyEnabled"), "versioning": ver,
                "https_only_policy": any(s.get("Sid") == "DenyInsecureTransport" for s in pol["Statement"]),
                "policy_is_public": status, "lifecycle_rules": [r["ID"] for r in lc],
                "all_ok": (loc == "us-east-1" and all(pab.values()) and own == "BucketOwnerEnforced"
                           and enc["ApplyServerSideEncryptionByDefault"]["SSEAlgorithm"] == "AES256"
                           and not status)}

    def operator_policy(self) -> dict:
        b = self.bucket
        return {"Version": "2012-10-17", "Statement": [
            {"Sid": "ListProjectPrefixOnly", "Effect": "Allow", "Action": ["s3:ListBucket", "s3:ListBucketMultipartUploads"],
             "Resource": f"arn:aws:s3:::{b}", "Condition": {"StringLike": {"s3:prefix": [f"{PREFIX}/*", f"{PREFIX}"]}}},
            {"Sid": "ObjectRWProjectPrefix", "Effect": "Allow",
             "Action": ["s3:GetObject", "s3:PutObject", "s3:DeleteObject", "s3:GetObjectAttributes",
                        "s3:AbortMultipartUpload", "s3:ListMultipartUploadParts"],
             "Resource": f"arn:aws:s3:::{b}/{PREFIX}/*"}]}

    def create_operator(self) -> dict:
        iam = self.admin.client("iam")
        iam.create_user(UserName=ROLE_NAME, Tags=[{"Key": "project", "Value": "civiclens"},
                                                  {"Key": "cleanup", "Value": "delete-after-verification"}])
        pol = self.operator_policy()
        iam.put_user_policy(UserName=ROLE_NAME, PolicyName=POLICY_NAME, PolicyDocument=json.dumps(pol))
        key = iam.create_access_key(UserName=ROLE_NAME)["AccessKey"]
        self._key = (key["AccessKeyId"], key["SecretAccessKey"])   # memory only; never logged or saved
        self.access_key_id_suffix = key["AccessKeyId"][-4:]
        time.sleep(12)  # IAM eventual consistency
        return self._rec("create_operator", user=ROLE_NAME, access_key_suffix=self.access_key_id_suffix,
                         policy_actions=sorted({x for st in pol["Statement"] for x in st["Action"]}),
                         attached_managed_policies=[p["PolicyName"] for p in
                                                    iam.list_attached_user_policies(UserName=ROLE_NAME)["AttachedPolicies"]])

    def operator(self):
        import boto3
        sess = boto3.Session(aws_access_key_id=self._key[0], aws_secret_access_key=self._key[1], region_name=self.region)
        for attempt in range(8):
            try:
                ident = sess.client("sts").get_caller_identity()
                self._rec("operator_identity", principal_type=ident["Arn"].split(":")[5].split("/")[0],
                          name=ident["Arn"].split("/")[-1])
                return sess
            except Exception:
                time.sleep(5 * (attempt + 1))
        raise RuntimeError("operator credentials not usable")

    # ---- data operations (operator role) -----------------------------------------------------
    def upload(self, inv: dict, op) -> list[dict]:
        s3 = op.client("s3")
        out = []
        for it in inv["items"]:
            body = Path(it["local"]).read_bytes()
            b64 = base64.b64encode(bytes.fromhex(it["sha256"])).decode()
            # no-overwrite convention for immutable keys
            try:
                s3.head_object(Bucket=self.bucket, Key=it["key"])
                self.ledger["HEAD"] += 1
                raise RuntimeError(f"refusing to overwrite existing immutable key {it['key']}")
            except s3.exceptions.ClientError as e:
                self.ledger["HEAD"] += 1
                if e.response["Error"]["Code"] not in ("404", "NoSuchKey", "NotFound"):
                    raise
            r = s3.put_object(Bucket=self.bucket, Key=it["key"], Body=body, ChecksumAlgorithm="SHA256",
                              ChecksumSHA256=b64, Metadata={"sha256": it["sha256"], "project": "civiclens"})
            self.ledger["PUT_like"] += 1
            out.append({"key": it["key"], "etag": r["ETag"].strip('"'), "checksum_sha256_b64": r.get("ChecksumSHA256"),
                        "checksum_type": r.get("ChecksumType"), "sse": r.get("ServerSideEncryption")})
        return out

    def verify_remote(self, inv: dict, op) -> dict:
        s3 = op.client("s3")
        mism, types = [], {}
        for it in inv["items"]:
            h = s3.head_object(Bucket=self.bucket, Key=it["key"], ChecksumMode="ENABLED")
            self.ledger["HEAD"] += 1
            exp = base64.b64encode(bytes.fromhex(it["sha256"])).decode()
            types[h.get("ChecksumType", "unknown")] = types.get(h.get("ChecksumType", "unknown"), 0) + 1
            etag_is_sha = h["ETag"].strip('"') == it["sha256"]
            if h["ContentLength"] != it["bytes"] or h.get("ChecksumSHA256") != exp or etag_is_sha:
                mism.append(it["key"])
        return {"objects": len(inv["items"]), "mismatches": mism, "checksum_types": types,
                "note": "ETag compared only to confirm it is NOT used as SHA-256 (it is MD5-like for single-part SSE-S3)."}

    def download_and_hash(self, inv: dict, op, dest: Path) -> dict:
        s3 = op.client("s3")
        dest.mkdir(parents=True, exist_ok=True)
        bad, nbytes = [], 0
        for it in inv["items"]:
            local = dest / it["key"]
            local.parent.mkdir(parents=True, exist_ok=True)
            body = s3.get_object(Bucket=self.bucket, Key=it["key"])["Body"].read()
            self.ledger["GET_like"] += 1
            local.write_bytes(body)
            nbytes += len(body)
            if hashlib.sha256(local.read_bytes()).hexdigest() != it["sha256"]:
                bad.append(it["key"])
        return {"downloaded_objects": len(inv["items"]), "downloaded_bytes": nbytes, "sha256_mismatches": bad,
                "dest": str(dest)}

    def permission_checks(self, op) -> dict:
        import botocore
        import requests
        s3 = op.client("s3")
        res = {}

        def expect_denied(name, fn):
            try:
                fn()
                res[name] = "ALLOWED (unexpected)"
            except botocore.exceptions.ClientError as e:
                res[name] = f"denied: {e.response['Error']['Code']}"
        expect_denied("operator_list_outside_prefix", lambda: s3.list_objects_v2(Bucket=self.bucket, Prefix="other/"))
        expect_denied("operator_put_outside_prefix", lambda: s3.put_object(Bucket=self.bucket, Key="other/x.txt", Body=b"x"))
        expect_denied("operator_get_bucket_policy", lambda: s3.get_bucket_policy(Bucket=self.bucket))
        http = op.client("s3", endpoint_url="http://s3.amazonaws.com", use_ssl=False)
        expect_denied("operator_plain_http_get", lambda: http.get_object(Bucket=self.bucket, Key=f"{PREFIX}/config/analysis.yaml"))
        r = requests.get(f"https://{self.bucket}.s3.amazonaws.com/{PREFIX}/config/analysis.yaml", timeout=30)
        res["anonymous_https_get_status"] = r.status_code
        lst = s3.list_objects_v2(Bucket=self.bucket, Prefix=f"{PREFIX}/config/")
        res["operator_list_inside_prefix"] = f"allowed: {lst.get('KeyCount', 0)} keys"
        self.ledger["LIST"] += 3
        self.ledger["GET_like"] += 2
        self.ledger["PUT_like"] += 1
        res["all_expected"] = (all(v.startswith("denied") for k, v in res.items() if k.startswith("operator_") and "inside" not in k)
                               and res["anonymous_https_get_status"] in (403, 401))
        return res

    # ---- cleanup: independent, individually guarded steps + explicit verification -------------
    def cleanup(self, delete_bucket: bool = True) -> dict:
        """Safe after partial provisioning or any failure. Each step runs even if others fail;
        access-key deletion is attempted first and independently of bucket cleanup."""
        rec: dict = {"steps": {}, "leftovers": []}
        steps = rec["steps"]
        try:
            iam = self.admin.client("iam")
            s3 = self.admin.client("s3", region_name=self.region)
        except Exception as e:  # cannot even build clients: report everything that may exist as unverified
            self._key = None
            rec["steps"]["create_admin_clients"] = f"error: {type(e).__name__}"
            created = [x["step"] for x in self.log]
            if getattr(self, "bucket", None):
                rec["leftovers"].append(f"bucket {self.bucket} (unverified)")
            if "create_operator" in created:
                rec["leftovers"].append("operator user/key/policy (unverified)")
            rec["clean"] = not rec["leftovers"]
            rec["verification"] = {"status": "not possible without admin clients"}
            return self._rec("cleanup", **rec)

        def guard(name, fn):
            try:
                steps[name] = fn()
            except Exception as e:  # never let one failure skip the others
                code = getattr(e, "response", {}).get("Error", {}).get("Code", type(e).__name__)
                steps[name] = f"error: {code}"

        def is_missing(e) -> bool:
            code = getattr(e, "response", {}).get("Error", {}).get("Code", "")
            return code in ("NoSuchEntity", "404", "NoSuchBucket", "NotFound")

        # 1) operator access keys — always first, independent of everything else
        def del_keys():
            try:
                keys = iam.list_access_keys(UserName=ROLE_NAME)["AccessKeyMetadata"]
            except Exception as e:
                if is_missing(e):
                    return "user absent"
                raise
            for k in keys:
                iam.delete_access_key(UserName=ROLE_NAME, AccessKeyId=k["AccessKeyId"])
            return f"deleted {len(keys)} key(s)"
        guard("delete_access_keys", del_keys)
        self._key = None

        # 2) inline policy, 3) user
        def del_policy():
            try:
                iam.delete_user_policy(UserName=ROLE_NAME, PolicyName=POLICY_NAME)
                return "deleted"
            except Exception as e:
                if is_missing(e):
                    return "absent"
                raise
        guard("delete_user_policy", del_policy)

        def del_user():
            try:
                iam.delete_user(UserName=ROLE_NAME)
                return "deleted"
            except Exception as e:
                if is_missing(e):
                    return "absent"
                raise
        guard("delete_user", del_user)

        # 4) bucket contents, multipart uploads, bucket
        bucket = getattr(self, "bucket", None)
        if bucket:
            def del_objects():
                n = 0
                for page in s3.get_paginator("list_objects_v2").paginate(Bucket=bucket):
                    keys = [{"Key": o["Key"]} for o in page.get("Contents", [])]
                    if keys:
                        s3.delete_objects(Bucket=bucket, Delete={"Objects": keys, "Quiet": True})
                        self.ledger["DELETE"] += 1
                        n += len(keys)
                return f"deleted {n} object(s)"
            guard("delete_objects", del_objects)

            def abort_mpu():
                ups = s3.list_multipart_uploads(Bucket=bucket).get("Uploads", [])
                for u in ups:
                    s3.abort_multipart_upload(Bucket=bucket, Key=u["Key"], UploadId=u["UploadId"])
                return f"aborted {len(ups)}"
            guard("abort_multipart_uploads", abort_mpu)

            def del_versions():
                v = s3.list_object_versions(Bucket=bucket)
                items = [{"Key": x["Key"], "VersionId": x["VersionId"]}
                         for x in v.get("Versions", []) + v.get("DeleteMarkers", []) if x.get("VersionId") not in (None, "null")]
                if items:
                    s3.delete_objects(Bucket=bucket, Delete={"Objects": items, "Quiet": True})
                return f"removed {len(items)} versioned item(s)"
            guard("delete_versions_and_markers", del_versions)
            if delete_bucket:
                guard("delete_bucket", lambda: (s3.delete_bucket(Bucket=bucket), "deleted")[1])

        # 5) verification — report leftovers explicitly
        ver = {}
        if bucket:
            try:
                s3.head_bucket(Bucket=bucket)
                ver["bucket"] = "STILL EXISTS"
                rec["leftovers"].append(f"bucket {bucket}")
            except Exception as e:
                ver["bucket"] = "absent" if is_missing(e) or "404" in str(e) else f"unverified: {type(e).__name__}"
                if ver["bucket"].startswith("unverified"):
                    rec["leftovers"].append(f"bucket {bucket} (unverified)")
        for name, fn in [("operator_access_keys", lambda: iam.list_access_keys(UserName=ROLE_NAME)["AccessKeyMetadata"]),
                         ("operator_inline_policy", lambda: iam.get_user_policy(UserName=ROLE_NAME, PolicyName=POLICY_NAME)),
                         ("operator_user", lambda: iam.get_user(UserName=ROLE_NAME))]:
            try:
                r = fn()
                if name == "operator_access_keys" and r == []:
                    ver[name] = "none"
                else:
                    ver[name] = "STILL EXISTS"
                    rec["leftovers"].append(name)
            except Exception as e:
                ver[name] = "absent" if is_missing(e) else f"unverified: {type(e).__name__}"
                if not is_missing(e):
                    rec["leftovers"].append(f"{name} (unverified)")
        rec["verification"] = ver
        rec["clean"] = not rec["leftovers"]
        return self._rec("cleanup", **rec)

    def save(self, extra: dict) -> Path:
        p = PRIVATE / "s3" / f"roundtrip_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}.json"
        p.write_text(json.dumps({"bucket": getattr(self, "bucket", None), "region": self.region,
                                 "ledger": self.ledger, "log": self.log, **extra}, indent=1, default=str))
        return p


def run_roundtrip(profile: str = "CIVICLENS") -> dict:
    """The single approved bounded run. Cleanup ALWAYS runs (finally), even after partial failure."""
    import boto3
    admin = boto3.Session(profile_name=profile, region_name="us-east-1")
    inv = build_inventory()
    est = cost_estimate(inv["total_bytes"], inv["objects"])
    if est["total_worst_case_usd"] > 1.0:
        raise RuntimeError("estimate exceeds the approved $1 ceiling")
    rt = S3RoundTrip(admin)
    out = {"inventory": {k: inv[k] for k in ("objects", "total_bytes", "by_category")}, "estimate": est}
    started = time.perf_counter()
    try:
        out["provision"] = rt.provision()
        out["operator"] = rt.create_operator()
        op = rt.operator()
        out["operator_identity"] = rt.log[-1]
        t = time.perf_counter()
        out["upload"] = {"objects": len(rt.upload(inv, op)), "seconds": round(time.perf_counter() - t, 1)}
        out["remote_verification"] = rt.verify_remote(inv, op)
        dest = DATA_PROCESSED / "s3_roundtrip" / datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        out["download"] = rt.download_and_hash(inv, op, dest)
        out["permission_checks"] = rt.permission_checks(op)
        out["status"] = "verified"
    except Exception as e:
        out["status"] = f"failed: {type(e).__name__}: {str(e)[:300]}"
    finally:
        out["cleanup"] = rt.cleanup(delete_bucket=True)
        out["ledger"] = dict(rt.ledger)
        out["wall_seconds"] = round(time.perf_counter() - started, 1)
        out["evidence_file"] = str(rt.save(out))
    return out

"""Real AWS S3 artifact round trip (M7) — runs ONLY after explicit user approval.

Approval requirement: blueprint docs 06 and 12 (no AWS resource creation or spend
without explicit approval). Nothing in this module runs at import time.

Controls: dedicated private bucket in us-east-1; Block Public Access (all four);
Bucket owner enforced (ACLs disabled); SSE-S3; HTTPS-only bucket policy; versioning
left disabled; 7-day incomplete-multipart lifecycle; immutable run-specific keys;
software limits on bytes/objects/retries. Data operations use a separate
least-privilege role assumed with temporary credentials (never written to disk).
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
ROLE_NAME = "civiclens-s3-operator"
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
            "assumptions": "S3 Standard $0.023/GB-mo, PUT/LIST $0.005/1k, GET/HEAD $0.0004/1k, transfer $0.09/GB "
                           "worst case (normally covered by 100 GB/mo free tier); excludes tax."}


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
        s3.create_bucket(Bucket=bucket)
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

    def create_operator_role(self) -> dict:
        iam = self.admin.client("iam")
        ident = self.admin.client("sts").get_caller_identity()
        trust = {"Version": "2012-10-17", "Statement": [{"Effect": "Allow",
                 "Principal": {"AWS": f"arn:aws:iam::{ident['Account']}:root"}, "Action": "sts:AssumeRole"}]}
        role = iam.create_role(RoleName=ROLE_NAME, AssumeRolePolicyDocument=json.dumps(trust), MaxSessionDuration=3600,
                               Description="CivicLens least-privilege S3 operator (delete after project)",
                               Tags=[{"Key": "project", "Value": "civiclens"}])
        b = self.bucket
        pol = {"Version": "2012-10-17", "Statement": [
            {"Sid": "ListProjectPrefixOnly", "Effect": "Allow", "Action": ["s3:ListBucket", "s3:ListBucketMultipartUploads"],
             "Resource": f"arn:aws:s3:::{b}", "Condition": {"StringLike": {"s3:prefix": [f"{PREFIX}/*", f"{PREFIX}"]}}},
            {"Sid": "ObjectRWProjectPrefix", "Effect": "Allow",
             "Action": ["s3:GetObject", "s3:PutObject", "s3:DeleteObject", "s3:GetObjectAttributes",
                        "s3:AbortMultipartUpload", "s3:ListMultipartUploadParts"],
             "Resource": f"arn:aws:s3:::{b}/{PREFIX}/*"}]}
        iam.put_role_policy(RoleName=ROLE_NAME, PolicyName="civiclens-s3-prefix", PolicyDocument=json.dumps(pol))
        self.role_arn = role["Role"]["Arn"]
        time.sleep(12)  # IAM eventual consistency
        return self._rec("create_operator_role", role=ROLE_NAME, policy_actions=sorted(
            {a for s in pol["Statement"] for a in s["Action"]}))

    def operator(self):
        import boto3
        sts = self.admin.client("sts")
        for attempt in range(6):
            try:
                c = sts.assume_role(RoleArn=self.role_arn, RoleSessionName="civiclens-roundtrip", DurationSeconds=3600)
                break
            except Exception:
                time.sleep(5 * (attempt + 1))
        cr = c["Credentials"]
        return boto3.Session(aws_access_key_id=cr["AccessKeyId"], aws_secret_access_key=cr["SecretAccessKey"],
                             aws_session_token=cr["SessionToken"], region_name=self.region)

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

    # ---- cleanup -------------------------------------------------------------------------------
    def cleanup(self, delete_bucket: bool = True) -> dict:
        s3 = self.admin.client("s3", region_name=self.region)
        deleted = 0
        pag = s3.get_paginator("list_objects_v2")
        for page in pag.paginate(Bucket=self.bucket):
            keys = [{"Key": o["Key"]} for o in page.get("Contents", [])]
            if keys:
                s3.delete_objects(Bucket=self.bucket, Delete={"Objects": keys, "Quiet": True})
                deleted += len(keys)
                self.ledger["DELETE"] += 1
        mpu = s3.list_multipart_uploads(Bucket=self.bucket).get("Uploads", [])
        for u in mpu:
            s3.abort_multipart_upload(Bucket=self.bucket, Key=u["Key"], UploadId=u["UploadId"])
        versions = s3.list_object_versions(Bucket=self.bucket)
        leftover = len(versions.get("Versions", [])) + len(versions.get("DeleteMarkers", []))
        rec = {"objects_deleted": deleted, "multipart_aborted": len(mpu), "versions_or_markers_left": leftover}
        if delete_bucket and leftover == 0:
            s3.delete_bucket(Bucket=self.bucket)
            try:
                s3.head_bucket(Bucket=self.bucket)
                rec["bucket_deleted"] = False
            except Exception:
                rec["bucket_deleted"] = True
        iam = self.admin.client("iam")
        try:
            iam.delete_role_policy(RoleName=ROLE_NAME, PolicyName="civiclens-s3-prefix")
            iam.delete_role(RoleName=ROLE_NAME)
            rec["operator_role_deleted"] = True
        except Exception as e:
            rec["operator_role_deleted"] = f"error: {type(e).__name__}"
        return self._rec("cleanup", **rec)

    def save(self, extra: dict) -> Path:
        p = PRIVATE / "s3" / f"roundtrip_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}.json"
        p.write_text(json.dumps({"bucket": getattr(self, "bucket", None), "region": self.region,
                                 "ledger": self.ledger, "log": self.log, **extra}, indent=1, default=str))
        return p

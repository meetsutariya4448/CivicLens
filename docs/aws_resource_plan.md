# AWS S3 resource plan (for explicit approval)

**Why approval is needed:** blueprint document 06 (“Explicit cloud approval is required … A coding approval by itself does not authorize AWS creation”) and document 12 (“Before resources, obtain explicit S3 budget/resource approval”). Nothing below has been created. Code: [`src/civiclens/s3_artifacts.py`](../src/civiclens/s3_artifacts.py).

## Resources to create (Architecture A only)

| Resource | Configuration |
|---|---|
| Account / region | Your AWS account (credentials you configure locally via `aws login` / `aws configure sso`); **us-east-1** |
| Bucket | One dedicated general-purpose bucket `civiclens-artifacts-<last 4 of account id>-<6 random hex>` |
| Storage class | S3 Standard |
| Public access | Block Public Access: all four settings ON (bucket level); verified by read-back and an anonymous HTTPS GET expected to return 403 |
| Ownership | Bucket owner enforced (ACLs disabled) |
| Encryption | SSE-S3 (AES256) with S3 Bucket Key; no KMS customer key |
| Transport | Bucket policy `DenyInsecureTransport` (`aws:SecureTransport=false` → deny); verified with a plain-HTTP request expected to be denied |
| Versioning | Left disabled (never enabled) |
| Lifecycle | Abort incomplete multipart uploads after 7 days |
| Tags | `project=civiclens`, `cleanup=delete-after-verification` |
| IAM | One role `civiclens-s3-operator` (trust: your account), inline policy limited to `s3:ListBucket`/`ListBucketMultipartUploads` on prefix `civiclens/v1/*` and `Get/Put/DeleteObject`, `GetObjectAttributes`, `AbortMultipartUpload`, `ListMultipartUploadParts` on `civiclens/v1/*`. Data operations run with 1-hour temporary STS credentials held in memory only — no access keys created |
| Not created | No EC2, EMR, Athena, Glue, NAT, KMS key, database, endpoint, website hosting, replication, analytics add-ons or paid Databricks |

## Object inventory (measured 2026-10-10 from the local frozen artifacts)

| Category | Objects | Bytes | Contents |
|---|---:|---:|---|
| Raw frozen pages | 792 | 104,856,944 | gzipped API response bytes: heat2024 (366), recent60 (60), all-311 2024 (366) — **private request-level, minimal projection (no addresses/coordinates/free text)** |
| Manifests | 12 | 1,402,958 | Acquisition manifests, summaries, metadata before/after |
| Census | 3 | 18,324,097 | ACS 2024 5-yr B01003 table file, 5-row county Parquet, manifest |
| Config | 2 | 12,359 | `analysis.yaml`, cutoff record |
| Public aggregates | 39 | 999,158 | `reports/tables/*.csv` |
| **Total** | **848** | **125,595,516 (0.117 GiB)** | Keys: `civiclens/v1/<category>/…` (snapshot-specific, no-overwrite convention) |

Software limits in the code: refuse > 2,000,000,000 bytes or > 2,000 objects; refuse to overwrite an existing key; bounded retries.

## Operations and estimated cost

Per object: 1 HEAD (no-overwrite check), 1 PUT with `ChecksumSHA256` (S3 validates the full-object SHA-256), 1 HEAD with checksum mode, 1 GET (download to a clean local directory, SHA-256 recomputed independently). Plus ~25 configuration/verification calls and 7 permission-check calls.

| Item | Rate (us-east-1, price list v20260928230416) | Quantity | Estimate |
|---|---|---|---:|
| Storage | $0.023 / GB-month | 0.117 GB × ≤1 month | $0.003 |
| PUT/LIST/COPY | $0.005 / 1,000 | ~900 | $0.005 |
| GET/HEAD | $0.0004 / 1,000 | ~2,600 | $0.001 |
| Data transfer out | $0.09/GB worst case (normally within the 100 GB/month free allowance) | ~0.12 GB download + Databricks copy is from the Mac, not S3 | ≤ $0.011 |
| Cost Explorer API (optional billing evidence) | $0.01 per request | ≤ 3 | ≤ $0.03 |
| **Expected total** | | | **≈ $0.02–0.05** (before tax) |

Blueprint allowance $5–15; **hard approval ceiling $25**. Budget alerts are notifications, not a hard cap; the volume limits and immediate cleanup are the real controls. Optional: one AWS Budgets monthly cost budget of $5 with 80% actual / 100% forecast email alerts to your account email (first two budgets are free) — created only if you say so.

## Retention and cleanup

Default: run the round trip, record evidence, then **delete all objects, abort any multipart uploads, delete the bucket, and delete the operator role** in the same session (retention ≈ minutes to hours). Alternatively keep the bucket for ≤ 30 days for reproduction (storage ≈ $0.003). Cleanup steps (automated in `S3RoundTrip.cleanup`, documented in `docs/cost_cleanup_ledger.md`):

1. List and delete every object under the bucket; abort incomplete multipart uploads.
2. Confirm no object versions or delete markers remain (versioning never enabled).
3. Delete the bucket; confirm `HeadBucket` fails.
4. Delete the inline policy and the `civiclens-s3-operator` role.
5. Re-check the AWS bill / Cost Explorer after 24–48 h of billing lag and record the actual charge.

Nothing outside the dedicated bucket and role is touched.

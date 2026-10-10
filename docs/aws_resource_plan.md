# AWS S3 resource plan (for explicit approval) — revision 2, $1 ceiling

**Revision 2 (2026-10-10, at your request):** spending ceiling **$1** (was $25); no paid billing API calls (no Cost Explorer), no budget alert; resources deleted immediately after verification; AWS Free plan kept (no plan upgrade); any expansion requires a new approval. Because the `CIVICLENS` profile authenticates as the **root user**, and AWS does not allow root to assume IAM roles, the operator identity is now a dedicated least-privilege **IAM user** (details below). Root is used only for bucket/identity administration.

**Why approval is needed:** blueprint document 06 (“Explicit cloud approval is required … A coding approval by itself does not authorize AWS creation”) and document 12 (“Before resources, obtain explicit S3 budget/resource approval”). Nothing below has been created. Code: [`src/civiclens/s3_artifacts.py`](../src/civiclens/s3_artifacts.py).

## Resources to create (Architecture A only)

| Resource | Configuration |
|---|---|
| Account / region | Your AWS account via `AWS_PROFILE=CIVICLENS` (root — admin steps only); **us-east-1**; Free plan unchanged |
| Bucket | One dedicated general-purpose bucket `civiclens-artifacts-<last 4 of account id>-<6 random hex>` |
| Storage class | S3 Standard |
| Public access | Block Public Access: all four settings ON (bucket level); verified by read-back and an anonymous HTTPS GET expected to return 403 |
| Ownership | Bucket owner enforced (ACLs disabled) |
| Encryption | SSE-S3 (AES256) with S3 Bucket Key; no KMS customer key |
| Transport | Bucket policy `DenyInsecureTransport` (`aws:SecureTransport=false` → deny); verified with a plain-HTTP request expected to be denied |
| Versioning | Left disabled (never enabled) |
| Lifecycle | Abort incomplete multipart uploads after 7 days |
| Tags | `project=civiclens`, `cleanup=delete-after-verification` |
| IAM | One IAM user `civiclens-s3-operator` with **no console password, no managed policies**, and one inline policy limited to `s3:ListBucket`/`ListBucketMultipartUploads` on prefix `civiclens/v1/*` and `Get/Put/DeleteObject`, `GetObjectAttributes`, `AbortMultipartUpload`, `ListMultipartUploadParts` on `civiclens/v1/*`. One access key is created, held **in process memory only** (never written to disk, logs, Git or reports), used for all data operations, and deleted together with the user at cleanup (lifetime ≈ minutes). Root performs only: bucket create/configure/delete and operator-user create/delete |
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
| Cost Explorer / billing APIs | — | **0 (skipped at your request)** | $0 |
| **Expected total** | | | **≈ $0.02** (before tax); IAM is free |

**Proposed ceiling: $1** (revision 2, pending your approval; blueprint default was $5–15 allowance / $25 ceiling). No budget alert is created; budget alerts are not hard caps anyway. The real controls are the software limits (≤ 2 GB, ≤ 2,000 objects, no overwrite, bounded retries), a single bounded run, and immediate cleanup. Billing evidence will come from the free console Bills page that you can view after AWS's 24–48 h lag — no paid API.

## Retention and cleanup

Run the round trip once, record evidence, then immediately **delete all objects, abort any multipart uploads, delete the bucket, and delete the operator user's access key, inline policy and user** in the same session (retention ≈ minutes). Cleanup steps (automated in `S3RoundTrip.cleanup`, documented in `docs/cost_cleanup_ledger.md`):

1. List and delete every object under the bucket; abort incomplete multipart uploads.
2. Confirm no object versions or delete markers remain (versioning never enabled).
3. Delete the bucket; confirm `HeadBucket` fails.
4. Delete the operator user's access key, inline policy and the `civiclens-s3-operator` user; confirm `GetUser` fails.
5. You check the free console Bills page after 24–48 h of billing lag; the actual charge is recorded then (no paid API).

Nothing outside the dedicated bucket and operator user is touched.

# Cost and cleanup ledger

## AWS S3 (approved: revision 2 plan, $1 ceiling, Free plan unchanged)

| Item | Value |
|---|---|
| Approval | 2026-10-10, single bounded verification run with immediate cleanup; ceiling **$1**; no Cost Explorer/billing API calls; no budget alert |
| Account / principal | Profile `CIVICLENS` (root) for admin steps only; data operations by IAM user `civiclens-s3-operator` (inline prefix-only policy, no managed policies, key held in memory) |
| Region / class | us-east-1, S3 Standard |
| Bucket | `civiclens-artifacts-7206-2e99b8` (created 18:57:04 UTC, deleted by 19:06:12 UTC; lifetime ≈ 9 minutes) |
| Settings verified by read-back | Block Public Access ×4 ON; BucketOwnerEnforced; SSE-S3 (AES256) + Bucket Key; HTTPS-only deny policy; versioning never enabled; abort-incomplete-MPU-7d; policy not public |
| Objects | 848 / 125,595,516 bytes (0.117 GiB) |
| Requests recorded by the script | 849 PUT-class + 3 LIST + 16 configuration calls; 850 GET + 1,696 HEAD; 1 batch DELETE |
| Integrity | S3 FULL_OBJECT SHA-256 validated on all 848 PUTs; HEAD checksum = local SHA-256 for 848/848; downloaded bytes re-hashed: 0 mismatches. ETag was never used as SHA-256 |
| Permission checks | Operator: list/put outside prefix → AccessDenied; GetBucketPolicy → AccessDenied; plain HTTP → AccessDenied; anonymous HTTPS GET → 403 |

### Cost (computed from the recorded counts; not a bill)

| Component | Rate (us-east-1 price list v20260928230416) | Usage | Estimate |
|---|---|---|---:|
| PUT/LIST/config (Tier 1) | $0.005 / 1,000 | ≈ 868 | $0.0043 |
| GET/HEAD (Tier 2) | $0.0004 / 1,000 | ≈ 2,554 | $0.0010 |
| Storage | $0.023 / GB-month | 0.117 GB × ≈ 9 min | < $0.0001 |
| Data transfer out | 100 GB/month free allowance (worst case $0.09/GB) | 0.117 GB | $0 (worst case $0.011) |
| IAM | free | 1 user, 1 key | $0 |
| **Total** | | | **≈ $0.005 (worst case ≈ $0.016), before tax — below the $1 ceiling** |

**Actual charge: not yet observable.** AWS billing lags 24–48 h; per your instruction no paid billing API was called. To confirm, open the AWS console → Billing → Bills (free) after 2026-10-12 and record the S3 line for us-east-1 here.

### Cleanup (executed 2026-10-10 19:06 UTC, independently verified)

| Step | Result |
|---|---|
| Delete operator access key (first, independent) | deleted 1 key |
| Delete inline policy / IAM user | deleted / deleted |
| Delete objects / abort multipart / versions | 848 deleted / 0 / 0 |
| Delete bucket | deleted |
| Verification (SDK) | bucket absent, keys none, policy absent, user absent → **leftovers: none** |
| Verification (CLI, separate process) | `list-buckets` → no `civiclens*` bucket; `list-users` → no `civiclens*` user; `head-bucket` → 404 |

Remaining AWS resources from this project: **none**. The local copy of the downloaded objects is kept privately at `data/processed/s3_roundtrip/20261010T190347Z/` (git-ignored) because it fed the Databricks upload.

Recommended (your action, outside this project's scope): the `CIVICLENS` profile authenticates as the account root user; AWS recommends day-to-day work with a non-root identity and MFA on root.

## Databricks Free Edition

| Item | Value |
|---|---|
| Plan | Free Edition (no upgrade, no paid compute, no clusters created) |
| Objects created | Schema `workspace.civiclens`; managed volume `civiclens_inputs` (≈ 106 MB uploaded); 16 managed Delta tables (`smoke_*` 8, `full_*` 8); workspace folder `civiclens/` (notebook + 3 code files); 2 one-time serverless job runs |
| Cost | $0 (Free Edition quota) |
| Retention | Kept as inspectable evidence. To remove: `DROP SCHEMA workspace.civiclens CASCADE;` (drops tables and the volume) and delete the `civiclens` workspace folder |

## Other services

NYC Open Data and Census downloads: no cost, no credentials. Tableau Desktop Public Edition: free; nothing published.

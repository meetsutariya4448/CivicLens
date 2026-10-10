# Implementation log

Chronological record of what was executed, what failed and how it was repaired. Times are UTC. Environment: Apple M1 Pro (arm64, 10 cores, 32 GB RAM, 191 GiB free at start), macOS 26.6.2.

## 2026-10-10 — Phase 1 (M0–M1)

| Time (UTC) | Step | Outcome |
|---|---|---|
| 16:20 | Workspace inspection | `~/Desktop/CivicLens` existed and was empty; no prior repository. Blueprint (13 docs + 3 JSON records) read in full. |
| 16:22 | Tooling inventory | Anaconda Python 3.11.7 (not used), Oracle JDK 22/25 (unsupported by Spark 4.0 docs' tested matrix → not used), Homebrew, AWS CLI 2.36.31 (**no credentials configured**), no Databricks CLI/config, **no Tableau installed**, Docker present (unused). |
| 16:25 | Source/API reachability | NYC count query OK: **22,749,152** rows (blueprint: 22,737,981 on 2026-10-10 00:48 UTC; source grows daily). Census API data query still redirects to `missing_key.html`. Official ACS table-based summary file `acsdt5y2024-b01003.dat` and `Geos20245YR.txt` are downloadable without a key → bulk route chosen. |
| 16:27 | Environment | `brew install uv openjdk@17` → OpenJDK 17.0.20.1 (arm64). `uv` CPython 3.12.15 venv `.venv`. Hashed lock `requirements.lock` via `uv pip compile --generate-hashes`. Pins: pyspark 4.0.4 (latest 4.0.x), duckdb 1.5.6, pandas 2.3.3 (held < 3 for PySpark 4.0/lifelines compatibility), numpy 2.3.5, pyarrow 26.0.0, lifelines 0.30.3, scipy 1.18.1. |
| 16:29 | Spark smoke test #1 | **FAIL** `PYTHON_VERSION_MISMATCH`: Spark workers resolved Anaconda 3.11. Repair: `civiclens.config.spark_env()` pins `PYSPARK_PYTHON`/`PYSPARK_DRIVER_PYTHON` to the venv interpreter. |
| 16:30 | Spark smoke test #2 | **FAIL** `dst_flags_match_python=False`: naive Python datetimes used for the DST dimension were shifted by the driver's local zone when Spark created the DataFrame. Repair: transitions passed as strings and cast explicitly with `to_timestamp_ntz`; session time zone fixed to UTC. |
| 16:31 | Spark smoke test #3 | **PASS** all 7 checks (invalid/null casts, DST flags = zoneinfo, Parquet round trip count/schema, Spark = DuckDB SQL). Spark startup 2.96 s. Record: `artifacts/env_smoke.json`. |
| 16:40 | M0 freeze | `config/analysis.yaml` + `docs/analysis_plan.md` written before any request-level outcome data was acquired; committed (hash below). |
| 16:35 | Source revalidation | 44 business columns, all 11 projection fields present; source rows 22,749,152 (+11,171 vs blueprint); **HEAT 2024 = 264,750 (unchanged)**; status Closed 261,783 / Open 2,967 (unchanged); descriptor query succeeded (timed out in planning): APARTMENT ONLY 90,109, ENTIRE BUILDING 174,641; rowsUpdatedAt 2026-10-10 01:38:17 UTC. Note: metadata `columns` array has 48 entries including 4 system columns. |
| 16:36 | Feasibility sample (3 days incl. both DST days) | 2,780 rows, 3/3 stable; contract passed (no dup/missing IDs, strict timestamp format, expected vocabularies). 58 created times in the 2024-11-03 ambiguous hour; **0 in the 2024-03-10 nonexistent hour** (consistent with NY-local assumption A5). |
| 16:36–16:38 | Main cohort `heat2024_20261010T163633Z` | 264,750 rows, 366/366 day partitions stable, revision unchanged, partition sum = scope count pre & post. 101.9 MB raw JSON / 4.77 MB gz. Cutoff C = 2026-10-09 00:00 NY (update-day midnight < acquisition-day midnight). |
| 16:39 | Recent cohort `recent60_20261010T163856Z` | Created [2026-08-10, 2026-10-09) NY; 11,056 rows; 60/60 stable. |
| 16:40 | Engineering scope measured before download | All-311 created 2024: **3,456,770** rows. Estimated 1.33 GB raw JSON (385 B/row measured on cohort), est. 60–200 MB gz; < 5 GB ceiling; RAM 32 GB adequate → acquisition approved under doc 05 ladder. |
| 16:40–16:45 | Engineering extraction `all311_2024_20261010T163935Z` | **3,456,770 rows**, 366/366 stable, partition sum = scope count pre & post; 1,292,226,208 raw bytes / 99,841,464 gz bytes; 288.7 s. |
| 16:44 | Census bulk acquisition | `acsdt5y2024-b01003.dat` (18,313,708 B, Last-Modified 2026-01-29) + `Geos20245YR.txt` (90,707,242 B); 5 county rows validated (names, FIPS, GEOID, positive estimates). All 5 MOEs = −555555555 (controlled estimate). |
| 16:50 | DuckDB SQL chain 01–06 on main cohort | Full-cohort identity audit (planning gate): 264,750 occurrences, 264,750 distinct keys, 0 rejects/conflicts/redundancies. Vocabulary: 2 descriptors, 3 channels, 5 boroughs, 2 statuses. 58 DST-ambiguous creations quarantined. Partition recon initially flagged 5 zero-row days (bug: empty partitions had no loaded row) → fixed to reconcile empty partitions explicitly. Zero-row days: 2024-04-11..14, 2024-07-13. |
| 17:05 | Outcome-blind addendum frozen | Support/coverage computed from counts/weeks only; both primary contrasts → standardize. Committed before survival estimators were run on real data. |
| 19:36 | Clean reproduction attempt #1 (fresh clone + new venv from lock) | **FAIL**: `OutOfMemoryError: Java heap space` in the engineering stage. Cause: the combined `all` stage started the Spark JVM for the smoke test with the default 1 GB heap; a later session's `spark.driver.memory=12g` was silently ignored. Repair: Spark stages run in fresh subprocesses; `get_spark` now raises if the live JVM's driver memory differs from the configured value. |
| 19:55 | Clean reproduction comparison #1 | Found (a) nondeterministic row order in exported aggregates (parallel GROUP BY) → all exports now `ORDER BY ALL`; (b) workbook sheet ids used Python's randomized `hash()` → SHA-256-derived ids; (c) **real bug**: dashboard `coverage_group_a/b` were read by row position from an unordered table, so groups could be swapped → explicit group labels. |

## Tableau opening repair (user-reported D2E8DA72)

Tableau Public 2026.2.3 rejected the generated workbook's six bare worksheet
`simple-id` elements and two empty `slices` elements. The generator and workbook
now omit the unsupported identifiers and omit `slices` on unfiltered sheets
(the reported schema requires one or more columns when this element exists).
The earlier SHA-256 identifiers are therefore no longer emitted in this base
18.1 workbook format.

Validation: two targeted regression cases pass, all five aggregate-grain checks
pass, and a parsed before/after comparison confirms that every other workbook
element, attribute and text value is unchanged. The saved workbook exactly
matches the generator. Evidence: `artifacts/tableau_xml_repair.json`. Opening,
rendering, packaging and image export in the Tableau application remain pending
the user's retry; these checks do not establish that the workbook renders.

On retry Tableau reported `2805CF18`: dashboard sheet "1 Volume and case mix"
had no visual representation. The dashboard window had an empty `viewpoints`
list. Its six named worksheet viewpoints and each worksheet window's own
viewpoint are now emitted, following the structure in Tableau Public's bundled
`PerformanceRecording_new.twb`. Three targeted regression cases pass, including
a cross-reference check of dashboard zones, worksheets, worksheet windows and
dashboard viewpoints. Actual generated references and all five aggregate-grain
checks also pass. Chart definitions, source connections and dashboard zones are
unchanged beyond the earlier schema repairs. Application opening/rendering and
export remain pending the user's retry.

The next user screenshot showed `3C242D89`: Tableau Public requires extracts;
`borough_rates_quality` still used a live CSV connection. The project now pins
Tableau Hyper API `0.0.26479`, with no other dependency version changes. The
generator creates six real Hyper extracts in `dashboard/data/extracts/` before
writing the workbook and enables each extract connection. Only the six reviewed
aggregate exports are used, never request-level records. Telemetry is disabled.
Every extract is read back and its entire row multiset compared to the source
values, preserving nulls and duplicate rows. All six comparisons pass (10,515
rows in total), all five chart-grain checks pass, and four targeted regression
tests pass, including a real Hyper round trip with nullable text, nullable
numbers, integers and booleans. Evidence: `artifacts/tableau_extract_repair.json`.
This is local extract/API verification; application rendering, packaged saving
and image export still require the user's retry. The earlier clean reproduction
record predates these Tableau repairs.

The user's next screenshot confirms that the workbook opens in Tableau Public
and the visible volume, survival, RMST and comparison charts render. The rate
and quality panels are partially below the visible window; the Show Me panel
also covers the right side. Opening evidence is saved separately as
`artifacts/tableau_diagnostics/opened_dashboard.png`. This screenshot is not a
native dashboard export. Packaged-workbook verification and review of the full
exported dashboard remain pending.

## Packaged workbook inspection (2026-10-10, after the user's save)

The user saved `dashboard/CivicLens.twbx` from Tableau Public 2026.2.3 (source-build 20262.26.0912.1023, workbook version 18.1). Inspection (`artifacts/tableau_twbx_inspection.json`): the package contains only `CivicLens.twb` and the six aggregate `.hyper` extracts — no CSVs, no request-level data. Each embedded extract was read with Hyper API 0.0.26479 and compared to its reviewed CSV: identical columns and identical row multisets for all six (10,515 rows). The embedded workbook has 6 worksheets, 1 dashboard, 6 enabled extract connections and the preset filters (`P1_ALL_2024`, `P2_BOROUGH`, `raw KM`, `RMST30`, `KM (mature cohort)`). No forbidden field names, 0 source request keys, no credentials. A `key=` scanner hit is Tableau's default `semantic-value key='[Country].[Name]'` locale metadata (false positive). Six `directory=` attributes contain the local macOS home path — acceptable locally, to be removed before any publication. The Tableau repairs made by the parallel session (removed `simple-id`/empty `slices`, added viewpoints, Hyper extracts) were preserved unchanged.

## Tableau preview (2026-10-10 ~22:45 UTC)

Tableau Public 2026.2.3 offered no Dashboard → Export Image, Copy Image or Print-to-PDF route. With the user's agreement the preview is a macOS screen capture of Tableau's own rendering of the full 1600 × 1300 dashboard (`dashboard/previews/dashboard_screen_capture.png`, 2560 × 1440, copied from the user's Desktop). Reviewed against the tables: all six panels render; panel 1 status bar `SUM(n) = 264,613` equals the published (suppressed) composition total; interval, contrast, rate and quality values match their CSVs; nothing request-level is visible. Cosmetic items (missing point labels on interval bars, default axis titles, no channel legend on the dashboard, an active selection highlight) are recorded, not fixed, because the user asked to preserve the current workbook. Tableau gate: PASS for local workbook, packaged extracts and reviewed preview; publication not performed.

## Phases 3–5 summary (2026-10-10, UTC)

| Time | Step | Outcome |
|---|---|---|
| 17:05–17:40 | Estimators + known-truth tests | 26 survival/standardization/bootstrap tests (1 fixture error corrected). Real data: SQL/Python risk sets identical; lifelines parity ≤ 2.1e-13; mature identities hold; expanded-row vs sufficient-statistic replicates ≤ 4.7e-14 |
| 17:40–18:00 | Primary contrasts, sensitivities, recent cohort, rates, simulation | Results in `reports/tables`; invalid-replicate mask scope bug fixed (D08); recent-cohort rule fixed before analysis (D07); informative-censoring scenario strengthened (synthetic design only) |
| 18:00–18:20 | Figures | 7 figures; visual review fixed caption overlap, gridlines, clipped labels |
| 18:20–18:45 | Local PySpark engineering | 3,456,770 rows; Spark ingest = Python loader; 9 tables identical to DuckDB; matched benchmark (DuckDB faster on all workloads); Databricks-portable refactor (`_metadata.file_path`, lazy config) re-verified |
| 18:45–18:55 | AWS plan → approval | Plan rev. 1 approved, then revised at user request to $1 ceiling, no billing APIs, root-for-admin-only with an IAM-user operator (root cannot assume roles); cleanup hardened per user conditions; approved |
| 18:55 | S3 attempt #1 | Failed at first STS client (`botocore[crt]` missing for `aws login`); no resources created (CLI-verified); cleanup crash on client creation fixed and tested |
| 18:57–19:06 | S3 round trip | 848 objects / 125.6 MB; S3 SHA-256 validated; re-download 0 mismatches; 4 expected denials + anonymous 403; bucket/objects/key/policy/user deleted, verified by SDK and CLI |
| 19:08–19:16 | Databricks smoke | Schema + managed volume created; 371 files / 5.39 MB uploaded from the S3-downloaded copy; serverless job SUCCESS (DBR 19.9.x Photon, Spark 4.2.0); exact parity with local Spark |
| 19:16–19:27 | Databricks full | 371 files / 100.4 MB; 3,456,770 rows → 8 managed Delta tables; schema probes rejected (DELTA_METADATA_MISMATCH, CAST_INVALID_INPUT); idempotent rebuild 0-row difference; exact parity |
| 19:30–20:10 | Test layers + reproduction | test_data/test_sql/test_pipeline/test_platform; reproduction attempts #1–#3 (fixes logged above) |
| 20:10–21:30 | Reports and number audit | Closed-only comparator bug found and fixed (D12); 35/35 claims audited |
| 21:30–22:50 | Tableau | Parallel-session XML/extract repairs preserved; `.twbx` inspected; preview capture reviewed |
| 22:55 | Final clean reproduction | Commit `e2d58b7`: 49 byte-identical, 6 within tolerance, engine parity |

# Benchmark report — DuckDB vs local PySpark on identical inputs

**Bottom line:** on this one Mac, DuckDB was 6× to 64× faster than local Spark for every matched workload. That is a valid result: local Spark pays JVM, scheduling and shuffle overheads that only pay off on clusters or much larger data. No distributed-speed claim is made.

## Setup

| Item | Value |
|---|---|
| Hardware | Apple M1 Pro, 10 cores, 32 GB RAM, macOS 26.6.2 |
| Input | `all311_2024_20261010T163935Z` `source_pages`: 3,456,770 rows, 366 zstd Parquet files, 91.7 MB (from 99.8 MB gzipped / 1.29 GB raw JSON) |
| DuckDB | 1.5.6, `SET threads = 8`, in-process |
| Spark | 4.0.4, `local[8]`, driver 12 GB, 32 shuffle partitions, AQE on, ANSI on, OpenJDK 17.0.20.1 |
| Protocol | Same files and semantics for both; outputs checked equal **before** timing; 1 cold run (first in a fresh engine session) + 3 warm runs; median and range reported; Spark session start timed separately |
| Cache | OS page cache warm for all runs (no privileged cache purge was possible) |

## Results (seconds)

| Workload | DuckDB warm median (range) | Spark warm median (range) | Spark cold | Spark / DuckDB | Results equal |
|---|---:|---:|---:|---:|:---:|
| W1 projected scan + filter + group (agency × month) | 0.050 (0.044–0.057) | 0.438 (0.420–0.697) | 2.81 | 8.8× | yes |
| W2 key validation (rows, distinct keys, null keys) | 0.075 (0.061–0.085) | 1.092 (0.904–1.098) | 2.94 | 14.6× | yes |
| W3 small-dimension join (borough → county → ACS) | 0.033 (0.033–0.042) | 2.120 (2.076–2.525) | 3.59 | 64× | yes |
| W4 full canonical pipeline → Parquet (dedup/conflict ledger, DST localization, quality reasons, dispositions, cohort; 3 outputs written) | 5.96 (5.73–6.15) | 35.66 (35.03–38.85) | 45.58 | 6.0× | yes (3,456,770 rows each; row-level parity verified separately) |

Spark session start: 3.8 s. Peak memory: Spark JVM 6.6 GB (sampled via `ps`); the Python process hosting DuckDB peaked at 10.5 GB over the whole session (includes earlier pandas work), so memory figures are indicative, not a controlled comparison.

## Related measured runs (not part of the controlled benchmark)

| Run | Scope | Time |
|---|---|---|
| Spark engineering job (raw JSON ingest 10.6 s; transform + month-partitioned writes of 8 outputs 122.5 s) | 3,456,770 rows | 142.8 s total |
| DuckDB SQL chain 01–03 + 10, in memory (no Parquet writes) | 3,456,770 rows | 7.1 s |
| Databricks Free Edition serverless job (ingest + transform + 8 managed Delta writes + Delta tests) | 3,456,770 rows | 273 s execution |

Databricks and local timings use different hardware and include different work; they are not an engine-speed comparison. Raw data: `artifacts/private/benchmark.json`, `artifacts/private/engineering_evidence.json` (private, aggregate-only content).

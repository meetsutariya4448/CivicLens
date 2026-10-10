"""Source-to-canonical contract: frozen pages → ``source_pages`` → DuckDB SQL.

``build_source_pages`` streams each hash-verified raw page into a typed Parquet
part (one per partition day) at the grain ``(snapshot_id, page_id,
row_ordinal)``. All source values stay raw strings; parsing happens in SQL so
DuckDB and Spark apply the same documented rules. Records that are not JSON
objects or contain fields outside the projection are kept and flagged (they
become structural rejects), never silently dropped.

``SqlRunner`` executes the numbered ``sql/*.sql`` files in DuckDB with typed
session variables (``getvariable``) instead of string-formatted literals.
"""
from __future__ import annotations

import gzip
import json
import re
import time
from pathlib import Path

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq

from civiclens.acquire import AcquisitionError, sha256_bytes, sha256_file
from civiclens.config import DATA_PROCESSED, DATA_RAW, PRIVATE, SQL_DIR, load_config
from civiclens.time import dst_transition_rows

RAW_FIELDS = ["unique_key", "created_date", "closed_date", "agency", "agency_name", "complaint_type",
              "descriptor", "status", "borough", "open_data_channel_type",
              "resolution_action_updated_date"]

SOURCE_SCHEMA = pa.schema(
    [("snapshot_id", pa.string()), ("partition_id", pa.string()), ("page_id", pa.string()),
     ("row_ordinal", pa.int32()), ("is_object", pa.bool_()), ("extra_keys", pa.string())]
    + [(f, pa.string()) for f in RAW_FIELDS]
)


def manifest_path(snapshot_id: str) -> Path:
    return PRIVATE / "manifests" / snapshot_id / "manifest.json"


def load_manifest(snapshot_id: str) -> dict:
    return json.loads(manifest_path(snapshot_id).read_text())


def source_pages_dir(snapshot_id: str) -> Path:
    return DATA_PROCESSED / snapshot_id / "source_pages"


def _value(v):
    if v is None:
        return None
    return v if isinstance(v, str) else json.dumps(v)


def build_source_pages(snapshot_id: str, force: bool = False) -> dict:
    man = load_manifest(snapshot_id)
    out = source_pages_dir(snapshot_id)
    done_marker = out / "_SUCCESS.json"
    if done_marker.exists() and not force:
        return json.loads(done_marker.read_text())
    out.mkdir(parents=True, exist_ok=True)
    t0 = time.perf_counter()
    rows_total = 0
    parts = []
    allowed = set(RAW_FIELDS)
    for part in man["partitions"]:
        if part["status"] != "stable":
            raise AcquisitionError(f"partition {part['partition_id']} unstable; not loading")
        cols = {k: [] for k in SOURCE_SCHEMA.names}
        for pg in part["pages"]:
            fp = DATA_RAW / pg["file"]
            raw = gzip.decompress(fp.read_bytes())
            if sha256_bytes(raw) != pg["raw_sha256"]:
                raise AcquisitionError(f"raw hash mismatch for {pg['page_id']}")
            data = json.loads(raw)
            if len(data) != pg["rows"]:
                raise AcquisitionError(f"row count mismatch for {pg['page_id']}")
            for i, rec in enumerate(data):
                is_obj = isinstance(rec, dict)
                rec_d = rec if is_obj else {}
                extra = sorted(set(rec_d) - allowed)
                cols["snapshot_id"].append(snapshot_id)
                cols["partition_id"].append(part["partition_id"])
                cols["page_id"].append(pg["page_id"])
                cols["row_ordinal"].append(i)
                cols["is_object"].append(is_obj)
                cols["extra_keys"].append(json.dumps(extra) if extra else None)
                for f in RAW_FIELDS:
                    cols[f].append(_value(rec_d.get(f)))
        tbl = pa.table(cols, schema=SOURCE_SCHEMA)
        fp = out / f"partition_id={part['partition_id']}.parquet"
        pq.write_table(tbl, fp, compression="zstd")
        rows_total += tbl.num_rows
        parts.append({"partition_id": part["partition_id"], "rows": tbl.num_rows,
                      "bytes": fp.stat().st_size, "sha256": sha256_file(fp)})
    if rows_total != man["rows_acquired"]:
        raise AcquisitionError(f"loaded {rows_total} != manifest {man['rows_acquired']}")
    rec = {"snapshot_id": snapshot_id, "rows": rows_total, "files": len(parts),
           "bytes": sum(p["bytes"] for p in parts), "seconds": round(time.perf_counter() - t0, 1),
           "parts": parts}
    done_marker.write_text(json.dumps(rec, indent=1))
    return rec


class SqlRunner:
    """Run numbered SQL files against a DuckDB database with typed variables."""

    def __init__(self, db_path: Path | str = ":memory:", threads: int | None = None):
        self.con = duckdb.connect(str(db_path))
        if threads:
            self.con.execute(f"SET threads = {int(threads)}")
        self.con.execute("SET TimeZone = 'UTC'")
        self.timings: dict[str, float] = {}

    def set_vars(self, **kw) -> None:
        for k, v in kw.items():
            if not re.fullmatch(r"[a-z_][a-z0-9_]*", k):
                raise ValueError(k)
            self.con.execute(f"SET VARIABLE {k} = ?", [v])

    def register_dst(self, first_year: int = 2019, last_year: int = 2027) -> None:
        rows = dst_transition_rows(first_year, last_year)
        self.con.execute("CREATE OR REPLACE TABLE dst_dim (year INTEGER, dst_start_local TIMESTAMP, "
                         "dst_end_local TIMESTAMP, std_offset_hours INTEGER, dst_offset_hours INTEGER)")
        self.con.executemany("INSERT INTO dst_dim VALUES (?, CAST(? AS TIMESTAMP), CAST(? AS TIMESTAMP), ?, ?)",
                             [(r["year"], r["dst_start_local"], r["dst_end_local"],
                               r["std_offset_hours"], r["dst_offset_hours"]) for r in rows])

    def register_source(self, snapshot_id: str, view: str = "source_pages") -> None:
        d = source_pages_dir(snapshot_id)
        # read_parquet requires a constant path; the path is project-controlled, not user input.
        path = str(d / "*.parquet").replace("'", "''")
        self.con.execute(f"CREATE OR REPLACE VIEW {view} AS SELECT * FROM read_parquet('{path}')")

    def register_manifest(self, snapshot_id: str) -> None:
        man = load_manifest(snapshot_id)
        self.con.execute("CREATE OR REPLACE TABLE manifest_partitions (partition_id VARCHAR, "
                         "status VARCHAR, rows BIGINT, pages INTEGER, pages_nonempty INTEGER)")
        self.con.executemany("INSERT INTO manifest_partitions VALUES (?, ?, ?, ?, ?)",
                             [(p["partition_id"], p["status"], p["rows"], len(p["pages"]),
                               sum(1 for pg in p["pages"] if pg["rows"] > 0))
                              for p in man["partitions"]])

    def run_file(self, name: str) -> None:
        sql = (SQL_DIR / name).read_text()
        t0 = time.perf_counter()
        self.con.execute(sql)
        self.timings[name] = round(time.perf_counter() - t0, 3)

    def df(self, q: str, params: list | None = None):
        return self.con.execute(q, params or []).df()

    def scalar(self, q: str, params: list | None = None):
        return self.con.execute(q, params or []).fetchone()[0]


def status_sets(cfg: dict | None = None) -> tuple[list[str], list[str]]:
    cfg = cfg or load_config()
    sv = cfg["status_vocabulary"]
    return sv["closed"], sv["clearly_nonclosed"]

"""Bounded, partitioned, provenance-recording acquisition from NYC Open Data.

Design (blueprint 02/05/07 T1):
* One partition = one New York local creation day, half-open
  ``[day 00:00, next day 00:00)`` in source floating time.
* Explicit minimal projection; deterministic ``$order=created_date,unique_key``.
* Per partition: metadata revision + count before, ordered pages, count +
  revision after. A partition is *stable* only if pre-count = post-count =
  acquired rows and the revision did not change; otherwise it is retried and,
  if still unstable, recorded as unstable (never merged silently).
* Exact response bytes are stored gzip-compressed (mtime=0) with SHA-256 of
  the raw bytes and of the file. Retries with bounded exponential backoff and
  Retry-After for 429/5xx; timeouts on every request.
* No secrets in URLs: an optional ``NYC_APP_TOKEN`` env var is sent as the
  ``X-App-Token`` header and never logged.

A mutable API extraction is not an atomic snapshot; manifests record the
extraction interval so that analyses reproduce from the frozen files.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import os
import random
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

import requests

from civiclens.config import DATA_RAW, PRIVATE, load_config

NY = ZoneInfo("America/New_York")
USER_AGENT = "CivicLens-research/1.0 (bounded academic extraction)"
RETRY_STATUS = {429, 500, 502, 503, 504}


class AcquisitionError(RuntimeError):
    pass


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat()


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def sha256_file(p: Path, chunk: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for blk in iter(lambda: f.read(chunk), b""):
            h.update(blk)
    return h.hexdigest()


def redact(url: str) -> str:
    """Remove any credential-like query parameters before logging."""
    for key in ("$$app_token", "key", "token", "app_token"):
        if f"{key}=" in url:
            import re
            url = re.sub(rf"({re.escape(key)}=)[^&]+", r"\1REDACTED", url)
    return url


@dataclass
class HttpResult:
    url: str
    status: int
    body: bytes
    attempts: int
    elapsed_s: float
    retrieved_utc: str


class SodaClient:
    def __init__(self, cfg: dict | None = None, session: requests.Session | None = None):
        cfg = cfg or load_config()
        a = cfg["acquisition"]
        self.resource_url = cfg["source"]["resource_url"]
        self.metadata_url = cfg["source"]["metadata_url"]
        self.timeout = a["timeout_seconds"]
        self.max_retries = a["max_retries"]
        self.backoff = a["backoff_base_seconds"]
        self.max_backoff = a["max_backoff_seconds"]
        self.session = session or requests.Session()
        self.session.headers["User-Agent"] = USER_AGENT
        tok = os.environ.get("NYC_APP_TOKEN")
        if tok:
            self.session.headers["X-App-Token"] = tok
        self.sleep = time.sleep

    def get(self, url: str) -> HttpResult:
        attempts = 0
        t0 = time.perf_counter()
        last_err = None
        while attempts <= self.max_retries:
            attempts += 1
            try:
                r = self.session.get(url, timeout=self.timeout)
            except (requests.Timeout, requests.ConnectionError) as e:
                last_err = f"{type(e).__name__}"
                self._backoff(attempts, None)
                continue
            if r.status_code == 200:
                return HttpResult(redact(url), 200, r.content, attempts,
                                  round(time.perf_counter() - t0, 3), utcnow())
            if r.status_code in RETRY_STATUS:
                last_err = f"HTTP {r.status_code}"
                self._backoff(attempts, r.headers.get("Retry-After"))
                continue
            raise AcquisitionError(f"HTTP {r.status_code} for {redact(url)}: {r.text[:300]}")
        raise AcquisitionError(f"retries exhausted ({last_err}) for {redact(url)}")

    def _backoff(self, attempt: int, retry_after: str | None) -> None:
        if retry_after:
            try:
                wait = min(float(retry_after), self.max_backoff)
            except ValueError:
                wait = self.max_backoff
        else:
            wait = min(self.max_backoff, self.backoff * (2 ** (attempt - 1))) + random.uniform(0, 1)
        self.sleep(wait)

    def query_url(self, params: dict) -> str:
        return f"{self.resource_url}?{urlencode(params)}"

    def metadata(self) -> tuple[dict, HttpResult]:
        res = self.get(self.metadata_url)
        return json.loads(res.body), res

    def count(self, where: str) -> tuple[int, HttpResult]:
        res = self.get(self.query_url({"$select": "count(*) as n", "$where": where}))
        return int(json.loads(res.body)[0]["n"]), res


def soql_quote(s: str) -> str:
    return "'" + s.replace("'", "''") + "'"


def day_where(base_where: str | None, day: date) -> str:
    lo = f"{day.isoformat()}T00:00:00"
    hi = f"{(day + timedelta(days=1)).isoformat()}T00:00:00"
    w = f"created_date >= '{lo}' AND created_date < '{hi}'"
    return f"{base_where} AND {w}" if base_where else w


def window_where(base_where: str | None, lo_local: str, hi_local: str) -> str:
    w = f"created_date >= '{lo_local}' AND created_date < '{hi_local}'"
    return f"{base_where} AND {w}" if base_where else w


def cohort_base_where(cohort: str, cfg: dict) -> str | None:
    if cohort in ("main", "sample", "recent"):
        m = cfg["cohorts"]["main"]
        return f"agency={soql_quote(m['agency'])} AND complaint_type={soql_quote(m['complaint_type'])}"
    if cohort == "engineering":
        return None
    raise ValueError(cohort)


def ny_midnight_floor(ts_utc: datetime) -> datetime:
    loc = ts_utc.astimezone(NY)
    return datetime(loc.year, loc.month, loc.day, tzinfo=NY)


def compute_cutoff(acq_start_utc: datetime, rows_updated_at_epoch: int | None) -> dict:
    """C = min(NY midnight of acquisition-start day, NY midnight of update day)."""
    a = ny_midnight_floor(acq_start_utc)
    rec = {"acquisition_start_utc": acq_start_utc.isoformat(),
           "acquisition_start_ny_midnight": a.isoformat()}
    if rows_updated_at_epoch:
        upd = datetime.fromtimestamp(rows_updated_at_epoch, tz=timezone.utc)
        u = ny_midnight_floor(upd)
        rec.update({"rows_updated_at_epoch": rows_updated_at_epoch,
                    "rows_updated_at_utc": upd.isoformat(),
                    "rows_updated_ny_midnight": u.isoformat()})
        c = min(a, u)
        rec["rule_applied"] = "min(acquisition-start NY midnight, update NY midnight)"
    else:
        c = a
        rec["rule_applied"] = "fallback: acquisition-start NY midnight (update metadata unavailable)"
    rec["cutoff_ny_local"] = c.replace(tzinfo=None).isoformat()
    rec["cutoff_utc"] = c.astimezone(timezone.utc).isoformat()
    return rec


@dataclass
class PartitionResult:
    partition_id: str
    where: str
    attempts: list = field(default_factory=list)
    status: str = "pending"
    rows: int = 0
    pages: list = field(default_factory=list)


class Acquirer:
    def __init__(self, snapshot_id: str, cohort: str, cfg: dict | None = None,
                 client: SodaClient | None = None, raw_root: Path | None = None,
                 manifest_root: Path | None = None):
        self.cfg = cfg or load_config()
        self.snapshot_id = snapshot_id
        self.cohort = cohort
        self.client = client or SodaClient(self.cfg)
        self.raw_dir = (raw_root or DATA_RAW) / snapshot_id
        self.manifest_dir = (manifest_root or PRIVATE / "manifests") / snapshot_id
        self.fields = self.cfg["acquisition"]["fields"]
        self.page_size = self.cfg["acquisition"]["page_size"]
        self.order = self.cfg["acquisition"]["order"]
        self.max_unstable_retries = self.cfg["acquisition"]["unstable_partition_retries"]
        self._lock = threading.Lock()

    # -- single partition -------------------------------------------------
    def _revision(self) -> int | None:
        meta, _ = self.client.metadata()
        return meta.get("rowsUpdatedAt")

    def acquire_partition(self, partition_id: str, where: str) -> dict:
        part_dir = self.raw_dir / partition_id
        attempts = []
        for attempt in range(1, self.max_unstable_retries + 2):
            rec = {"attempt": attempt, "started_utc": utcnow()}
            rec["revision_before"] = self._revision()
            rec["count_before"], _ = self.client.count(where)
            pages, rows_total, prev_last = [], 0, None
            order_ok, boundary_ok = True, True
            offset = 0
            page_no = 0
            tmp_pages = []
            while True:
                params = {"$select": ",".join(self.fields), "$where": where,
                          "$order": self.order, "$limit": self.page_size, "$offset": offset}
                res = self.client.get(self.client.query_url(params))
                data = json.loads(res.body)
                n = len(data)
                keys = [(d.get("created_date", ""), d.get("unique_key", "")) for d in data]
                if keys != sorted(keys):
                    order_ok = False
                if prev_last is not None and keys and keys[0] <= prev_last:
                    boundary_ok = False
                if keys:
                    prev_last = keys[-1]
                tmp_pages.append((page_no, res, n))
                rows_total += n
                page_no += 1
                if n < self.page_size:
                    break
                offset += self.page_size
            rec["revision_after"] = self._revision()
            rec["count_after"], _ = self.client.count(where)
            rec["rows_acquired"] = rows_total
            rec["order_ok"] = order_ok
            rec["page_boundary_ok"] = boundary_ok
            rec["finished_utc"] = utcnow()
            stable = (rec["count_before"] == rec["count_after"] == rows_total
                      and rec["revision_before"] == rec["revision_after"]
                      and order_ok and boundary_ok)
            rec["stable"] = stable
            attempts.append(rec)
            if stable:
                part_dir.mkdir(parents=True, exist_ok=True)
                for page_no, res, n in tmp_pages:
                    fp = part_dir / f"page_{page_no:04d}.json.gz"
                    with open(fp, "wb") as fh:
                        with gzip.GzipFile(fileobj=fh, mode="wb", mtime=0, compresslevel=6) as gz:
                            gz.write(res.body)
                    pages.append({
                        "page_id": f"{partition_id}/p{page_no:04d}",
                        "file": str(fp.relative_to(self.raw_dir.parent)),
                        "rows": n,
                        "raw_bytes": len(res.body),
                        "raw_sha256": sha256_bytes(res.body),
                        "file_bytes": fp.stat().st_size,
                        "file_sha256": sha256_file(fp),
                        "http_attempts": res.attempts,
                        "elapsed_s": res.elapsed_s,
                        "retrieved_utc": res.retrieved_utc,
                        "query_url": res.url,
                    })
                return {"partition_id": partition_id, "where": where, "status": "stable",
                        "rows": rows_total, "pages": pages, "attempts": attempts}
        return {"partition_id": partition_id, "where": where, "status": "unstable",
                "rows": None, "pages": [], "attempts": attempts}

    # -- many partitions -------------------------------------------------
    def run(self, partitions: list[tuple[str, str]], scope_where: str, workers: int = 4,
            extra: dict | None = None) -> dict:
        self.raw_dir.mkdir(parents=True, exist_ok=True)
        self.manifest_dir.mkdir(parents=True, exist_ok=True)
        start = datetime.now(timezone.utc)
        meta_before, meta_res = self.client.metadata()
        (self.manifest_dir / "metadata_before.json").write_bytes(meta_res.body)
        scope_before, _ = self.client.count(scope_where)
        results: dict[str, dict] = {}
        with ThreadPoolExecutor(max_workers=workers) as ex:
            futs = {ex.submit(self.acquire_partition, pid, w): pid for pid, w in partitions}
            for i, fut in enumerate(as_completed(futs), 1):
                pid = futs[fut]
                results[pid] = fut.result()
                if i % 25 == 0 or i == len(partitions):
                    print(f"[{self.snapshot_id}] {i}/{len(partitions)} partitions", flush=True)
        meta_after, meta_res2 = self.client.metadata()
        (self.manifest_dir / "metadata_after.json").write_bytes(meta_res2.body)
        scope_after, _ = self.client.count(scope_where)
        end = datetime.now(timezone.utc)
        parts = [results[pid] for pid, _ in partitions]
        acquired = sum(p["rows"] or 0 for p in parts)
        manifest = {
            "snapshot_id": self.snapshot_id,
            "cohort": self.cohort,
            "dataset_id": self.cfg["source"]["dataset_id"],
            "projection": self.fields,
            "order": self.order,
            "page_size": self.page_size,
            "partition_unit": self.cfg["acquisition"]["partition_unit"],
            "scope_where": scope_where,
            "extraction_interval_utc": [start.isoformat(), end.isoformat()],
            "metadata_before": {"rowsUpdatedAt": meta_before.get("rowsUpdatedAt"),
                                "viewLastModified": meta_before.get("viewLastModified"),
                                "sha256": sha256_bytes(meta_res.body),
                                "columns": len(meta_before.get("columns", []))},
            "metadata_after": {"rowsUpdatedAt": meta_after.get("rowsUpdatedAt"),
                               "viewLastModified": meta_after.get("viewLastModified"),
                               "sha256": sha256_bytes(meta_res2.body)},
            "scope_count_before": scope_before,
            "scope_count_after": scope_after,
            "rows_acquired": acquired,
            "partitions_total": len(parts),
            "partitions_stable": sum(p["status"] == "stable" for p in parts),
            "partitions_unstable": [p["partition_id"] for p in parts if p["status"] != "stable"],
            "partition_sum_equals_scope_before": acquired == scope_before,
            "partition_sum_equals_scope_after": acquired == scope_after,
            "files": sum(len(p["pages"]) for p in parts),
            "raw_bytes": sum(pg["raw_bytes"] for p in parts for pg in p["pages"]),
            "file_bytes": sum(pg["file_bytes"] for p in parts for pg in p["pages"]),
            "partitions": parts,
        }
        if extra:
            manifest.update(extra)
        manifest["manifest_note"] = ("Ordered, partition-reconciled extraction from a mutable live API. "
                                     "Not an atomic historical snapshot; reproduce from these frozen files.")
        (self.manifest_dir / "manifest.json").write_text(json.dumps(manifest, indent=1, default=str))
        return manifest


def day_partitions(base_where: str | None, first: date, last_exclusive: date) -> list[tuple[str, str]]:
    out = []
    d = first
    while d < last_exclusive:
        out.append((d.isoformat(), day_where(base_where, d)))
        d += timedelta(days=1)
    return out


def load_pages(snapshot_dir: Path, manifest: dict, verify: bool = True):
    """Yield (page_id, row_ordinal, record) from frozen files, verifying hashes."""
    for part in manifest["partitions"]:
        for pg in part["pages"]:
            fp = snapshot_dir.parent / pg["file"]
            raw = gzip.decompress(fp.read_bytes())
            if verify and sha256_bytes(raw) != pg["raw_sha256"]:
                raise AcquisitionError(f"raw hash mismatch for {pg['page_id']}")
            for i, rec in enumerate(json.loads(raw)):
                yield pg["page_id"], i, rec

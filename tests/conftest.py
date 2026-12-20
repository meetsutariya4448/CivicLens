"""Shared synthetic fixtures: a tiny frozen snapshot written in the real on-disk layout."""
import gzip
import hashlib
import json
from pathlib import Path

import pytest

FIELDS = ["unique_key", "created_date", "closed_date", "agency", "agency_name", "complaint_type", "descriptor",
          "status", "borough", "open_data_channel_type", "resolution_action_updated_date"]


def rec(key, created, closed=None, status="Closed", borough="BRONX", channel="ONLINE",
        descriptor="ENTIRE BUILDING", agency="HPD", ctype="HEAT/HOT WATER", **extra):
    r = {"unique_key": key, "created_date": created, "agency": agency,
         "agency_name": "Department of Housing Preservation and Development", "complaint_type": ctype,
         "descriptor": descriptor, "status": status, "borough": borough, "open_data_channel_type": channel,
         "resolution_action_updated_date": created}
    if closed is not None:
        r["closed_date"] = closed
    r = {k: v for k, v in r.items() if v is not None}
    r.update(extra)
    return r


# A deliberately messy fixture covering every routing rule.
FIXTURE_ROWS = {
    "2024-03-10": [
        rec("00000001", "2024-03-10T01:59:59.000", "2024-03-10T05:00:00.000"),          # ok, crosses DST gap
        rec("00000002", "2024-03-10T02:30:00.000", "2024-03-11T02:30:00.000"),          # created in DST gap
        rec("00000003", "2024-03-10T08:00:00.000", "2024-03-10T07:00:00.000"),          # close before create
        rec("00000004", "2024-03-10T09:00:00.000", None, status="Closed"),               # closed, missing close
        rec("00000005", "2024-03-10T09:30:00.000", "2024-03-12T09:30:00.000", status="Open"),  # status/date conflict
        rec("00000006", "2024-03-10T10:00:00.000", None, status="Open"),                 # censored
        rec("00000007", "2024-03-10T10:30:00.000", None, status="Weird"),                # unknown status
        rec("00000008", "2024-03-10T11:00:00.000", "2024-03-10T12:00:00.000"),          # duplicate identical (x2)
        rec("00000008", "2024-03-10T11:00:00.000", "2024-03-10T12:00:00.000"),
        rec("00000009", "2024-03-10T11:30:00.000", "2024-03-10T12:00:00.000"),          # conflicting payloads
        rec("00000009", "2024-03-10T11:30:00.000", "2024-03-11T12:00:00.000"),
        rec("", "2024-03-10T12:00:00.000", "2024-03-10T13:00:00.000"),                 # missing key
        rec("00000010", "not-a-date", None),                                              # unparseable creation
        rec("00000011", "2024-03-10T13:00:00.000", "2024-03-10T14:00:00.000", borough="Unspecified"),
        rec("00000012", "2024-03-10T13:30:00.000", "2024-03-10T14:00:00.000", secret_address="1 Main St"),
        rec("00000013", "2024-03-10T14:00:00.000", "2024-03-10T14:00:00.000"),          # zero duration
    ],
    "2024-11-03": [
        rec("00000020", "2024-11-03T01:30:00.000", "2024-11-03T03:00:00.000"),          # created ambiguous
        rec("00000021", "2024-11-02T23:00:00.000", "2024-11-03T01:15:00.000"),          # closed ambiguous
        rec("00000022", "2024-11-03T03:00:00.000", "2024-12-03T03:00:00.000"),          # exactly 30 days (UTC)
        rec("00000023", "2024-02-29T23:59:59.000", "2024-03-01T00:00:01.000"),          # leap day
        rec("00000024", "2024-11-03T05:00:00.000", "2026-10-10T00:00:00.000"),          # closed after cutoff
        rec("00000025", "2024-11-03T06:00:00.000", "2024-11-04T06:00:00.000", agency="DOT", ctype="STREET"),
        rec("00000026", "2024-11-03T01:45:00.000", "2024-11-03T05:00:00.000", borough="Unspecified"),  # 2 reasons
    ],
    "2024-04-11": [],                                                                  # empty partition
}


def write_snapshot(root: Path, snapshot_id: str, rows_by_part: dict) -> dict:
    raw = root / "data" / "raw"
    parts = []
    for pid, rows in rows_by_part.items():
        body = json.dumps(rows).encode()
        d = raw / snapshot_id / pid
        d.mkdir(parents=True, exist_ok=True)
        fp = d / "page_0000.json.gz"
        with open(fp, "wb") as fh:
            with gzip.GzipFile(fileobj=fh, mode="wb", mtime=0) as gz:
                gz.write(body)
        parts.append({"partition_id": pid, "status": "stable", "rows": len(rows), "pages": [{
            "page_id": f"{pid}/p0000", "file": f"{snapshot_id}/{pid}/page_0000.json.gz", "rows": len(rows),
            "raw_bytes": len(body), "raw_sha256": hashlib.sha256(body).hexdigest(),
            "file_bytes": fp.stat().st_size, "file_sha256": hashlib.sha256(fp.read_bytes()).hexdigest()}]})
    man = {"snapshot_id": snapshot_id, "rows_acquired": sum(p["rows"] for p in parts), "partitions": parts,
           "raw_bytes": 0, "file_bytes": 0}
    md = root / "artifacts" / "private" / "manifests" / snapshot_id
    md.mkdir(parents=True, exist_ok=True)
    (md / "manifest.json").write_text(json.dumps(man))
    return man


def write_census_fixture(root: Path) -> None:
    """Write synthetic Census rows through the same parser used by acquisition."""
    from civiclens.config import load_config
    from civiclens.geography import borough_map_df, parse_county_rows

    cfg = load_config()
    census_dir = root / "data" / "raw" / "census"
    census_dir.mkdir(parents=True)
    estimates = ["GEO_ID|B01003_E001|B01003_M001"]
    geographies = ["GEO_ID|NAME|STATE|COUNTY|SUMLEVEL"]
    for index, row in enumerate(borough_map_df(cfg).itertuples(index=False), start=1):
        geo_id = f"0500000US{row.geoid}"
        estimates.append(f"{geo_id}|{100_000 * index}|-555555555")
        geographies.append(f"{geo_id}|{row.county}, New York|{row.state_fips}|{row.county_fips}|050")
    estimate_path = census_dir / "estimates.txt"
    geography_path = census_dir / "geographies.txt"
    estimate_path.write_text("\n".join(estimates) + "\n")
    geography_path.write_text("\n".join(geographies) + "\n")
    parquet_path = census_dir / "census_county.parquet"
    parse_county_rows(estimate_path, geography_path, cfg).to_parquet(parquet_path, index=False)
    manifest = {"dir": str(census_dir.relative_to(root)),
                "census_county_sha256": hashlib.sha256(parquet_path.read_bytes()).hexdigest()}
    (root / "artifacts" / "private" / "manifests" / "census_latest.json").write_text(json.dumps(manifest))


@pytest.fixture
def fixture_project(tmp_path, monkeypatch):
    """Point the pipeline's data/manifests at a temporary project tree."""
    import civiclens.config as config
    import civiclens.geography as geography
    import civiclens.quality as quality
    snap = "fixture_20240101T000000Z"
    man = write_snapshot(tmp_path, snap, FIXTURE_ROWS)
    write_census_fixture(tmp_path)
    monkeypatch.setattr(geography, "DATA_RAW", tmp_path / "data" / "raw")
    monkeypatch.setattr(geography, "PRIVATE", tmp_path / "artifacts" / "private")
    monkeypatch.setattr(quality, "DATA_RAW", tmp_path / "data" / "raw")
    monkeypatch.setattr(quality, "DATA_PROCESSED", tmp_path / "data" / "processed")
    monkeypatch.setattr(quality, "PRIVATE", tmp_path / "artifacts" / "private")
    monkeypatch.setattr(config, "DATA_RAW", tmp_path / "data" / "raw")
    return {"root": tmp_path, "snapshot_id": snap, "manifest": man}

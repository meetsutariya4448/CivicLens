"""Census ACS 2024 5-year B01003 acquisition and the borough→county dimension.

Primary route: the official ACS table-based summary file (www2.census.gov),
which needs no API key. If ``CENSUS_API_KEY`` is set, the API is queried as an
independent cross-check; the key is sent as a parameter but every logged URL
is redacted. Sentinel values (e.g. -555555555 = controlled estimate, no
sampling MOE) are preserved verbatim and never enter numeric arithmetic.
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import requests

from civiclens.acquire import redact, sha256_bytes, sha256_file
from civiclens.config import DATA_RAW, PRIVATE, load_config

SENTINEL_MEANING = {
    "-111111111": "estimate not applicable / insufficient sample",
    "-222222222": "MOE not appropriate: insufficient sample observations",
    "-333333333": "median falls in open-ended distribution / MOE not appropriate",
    "-555555555": "controlled estimate: no sampling error (MOE not applicable)",
    "-666666666": "estimate could not be computed (insufficient sample)",
    "-888888888": "estimate or MOE not applicable",
    "-999999999": "MOE not computed (insufficient sample) / not applicable",
    "*****": "controlled estimate: MOE not appropriate",
}


def borough_map_df(cfg: dict | None = None) -> pd.DataFrame:
    cfg = cfg or load_config()
    df = pd.DataFrame(cfg["geography"]["borough_map"])
    assert df["borough"].is_unique and df["geoid"].is_unique and len(df) == 5
    return df


def acquire_census(cfg: dict | None = None) -> dict:
    cfg = cfg or load_config()
    acs = cfg["geography"]["acs"]
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out = DATA_RAW / "census" / f"acs2024_5yr_b01003_{stamp}"
    out.mkdir(parents=True, exist_ok=True)
    files = {}
    for name, url in [("b01003.dat", acs["bulk_url"]), ("Geos20245YR.txt", acs["geo_lookup_url"])]:
        r = requests.get(url, timeout=300)
        r.raise_for_status()
        (out / name).write_bytes(r.content)
        files[name] = {"url": url, "bytes": len(r.content), "sha256": sha256_bytes(r.content),
                       "retrieved_utc": datetime.now(timezone.utc).isoformat(),
                       "last_modified": r.headers.get("Last-Modified")}
    county = parse_county_rows(out / "b01003.dat", out / "Geos20245YR.txt", cfg)
    api_check = None
    key = os.environ.get("CENSUS_API_KEY")
    if key:
        url = acs["api_url"] + f"&key={key}"
        r = requests.get(url, timeout=120)
        api_check = {"url": redact(url), "status": r.status_code}
        if r.status_code == 200 and r.headers.get("content-type", "").startswith("application/json"):
            rows = r.json()
            hdr = rows[0]
            api = {f"36{x[hdr.index('county')]}": dict(zip(hdr, x)) for x in rows[1:]}
            api_check["matches_bulk"] = all(
                api[g]["B01003_001E"] == e for g, e in zip(county["geoid"], county["estimate_raw"]))
            api_check["rows"] = api
    else:
        api_check = {"status": "not run (no CENSUS_API_KEY in environment); bulk file used"}
    county_path = out / "census_county.parquet"
    county.to_parquet(county_path, index=False)
    manifest = {"vintage": acs["vintage"], "table": acs["table"], "files": files,
                "county_rows": len(county), "census_county_sha256": sha256_file(county_path),
                "api_cross_check": api_check,
                "annotation_note": ("Table-based summary files encode annotations as special values in the "
                                    "estimate/MOE columns; separate EA/MA annotation variables exist only in the API."),
                "sentinel_meanings": SENTINEL_MEANING}
    (out / "manifest.json").write_text(json.dumps(manifest, indent=1, default=str))
    pm = PRIVATE / "manifests" / "census_latest.json"
    pm.parent.mkdir(parents=True, exist_ok=True)
    pm.write_text(json.dumps({"dir": str(out.relative_to(DATA_RAW.parent.parent)), **manifest}, indent=1, default=str))
    return manifest


def parse_county_rows(dat: Path, geos: Path, cfg: dict) -> pd.DataFrame:
    bmap = borough_map_df(cfg)
    want = {f"0500000US{g}": g for g in bmap["geoid"]}
    est = pd.read_csv(dat, sep="|", dtype=str, keep_default_na=False)
    est = est[est["GEO_ID"].isin(want)]
    geo = pd.read_csv(geos, sep="|", dtype=str, keep_default_na=False,
                      usecols=["GEO_ID", "NAME", "STATE", "COUNTY", "SUMLEVEL"])
    geo = geo[geo["GEO_ID"].isin(want)]
    # Dimension uniqueness before join (doc 04 Q5).
    if not (est["GEO_ID"].is_unique and geo["GEO_ID"].is_unique):
        raise ValueError("duplicate GEO_ID in Census inputs")
    df = est.merge(geo, on="GEO_ID", how="left", validate="one_to_one")
    df["geoid"] = df["GEO_ID"].map(want)
    df = df.rename(columns={"B01003_E001": "estimate_raw", "B01003_M001": "moe_raw", "NAME": "name"})
    sentinels = set(cfg["geography"]["acs"]["sentinels"])
    df["estimate_is_sentinel"] = df["estimate_raw"].isin(sentinels)
    df["moe_is_sentinel"] = df["moe_raw"].isin(sentinels)
    df["estimate"] = pd.to_numeric(df["estimate_raw"].where(~df["estimate_is_sentinel"]), errors="coerce")
    df["moe_numeric"] = pd.to_numeric(df["moe_raw"].where(~df["moe_is_sentinel"]), errors="coerce")
    df["moe_annotation"] = df["moe_raw"].map(SENTINEL_MEANING).fillna(
        df["moe_raw"].where(df["moe_is_sentinel"]).map(lambda v: f"sentinel {v}" if isinstance(v, str) else None))
    df["acs_vintage"] = "acs5_2024"
    df["state_fips"] = df["STATE"]
    df["county_fips"] = df["COUNTY"]
    cols = ["acs_vintage", "geoid", "GEO_ID", "name", "state_fips", "county_fips", "SUMLEVEL",
            "estimate_raw", "moe_raw", "estimate", "moe_numeric", "estimate_is_sentinel",
            "moe_is_sentinel", "moe_annotation"]
    df = df[cols].sort_values("geoid").reset_index(drop=True)
    validate_census(df, bmap)
    return df


def validate_census(df: pd.DataFrame, bmap: pd.DataFrame) -> None:
    """Exactly five rows, unique (vintage, geoid), names/codes consistent, positive estimates."""
    if len(df) != 5:
        raise ValueError(f"expected 5 county rows, got {len(df)}")
    if df.duplicated(["acs_vintage", "geoid"]).any():
        raise ValueError("duplicate (vintage, geoid)")
    m = df.merge(bmap, on="geoid", how="outer", indicator=True, validate="one_to_one")
    if not (m["_merge"] == "both").all():
        raise ValueError("borough map and Census rows do not match one-to-one")
    for _, r in m.iterrows():
        if not r["name"].startswith(r["county"]) or r["state_fips_x"] != r["state_fips_y"] \
                or r["county_fips_x"] != r["county_fips_y"]:
            raise ValueError(f"name/code mismatch for {r['geoid']}")
    if not (df["estimate"] > 0).all():
        raise ValueError("non-positive or sentinel population estimate")


def load_census_county() -> pd.DataFrame:
    pm = json.loads((PRIVATE / "manifests" / "census_latest.json").read_text())
    p = DATA_RAW.parent.parent / pm["dir"] / "census_county.parquet"
    if sha256_file(p) != pm["census_county_sha256"]:
        raise ValueError("census_county parquet hash mismatch")
    return pd.read_parquet(p)

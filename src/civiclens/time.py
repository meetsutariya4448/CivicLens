"""Floating-timestamp handling under the documented America/New_York assumption.

Source timestamps (Socrata ``floating_timestamp``) carry no offset. We preserve
the raw text, parse strictly, and *assume* New York civil time (assumption A5).
Nonexistent (spring-forward gap) and ambiguous (fall-back fold) local times are
flagged and never assigned a guessed offset.

The same rule is expressed as a small DST-transition dimension so DuckDB, local
Spark and Databricks apply identical arithmetic without depending on each
engine's own time-zone database (doc 04 Q3 guidance). ``localize_ny`` is the
zoneinfo reference implementation used to validate the SQL rule.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

NY = ZoneInfo("America/New_York")
UTC = timezone.utc
RAW_TS = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d{1,3})?$")

TZ_OK = "ok"
TZ_NONEXISTENT = "nonexistent"
TZ_AMBIGUOUS = "ambiguous"
TZ_UNPARSEABLE = "unparseable"
TZ_MISSING = "missing"


def parse_floating(raw: str | None) -> datetime | None:
    """Strictly parse a Socrata floating timestamp into a naive datetime."""
    if raw is None:
        return None
    if not RAW_TS.match(raw):
        return None
    try:
        fmt = "%Y-%m-%dT%H:%M:%S.%f" if "." in raw else "%Y-%m-%dT%H:%M:%S"
        return datetime.strptime(raw, fmt)
    except ValueError:
        return None


def localize_ny(raw: str | None) -> tuple[float | None, str]:
    """Return (UTC epoch seconds, status) for a raw floating timestamp.

    Status is one of ok/nonexistent/ambiguous/unparseable/missing. Epoch is
    None unless status is ok. No fold is chosen for ambiguous times.
    """
    if raw is None or raw == "":
        return None, TZ_MISSING
    naive = parse_floating(raw)
    if naive is None:
        return None, TZ_UNPARSEABLE
    a = naive.replace(tzinfo=NY, fold=0)
    b = naive.replace(tzinfo=NY, fold=1)
    if a.utcoffset() != b.utcoffset():
        # Either a gap (nonexistent) or a fold (ambiguous).
        roundtrip = a.astimezone(UTC).astimezone(NY).replace(tzinfo=None)
        if roundtrip != naive:
            return None, TZ_NONEXISTENT
        return None, TZ_AMBIGUOUS
    return a.astimezone(UTC).timestamp(), TZ_OK


def dst_transition_rows(first_year: int, last_year: int) -> list[dict]:
    """One row per year: local wall-clock DST start/end instants for New York.

    dst_start_local: first nonexistent local instant (clocks jump +1h).
    dst_end_local:   end of the ambiguous hour (local times in
                     [dst_end_local - 1h, dst_end_local) are ambiguous).
    Derived from the installed tz database rather than hard-coded.
    """
    rows = []
    for y in range(first_year, last_year + 1):
        start = end = None
        t = datetime(y, 1, 1, tzinfo=UTC)
        prev = t.astimezone(NY).utcoffset()
        while t.year == y:
            t2 = t + timedelta(hours=1)
            off = t2.astimezone(NY).utcoffset()
            if off != prev:
                local_before = t.astimezone(NY).replace(tzinfo=None) + timedelta(hours=1)
                if off > prev:   # spring forward: local wall clock at the gap start
                    start = local_before
                else:            # fall back: end of ambiguous hour on the old (DST) clock
                    end = local_before
                prev = off
            t = t2
        rows.append({
            "year": y,
            # Strings, not datetime objects: engines must cast these explicitly
            # to TIMESTAMP_NTZ. Passing naive Python datetimes into Spark let the
            # driver's local zone shift them (smoke-test finding 2026-10-10).
            "dst_start_local": start.strftime("%Y-%m-%d %H:%M:%S"),
            "dst_end_local": end.strftime("%Y-%m-%d %H:%M:%S"),
            "std_offset_hours": 5,
            "dst_offset_hours": 4,
        })
    return rows


def tzdata_version() -> str:
    try:
        import tzdata  # type: ignore
        return getattr(tzdata, "IANA_VERSION", "unknown")
    except Exception:  # pragma: no cover
        return "system"

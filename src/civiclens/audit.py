"""Numerical-claim audit: each headline number in public documents is recomputed from artifacts.

A claim passes when (1) the quoted text appears in the document and (2) the value recomputed
from reports/tables (or private evidence) rounds to the quoted value.
"""
from __future__ import annotations

import json

import pandas as pd

from civiclens.config import PRIVATE, PROJECT_ROOT, TABLES


def _t(name):
    return pd.read_csv(TABLES / f"{name}.csv")


def claims() -> list[dict]:
    g = _t("group_metrics").set_index(["axis", "group_id"])
    c = _t("comparison_metrics")
    pick = lambda cid, et, m: c[(c.comparison_id == cid) & (c.estimate_type == et) & (c.group == "diff") & (c.metric == m)].iloc[0]  # noqa: E731
    bb_s, bb_r = pick("borough_bronx_minus_brooklyn", "standardized", "RMST30"), pick("borough_bronx_minus_brooklyn", "raw", "RMST30")
    po_s, po_r = pick("channel_phone_minus_online", "standardized", "RMST30"), pick("channel_phone_minus_online", "raw", "RMST30")
    a = g.loc[("ALL", "ALL")]
    br = _t("borough_rates").query("channel == 'ALL'").set_index("borough")
    rc = _t("recent_cohort_metrics").query("axis == 'ALL'").iloc[0]
    sim = _t("simulation_diagnostics").set_index("scenario")
    bench = json.loads((PRIVATE / "benchmark.json").read_text())
    eng = json.loads((PRIVATE / "engineering_evidence.json").read_text())
    rows = [
        ("README.md", "98.9% within 30 days", 100 * a.F30, 1),
        ("README.md", "**RMST30 = 2.06 days**", a.RMST30, 2),
        ("README.md", "(1.82–2.28)", a.RMST30_week_boot_lo, 2),
        ("README.md", "**1.74 days** with each duration capped at 30 days", a.closed_only_mean_capped_h, 2),
        ("README.md", "**1.77 days** unrestricted", a.closed_only_mean_unrestricted, 2),
        ("README.md", "the 2,964 requests still open", a.n - a.closed_only_n, 0),
        ("README.md", "**−0.68 days**", bb_s.estimate, 2),
        ("README.md", "(97.5% Bonferroni −0.89 to −0.49)", bb_s.bonf975_lo, 2),
        ("README.md", "raw −0.71", bb_r.estimate, 2),
        ("README.md", "raw +0.42", po_r.estimate, 2),
        ("README.md", "**+0.19 days**", po_s.estimate, 2),
        ("README.md", "(97.5% Bonferroni 0.06–0.29)", po_s.bonf975_lo, 2),
        ("README.md", "68.0 (Bronx)", br.loc["BRONX", "rate_per_1000"], 1),
        ("README.md", "5.8 (Staten Island)", br.loc["STATEN ISLAND", "rate_per_1000"], 1),
        ("reports/executive_memo.md", "98.9% of requests were recorded closed within 30 days", 100 * a.F30, 1),
        ("reports/executive_memo.md", "the median was 1.5 days", a.median_days, 1),
        ("reports/executive_memo.md", "**0.68 fewer days**", -bb_s.estimate, 2),
        ("reports/executive_memo.md", "(97.5% Bonferroni interval 0.49–0.89 days)", -bb_s.bonf975_hi, 2),
        ("reports/executive_memo.md", "**0.19 days**", po_s.estimate, 2),
        ("reports/executive_memo.md", "~1.8% still unclosed at day 30 in Brooklyn", 100 * (1 - g.loc[("borough", "BROOKLYN")].F30), 1),
        ("reports/executive_memo.md", "(0.75% in the Bronx)", 100 * (1 - g.loc[("borough", "BRONX")].F30), 2),
        ("reports/technical_report.md", "| Recorded closed by day 7, F(7) | 98.64%", 100 * a.F7, 2),
        ("reports/technical_report.md", "| Recorded closed by day 30, F(30) | 98.86%", 100 * a.F30, 2),
        ("reports/technical_report.md", "| Median time to recorded closure | 1.54 days", a.median_days, 2),
        ("reports/technical_report.md", "**−0.68** | −0.87 to −0.51", bb_s.final95_lo, 2),
        ("reports/technical_report.md", "**+0.19** | +0.08 to +0.28", po_s.final95_lo, 2),
        ("reports/technical_report.md", "KM F(30) = 94.2%", 100 * rc.F30_km, 1),
        ("reports/technical_report.md", "proportion is 83.8%", 100 * rc.F30_naive_all_denominator, 1),
        ("reports/technical_report.md", "KM RMST30 is 3.47 days", rc.RMST30_km, 2),
        ("reports/technical_report.md", "1.70 days for the closed-only capped mean", rc.closed_only_mean_capped30, 2),
        ("reports/technical_report.md", "93.8% (independent weeks)", 100 * sim.loc["iid", "coverage_95"], 1),
        ("reports/technical_report.md", "92.6% (shared week shocks)", 100 * sim.loc["week_shocks", "coverage_95"], 1),
        ("reports/technical_report.md", "biased by +4.2 percentage points", 100 * sim.loc["informative_censoring", "bias_informative"], 1),
        ("reports/benchmark_report.md", "| 5.96 (5.73–6.15)", bench["duckdb"]["workloads"]["W4_full_canonical_pipeline_to_parquet"]["warm_median_s"], 2),
        ("reports/benchmark_report.md", "| 35.66 (35.03–38.85)", bench["spark"]["workloads"]["W4_full_canonical_pipeline_to_parquet"]["warm_median_s"], 2),
        ("README.md", "3,456,770 all-311 2024 requests", eng["input"]["rows"], 0),
    ]
    return [{"doc": d, "quoted_text": q, "artifact_value": float(v), "decimals": k} for d, q, v, k in rows]


def _num_in(text: str) -> list[float]:
    import re
    return [float(x.replace(",", "").replace("−", "-")) for x in re.findall(r"[−+-]?\d[\d,]*\.?\d*", text)]


def run_audit() -> pd.DataFrame:
    out = []
    for c in claims():
        doc = (PROJECT_ROOT / c["doc"]).read_text()
        present = c["quoted_text"] in doc
        expect = round(c["artifact_value"], c["decimals"])
        nums = _num_in(c["quoted_text"])
        match = any(abs(abs(n) - abs(expect)) < 10 ** (-c["decimals"]) / 2 + 1e-9 for n in nums)
        out.append({**c, "rounded_artifact_value": expect, "text_present": present, "value_matches": match,
                    "pass": present and match})
    df = pd.DataFrame(out)
    df.to_csv(TABLES / "claim_audit.csv", index=False)
    return df

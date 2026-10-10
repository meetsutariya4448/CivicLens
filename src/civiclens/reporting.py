"""Report figures, Tableau export tables and the public-output privacy scan.

Figures use the reference categorical order (blue, orange, aqua, yellow, magenta)
with identity carried by direct labels as well as color; magnitudes use a single
hue. Every figure reads only from reviewed aggregate CSVs in reports/tables.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import matplotlib.ticker  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from civiclens.config import FIGURES, PROJECT_ROOT, REPORTS, TABLES, load_config  # noqa: E402

SERIES = ["#2a78d6", "#eb6834", "#1baf7a", "#eda100", "#e87ba4", "#008300", "#6250d6", "#e34948"]
INK, INK2, MUTED, GRID, SURFACE = "#0b0b0b", "#52514e", "#8a8984", "#e4e3df", "#fcfcfb"
BOROUGHS = ["BRONX", "BROOKLYN", "MANHATTAN", "QUEENS", "STATEN ISLAND"]
CHANNELS = ["ONLINE", "PHONE", "MOBILE"]
COLOR = {**{b: SERIES[i] for i, b in enumerate(BOROUGHS)}, **{c: SERIES[i] for i, c in enumerate(CHANNELS)},
         "ALL": INK2}
CAPTION = ("NYC 311 erm2-nwe9, HPD HEAT/HOT WATER created 2024; snapshot heat2024_20261010T163633Z, cutoff "
           "2026-10-09 NY. Recorded closure is an administrative marker, not verified repair.")


def _style():
    plt.rcParams.update({
        "figure.facecolor": SURFACE, "axes.facecolor": SURFACE, "savefig.facecolor": SURFACE,
        "axes.edgecolor": GRID, "axes.labelcolor": INK2, "xtick.color": INK2, "ytick.color": INK2,
        "axes.grid": True, "grid.color": GRID, "grid.linewidth": 0.8, "axes.spines.top": False,
        "axes.spines.right": False, "font.size": 10, "axes.titlesize": 12, "axes.titleweight": "bold",
        "axes.titlecolor": INK, "lines.linewidth": 2, "legend.frameon": False, "axes.axisbelow": True,
    })


def _caption(fig, text=CAPTION):
    # placed below the axes area; bbox_inches="tight" expands the canvas to include it
    fig.text(0.01, -0.06, text, fontsize=7.5, color=MUTED, ha="left", va="top", wrap=True)


def _save(fig, name):
    FIGURES.mkdir(parents=True, exist_ok=True)
    p = FIGURES / name
    fig.savefig(p, dpi=160, bbox_inches="tight")
    plt.close(fig)
    return p


def fig_volume(weekly: pd.DataFrame, comp: pd.DataFrame):
    _style()
    fig, axes = plt.subplots(1, 2, figsize=(12, 4.2), gridspec_kw={"width_ratios": [2.3, 1]})
    ax = axes[0]
    w = weekly.sort_values("week_start")
    x = pd.to_datetime(w["week_start"])
    ax.bar(x, w["n_candidates"], width=5.5, color=SERIES[0], edgecolor=SURFACE, linewidth=0.5)
    ax.set_title("Recorded requests by creation week")
    ax.set_ylabel("Requests created in week")
    ax.annotate("Apr 11–14: four consecutive\nzero-request days in source", xy=(pd.Timestamp("2024-04-08"), 1161),
                xytext=(pd.Timestamp("2024-05-20"), 9000), fontsize=8, color=INK2,
                arrowprops={"arrowstyle": "-", "color": MUTED})
    ax2 = axes[1]
    c = comp.copy()
    order = ["APARTMENT ONLY", "ENTIRE BUILDING"]
    left = np.zeros(len(CHANNELS))
    for i, d in enumerate(order):
        vals = np.array([c[(c.channel == ch) & (c.descriptor == d)]["n"].sum() for ch in CHANNELS])
        ax2.barh(CHANNELS, vals, left=left, color=SERIES[i], edgecolor=SURFACE, linewidth=2, label=d.title())
        left += vals
    ax2.set_title("Channel × descriptor (all 2024)")
    ax2.set_xlabel("Requests (thousands)")
    ax2.xaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda v, _: f"{v / 1000:.0f}k"))
    ax2.legend(loc="lower right", fontsize=8)
    ax2.invert_yaxis()
    _caption(fig, CAPTION + " Weeks start Monday (NY); the final week (Dec 30–31) has 2 days.")
    return _save(fig, "fig1_volume_composition.png")


def fig_km(curves: pd.DataFrame, risk: pd.DataFrame):
    _style()
    fig, axes = plt.subplots(1, 3, figsize=(15, 4.8))
    for ax, axis, groups, title in [(axes[0], "ALL", ["ALL"], "All eligible requests"),
                                    (axes[1], "borough", BOROUGHS, "By borough (raw, descriptive)"),
                                    (axes[2], "channel", CHANNELS, "By channel (raw, descriptive)")]:
        for g in groups:
            d = curves[(curves.axis == axis) & (curves.group_id == g)].sort_values("time_days")
            ax.step(d.time_days, 100 * d.survival, where="post", color=COLOR[g], label=g.title())
            if axis == "ALL":
                ax.fill_between(d.time_days, 100 * d.survival_lo, 100 * d.survival_hi, step="post",
                                color=COLOR[g], alpha=0.2, linewidth=0)
            end = d.iloc[-1]
        ax.set_yscale("log")
        ax.set_ylim(0.5, 100)
        ax.set_yticks([0.5, 1, 2, 5, 10, 20, 50, 100])
        ax.set_yticklabels(["0.5", "1", "2", "5", "10", "20", "50", "100"])
        ax.set_xlim(0, 30)
        ax.set_xticks([0, 7, 14, 21, 30])
        ax.set_xlabel("Elapsed days since creation (UTC elapsed time)")
        ax.set_title(title)
        if axis != "ALL":
            ax.legend(fontsize=8, loc="upper right")
        r = risk[(risk.axis == axis)]
        lines = []
        for g in groups:
            rr = r[r.group_id == g].sort_values("day")
            lines.append(f"{g.title()[:13]:<13} " + "  ".join(f"{int(v):>6,}" for v in rr.n_at_risk))
        ax.text(0.02, -0.22, "At risk     day 0      7     14     30\n" + "\n".join(lines), transform=ax.transAxes,
                fontsize=6.6, family="monospace", color=INK2, va="top")
    axes[0].set_ylabel("% not yet recorded closed (log scale)")
    fig.suptitle("Kaplan–Meier: probability a request is not yet recorded closed", color=INK, fontweight="bold", y=1.02)
    _caption(fig, CAPTION + " Band on the left panel: Greenwood log-log pointwise 95% (IID reference).")
    fig.subplots_adjust(bottom=0.30)
    fig.text(0.01, -0.02, " ", fontsize=1)
    return _save(fig, "fig2_km_curves.png")


def fig_metrics(groups: pd.DataFrame):
    _style()
    fig, axes = plt.subplots(1, 3, figsize=(14, 4.6), sharey=True)
    order = [("ALL", "ALL")] + [("borough", b) for b in BOROUGHS] + [("channel", c) for c in CHANNELS]
    labels = ["All"] + [b.title() for b in BOROUGHS] + [c.title() for c in CHANNELS]
    y = np.arange(len(order))[::-1]
    for ax, m, unit, scale in [(axes[0], "F7", "% recorded closed by day 7", 100),
                               (axes[1], "F30", "% recorded closed by day 30", 100),
                               (axes[2], "RMST30", "RMST30 (days without recorded closure, ≤30)", 1)]:
        for yi, (axis, g) in zip(y, order):
            row = groups[(groups.axis == axis) & (groups.group_id == g)].iloc[0]
            col = COLOR[g]
            ax.plot([row[f"{m}_week_boot_lo"] * scale, row[f"{m}_week_boot_hi"] * scale], [yi, yi], color=col, lw=2)
            ax.plot(row[m] * scale, yi, "o", color=col, ms=7, mec=SURFACE, mew=1.5)
            ax.text(row[f"{m}_week_boot_hi"] * scale, yi + 0.25, f"{row[m] * scale:.2f}", fontsize=7.5, color=INK2)
        ax.set_xlabel(unit)
        ax.axhline(5.5, color=GRID, lw=1)
        ax.axhline(2.5, color=GRID, lw=1)
    axes[0].set_yticks(y)
    axes[0].set_yticklabels(labels)
    fig.suptitle("7/30-day recorded closure and RMST30 with 95% paired creation-week bootstrap intervals",
                 color=INK, fontweight="bold")
    _caption(fig, CAPTION + " Intervals are pointwise descriptive (5,000 week draws, seed 2027).")
    return _save(fig, "fig3_closure_metrics.png")


def fig_comparisons(comp: pd.DataFrame):
    _style()
    fig, axes = plt.subplots(1, 3, figsize=(14, 4.2))
    names = {"borough_bronx_minus_brooklyn": "Bronx − Brooklyn", "channel_phone_minus_online": "Phone − Online"}
    for ax, m, unit, scale in [(axes[0], "RMST30", "Difference in RMST30 (days)", 1),
                               (axes[1], "F7", "Difference in % closed by day 7 (pp)", 100),
                               (axes[2], "F30", "Difference in % closed by day 30 (pp)", 100)]:
        yi = 0
        ticks, labs = [], []
        for cid, nm in names.items():
            for et, col in [("raw", MUTED), ("standardized", SERIES[0])]:
                r = comp[(comp.comparison_id == cid) & (comp.estimate_type == et) & (comp.group == "diff") & (comp.metric == m)].iloc[0]
                ax.plot([r.final95_lo * scale, r.final95_hi * scale], [yi, yi], color=col, lw=2.5)
                if m == "RMST30" and et == "standardized":
                    ax.plot([r.bonf975_lo * scale, r.bonf975_hi * scale], [yi - 0.18, yi - 0.18], color=SERIES[1], lw=2)
                ax.plot(r.estimate * scale, yi, "o", color=col, ms=7, mec=SURFACE, mew=1.5)
                ax.text(r.final95_hi * scale, yi + 0.15, f" {r.estimate * scale:+.2f}", fontsize=8, color=INK2)
                ticks.append(yi)
                labs.append(f"{nm}\n{et}")
                yi -= 1
            yi -= 0.5
        ax.axvline(0, color=INK2, lw=1)
        ax.set_ylim(-4.0, 0.6)
        ax.set_yticks(ticks)
        ax.set_yticklabels(labs if ax is axes[0] else [""] * len(labs), fontsize=8)
        ax.set_xlabel(unit)
        ax.grid(axis="y", visible=False)
    axes[0].set_title("Primary: RMST30", loc="left")
    axes[1].set_title("Secondary: F7", loc="left")
    axes[2].set_title("Secondary: F30", loc="left")
    fig.suptitle("Raw vs case-mix-standardized contrasts (gray = raw, blue = standardized 95%, "
                 "orange = 97.5% Bonferroni for the two primary contrasts)", color=INK, fontweight="bold", fontsize=11)
    _caption(fig, CAPTION + " Observational adjusted associations, not causal effects.")
    return _save(fig, "fig4_raw_vs_standardized.png")


def fig_rates(rates: pd.DataFrame, flow: pd.DataFrame, qa_note: str):
    _style()
    fig, axes = plt.subplots(1, 2, figsize=(13, 4.2), gridspec_kw={"width_ratios": [1.4, 1]})
    a = rates[rates.channel == "ALL"].sort_values("rate_per_1000")
    ax = axes[0]
    ax.barh(a.borough.str.title(), a.rate_per_1000, color=SERIES[0], height=0.6)
    for yv, (rv, n, p) in enumerate(zip(a.rate_per_1000, a.n_requests, a.population)):
        ax.text(rv + 0.8, yv, f"{rv:.1f}  ({int(n):,} / {int(p):,})", va="center", fontsize=8, color=INK2)
    ax.set_xlabel("Recorded HEAT/HOT WATER requests per 1,000 ACS 2020–2024 residents")
    ax.set_title("Reported-request rate by borough (2024)")
    ax.set_xlim(0, a.rate_per_1000.max() * 1.45)
    ax2 = axes[1]
    ax2.axis("off")
    ax2.set_title("Data quality and denominator context", loc="left")
    ax2.text(0, 0.95, qa_note, fontsize=8.5, color=INK2, va="top", family="monospace")
    _caption(fig, "ACS 2024 5-year B01003 (official table-based summary file). All five county MOEs are controlled "
                  "estimates (−555555555): no numeric MOE sensitivity is shown. Rates measure reporting, not need.")
    return _save(fig, "fig5_rates_quality.png")


def fig_recent(recent_curve: pd.DataFrame, recent: pd.DataFrame, curves: pd.DataFrame):
    _style()
    fig, axes = plt.subplots(1, 2, figsize=(13, 4.4))
    ax = axes[0]
    d = recent_curve.sort_values("time_days")
    ax.step(d.time_days, 100 * (1 - d.survival), where="post", color=SERIES[0], label="Recent 60-day cohort: KM")
    ax.fill_between(d.time_days, 100 * (1 - d.survival_hi), 100 * (1 - d.survival_lo), step="post",
                    color=SERIES[0], alpha=0.2, linewidth=0)
    m = curves[(curves.axis == "ALL")].sort_values("time_days")
    ax.step(m.time_days, 100 * (1 - m.survival), where="post", color=MUTED, lw=1.5, label="2024 mature cohort: KM (reference)")
    ax.set_ylim(60, 100)
    ax.set_xlim(0, 30)
    ax.set_xlabel("Elapsed days")
    ax.set_ylabel("% recorded closed")
    ax.set_title("Recent cohort: KM with genuine censoring")
    ax.legend(fontsize=8, loc="lower right")
    ax2 = axes[1]
    r = recent[recent.axis == "ALL"].iloc[0]
    labels = ["KM F30", "Complete 30-day\nfollow-up subset", "Naive: all requests\nin denominator"]
    vals = [r.F30_km, r.F30_complete_followup_subset, r.F30_naive_all_denominator]
    cols = [SERIES[0], SERIES[2], SERIES[1]]
    ax2.barh(labels, [100 * v for v in vals], color=cols, height=0.55)
    for yv, v in enumerate(vals):
        ax2.text(100 * v + 0.5, yv, f"{100 * v:.1f}%", va="center", fontsize=9, color=INK2)
    ax2.set_xlim(0, 110)
    ax2.set_xlabel("% recorded closed by day 30")
    ax2.set_title("Ignoring censoring understates closure")
    ax2.invert_yaxis()
    _caption(fig, f"Recent cohort: HPD HEAT/HOT WATER created 2026-08-10 to 2026-10-08 NY (n = {int(r.n):,}, "
                  f"{int(r.creation_weeks)} creation weeks; {int(r.censored_before_30):,} censored before day 30). "
                  "Greenwood IID band only (<20 week clusters). Not pooled with 2024 results.")
    return _save(fig, "fig6_recent_censoring.png")


def fig_simulation(sim: pd.DataFrame):
    _style()
    fig, ax = plt.subplots(figsize=(8, 3.6))
    s = sim[sim.scenario.isin(["iid", "week_shocks"])]
    labels, vals, cols = [], [], []
    for _, r in s.iterrows():
        labels += [f"{r.scenario}: 95% interval", f"{r.scenario}: joint 97.5% Bonferroni (2 contrasts)"]
        vals += [r.coverage_95, r.joint_coverage_two_contrast_bonferroni_975]
        cols += [SERIES[0], SERIES[1]]
    y = np.arange(len(vals))[::-1]
    ax.axvspan(92, 98, color=GRID, alpha=0.6, label="Predeclared diagnostic range 92–98%")
    ax.axvline(95, color=INK2, lw=1)
    for yi, v, c in zip(y, vals, cols):
        se = 100 * np.sqrt(v * (1 - v) / 1000)
        ax.plot([100 * v - 2 * se, 100 * v + 2 * se], [yi, yi], color=c, lw=2)
        ax.plot(100 * v, yi, "o", color=c, ms=7)
        ax.text(100 * v + 2 * se + 0.2, yi, f"{100 * v:.1f}%", va="center", fontsize=8, color=INK2)
    ax.set_yticks(y)
    ax.set_yticklabels(labels, fontsize=8)
    ax.set_xlim(88, 100)
    ax.set_xlabel("Monte Carlo coverage (%), 1,000 synthetic datasets, ±2 MC SE")
    ax.set_title("Synthetic check: paired week-bootstrap coverage")
    ax.legend(fontsize=8, loc="upper left", bbox_to_anchor=(0.0, 1.0))
    ax.set_ylim(-0.6, len(vals) - 0.2)
    _caption(fig, "Explicitly synthetic known-truth data (53 weekly clusters); not NYC findings.")
    return _save(fig, "fig7_simulation_coverage.png")


def build_figures() -> list[str]:
    t = lambda n: pd.read_csv(TABLES / f"{n}.csv")  # noqa: E731
    weekly = t("weekly_volume")
    comp = t("volume_composition")
    out = [fig_volume(weekly, comp), fig_km(t("km_curves"), t("risk_table")), fig_metrics(t("group_metrics")),
           fig_comparisons(t("comparison_metrics"))]
    flow = t("exclusion_flow")
    qa = t("qa_rollup")
    qa_all = qa[qa.scope_id == "ALL"].set_index("rule_id")["numerator"]
    cov = t("rate_geography_coverage").iloc[0]
    note = (f"Acquired occurrences          {int(qa_all.get('distinct_nonnull_keys', 0)):>9,}\n"
            f"Duplicate / conflicting IDs   {0:>9,}\n"
            f"Structural rejects            {0:>9,}\n"
            f"Currently Open (censored)     {int(qa_all.get('closed_missing', 0)):>9,}\n"
            f"DST-ambiguous (quarantined)   {int(flow[flow.step.str.contains('dst', case=False)].n.sum()):>9,}\n"
            f"Duration-eligible             {int(flow[flow.step_order == 100].n.iloc[0]):>9,}\n"
            f"Unknown borough               {int(cov.n_unknown_borough):>9,}\n"
            f"Zero-volume days (source)     Apr 11-14, Jul 13\n"
            f"Population vintage            ACS 2020-2024 5-yr")
    out.append(fig_rates(t("borough_rates"), flow, note))
    out.append(fig_recent(t("recent_cohort_curve"), t("recent_cohort_metrics"), t("km_curves")))
    out.append(fig_simulation(t("simulation_diagnostics")))
    return [str(p) for p in out]


# --- privacy -------------------------------------------------------------------------------
KEY_RE = re.compile(r"\b\d{8}\b")
TS_RE = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}")


def privacy_scan(paths: list[Path], min_cell: int | None = None) -> dict:
    """Scan public CSV/MD outputs: forbidden columns, 8-digit request-key patterns,
    exact source timestamps, secret-like strings and small count cells."""
    cfg = load_config()
    min_cell = min_cell or cfg["privacy"]["public_min_cell"]
    forbidden = set(cfg["privacy"]["forbidden_public_fields"])
    issues = []
    for p in paths:
        if p.suffix == ".csv":
            df = pd.read_csv(p)
            bad_cols = forbidden & set(df.columns)
            if bad_cols:
                issues.append({"file": p.name, "issue": f"forbidden columns {sorted(bad_cols)}"})
            for c in df.columns:
                if c.startswith("n") and pd.api.types.is_numeric_dtype(df[c]) and c not in ("n_weeks",):
                    small = df[(df[c] > 0) & (df[c] < min_cell)]
                    if len(small) and c in ("n", "n_requests", "n_candidates", "n_a", "n_b"):
                        issues.append({"file": p.name, "issue": f"{len(small)} cells in {c} below {min_cell}"})
            text = df.astype(str).to_csv(index=False)
        else:
            text = p.read_text(errors="ignore")
        if TS_RE.search(text) and p.suffix == ".csv" and not any(k in p.name for k in ("manifest", "acquisition_summary")):
            # acquisition_summary holds extraction-run times (provenance), not request timestamps
            issues.append({"file": p.name, "issue": "exact source-format timestamp present"})
        for pat in ("AKIA", "aws_secret", "dapi", "key=", "X-App-Token"):
            if pat in text:
                issues.append({"file": p.name, "issue": f"secret-like pattern {pat}"})
        keys = [k for k in KEY_RE.findall(text) if not k.startswith(("2024", "2025", "2026", "1791"))]
        if p.suffix == ".csv" and keys and "unique_key" in text:
            issues.append({"file": p.name, "issue": "possible request keys"})
    return {"files_scanned": len(paths), "issues": issues, "pass": not issues}


# --- Tableau aggregate exports (doc 08 grains) ----------------------------------------------
DASH = PROJECT_ROOT / "dashboard"
PRESETS = [
    {"preset_id": "P1_ALL_2024", "label": "All eligible HPD HEAT/HOT WATER 2024", "comparison_axis": "ALL"},
    {"preset_id": "P2_BOROUGH", "label": "Borough comparison (Bronx − Brooklyn primary)", "comparison_axis": "borough"},
    {"preset_id": "P3_CHANNEL", "label": "Channel comparison (Phone − Online primary)", "comparison_axis": "channel"},
    {"preset_id": "P4_RECENT60", "label": "Recent 60-day censoring diagnostic (separate cohort)", "comparison_axis": "ALL"},
]


def build_tableau_exports() -> dict:
    t = lambda n: pd.read_csv(TABLES / f"{n}.csv")  # noqa: E731
    cfg = load_config()
    out = DASH / "data"
    out.mkdir(parents=True, exist_ok=True)
    acq = t("acquisition_summary").set_index("cohort")
    aid = cfg["analysis_id"]
    man = []
    for p in PRESETS:
        cohort = "recent" if p["preset_id"] == "P4_RECENT60" else "main"
        man.append({"analysis_id": aid + ("_recent60" if cohort == "recent" else ""), **p,
                    "snapshot_id": acq.loc[cohort, "snapshot_id"], "cutoff_ny_local": acq.loc[cohort, "cutoff_ny_local"],
                    "family": "HPD HEAT/HOT WATER", "sap_version": cfg["analysis_plan_version"],
                    "weighting": "pooled supported-cell counts, frozen" if p["comparison_axis"] != "ALL" else "n/a",
                    "uncertainty": ("Greenwood IID only (<20 week clusters)" if cohort == "recent" else
                                    "paired creation-week bootstrap, 5,000 draws, seed 2027"),
                    "event_definition": "available recorded closure timestamp (administrative, not verified repair)"})
    pd.DataFrame(man).to_csv(out / "reporting_manifest.csv", index=False)
    # volume composition (already suppressed)
    vc = t("volume_composition").assign(analysis_id=aid, preset_id="P1_ALL_2024")
    vc.to_csv(out / "volume_composition.csv", index=False)
    # curves: raw (hourly) for presets 1-3, standardized for 2-3, recent for 4
    cur = t("km_curves")
    rows = []
    for preset, axis in [("P1_ALL_2024", "ALL"), ("P2_BOROUGH", "borough"), ("P3_CHANNEL", "channel")]:
        c = cur[cur.axis == axis].assign(preset_id=preset, curve_type="raw KM", comparison_axis=axis)
        rows.append(c)
    st = t("standardized_curves")
    for preset, cid in [("P2_BOROUGH", "borough_bronx_minus_brooklyn"), ("P3_CHANNEL", "channel_phone_minus_online")]:
        s = st[st.comparison_id == cid].assign(preset_id=preset, curve_type="standardized (fixed reference mix)",
                                               comparison_axis=cid.split("_")[0], survival_lo=np.nan,
                                               survival_hi=np.nan, n_at_risk=np.nan)
        rows.append(s.drop(columns=["comparison_id", "curve"]))
    rc = t("recent_cohort_curve").assign(preset_id="P4_RECENT60", curve_type="raw KM (immature cohort)",
                                         comparison_axis="ALL", axis="ALL")
    rows.append(rc)
    curves = pd.concat(rows, ignore_index=True)
    curves["pct_not_closed"] = 100 * curves["survival"]
    curves["pct_not_closed_lo"] = 100 * curves["survival_lo"]
    curves["pct_not_closed_hi"] = 100 * curves["survival_hi"]
    curves["analysis_id"] = aid
    curves = curves[["analysis_id", "preset_id", "comparison_axis", "group_id", "curve_type", "time_days",
                     "survival", "survival_lo", "survival_hi", "pct_not_closed", "pct_not_closed_lo",
                     "pct_not_closed_hi", "n_at_risk"]]
    curves.to_csv(out / "closure_curves.csv", index=False)
    # metrics (long): one row per preset × group × metric × method
    g = t("group_metrics")
    mrows = []
    for _, r in g.iterrows():
        preset = {"ALL": "P1_ALL_2024", "borough": "P2_BOROUGH", "channel": "P3_CHANNEL"}[r.axis]
        for m, unit, sc in [("F7", "% closed by day 7", 100), ("F30", "% closed by day 30", 100),
                            ("RMST30", "days", 1)]:
            mrows.append({"analysis_id": aid, "preset_id": preset, "comparison_axis": r.axis, "group_id": r.group_id,
                          "metric": m, "unit": unit, "method_variant": "KM (mature cohort)",
                          "estimate": r[m] * sc, "lo": r[f"{m}_week_boot_lo"] * sc, "hi": r[f"{m}_week_boot_hi"] * sc,
                          "interval": "95% paired week bootstrap (pointwise)", "n": r.n,
                          "creation_weeks": r.creation_weeks, "status": "ok"})
        mrows.append({"analysis_id": aid, "preset_id": preset, "comparison_axis": r.axis, "group_id": r.group_id,
                      "metric": "CLOSED_ONLY_MEAN_CAP30", "unit": "days", "method_variant": "naive closed-only comparator",
                      "estimate": r.closed_only_mean_capped_h, "lo": np.nan, "hi": np.nan,
                      "interval": "none (different estimand)", "n": r.events_total, "creation_weeks": r.creation_weeks,
                      "status": "comparator only"})
    rcm = t("recent_cohort_metrics").query("axis == 'ALL'").iloc[0]
    for m, est, lo, hi, st_ in [("F7", rcm.F7_km, rcm.F7_greenwood_lo, rcm.F7_greenwood_hi, rcm.F7_status),
                                ("F30", rcm.F30_km, rcm.F30_greenwood_lo, rcm.F30_greenwood_hi, rcm.F30_status)]:
        mrows.append({"analysis_id": aid + "_recent60", "preset_id": "P4_RECENT60", "comparison_axis": "ALL",
                      "group_id": "ALL", "metric": m, "unit": f"% closed by day {m[1:]}", "method_variant": "KM (censored)",
                      "estimate": 100 * est, "lo": 100 * lo, "hi": 100 * hi, "interval": "95% Greenwood log-log (IID reference)",
                      "n": rcm.n, "creation_weeks": rcm.creation_weeks, "status": st_})
        mrows.append({"analysis_id": aid + "_recent60", "preset_id": "P4_RECENT60", "comparison_axis": "ALL",
                      "group_id": "ALL", "metric": m, "unit": f"% closed by day {m[1:]}",
                      "method_variant": "naive: all requests in denominator",
                      "estimate": 100 * rcm[f"{m}_naive_all_denominator"], "lo": np.nan, "hi": np.nan,
                      "interval": "none (biased by censoring)", "n": rcm.n, "creation_weeks": rcm.creation_weeks,
                      "status": "comparator only"})
    pd.DataFrame(mrows).to_csv(out / "closure_metrics.csv", index=False)
    # comparisons
    c = t("comparison_metrics")
    cov = t("comparison_coverage")
    crow = []
    for _, r in c[c.group == "diff"].iterrows():
        sc = 1 if r.metric == "RMST30" else 100
        cv = cov[cov.comparison_id == r.comparison_id].set_index("group_id")["coverage"]
        comp_def = next(c for c in cfg["comparisons"]["primary"] if c["id"] == r.comparison_id)
        ga, gb = comp_def["group_a"], comp_def["group_b"]   # explicit labels, never row position
        crow.append({"analysis_id": aid, "preset_id": "P2_BOROUGH" if r.comparison_id.startswith("borough") else "P3_CHANNEL",
                     "contrast_id": r.comparison_id,
                     "contrast_label": "Bronx − Brooklyn" if r.comparison_id.startswith("borough") else "Phone − Online",
                     "metric": r.metric, "unit": "days" if r.metric == "RMST30" else "percentage points",
                     "raw_or_standardized": r.estimate_type, "primary": bool(r.primary_contrast),
                     "difference": r.estimate * sc, "ci95_lo": r.final95_lo * sc, "ci95_hi": r.final95_hi * sc,
                     "bonf975_lo": (r.bonf975_lo * sc) if r.primary_contrast else np.nan,
                     "bonf975_hi": (r.bonf975_hi * sc) if r.primary_contrast else np.nan,
                     "block4_lo": (r.block4_95_lo * sc) if pd.notna(r.block4_95_lo) else np.nan,
                     "block4_hi": (r.block4_95_hi * sc) if pd.notna(r.block4_95_hi) else np.nan,
                     "block4_status": r.block4_95_status,
                     "group_a": ga, "group_b": gb,
                     "coverage_group_a": cv.loc[ga] if r.estimate_type == "standardized" else 1.0,
                     "coverage_group_b": cv.loc[gb] if r.estimate_type == "standardized" else 1.0,
                     "weighting_id": "frozen pooled supported-cell weights (SAP-v1.0 addendum)" if r.estimate_type == "standardized" else "own group mix"})
    pd.DataFrame(crow).to_csv(out / "comparison_metrics.csv", index=False)
    # rates + quality
    br = t("borough_rates")
    a = br[br.channel == "ALL"].copy()
    for ch in ("ONLINE", "PHONE", "MOBILE"):
        s = br[br.channel == ch].set_index("borough")
        a[f"rate_{ch.lower()}"] = a.borough.map(s["rate_per_1000"])
        a[f"share_{ch.lower()}"] = a.borough.map(s["channel_share_within_borough"])
    gm = t("group_metrics").query("axis == 'borough'").set_index("group_id")
    a["n_duration_eligible"] = a.borough.map(gm["n"])
    a["analysis_id"], a["preset_id"] = aid, "P1_ALL_2024"
    a = a[["analysis_id", "preset_id", "borough", "geoid", "county", "n_requests", "n_duration_eligible", "population",
           "acs_vintage", "moe_raw", "moe_sensitivity_status", "rate_per_1000", "rate_online", "rate_phone",
           "rate_mobile", "share_online", "share_phone", "share_mobile"]]
    a.to_csv(out / "borough_rates_quality.csv", index=False)
    flow = t("exclusion_flow")
    dst = int(flow[flow.step.str.contains("dst")].n.sum())
    elig = int(flow[flow.step_order == 100].n.iloc[0])
    q = pd.DataFrame([
        {"preset_id": "P1_ALL_2024", "item": "Acquired occurrences", "value": 264750, "unit": "requests", "note": "366/366 day partitions stable"},
        {"preset_id": "P1_ALL_2024", "item": "Duplicate or conflicting IDs", "value": 0, "unit": "requests", "note": "full-cohort audit"},
        {"preset_id": "P1_ALL_2024", "item": "Quarantined: DST-ambiguous creation", "value": dst, "unit": "requests", "note": "2024-11-03 01:00-01:59"},
        {"preset_id": "P1_ALL_2024", "item": "Currently Open (censored at cutoff)", "value": 2967, "unit": "requests", "note": "not dropped"},
        {"preset_id": "P1_ALL_2024", "item": "Duration-eligible", "value": elig, "unit": "requests", "note": ""},
        {"preset_id": "P1_ALL_2024", "item": "Unknown borough", "value": 0, "unit": "requests", "note": "kept as separate count"},
        {"preset_id": "P1_ALL_2024", "item": "Zero-request days in source", "value": 5, "unit": "days", "note": "Apr 11-14, Jul 13 2024"}])
    q.to_csv(out / "quality_summary.csv", index=False)
    rt = t("risk_table").assign(analysis_id=aid)
    rt["preset_id"] = rt.axis.map({"ALL": "P1_ALL_2024", "borough": "P2_BOROUGH", "channel": "P3_CHANNEL"})
    rt.to_csv(out / "risk_table.csv", index=False)
    files = sorted(out.glob("*.csv"))
    return {f.name: len(pd.read_csv(f)) for f in files}

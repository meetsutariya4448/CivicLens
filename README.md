# CivicLens

Source repository: [CivicLens](https://github.com/meetsutariya4448/CivicLens). See [GitHub publication scope](docs/github_publication.md) for included assets and reproduction boundaries.

**How quickly are NYC heat and hot-water complaints recorded as closed — and which comparisons can the records actually support?**

CivicLens is a reproducible observational study of 264,750 HPD `HEAT/HOT WATER` service requests created in 2024 (NYC 311, `erm2-nwe9`), with measured data-platform evidence: DuckDB SQL, local PySpark, a real AWS S3 round trip, Databricks managed Delta and a local Tableau workbook. Closure means the administrative marker in 311, not a verified repair; requests are reported contacts, not incidents or need.

![Kaplan–Meier curves](reports/figures/fig2_km_curves.png)

## Results (snapshot 2026-10-10, cutoff 2026-10-09)

* **Recorded closure is fast and nearly complete:** 98.9% within 30 days (95% CI 98.2–99.4%); median 1.5 days; **RMST30 = 2.06 days** (1.82–2.28). Averaging only the 261,728 recorded closures answers a different question: **1.74 days** with each duration capped at 30 days, or **1.77 days** unrestricted — both leave out the 2,964 requests still open at the cutoff, which RMST30 keeps (each contributes 30 days).
* **Bronx − Brooklyn (primary):** standardized RMST30 **−0.68 days** (97.5% Bonferroni −0.89 to −0.49); raw −0.71. The observed descriptor/season/channel mix does not explain the gap.
* **PHONE − ONLINE (primary):** raw +0.42 → standardized **+0.19 days** (97.5% Bonferroni 0.06–0.29). Most of the raw gap is case mix.
* **Rates:** 5.8 (Staten Island) to 68.0 (Bronx) recorded requests per 1,000 ACS residents. These measure reporting intensity, not need. All five county MOEs are Census controlled-estimate sentinels, so no MOE band is shown.
* **Caveats:** paired week-bootstrap intervals under-covered slightly in synthetic checks (92–94% for nominal 95%). Four zero-request days in April 2024 look like a source recording gap.

Read next: [executive memo](reports/executive_memo.md) · [technical report](reports/technical_report.md) · [case study](reports/case_study.md) · [deliverables index](DELIVERABLES.md)

## What ran where

| Platform | Executed work | Key evidence |
|---|---|---|
| DuckDB 1.5.6 | Nine SQL designs (`sql/01–09`): quality, canonicalization, cohorts, case mix, geography, reference weights, risk sets, rates, reconciliation | All reconciliation, join and risk-set checks pass |
| Python (lifelines/NumPy) | KM, RMST30, standardization, paired week bootstrap (5,000 draws, seed 2027), sensitivities, simulation | lifelines parity ≤ 2e-13; mature identities verified |
| Local PySpark 4.0.4 | 3,456,770 all-311 2024 requests: raw-JSON ingest → canonical/quality/cohort → month-partitioned Parquet | Row-level parity with DuckDB on 9 tables; DuckDB was 6× faster on the full pipeline |
| AWS S3 (approved, $1 ceiling) | 848 objects / 125.6 MB with SHA-256 integrity, least-privilege checks, then full deletion | Cost estimated ≈ $0.005; bill pending AWS lag |
| Databricks Free Edition | S3-downloaded files → managed volume → same Spark code on serverless → 8 managed Delta tables; schema enforcement, idempotency, history | Exact parity with local Spark on 3.46M rows |
| Tableau Public 2026.2.3 (Desktop) | Five-panel local workbook; packaged `.twbx` with six Hyper extracts of the aggregate CSVs | Extracts equal source tables cell-for-cell; full dashboard rendered ([preview](dashboard/previews/dashboard_screen_capture.png), screen capture); not published |
| Reproduction | Fresh clone + new venv from `requirements.lock` + frozen inputs | 49 outputs byte-identical, 6 within floating tolerance |

## Verify a public checkout

```bash
brew install uv openjdk@17
uv venv --python 3.12 .venv && VIRTUAL_ENV=.venv uv pip sync requirements.lock && VIRTUAL_ENV=.venv uv pip install -e . --no-deps
.venv/bin/python -m civiclens.run smoke          # environment checks
.venv/bin/python -m pytest -ra                   # show why checks that need private inputs are skipped
```

The public checkout contains reviewed aggregates and the portable Tableau workbook.
A full rebuild with `.venv/bin/python -m civiclens.run all` requires the private
frozen inputs listed in the [reproducibility guide](docs/reproducibility.md#2-frozen-input-reproduction-no-network).

Re-acquiring data (`civiclens.run revalidate/acquire`) creates a new snapshot of a mutable source; see [docs/reproducibility.md](docs/reproducibility.md).

The dashboard generator creates six `.hyper` extracts of the reviewed aggregate
CSVs in `dashboard/data/extracts/`, because Tableau Desktop Public Edition requires
extract connections. The pinned Hyper API is included in `requirements.lock`.
Run `.venv/bin/python -c 'from civiclens.tableau import write_twb; print(write_twb())'`
to rebuild the workbook and verify every extract's values against its CSV.
Open `dashboard/CivicLens.twb` in Tableau to check rendering, then save a packaged
`.twbx` workbook and export the dashboard image. Generating the files alone does
not establish that the Tableau application opens and renders them.

## Repository map

`config/analysis.yaml` (frozen SAP v1.0 + outcome-blind addendum) · `docs/` (analysis plan, data dictionary, rights/assumptions, implementation log, deviations, completion checklist, reproducibility, AWS plan, cost/cleanup ledger, quality audit) · `sql/` · `src/civiclens/` · `notebooks/databricks_validation.py` · `tests/` · `reports/` (tables, figures, report, memo, case study, evidence ledger, resume drafts, interview notes, benchmark) · `dashboard/` (workbook, data, metric dictionary).

Request-level data (`data/`, `artifacts/private/`) are private and git-ignored.

## Sources and license

Data: NYC 311 / Office of Technology and Innovation via NYC Open Data (no license assigned in metadata; NYC Open Data terms apply). U.S. Census Bureau, 2020–2024 ACS 5-Year Estimates, Table B01003. See [docs/rights_and_assumptions.md](docs/rights_and_assumptions.md). Code: MIT ([LICENSE](LICENSE)); the license covers authored code only, not source data.

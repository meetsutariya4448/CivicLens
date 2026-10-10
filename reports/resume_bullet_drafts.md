# Resume bullet drafts (not applied to any resume)

Three measured drafts, each traceable to [evidence_ledger.md](evidence_ledger.md). Pick two for a one-page resume. Keep them narrower than the report, not stronger. Do not add "reduced delays", "causal", "production-scale" or "N× faster" claims. The Tableau clause is supported by a local, unpublished workbook (ledger C20); say "local" unless it is later published.

1. **Processing / SQL** — Built a reproducible pipeline over 3.46M NYC 311 requests (2024) with DuckDB SQL and PySpark, enforcing one-request grain via a duplicate/conflict ledger and DST-aware timestamp rules. Spark and DuckDB matched row for row on 9 tables, and a clean rebuild from frozen inputs reproduced every output. *(C02, C03, C14, C18)*

2. **Statistics** — Estimated censoring-aware closure metrics (Kaplan–Meier, 7/30-day closure, RMST30) for 264,692 heat/hot-water requests using a paired creation-week bootstrap. Case-mix standardization cut the phone-vs-online gap from 0.42 to 0.19 days, while the Bronx–Brooklyn gap held (−0.68 days, 97.5% CI −0.89 to −0.49). *(C04, C06, C07)*

3. **Cloud / reporting** — Verified a least-privilege AWS S3 round trip (848 objects, SHA-256-checked, then fully deleted; estimated cost under $0.02) and reran the same Spark transformations on Databricks serverless into managed Delta tables with schema-enforcement and idempotency tests; built a local aggregate-only Tableau workbook with Hyper extracts verified against source tables. *(C16, C17, C20)*

Shorter variants:

* "Analyzed 264K NYC heat complaints with Kaplan–Meier/RMST and a paired cluster bootstrap; standardization showed most of a phone-vs-online gap was case mix."
* "Processed 3.46M 311 records with exact DuckDB/PySpark/Databricks-Delta parity and a reproducible frozen-input rebuild."

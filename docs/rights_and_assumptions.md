# Source rights, attribution, privacy and assumptions

## Sources and rights

| Source | Use | Rights / terms as inspected | Attribution |
|---|---|---|---|
| NYC Open Data `erm2-nwe9` “311 Service Requests from 2020 to Present” | Request records (minimal projection) | NYC Open Data FAQ: no restrictions on use of Open Data; portal Terms of Use refer to NYC terms/privacy. Metadata `licenseId` is null — **no Creative Commons license is assigned or implied** | “Data: NYC 311 / Office of Technology and Innovation, NYC Open Data, dataset erm2-nwe9, retrieved <date>” |
| U.S. Census Bureau ACS 2024 5-year, table B01003 | County population estimate + MOE | U.S. government work; public domain. Census requests citation | “Source: U.S. Census Bureau, 2020–2024 American Community Survey 5-Year Estimates, Table B01003” |
| NYC311 county guide, Census TIGERweb county table | Borough→county/GEOID verification | Official reference pages | Cited in data dictionary |

Code license (`LICENSE`) covers authored code only; it does not relicense source data.

## Privacy rules (enforced by `civiclens.reporting.privacy_scan` and tests)

1. Acquisition projects only: `unique_key, created_date, closed_date, agency, agency_name, complaint_type, descriptor, status, borough, open_data_channel_type, resolution_action_updated_date`. No address, street, BBL, ZIP, coordinates, location point or resolution narrative is ever requested.
2. Request-level files (`data/`, `artifacts/private/`) are git-ignored and never exported to reports, Tableau, Databricks evidence exports or S3 outside the dedicated private bucket.
3. Public aggregates contain no request IDs, exact timestamps, or per-request durations. Count cells 1–10 are suppressed in public tables (`public_min_cell = 11`), with complementary-cell checks. This is a disclosure-reduction rule, not a formal privacy guarantee.
4. Credentials (Census key, AWS, Databricks) live only in environment variables or the providers' own config files outside the repository. URLs are logged with secret parameters redacted.

## Assumption register (from blueprint 13, with implementation status)

| ID | Assumption | Type | How handled |
|---|---|---|---|
| A1 | Requests are reported administrative contacts | Definition | No incident/need/person claims |
| A2 | Available valid closure timestamp is the event | Measurement | First/permanent closure unverified; unknown timing bounded |
| A3 | Coherent open/no-date status permits administrative censoring | Observability | Conditional on complete recording; reopening history unknown |
| A4 | Censoring sufficiently independent within groups/strata | Identification | Mature cohort; recent-cohort diagnostic |
| A5 | Floating timestamps are New York local time | Unverified convention | Raw text kept; DST flags; civil-clock sensitivity |
| A6 | Ordered extraction is reconciled, not atomic | Source behavior | Pre/post counts and revisions per partition; frozen bytes |
| A7 | Request ID defines unique grain | Contract | Full duplicate/conflict audit after acquisition |
| A8 | Descriptor/channel/agency are current observed attributes | Measurement | Vocabulary audit; not claimed immutable baseline |
| A9 | Shared support/fixed weights define comparisons | Design | ≥50/≥8/≥80% rule; withhold otherwise |
| A10 | Week clusters capture important shared variation | Uncertainty | Paired week bootstrap; 4-week block sensitivity |
| A11 | Borough↔county mapping suitable for coarse rates | Geography | 5-row verified dimension; no ZIP/ZCTA |
| A12 | ACS 2024 5-year is an illustrative resident denominator | Exposure | Period/commuter/housing caveats; MOE sensitivity |
| A13 | Census data access needs a key or official bulk file | Access | Official table-based summary file used (no key needed) |
| A14 | Local Spark/Databricks/AWS/Tableau work on the user's accounts/Mac | Execution | Smoke tests; platform gates marked blocked until executed |
| A15 | Million-plus engineering scope feasible | Target | Measured; actual scale reported |
| A16 | Budgets/no-cost products authorize no resources | Permission | Explicit AWS approval requested separately |
| A17 | Aggregation/suppression reduce disclosure | Publication | Workbook/export privacy audit; no publication without approval |

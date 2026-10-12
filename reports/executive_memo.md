# Memo: what 2024 heat/hot-water 311 records can and cannot tell us

**To:** HPD operations analytics (hypothetical stakeholder) · **From:** CivicLens study · **Data:** NYC 311 (`erm2-nwe9`) HPD HEAT/HOT WATER requests created in 2024, extracted 2026-10-10 (cutoff 2026-10-09); ACS 2020–2024 county population. Personal portfolio study; not commissioned by the City.

**Decision supported:** which request cohorts merit a closer look at how closures are recorded, and which comparisons should not be used for ranking.

## What we measured

264,750 recorded requests; 264,692 had usable timestamps (58 fell in the ambiguous fall-back hour and were set aside). "Closure" below means the administrative closure marker in 311, not a verified repair.

## Three findings

1. **Recorded closure is fast and nearly complete.** 98.9% of requests were recorded closed within 30 days (95% interval 98.2–99.4%); the median was 1.5 days. Within the first 30 days a request spent on average **2.06 days** without a closure marker (RMST30; 95% interval 1.82–2.28). An average over closed requests only answers a different question — 1.74 days with durations capped at 30 days (1.77 days unrestricted) — because it leaves out the 2,964 requests still open; report RMST30 or closure-by-day-N with the open count instead.

2. **Bronx requests were recorded closed faster than Brooklyn requests, and case mix does not explain it.** After holding the mix of descriptor, season and channel fixed, Bronx requests had **0.68 fewer days** without a recorded closure (97.5% Bonferroni interval 0.49–0.89 days). Raw and adjusted differences are almost the same. This is an observed difference in records, not evidence of better service or of discrimination.

3. **Most of the phone-versus-online gap is case mix.** Phone requests looked 0.42 days slower; after adjusting for descriptor, season and borough the gap is **0.19 days** (97.5% interval 0.06–0.29).

## What changes the interpretation

* The intervals are approximate: in synthetic checks the paired interval procedure covered the truth 92–94% of the time rather than 95%. A dependence check with four-week blocks widened the raw intervals by about half; both differences stayed on the same side of zero.
* Reported-request rates range from 5.8 (Staten Island) to 68.0 (Bronx) per 1,000 residents. These measure reporting intensity, which can depend on rental housing stock and reporting habits; they do not measure need.
* The source has zero heat requests on April 11–14, 2024 — likely a recording gap.

## Recommendations (investigations, not interventions)

1. Review closure-recording practice for Brooklyn versus Bronx heat requests, especially the ~1.8% still unclosed at day 30 in Brooklyn (0.75% in the Bronx).
2. Check whether phone intake routes requests differently before acting on the small residual channel gap.
3. Ask the data owner about the April 11–14, 2024 gap.
4. To speak to repair or need, obtain inspection/violation outcomes and a status history; these 311 records cannot answer those questions.

Full methods, sensitivity analyses and limitations: [technical_report.md](technical_report.md).

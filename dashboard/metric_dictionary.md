# Metric dictionary

| Metric (label in dashboard) | Definition | Unit | Denominator / population | Uncertainty shown | Do not read as |
|---|---|---|---|---|---|
| Recorded requests | Count of unique valid 311 request IDs created in the period | requests | All in-scope canonical requests (volume eligibility) | none (administrative count) | incidents, households, need |
| % recorded closed by day h, F(h) | 1 − KM S(h); a closure at exactly h counts | % | Duration-eligible requests (264,692 for 2024) | 95% paired creation-week bootstrap (2024); Greenwood IID (recent cohort) | % physically repaired |
| % not yet recorded closed | KM S(t) | % | Same | Greenwood log-log pointwise band (IID reference) | simultaneous band |
| RMST30 | ∫₀³⁰ S(t) dt, exact step integration | days | Same; open requests contribute up to 30 days | 95% paired week bootstrap | average time among closed requests |
| Closed-only mean (capped 30) | mean min(D, 30) over recorded closures | days | Closed requests only | none | an alternative to RMST30 (different population) |
| Raw difference | Group A metric − group B metric, each with its own case mix | days / pp | Compared groups | 95% paired week bootstrap; 4-week block (raw only) | causal effect |
| Standardized difference | Σ_s w_s (metric_A,s − metric_B,s) with frozen pooled supported-cell weights | days / pp | Supported cells (coverage ≥ 99.86%) | 95% and, for the two primary RMST30 contrasts, 97.5% Bonferroni | causal effect; global error control |
| Requests per 1,000 residents | 1,000 × recorded requests / ACS 2020–2024 B01003 estimate | per 1,000 | County population (one per borough, same for every channel) | none; MOE sensitivity withheld (controlled estimates) | incidence, need, equity |
| Channel share | Channel requests / all recorded requests in the borough or city | % | Recorded requests | none | channel preference of residents |

Presets: P1 all 2024 eligible requests; P2 borough comparison (Bronx − Brooklyn primary); P3 channel comparison (Phone − Online primary); P4 recent 60-day cohort (2026-08-10 to 2026-10-08; immature; separate). Source attribution: NYC 311 / OTI via NYC Open Data (`erm2-nwe9`, retrieved 2026-10-10); U.S. Census Bureau ACS 2020–2024 5-year Table B01003.

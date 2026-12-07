-- question: What hurts video completion rate the most across all audiences?
-- question: Which creative features lower CTR?
-- question: What helps conversion rate the most?
-- question: What is associated with a higher CPA across all audiences?
-- usage: All-audience lifts from feature_lift (model fingerprint) for one KPI: effect 'hurts' sorted by lift ascending (or 'helps' descending), with z_score and n_creatives as the evidence; lift is vs each creative's own channel x placement baseline. For CPA, lift above 1 means a higher (worse) CPA, so 'hurts' rows sort by lift descending. SIMULATED; say 'in simulated data, X is associated with ...', never 'X causes' or 'X boosts'.
SELECT
  l.feature_name,
  l.feature_value,
  ROUND(l.lift_pct * 100, 1) AS lift_vs_baseline_pct,
  ROUND(l.z_score, 2) AS z_score,
  l.n_creatives,
  ROUND(l.spend, 0) AS simulated_spend_usd
FROM {catalog}.{schema}.feature_lift l
WHERE l.fingerprint_source = 'model'
  AND l.kpi = 'vcr'
  AND l.effect = 'hurts'
  AND l.feature_value NOT IN ('not_applicable', 'unknown')
ORDER BY l.lift ASC
LIMIT 10

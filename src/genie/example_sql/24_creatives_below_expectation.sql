-- question: Which creatives are furthest below what their placements usually get on CPA?
-- question: Which creatives underperform on CTR for the placements they ran on?
-- question: Which ads beat expectations?
-- usage: Each creative's KPI against what the same delivery (its channel x placement mix) would get at the baseline, from the metric view creative_performance_metrics. For CPA a lift above 1 is a higher, worse CPA; for CTR, CVR, ROAS, VCR below 1 is worse. Keep only creatives with enough delivery (impressions). Filter `Quarter` ('2026-Q3', '2026-Q4') for one wave. All SIMULATED.
SELECT
  `Creative ID`,
  `Creative Title`,
  `Brand`,
  ROUND(MEASURE(`CPA`), 2) AS simulated_cpa_usd,
  ROUND(MEASURE(`Expected CPA`), 2) AS expected_cpa_usd,
  ROUND(MEASURE(`CPA Lift`), 2) AS cpa_vs_expected,
  MEASURE(`Impressions`) AS simulated_impressions
FROM {catalog}.{schema}.creative_performance_metrics
GROUP BY ALL
HAVING MEASURE(`Impressions`) >= 20000
ORDER BY cpa_vs_expected DESC
LIMIT 10

-- question: How did simulated CTR and spend trend week by week?
-- question: Show the weekly trend of CPA.
-- usage: Time trends from the metric view campaign_kpis by `Week` (or `Month`, `Date`). The simulated flight runs July to September 2026. SIMULATED.
SELECT
  `Week`,
  ROUND(MEASURE(`Spend`), 0) AS simulated_spend_usd,
  ROUND(100 * MEASURE(`CTR`), 2) AS simulated_ctr_pct,
  ROUND(MEASURE(`CPA`), 2) AS simulated_cpa_usd
FROM {catalog}.{schema}.campaign_kpis
GROUP BY ALL
ORDER BY `Week`

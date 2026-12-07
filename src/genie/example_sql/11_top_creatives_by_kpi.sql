-- question: Which 5 creatives have the highest simulated CTR?
-- question: Which creatives have the lowest CPA?
-- question: What are the top video creatives by completion rate?
-- usage: Rank creatives on one KPI from the metric view campaign_kpis grouped by `Creative ID`, `Creative Title`, `Brand` and `Media Type`; show spend and impressions next to the KPI so the volume behind it is visible. For CPA rank ascending (lower is better). SIMULATED.
SELECT
  `Creative ID`,
  `Creative Title`,
  `Brand`,
  `Media Type`,
  ROUND(100 * MEASURE(`CTR`), 2) AS simulated_ctr_pct,
  MEASURE(`Click Channel Impressions`) AS simulated_impressions_excl_ctv,
  ROUND(MEASURE(`Spend`), 0) AS simulated_spend_usd
FROM {catalog}.{schema}.campaign_kpis
GROUP BY ALL
ORDER BY simulated_ctr_pct DESC
LIMIT 5

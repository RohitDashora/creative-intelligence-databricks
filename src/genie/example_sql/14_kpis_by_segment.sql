-- question: Which audience segment has the highest simulated CTR?
-- question: How do the audience segments compare on conversion rate and CPA?
-- usage: Audience-segment KPIs from the metric view campaign_kpis by `Segment Name` (segment profile dimensions: `Age Bracket`, `Income Tier`, `Region`, `Lifestyle`). These are delivery KPIs; for which creative features suit a segment use top_features_for_segment. SIMULATED.
SELECT
  `Segment Name`,
  `Age Bracket`,
  ROUND(MEASURE(`Spend`), 0) AS simulated_spend_usd,
  ROUND(100 * MEASURE(`CTR`), 2) AS simulated_ctr_pct,
  ROUND(100 * MEASURE(`CVR`), 2) AS simulated_cvr_pct,
  ROUND(MEASURE(`CPA`), 2) AS simulated_cpa_usd
FROM {catalog}.{schema}.campaign_kpis
GROUP BY ALL
ORDER BY simulated_ctr_pct DESC

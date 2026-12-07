-- question: How did CR-0005 perform in each audience segment?
-- question: What was the CTR of creative 11 by channel?
-- usage: One creative's SIMULATED KPIs split by a dimension: filter the metric view campaign_kpis on `Creative ID` (normalise ids to CR- plus four digits) and group by `Segment Name`, `Channel` or `Week`. For which segments to target with it (with drivers and evidence) use segments_for_creative instead.
-- allow-empty: the example names a sample-library creative; a library of only your own creatives has none
SELECT
  `Segment Name`,
  ROUND(MEASURE(`Spend`), 0) AS simulated_spend_usd,
  ROUND(100 * MEASURE(`CTR`), 2) AS simulated_ctr_pct,
  ROUND(MEASURE(`CPA`), 2) AS simulated_cpa_usd
FROM {catalog}.{schema}.campaign_kpis
WHERE `Creative ID` = 'CR-0005'
GROUP BY ALL
ORDER BY simulated_ctr_pct DESC

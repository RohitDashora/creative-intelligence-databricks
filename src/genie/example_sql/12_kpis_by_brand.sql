-- question: How much simulated spend went to each brand, and at what CPA?
-- question: Which brand has the best ROAS?
-- usage: Brand-level SIMULATED KPIs from the metric view campaign_kpis (`Brand` comes from the campaign). Ratios of sums via MEASURE(); CTV excluded from CPA and ROAS by the measure definitions.
SELECT
  `Brand`,
  `Product Category`,
  ROUND(MEASURE(`Spend`), 0) AS simulated_spend_usd,
  ROUND(MEASURE(`CPA`), 2) AS simulated_cpa_usd,
  ROUND(MEASURE(`ROAS`), 2) AS simulated_roas,
  ROUND(100 * MEASURE(`CTR`), 2) AS simulated_ctr_pct
FROM {catalog}.{schema}.campaign_kpis
GROUP BY ALL
ORDER BY simulated_spend_usd DESC

-- question: What is the simulated CTR, CPA and ROAS by channel?
-- question: What is the CTR and VCR by channel and placement?
-- question: How did spend break down by channel?
-- usage: Campaign KPIs come from the metric view campaign_kpis: select dimensions, wrap every measure in MEASURE() with its backticked name, GROUP BY ALL. Ratios (CTR, VCR, CVR, CPA, ROAS) are ratios of sums, so never average them. CTR, CVR, CPA and ROAS are NULL for CTV (no clicks); VCR is NULL for images. All values SIMULATED. Show CTR and CVR as percentages (x 100).
SELECT
  `Channel`,
  `Placement`,
  ROUND(MEASURE(`Spend`), 0) AS simulated_spend_usd,
  MEASURE(`Impressions`) AS simulated_impressions,
  ROUND(100 * MEASURE(`CTR`), 2) AS simulated_ctr_pct,
  ROUND(100 * MEASURE(`VCR`), 1) AS simulated_vcr_pct,
  ROUND(MEASURE(`CPA`), 2) AS simulated_cpa_usd,
  ROUND(MEASURE(`ROAS`), 2) AS simulated_roas
FROM {catalog}.{schema}.campaign_kpis
GROUP BY ALL
ORDER BY simulated_spend_usd DESC

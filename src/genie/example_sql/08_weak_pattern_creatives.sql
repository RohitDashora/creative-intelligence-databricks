-- question: Which creatives have no clear hook, and how much did they spend?
-- question: Which creatives have no call to action, and what is their simulated CPA?
-- usage: Creatives carrying a weak pattern: the creative ids come from creative_feature_levels (model fingerprint; hook_style = none, cta_mechanism = none, first_brand_mention = late or visual_complexity = high), their SIMULATED spend and KPIs from the metric view campaign_kpis, filtered on `Creative ID`.
SELECT
  `Creative ID`,
  `Creative Title`,
  `Brand`,
  `Media Type`,
  ROUND(MEASURE(`Spend`), 0) AS simulated_spend_usd,
  ROUND(100 * MEASURE(`CTR`), 2) AS simulated_ctr_pct,
  ROUND(MEASURE(`CPA`), 2) AS simulated_cpa_usd
FROM {catalog}.{schema}.campaign_kpis
WHERE `Creative ID` IN (
  SELECT l.creative_id
  FROM {catalog}.{schema}.creative_feature_levels l
  WHERE l.fingerprint_source = 'model'
    AND l.feature_name = 'hook_style'
    AND l.feature_value = 'none'
)
GROUP BY ALL
ORDER BY simulated_spend_usd DESC

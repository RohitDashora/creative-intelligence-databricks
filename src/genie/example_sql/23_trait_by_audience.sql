-- question: How do creatives that talk to camera do with each audience on CTR?
-- question: Which audiences respond to creatives with a price appeal?
-- question: What is the CVR of creatives with no call to action, by audience?
-- usage: One creative trait (a feature level) across audiences, from the metric view feature_performance_metrics. Always filter one `Feature` and `Level`. CTR = the KPI of the ads with the trait shown to that audience; CTR Lift vs Audience = against that audience's own average on the same channels and placements (1.10 = 10% above). Creatives = the ads behind each number (fewer than 5 is weak evidence). All SIMULATED. For "especially for this audience vs the others" use audience_feature_affinity.index_vs_all instead (computed over all data).
SELECT
  `Segment Name`,
  ROUND(100 * MEASURE(`CTR`), 2) AS simulated_ctr_pct,
  ROUND(MEASURE(`CTR Lift vs Audience`), 2) AS ctr_vs_audience_baseline,
  MEASURE(`Creatives`) AS creatives,
  MEASURE(`CTR Volume`) AS impressions
FROM {catalog}.{schema}.feature_performance_metrics
WHERE `Feature` = 'direct_camera_engagement'
  AND `Level` = 'true'
GROUP BY ALL
ORDER BY ctr_vs_audience_baseline DESC

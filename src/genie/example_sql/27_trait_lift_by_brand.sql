-- question: For Kellogg's creatives, which creative choices go with a better CTR?
-- question: What works on social for video ads?
-- usage: Feature levels for one slice (brand, channel, media type, quarter), from the metric view feature_performance_metrics: CTR Lift = against ads on the same channel and placement (all audiences). Group by Feature and Level; leave out not_applicable and unknown; show Creatives as the evidence (fewer than 3 in a narrow slice is too few). All SIMULATED: associations from planted effects, not causes.
SELECT
  `Feature Label`,
  `Level Label`,
  ROUND(MEASURE(`CTR Lift`), 2) AS ctr_lift_vs_placement_baseline,
  MEASURE(`Creatives`) AS creatives,
  MEASURE(`CTR Volume`) AS impressions
FROM {catalog}.{schema}.feature_performance_metrics
WHERE `Channel` = 'social'
  AND `Media Type` = 'video'
  AND `Level` NOT IN ('not_applicable', 'unknown')
GROUP BY ALL
HAVING MEASURE(`Creatives`) >= 3
ORDER BY ctr_lift_vs_placement_baseline DESC
LIMIT 12

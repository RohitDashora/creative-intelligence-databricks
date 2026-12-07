-- question: Which creatives does the audience-fit model rate best for Value Seekers?
-- question: What does the model predict for Gen Z on CTR?
-- question: Which audience is the best fit for most creatives?
-- usage: The audience-fit model's batch scores (XGBoost in MLflow, Unity Catalog alias @champion) from the metric view audience_fit_metrics. Always filter `Model Alias` = 'champion' and one `KPI`. Avg Predicted Lift compares a creative with this audience vs its other audiences (it carries the audience's own level), so rank creatives WITHIN one audience. Trained on SIMULATED delivery: recommend-only.
SELECT
  `Creative ID`,
  `Creative Title`,
  `Media Type`,
  ROUND(100 * MEASURE(`Avg Predicted Value`), 2) AS predicted_ctr_pct,
  ROUND(MEASURE(`Avg Predicted Lift`), 1) AS predicted_lift_vs_other_audiences_pct
FROM {catalog}.{schema}.audience_fit_metrics
WHERE `Model Alias` = 'champion'
  AND `KPI` = 'ctr'
  AND `Segment Name` = 'Value Seekers'
GROUP BY ALL
ORDER BY predicted_lift_vs_other_audiences_pct DESC
LIMIT 10

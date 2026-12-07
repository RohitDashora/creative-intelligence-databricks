-- question: How accurate is the fingerprint on hook style?
-- question: How well does the model estimate speech rate?
-- question: Can we trust the model's scene cut velocity?
-- usage: Accuracy of one feature from the metric view fingerprint_quality_metrics, per reference source (measured / human / dataset, never blended) and media type, with the number of labels. Category features report Accuracy; numeric ones Within Tolerance and MAE (in the feature's unit); all report Applicability Agreement. A feature that is not in the view has no reference labels: check fingerprint_eval_coverage and say it is not yet evaluated.
SELECT
  `Feature Label`,
  `Reference Source`,
  `Media Type`,
  MEASURE(`Comparisons`) AS labels,
  ROUND(100 * MEASURE(`Accuracy`), 1) AS accuracy_pct,
  ROUND(100 * MEASURE(`Within Tolerance`), 1) AS within_tolerance_pct,
  ROUND(MEASURE(`MAE`), 2) AS mean_abs_error,
  ROUND(100 * MEASURE(`Applicability Agreement`), 1) AS applicability_agreement_pct
FROM {catalog}.{schema}.fingerprint_quality_metrics
WHERE `Feature` = 'hook_style'
GROUP BY ALL
ORDER BY `Reference Source`, `Media Type`

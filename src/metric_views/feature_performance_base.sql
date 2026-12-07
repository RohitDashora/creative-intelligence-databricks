-- Base view for the metric view feature_performance_metrics (a fixed, pre-computed step: the expected KPI counts).
-- Applied by scripts/create_metric_views.py before the metric views; {catalog} and {schema} are filled in there.
--
-- One row per creative x feature level x channel x placement x audience segment x week x quarter: creative_performance_base
-- (the actual and expected KPI counts, defined once there) joined to the model fingerprint's applicable levels (creative_feature_levels, fingerprint_source = 'model', status = 'applicable'). Each row carries
-- the actual KPI counts and the counts EXPECTED at the channel x placement baseline, exactly as
-- creative_intel.insights.feature_lift defines them, so SUM(actual) / SUM(expected) is that table's lift at any slice:
--   expected = KPI denominator x the channel x placement pooled rate (over every creative, rows with a denominator);
--   CTR, CVR, CPA and ROAS exclude CTV (not a click channel); VCR counts video placements only;
--   CVR, CPA and ROAS are also scaled by the product category's own over/under-performance vs the baseline,
--   computed leaving the creative out and clipped to [0.2, 5] (so a creative is never compared with itself).
-- The baseline is computed over ALL delivery, so a filtered slice (one segment, one brand) still compares with the
-- all-audience channel x placement baseline. "Especially for this segment vs the others" is selection-dependent and
-- stays in audience_feature_affinity / top_features_for_segment. All performance is SIMULATED.
CREATE OR REPLACE VIEW {catalog}.{schema}.feature_performance_base
COMMENT 'SIMULATED data (not real campaign results). Companion of the metric view feature_performance_metrics: one row per creative x applicable feature level (model fingerprint) x channel x placement x audience segment x week, with actual KPI counts and the counts expected at the channel x placement baseline (insights.feature_lift definition). Query feature_performance_metrics instead.'
AS
SELECT l.feature_name, meta.feature_label, meta.feature_group, l.feature_value, l.output_type, l.model, r.*
FROM {catalog}.{schema}.creative_performance_base r
JOIN {catalog}.{schema}.creative_feature_levels l
  ON l.creative_id = r.creative_id AND l.fingerprint_source = 'model' AND l.status = 'applicable'
-- feature labels and groups from creative_intel/taxonomy.py (filled in by the script)
LEFT JOIN (VALUES {feature_meta}) AS meta(feature_name, feature_label, feature_group, feature_output_type, tolerance)
  ON meta.feature_name = l.feature_name

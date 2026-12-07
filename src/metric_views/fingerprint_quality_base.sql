-- Base view for the metric view fingerprint_quality_metrics: one row per reference label (creative x feature x
-- reference source) next to the model's reading, scored with the rules of creative_intel.evaluate.compare:
--   applicability_match: the model's applicability equals the reference's (a missing model row counts as 'missing');
--   correct (category / boolean features, both sides applicable): case-insensitive equal labels;
--   abs_error and within_tolerance (numeric features, both sides applicable): |reference - model| and whether it is
--   within the feature's tolerance in its own unit (score 0.2, seconds 1.5, percent 15, wpm 25, energy 0.25).
-- Model rows the audio tools filled (filled_by = 'tools', hybrid frames mode) are left out, as in evaluate.compare;
-- model_filled_by says which values the model judged from the transcript ('transcript').
-- Applied by scripts/create_metric_views.py ({catalog}, {schema}, {feature_meta} filled in there).
CREATE OR REPLACE VIEW {catalog}.{schema}.fingerprint_quality_base
COMMENT 'Companion of the metric view fingerprint_quality_metrics: one row per reference label (creative x feature x reference source: measured, human or dataset) next to the model fingerprint, scored with the rules of creative_intel.evaluate (applicability match, label correct, absolute error, within tolerance). Query fingerprint_quality_metrics instead.'
AS
WITH meta AS (
  SELECT * FROM (VALUES {feature_meta}) AS m(feature_name, feature_label, feature_group, output_type, tolerance)
),
j AS (
  SELECT t.creative_id, t.feature_name, t.media_type, t.source AS reference_source,
         t.applicability AS applicability_reference, COALESCE(m.applicability, 'missing') AS applicability_model,
         t.raw_value AS reference_value, m.raw_value AS model_value,
         t.numeric_value AS reference_number, m.numeric_value AS model_number,
         m.confidence AS model_confidence, m.model, m.prompt_version, m.filled_by AS model_filled_by,
         meta.feature_label, meta.feature_group, meta.output_type, meta.tolerance
  FROM {catalog}.{schema}.creative_reference_labels t
  LEFT JOIN {catalog}.{schema}.creative_fingerprint m
    ON m.creative_id = t.creative_id AND m.feature_name = t.feature_name
  JOIN meta ON meta.feature_name = t.feature_name
  -- hybrid frames mode: a value the audio tools filled agrees with the measurement by construction, not model accuracy
  WHERE NOT (m.filled_by <=> 'tools')
)
SELECT j.*,
       applicability_reference = applicability_model AS applicability_match,
       CASE WHEN applicability_reference = 'applicable' AND applicability_model = 'applicable'
                 AND output_type IN ('category', 'boolean')
            THEN COALESCE(LOWER(reference_value) = LOWER(model_value), FALSE) END AS correct,
       CASE WHEN applicability_reference = 'applicable' AND applicability_model = 'applicable'
                 AND output_type NOT IN ('category', 'boolean')
            THEN ABS(reference_number - model_number) END AS abs_error,
       CASE WHEN applicability_reference = 'applicable' AND applicability_model = 'applicable'
                 AND output_type NOT IN ('category', 'boolean') AND reference_number IS NOT NULL
                 AND model_number IS NOT NULL
            THEN ABS(reference_number - model_number) <= tolerance END AS within_tolerance,
       -- tempo is a second number inside acoustic_energy ({"energy": .., "bpm": ..}): evaluate.compare's bpm_abs_error
       CASE WHEN feature_name = 'acoustic_energy' AND applicability_reference = 'applicable'
                 AND applicability_model = 'applicable' AND reference_number IS NOT NULL AND model_number IS NOT NULL
            THEN ABS(CAST(get_json_object(reference_value, '$.bpm') AS DOUBLE)
                     - CAST(get_json_object(model_value, '$.bpm') AS DOUBLE)) END AS bpm_abs_error
FROM j

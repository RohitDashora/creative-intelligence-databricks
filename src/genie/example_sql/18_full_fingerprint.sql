-- question: Show the model's fingerprint for CR-0005 with confidence and evidence.
-- question: List all 18 features of creative 11.
-- usage: The full Creative Fingerprint of one creative from creative_fingerprint: one row per feature with applicability (applicable / not_applicable / unknown), value, confidence, the model's evidence and whether it is an approximate estimate. For a short description use creative_profile.
-- allow-empty: the example names a sample-library creative; a library of only your own creatives has none
SELECT
  fp.feature_name,
  fp.applicability,
  fp.raw_value,
  fp.confidence,
  fp.is_approximate,
  fp.evidence
FROM {catalog}.{schema}.creative_fingerprint fp
WHERE fp.creative_id = 'CR-0005'
ORDER BY fp.feature_name

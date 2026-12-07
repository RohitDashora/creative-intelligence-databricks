-- question: About this ad (context from the Creative Intelligence app): a NEW upload with hook_style=product_reveal, cta_mechanism=verbal and audio_architecture=voiceover_music. Which audiences do ads with these traits do best with on CTR?
-- question: Which audiences respond best to a product reveal opening and a verbal call to action?
-- usage: For an ad that is not in the tables (a new upload, profile given in the message): its feature levels across audiences from audience_feature_affinity (model fingerprint only). lift_pct is against the audience's own baseline, index_vs_all how much more that audience responds than the others; z_score / index_z are the evidence (|z| >= 2 strong). n_creatives below 10 is thin evidence. SIMULATED performance: associations, recommend-only.
SELECT
  segment_name,
  feature_name,
  feature_value,
  ROUND(lift_pct * 100, 1) AS lift_vs_audience_baseline_pct,
  ROUND(z_score, 2) AS z_score,
  ROUND(index_vs_all, 2) AS index_vs_other_audiences,
  n_creatives
FROM {catalog}.{schema}.audience_feature_affinity
WHERE fingerprint_source = 'model'
  AND kpi = 'ctr'
  AND (feature_name, feature_value) IN (('hook_style', 'product_reveal'), ('cta_mechanism', 'verbal'),
                                        ('audio_architecture', 'voiceover_music'))
ORDER BY lift_vs_audience_baseline_pct DESC
LIMIT 20

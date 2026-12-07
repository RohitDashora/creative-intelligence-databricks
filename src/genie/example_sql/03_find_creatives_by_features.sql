-- question: Which videos have a product reveal hook and a voiceover?
-- question: Show me image ads with a bold text hook and a button call to action.
-- question: Which creatives show a single person looking into the camera?
-- usage: Find creatives by what they show or how they are made: filter creative_catalog (one row per creative, the model fingerprint as columns plus layout fields), one WHERE condition per property. Voiceover = audio_architecture voiceover_only or voiceover_music. Use creative_feature_levels only for numeric bands (fast / slow, early / late) that match feature_lift levels.
SELECT
  c.creative_id,
  c.title,
  c.brand,
  c.duration_s,
  c.hook_style,
  c.audio_architecture
FROM {catalog}.{schema}.creative_catalog c
WHERE c.media_type = 'video'
  AND c.hook_style = 'product_reveal'
  AND c.audio_architecture IN ('voiceover_only', 'voiceover_music')
ORDER BY c.creative_id

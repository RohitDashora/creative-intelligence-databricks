-- question: Which vertical videos show a person talking to camera?
-- question: Do we have TikTok or Reels style videos with someone speaking to the viewer?
-- question: Show 9:16 videos with a single presenter.
-- allow-empty: the library has no vertical videos until the modern social creatives land; the pattern is still the one to teach
-- usage: Vertical (TikTok / Reels / Shorts / Stories) videos from creative_catalog where a person looks into the camera (direct_camera_engagement = true) and there is speech (has_speech, or dialogue / voiceover). orientation is derived from width / height; platform_fit names where the shape runs. An empty result means none in the library yet: say so.
SELECT
  c.creative_id,
  c.title,
  c.brand,
  c.aspect_ratio,
  c.platform_fit,
  c.duration_s,
  c.talent_presence,
  c.audio_architecture
FROM {catalog}.{schema}.creative_catalog c
WHERE c.media_type = 'video'
  AND c.orientation = 'vertical'
  AND c.direct_camera_engagement = true
  AND c.has_speech
ORDER BY c.creative_id

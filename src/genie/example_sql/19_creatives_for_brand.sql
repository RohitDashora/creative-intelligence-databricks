-- question: What creatives do we have for Wonder Bread?
-- question: Show all Sanka ads.
-- question: Which creatives do we have for Kellogg's, and what format are they?
-- usage: The creatives of one advertiser from creative_catalog. Brand holds the advertiser's short name (Wonder for Wonder Bread), so match brand or title with ILIKE on the distinctive word. List id, title, media type, format, orientation, duration and the hook and appeal.
SELECT
  c.creative_id,
  c.title,
  c.brand,
  c.media_type,
  c.format,
  c.orientation,
  c.duration_s,
  c.hook_style,
  c.core_message_appeal
FROM {catalog}.{schema}.creative_catalog c
WHERE c.brand ILIKE '%wonder%' OR c.title ILIKE '%wonder%'
ORDER BY c.creative_id

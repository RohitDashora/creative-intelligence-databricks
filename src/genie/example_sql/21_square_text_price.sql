-- question: Which square images have on-screen text and a price appeal?
-- question: Show feed images that push a deal or discount with text on the image.
-- usage: Square images (orientation square, i.e. 1:1 feed) from creative_catalog with on-screen text (on_screen_text_presence_pct > 0) and a value / price appeal (core_message_appeal = value_price). Show how much of the canvas is text and the model's evidence for the appeal.
SELECT
  c.creative_id,
  c.title,
  c.brand,
  c.aspect_ratio,
  c.on_screen_text_presence_pct,
  c.cta_mechanism,
  c.core_message_appeal_evidence
FROM {catalog}.{schema}.creative_catalog c
WHERE c.media_type = 'image'
  AND c.orientation = 'square'
  AND c.on_screen_text_presence_pct > 0
  AND c.core_message_appeal = 'value_price'
ORDER BY c.on_screen_text_presence_pct DESC

-- question: Which creatives longer than 20 seconds do we have for food brands?
-- question: List food videos over 20 s with their hook and call to action.
-- usage: Videos in a broad category longer than a duration, from creative_catalog: category_group for broad words like food, beauty or home ('food & beverage' covers food, bakery, coffee, confectionery, beverages), product_category for one exact category, duration_s for the length in seconds. Show brand, length, hook, appeal and call to action.
SELECT
  c.creative_id,
  c.title,
  c.brand,
  c.product_category,
  c.duration_s,
  c.duration_bucket,
  c.hook_style,
  c.core_message_appeal,
  c.cta_mechanism
FROM {catalog}.{schema}.creative_catalog c
WHERE c.media_type = 'video'
  AND c.category_group = 'food & beverage'
  AND c.duration_s > 20
ORDER BY c.duration_s DESC

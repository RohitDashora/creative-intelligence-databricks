-- question: How many creatives do we have by format and orientation?
-- question: What share of our videos are vertical?
-- question: How many food creatives have someone talking to camera?
-- usage: Counts and shares of the creative library from the metric view creative_library_metrics (one row per creative, so every measure adds up). Dimensions include Category Group, Media Type, Format, Orientation, Platform Fit, Length, Licence and the model's taxonomy (Opening hook, Message appeal, Talent, Talks to camera, Call to action, Sound, Colour tone, On-screen text, Pace). Real creatives; nothing simulated.
SELECT
  `Media Type`,
  `Orientation`,
  MEASURE(`Creatives`) AS creatives,
  ROUND(100 * MEASURE(`Talks To Camera Share`), 0) AS talks_to_camera_pct,
  ROUND(MEASURE(`Avg Duration`), 1) AS avg_length_s
FROM {catalog}.{schema}.creative_library_metrics
GROUP BY ALL
ORDER BY `Media Type`, creatives DESC

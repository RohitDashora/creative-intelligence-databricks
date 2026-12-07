-- Unity Catalog SQL table functions owned by the "Creative Intelligence" Genie space (its trusted functions).
-- scripts/create_genie_space.py creates them (CREATE OR REPLACE) before it updates the space and lists them in
-- the space's sql_functions. Read-only lookups, model fingerprint only (fingerprint_source = 'model').
--
-- {catalog}.{schema} is replaced by the script. Statements end with a semicolon at the end of a line (the script
-- splits on that); keep semicolons inside a line only in string literals.
--
-- Try it:
--   SELECT * FROM {catalog}.{schema}.creative_profile('cr 5');
--   SELECT * FROM {catalog}.{schema}.top_features_for_segment('Gen Z Urban Trendsetters', 'ctr');
--   SELECT * FROM {catalog}.{schema}.segments_for_creative('CR-0005', NULL);

CREATE OR REPLACE FUNCTION {catalog}.{schema}.creative_profile(
  creative_id STRING COMMENT 'Creative id in any common form: CR-0005, cr-0005, CR0005, cr 5, creative 5. Only the number matters; it is padded to four digits.'
)
RETURNS TABLE (
  creative_id STRING COMMENT 'Normalised creative identifier, e.g. CR-0005 (creative_manifest.creative_id); your own creatives keep their BYO- id.',
  title STRING COMMENT 'Title of the creative at its open-licensed source.',
  description STRING COMMENT 'Short human description of the creative from its source catalog.',
  brand STRING COMMENT 'Advertiser or brand shown in the creative.',
  product_category STRING COMMENT 'Product category, e.g. coffee, home cleaning, travel.',
  campaign_name STRING COMMENT 'Campaign the creative belongs to (simulated campaign structure).',
  campaign_objective STRING COMMENT 'Objective of that campaign: awareness, consideration or conversion (simulated).',
  media_type STRING COMMENT 'image or video.',
  ad_format STRING COMMENT 'Ad format, e.g. feed_square, story_vertical, instream_landscape, banner_landscape.',
  duration_s DOUBLE COMMENT 'Video length in seconds; null for images.',
  orientation STRING COMMENT 'vertical, square or landscape (creative_catalog).',
  aspect_ratio STRING COMMENT 'Nearest standard aspect ratio, e.g. 9:16, 1:1, 16:9.',
  platform_fit STRING COMMENT 'Where this shape usually runs, e.g. TikTok / Reels / Shorts / Stories, social feed, in-stream / CTV, display.',
  collection STRING COMMENT 'Open collection the creative comes from, e.g. Prelinger Archives, Wikimedia Commons, Contra Labs.',
  license STRING COMMENT 'Open license of the file: Public Domain, CC0 1.0, CC BY 3.0 or CC BY 4.0.',
  hook_style STRING COMMENT 'Opening device of the first 3 seconds (video) or the dominant attention element (image), from the model fingerprint; not_applicable / unknown are reported as such.',
  hook_evidence STRING COMMENT 'The model''s evidence for hook_style (timestamps, quoted on-screen text).',
  core_message_appeal STRING COMMENT 'Main persuasion lever: functional_benefit, emotional, aspirational_lifestyle, social_proof, urgency_scarcity or value_price.',
  message_evidence STRING COMMENT 'The model''s evidence for core_message_appeal.',
  talent_presence STRING COMMENT 'Who appears: none, single_person, multiple_people, hands_only, illustrated_character, ...',
  direct_camera_engagement STRING COMMENT 'Whether someone looks into the lens: true, false or not_applicable (nobody appears).',
  context_setting STRING COMMENT 'Where the ad takes place, e.g. home_indoor, outdoor_nature, retail_store, studio_plain.',
  cta_mechanism STRING COMMENT 'How the ad asks for action: button, url_text, verbal, qr_code or none.',
  cta_evidence STRING COMMENT 'The model''s evidence for cta_mechanism.',
  audio_architecture STRING COMMENT 'Sound design (video only): voiceover_music, voiceover_only, dialogue, music_only, silent, ...; not_applicable for images.',
  dominant_color_tone STRING COMMENT 'Overall colour tone, e.g. warm, cool, neutral, dark_moody.',
  transcript STRING COMMENT 'What is said in the ad: speech-to-text of the soundtrack (faster-whisper); null for images and silent videos.',
  simulated_impressions BIGINT COMMENT 'SIMULATED impressions over the 90-day simulated flight, all channels.',
  simulated_spend_usd DOUBLE COMMENT 'SIMULATED media spend in USD, all channels.',
  simulated_ctr_pct DOUBLE COMMENT 'SIMULATED CTR in percent = clicks / impressions, ratio of sums, CTV excluded (no clicks on CTV).',
  simulated_vcr_pct DOUBLE COMMENT 'SIMULATED video completion rate in percent = video_completes / video_starts, ratio of sums; null for images.',
  simulated_cvr_pct DOUBLE COMMENT 'SIMULATED conversion rate in percent = conversions / clicks, ratio of sums, CTV excluded.',
  simulated_cpa_usd DOUBLE COMMENT 'SIMULATED cost per acquisition in USD = spend / conversions, ratio of sums, CTV excluded.',
  simulated_roas DOUBLE COMMENT 'SIMULATED return on ad spend = revenue / spend, ratio of sums, CTV excluded.',
  channels STRING COMMENT 'Channels the creative ran on in the simulation, e.g. social, olv, ctv, display.',
  data_note STRING COMMENT 'Caveat to carry into the answer.'
)
COMMENT 'Everything a media planner needs about one creative, in one row: what the ad is and its layout (creative_catalog, campaigns), what it shows and says (key features of the model fingerprint with the model''s evidence, plus the transcript, from creative_catalog), and its SIMULATED campaign metrics as ratios of sums (CTV excluded from CTR, CVR, CPA and ROAS). Read-only. Use it for "what is creative X about", "describe X", "tell me about X", "how did X perform".'
RETURN
WITH params AS (
  -- sample-library shorthands ("cr 5", "CR0005", "creative 5", "5") become CR-0005; any other id (your own
  -- creatives, e.g. BYO-SPRING-PROMO-3FA2C1) is used as given, upper-cased
  SELECT CASE WHEN upper(trim(creative_profile.creative_id)) RLIKE '^(CR|CREATIVE)?[ _-]*[0-9]+$'
              THEN concat('CR-', lpad(cast(cast(regexp_extract(creative_profile.creative_id, '([0-9]+)', 1) AS INT) AS STRING), 4, '0'))
              ELSE upper(trim(creative_profile.creative_id))
         END AS cid
),
m AS (
  SELECT cc.creative_id, cc.title, cc.description, cc.brand, cc.product_category, cc.campaign_name,
         c.objective AS campaign_objective, cc.media_type, cc.format AS ad_format, cc.duration_s,
         cc.orientation, cc.aspect_ratio, cc.platform_fit, cc.collection, cc.license,
         cc.hook_style, cc.hook_style_evidence AS hook_evidence, cc.core_message_appeal,
         cc.core_message_appeal_evidence AS message_evidence, cc.talent_presence,
         CASE WHEN cc.direct_camera_engagement IS NULL THEN 'not_applicable'
              ELSE lower(cast(cc.direct_camera_engagement AS STRING)) END AS direct_camera_engagement,
         cc.context_setting, cc.cta_mechanism, cc.cta_mechanism_evidence AS cta_evidence, cc.audio_architecture,
         cc.dominant_color_tone, cc.transcript
  FROM {catalog}.{schema}.creative_catalog cc
  JOIN params p ON cc.creative_id = p.cid
  LEFT JOIN {catalog}.{schema}.campaigns c ON c.campaign_id = cc.campaign_id
),
perf AS (
  SELECT cp.creative_id,
    SUM(cp.impressions) AS simulated_impressions,
    ROUND(SUM(cp.spend), 0) AS simulated_spend_usd,
    ROUND(100 * SUM(CASE WHEN cp.channel <> 'ctv' THEN cp.clicks END) / NULLIF(SUM(CASE WHEN cp.channel <> 'ctv' THEN cp.impressions END), 0), 2) AS simulated_ctr_pct,
    ROUND(100 * SUM(cp.video_completes) / NULLIF(SUM(cp.video_starts), 0), 1) AS simulated_vcr_pct,
    ROUND(100 * SUM(CASE WHEN cp.channel <> 'ctv' THEN cp.conversions END) / NULLIF(SUM(CASE WHEN cp.channel <> 'ctv' THEN cp.clicks END), 0), 1) AS simulated_cvr_pct,
    ROUND(SUM(CASE WHEN cp.channel <> 'ctv' THEN cp.spend END) / NULLIF(SUM(CASE WHEN cp.channel <> 'ctv' THEN cp.conversions END), 0), 2) AS simulated_cpa_usd,
    ROUND(SUM(CASE WHEN cp.channel <> 'ctv' THEN cp.revenue END) / NULLIF(SUM(CASE WHEN cp.channel <> 'ctv' THEN cp.spend END), 0), 2) AS simulated_roas,
    array_join(array_sort(collect_set(cp.channel)), ', ') AS channels
  FROM {catalog}.{schema}.campaign_performance cp
  JOIN params p ON cp.creative_id = p.cid
  GROUP BY cp.creative_id
)
SELECT m.creative_id, m.title, m.description, m.brand, m.product_category, m.campaign_name, m.campaign_objective,
       m.media_type, m.ad_format, m.duration_s, m.orientation, m.aspect_ratio, m.platform_fit, m.collection, m.license,
       m.hook_style, m.hook_evidence, m.core_message_appeal, m.message_evidence, m.talent_presence,
       m.direct_camera_engagement, m.context_setting, m.cta_mechanism, m.cta_evidence, m.audio_architecture,
       m.dominant_color_tone, m.transcript,
       perf.simulated_impressions, perf.simulated_spend_usd, perf.simulated_ctr_pct, perf.simulated_vcr_pct,
       perf.simulated_cvr_pct, perf.simulated_cpa_usd, perf.simulated_roas, perf.channels,
       'Features are model estimates with evidence; campaign metrics are SIMULATED (planted effects), not real results.' AS data_note
FROM m
LEFT JOIN perf ON perf.creative_id = m.creative_id;

-- top_features_for_segment and segments_for_creative mirror the helpers in src/creative_intel/insights.py and add
-- the evaluation status of each feature, so Genie can say which feature labels are unverified
-- (fingerprint_eval_coverage).

CREATE OR REPLACE FUNCTION {catalog}.{schema}.top_features_for_segment(
  segment_name STRING COMMENT 'Audience segment name or id, case-insensitive; a unique part of the name is enough (e.g. "Gen Z Urban Trendsetters", "Gen Z", "Value Seekers", "SEG-VALUE").',
  kpi STRING DEFAULT 'ctr' COMMENT 'KPI: ctr, vcr, cvr, cpa or roas. Plain names are mapped (click-through rate, completion rate, conversion rate, cost per acquisition, return on ad spend). NULL or empty = ctr.'
)
RETURNS TABLE (
  segment_name STRING COMMENT 'Audience segment.',
  segment_profile STRING COMMENT 'Age, income, region and lifestyle of the segment (simulated audience definition).',
  kpi STRING COMMENT 'KPI the lifts are measured on (lowercase).',
  lens STRING COMMENT 'works_best = highest lift vs the segment''s own channel x placement baseline; especially_for_segment = works better in this segment than the same creatives do in the other segments (index_vs_all); avoid = levels that hurt the KPI in this segment.',
  lens_rank INT COMMENT '1 = strongest within the lens.',
  feature_name STRING COMMENT 'Taxonomy feature (snake_case).',
  feature_value STRING COMMENT 'Feature level, e.g. hook_style = bold_text, cta_mechanism = none.',
  lift_pct DOUBLE COMMENT 'KPI vs the segment baseline in percent (+12.3 = 12.3% higher KPI). For cpa a negative value is better (cheaper).',
  z_score DOUBLE COMMENT 'Evidence strength of lift (creative-clustered), positive = helps.',
  evidence STRING COMMENT 'strong (|z| >= 2), moderate (|z| >= 1) or weak (|z| < 1).',
  index_vs_other_segments_pct DOUBLE COMMENT 'Same creatives in this segment vs in all other segments, in percent (+20 = works 20% better here). For cpa a negative value is better.',
  index_z DOUBLE COMMENT 'Evidence strength of the index, positive = helps more in this segment.',
  n_creatives BIGINT COMMENT 'Creatives with this feature level that ran in the segment (levels with fewer than 5 creatives are not in the table).',
  simulated_spend DOUBLE COMMENT 'SIMULATED spend in USD on those creatives in the segment.',
  kpi_value DOUBLE COMMENT 'KPI of creatives with the level in the segment.',
  baseline_value DOUBLE COMMENT 'Expected KPI at the segment''s channel x placement baseline.',
  fingerprint_eval_status STRING COMMENT 'evaluated = the model''s labels for this feature were checked against reference labels (see fingerprint_eval); not_yet_evaluated = no reference labels yet, so the label itself is unverified.',
  data_note STRING COMMENT 'Caveat to carry into the answer.'
)
COMMENT 'Which creative feature levels work best (and which to avoid) for one audience segment and KPI. Reads audience_feature_affinity for the model fingerprint. Performance is SIMULATED; lifts are associations, not causal effects. Read-only.'
RETURN
WITH params AS (
  SELECT
    lower(trim(top_features_for_segment.segment_name)) AS seg,
    CASE
      WHEN k IS NULL OR k = '' THEN 'ctr'
      WHEN k LIKE '%cpa%' OR k LIKE '%cost per%' OR k LIKE '%acquisition%' THEN 'cpa'
      WHEN k LIKE '%roas%' OR k LIKE '%return on%' THEN 'roas'
      WHEN k LIKE '%vcr%' OR k LIKE '%complet%' OR k LIKE '%view%' THEN 'vcr'
      WHEN k LIKE '%ctr%' OR k LIKE '%click%' THEN 'ctr'
      WHEN k LIKE '%cvr%' OR k LIKE '%conver%' THEN 'cvr'
      ELSE k
    END AS kpi
  FROM (SELECT lower(trim(top_features_for_segment.kpi)) AS k) AS kpi_in
),
aff AS (
  SELECT
    a.segment_id, a.segment_name, a.kpi, a.feature_name, a.feature_value, a.lift, a.lift_pct,
    a.z_score, a.effect, a.index_vs_all, a.index_z, a.n_creatives, a.spend, a.kpi_value,
    a.baseline_value,
    CASE WHEN a.kpi = 'cpa' THEN 1 / a.lift ELSE a.lift END AS good_lift,
    CASE WHEN a.kpi = 'cpa' THEN 1 / a.index_vs_all ELSE a.index_vs_all END AS good_index
  FROM {catalog}.{schema}.audience_feature_affinity a
  CROSS JOIN params p
  WHERE a.fingerprint_source = 'model'
    AND a.kpi = p.kpi
    AND (lower(a.segment_name) = p.seg
         OR lower(a.segment_id) = p.seg
         OR lower(a.segment_name) LIKE concat('%', p.seg, '%'))
),
ranked AS (
  -- strong / moderate evidence first, weak only to fill the list
  SELECT 'works_best' AS lens, f.*,
         row_number() OVER (PARTITION BY f.segment_id
                            ORDER BY CASE WHEN abs(f.z_score) >= 1 THEN 0 ELSE 1 END, f.good_lift DESC) AS lens_rank
  FROM aff f WHERE f.effect = 'helps'
  UNION ALL
  SELECT 'especially_for_segment' AS lens, f.*,
         row_number() OVER (PARTITION BY f.segment_id ORDER BY f.good_index DESC) AS lens_rank
  FROM aff f WHERE f.good_index > 1 AND f.index_z >= 1
  UNION ALL
  SELECT 'avoid' AS lens, f.*,
         row_number() OVER (PARTITION BY f.segment_id ORDER BY f.good_lift ASC) AS lens_rank
  FROM aff f WHERE f.effect = 'hurts' AND f.z_score <= -1
)
SELECT
  r.segment_name,
  concat_ws(', ', s.age_bracket, concat(s.income_tier, ' income'), s.region, s.lifestyle) AS segment_profile,
  r.kpi,
  r.lens,
  CAST(r.lens_rank AS INT) AS lens_rank,
  r.feature_name,
  r.feature_value,
  round(r.lift_pct * 100, 1) AS lift_pct,
  r.z_score,
  CASE WHEN abs(r.z_score) >= 2 THEN 'strong' WHEN abs(r.z_score) >= 1 THEN 'moderate' ELSE 'weak' END AS evidence,
  round((r.index_vs_all - 1) * 100, 1) AS index_vs_other_segments_pct,
  r.index_z,
  r.n_creatives,
  round(r.spend, 0) AS simulated_spend,
  round(r.kpi_value, 5) AS kpi_value,
  round(r.baseline_value, 5) AS baseline_value,
  coalesce(c.status, 'not_yet_evaluated') AS fingerprint_eval_status,
  'SIMULATED performance; association in simulated data, not a causal effect. Model fingerprint. Recommend-only.' AS data_note
FROM ranked r
LEFT JOIN {catalog}.{schema}.audience_segments s ON s.segment_id = r.segment_id
LEFT JOIN {catalog}.{schema}.fingerprint_eval_coverage c ON c.feature_name = r.feature_name
WHERE (r.lens = 'works_best' AND r.lens_rank <= 6)
   OR (r.lens = 'especially_for_segment' AND r.lens_rank <= 4)
   OR (r.lens = 'avoid' AND r.lens_rank <= 4)
ORDER BY r.segment_name,
         CASE r.lens WHEN 'works_best' THEN 1 WHEN 'especially_for_segment' THEN 2 ELSE 3 END,
         r.lens_rank;

CREATE OR REPLACE FUNCTION {catalog}.{schema}.segments_for_creative(
  creative_id STRING COMMENT 'Creative identifier, e.g. CR-0005 (case-insensitive).',
  kpi STRING DEFAULT NULL COMMENT 'ctr, cvr or vcr (plain names are mapped). NULL, empty, all or a KPI without recommendations (cpa, roas) = every KPI. VCR is returned for video creatives only.'
)
RETURNS TABLE (
  creative_id STRING COMMENT 'Creative identifier.',
  brand STRING COMMENT 'Brand shown in the creative.',
  title STRING COMMENT 'Title of the creative at its open-licensed source.',
  media_type STRING COMMENT 'image or video.',
  format STRING COMMENT 'Ad format.',
  kpi STRING COMMENT 'KPI the ranking is for: ctr, cvr or vcr.',
  segment_rank INT COMMENT '1 = best segment for the creative and KPI (top 3 are stored).',
  segment_id STRING COMMENT 'Segment identifier.',
  segment_name STRING COMMENT 'Recommended audience segment.',
  segment_profile STRING COMMENT 'Age, income, region and lifestyle of the segment (simulated audience definition).',
  expected_lift_vs_other_audiences_pct DOUBLE COMMENT 'Implied KPI difference vs the same creative in the other audiences, in percent (+9.0 = 9% higher). Model estimate from simulated data.',
  top_drivers STRING COMMENT 'The creative''s feature levels contributing most to the score, with their conditional effect in this segment.',
  driver_evidence STRING COMMENT 'Per driver: n_creatives with that level in the segment; index vs other segments (same creatives here vs elsewhere, the comparison behind the ranking) with index_z; lift vs the segment baseline with z; and whether the feature''s fingerprint is evaluated.',
  unverified_driver_features STRING COMMENT 'Driver features whose fingerprint has no reference labels yet (not_yet_evaluated); empty = all drivers evaluated.',
  n_levels BIGINT COMMENT 'Feature levels of the creative used in the score.',
  creative_weak_patterns STRING COMMENT 'Known weak patterns on the creative (e.g. hook_style=none; first_brand_mention=late), from creative_patterns; null = none.',
  data_note STRING COMMENT 'Caveat to carry into the answer.'
)
COMMENT 'Which audience segments to target with one creative, per KPI, from creative_segment_recommendations (model fingerprint), with the evidence behind each driver. Performance is SIMULATED; recommendations are associations, not causal effects, and are recommend-only. Read-only.'
RETURN
WITH params AS (
  SELECT
    upper(trim(segments_for_creative.creative_id)) AS cid,
    CASE
      WHEN k LIKE '%vcr%' OR k LIKE '%complet%' OR k LIKE '%view%' THEN 'vcr'
      WHEN k LIKE '%ctr%' OR k LIKE '%click%' THEN 'ctr'
      WHEN k LIKE '%cpa%' OR k LIKE '%cost per%' OR k LIKE '%roas%' OR k LIKE '%return on%' THEN NULL
      WHEN k LIKE '%cvr%' OR k LIKE '%conver%' THEN 'cvr'
      ELSE NULL
    END AS kpi
  FROM (SELECT lower(trim(segments_for_creative.kpi)) AS k) AS kpi_in
),
recs AS (
  SELECT r.creative_id, m.brand, m.title, m.media_type, m.format, r.kpi, r.rank, r.segment_id,
         s.segment_name,
         concat_ws(', ', s.age_bracket, concat(s.income_tier, ' income'), s.region, s.lifestyle) AS segment_profile,
         r.expected_index, r.top_drivers, r.n_levels
  FROM {catalog}.{schema}.creative_segment_recommendations r
  JOIN {catalog}.{schema}.creative_manifest m ON m.creative_id = r.creative_id
  JOIN {catalog}.{schema}.audience_segments s ON s.segment_id = r.segment_id
  CROSS JOIN params p
  WHERE r.fingerprint_source = 'model'
    AND upper(r.creative_id) = p.cid
    AND (p.kpi IS NULL OR r.kpi = p.kpi)
    AND NOT (r.kpi = 'vcr' AND m.media_type <> 'video')
),
drivers AS (
  SELECT recs.kpi, recs.segment_id, d.pos, d.driver,
         split_part(split_part(d.driver, ' (', 1), '=', 1) AS feature_name,
         split_part(split_part(d.driver, ' (', 1), '=', 2) AS feature_value
  FROM recs
  LATERAL VIEW posexplode(split(recs.top_drivers, '; ')) d AS pos, driver
),
driver_ev AS (
  SELECT dr.kpi, dr.segment_id,
         array_join(transform(array_sort(collect_list(named_struct(
           'pos', dr.pos,
           'txt', concat(dr.feature_name, '=', dr.feature_value, ': n_creatives=', coalesce(CAST(a.n_creatives AS STRING), '?'),
                         ', index vs other segments ', coalesce(CAST(round((a.index_vs_all - 1) * 100, 1) AS STRING), '?'), '%',
                         ' (index_z ', coalesce(CAST(a.index_z AS STRING), '?'), ')',
                         ', lift vs segment baseline ', coalesce(CAST(round(a.lift_pct * 100, 1) AS STRING), '?'), '%',
                         ' (z ', coalesce(CAST(a.z_score AS STRING), '?'), ')',
                         ', fingerprint ', coalesce(c.status, 'not_yet_evaluated'))))), x -> x.txt), '; ') AS driver_evidence,
         array_join(array_distinct(collect_list(
           CASE WHEN coalesce(c.status, 'not_yet_evaluated') <> 'evaluated' THEN dr.feature_name END)), ', ') AS unverified
  FROM drivers dr
  LEFT JOIN {catalog}.{schema}.audience_feature_affinity a
    ON a.fingerprint_source = 'model' AND a.segment_id = dr.segment_id AND a.kpi = dr.kpi
   AND a.feature_name = dr.feature_name AND a.feature_value = dr.feature_value
  LEFT JOIN {catalog}.{schema}.fingerprint_eval_coverage c ON c.feature_name = dr.feature_name
  GROUP BY dr.kpi, dr.segment_id
)
SELECT
  r.creative_id, r.brand, r.title, r.media_type, r.format, r.kpi,
  CAST(r.rank AS INT) AS segment_rank,
  r.segment_id, r.segment_name, r.segment_profile,
  round((r.expected_index - 1) * 100, 1) AS expected_lift_vs_other_audiences_pct,
  r.top_drivers,
  e.driver_evidence,
  e.unverified AS unverified_driver_features,
  r.n_levels,
  cp.red_flags AS creative_weak_patterns,
  'SIMULATED performance; ranking is a model estimate from associations in simulated data, not a causal effect. Model fingerprint. Recommend-only: no activation.' AS data_note
FROM recs r
LEFT JOIN driver_ev e ON e.kpi = r.kpi AND e.segment_id = r.segment_id
LEFT JOIN {catalog}.{schema}.creative_patterns cp ON cp.creative_id = r.creative_id AND cp.has_red_flag
ORDER BY r.kpi, r.rank;

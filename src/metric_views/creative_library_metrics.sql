-- Metric view: the creative library at a glance — how many creatives, of which kinds, with which properties.
-- Source: creative_catalog (one row per creative; notebook 10_creative_catalog). Numeric features appear as the
-- governed bands of creative_feature_levels (creative_intel/insights.py NUMERIC_BANDS), never re-cut here.
-- requires: creative_catalog
CREATE OR REPLACE VIEW {catalog}.{schema}.creative_library_metrics
WITH METRICS
LANGUAGE YAML
AS $$
version: 1.1
source: {catalog}.{schema}.creative_catalog
comment: >-
  The creative library: counts and shares of creatives by what they are (brand, format, orientation, platform fit,
  length, licence) and by what the multimodal model read in them (hook, appeal, talent, call to action, sound, colour,
  on-screen text, pace). One row per creative in creative_catalog, so every measure adds up across any dimension.
  Real, openly licensed or free-licence creatives; the taxonomy values are model output (check
  fingerprint_quality_metrics before trusting a feature). Nothing here is simulated.
joins:
  - name: lv_text
    source: {catalog}.{schema}.creative_feature_levels
    'on': "source.creative_id = lv_text.creative_id AND lv_text.feature_name = 'on_screen_text_presence' AND lv_text.fingerprint_source = 'model'"
  - name: lv_pace
    source: {catalog}.{schema}.creative_feature_levels
    'on': "source.creative_id = lv_pace.creative_id AND lv_pace.feature_name = 'scene_cut_velocity' AND lv_pace.fingerprint_source = 'model'"
  - name: lv_brand
    source: {catalog}.{schema}.creative_feature_levels
    'on': "source.creative_id = lv_brand.creative_id AND lv_brand.feature_name = 'first_brand_mention' AND lv_brand.fingerprint_source = 'model'"
dimensions:
  - name: Brand
    expr: source.brand
    display_name: Brand
    comment: Advertiser shown in the creative.
    synonyms: [advertiser]
  - name: Product Category
    expr: source.product_category
    display_name: Product category
    comment: Product category of the creative's campaign.
    synonyms: [category, vertical]
  - name: Category Group
    expr: source.category_group
    display_name: Category group
    comment: "Broad category (12 groups, e.g. food & beverage covers food, bakery, coffee, confectionery, beverages, nutrition)."
    synonyms: [broad category, sector]
  - name: Campaign
    expr: source.campaign_name
    display_name: Campaign
    comment: Campaign grouping the creative belongs to (simulated campaign structure).
  - name: Media Type
    expr: source.media_type
    display_name: Media type
    comment: "video or image."
  - name: Format
    expr: source.format
    display_name: Format
    comment: "Ad format, e.g. story_vertical, feed_square, instream_landscape, banner_landscape."
  - name: Orientation
    expr: source.orientation
    display_name: Orientation
    comment: "vertical, square or landscape, from width / height (creative_catalog.orientation)."
    synonyms: [aspect, vertical or horizontal]
  - name: Aspect Ratio
    expr: source.aspect_ratio
    display_name: Aspect ratio
    comment: "Nearest common aspect ratio, e.g. 9:16, 4:5, 1:1, 16:9."
  - name: Platform Fit
    expr: source.platform_fit
    display_name: Platform fit
    comment: "Where the shape fits: TikTok / Reels / Shorts / Stories, social feed, in-stream / CTV, display banner."
    synonyms: [platform, placement fit]
  - name: Duration Bucket
    expr: source.duration_bucket
    display_name: Length
    comment: "Video length band (up to 6 s bumper, 7-15 s, 16-30 s, over 30 s) or still image."
    synonyms: [length, duration]
  - name: License
    expr: source.license
    display_name: Licence
    comment: "Licence of the file, e.g. Public Domain, CC0 1.0, CC BY 4.0, Pexels License."
    synonyms: [licence, rights]
  - name: Collection
    expr: source.collection
    display_name: Collection
    comment: "Where the creative comes from, e.g. Prelinger Archives, Wikimedia Commons, Contra Labs, Pexels."
    synonyms: [source]
  - name: Hook Style
    expr: source.hook_style
    display_name: Opening hook
    comment: First 3-second hook style read by the model (none = no distinct opening device).
    synonyms: [hook, opening]
  - name: Message Appeal
    expr: source.core_message_appeal
    display_name: Message appeal
    comment: Core message appeal read by the model (functional benefit, emotional, value price, ...).
    synonyms: [appeal, message]
  - name: Talent
    expr: source.talent_presence
    display_name: Talent
    comment: Who is on screen (none, single person, group, celebrity, ...).
    synonyms: [people, talent presence]
  - name: Talks To Camera
    expr: "CASE WHEN source.direct_camera_engagement THEN 'yes' WHEN NOT source.direct_camera_engagement THEN 'no' END"
    display_name: Talks to camera
    comment: Whether someone looks or talks straight into the camera (direct camera engagement).
    synonyms: [direct camera engagement, to camera, ugc style]
  - name: Setting
    expr: source.context_setting
    display_name: Setting
    comment: Where the ad takes place (home indoor, outdoor urban, studio, ...).
  - name: CTA
    expr: source.cta_mechanism
    display_name: Call to action
    comment: How the ad asks the viewer to act (none, verbal, on-screen text, button, ...).
    synonyms: [call to action, cta mechanism]
  - name: Sound
    expr: source.audio_architecture
    display_name: Sound design
    comment: Audio architecture (voiceover with music, music only, dialogue, silent, ...); not applicable for images.
    synonyms: [audio, soundtrack]
  - name: Colour Tone
    expr: source.dominant_color_tone
    display_name: Colour tone
    comment: Dominant colour tone (warm, cool, neutral, vibrant, dark moody, ...).
    synonyms: [color, colour, palette]
  - name: On-Screen Text
    expr: lv_text.feature_value
    display_name: On-screen text
    comment: "On-screen text presence band (light, moderate, heavy; not_applicable when there is none to read), the governed band of creative_feature_levels."
    synonyms: [text overlay, captions on screen]
  - name: Pace
    expr: lv_pace.feature_value
    display_name: Pace
    comment: "Scene cut velocity band (fast, medium, slow); videos only."
    synonyms: [cut speed, editing pace]
  - name: Brand Timing
    expr: lv_brand.feature_value
    display_name: First brand mention
    comment: "When the brand first appears (early, mid, late); videos only."
  - name: Has Speech
    expr: "CASE WHEN source.has_speech THEN 'yes' ELSE 'no' END"
    display_name: Has speech
    comment: Whether someone speaks (transcript or a voice in the sound design).
  - name: Has Human Labels
    expr: "CASE WHEN source.has_human_labels THEN 'yes' ELSE 'no' END"
    display_name: Labelled by people
    comment: Whether people labelled this creative in the MLflow labeling session.
  - name: Prompt Version
    expr: source.prompt_version
    display_name: Prompt version
    comment: Prompt Registry version the fingerprint was made with.
measures:
  - name: Creatives
    expr: COUNT(DISTINCT source.creative_id)
    display_name: Creatives
    comment: Number of creatives.
    synonyms: [number of creatives, ads, count]
  - name: Videos
    expr: "COUNT(DISTINCT source.creative_id) FILTER (WHERE source.media_type = 'video')"
    display_name: Videos
    comment: Number of video creatives.
  - name: Images
    expr: "COUNT(DISTINCT source.creative_id) FILTER (WHERE source.media_type = 'image')"
    display_name: Images
    comment: Number of image creatives.
  - name: Vertical Creatives
    expr: "COUNT(DISTINCT source.creative_id) FILTER (WHERE source.orientation = 'vertical')"
    display_name: Vertical creatives
    comment: Number of vertical (portrait) creatives, e.g. 9:16 stories and reels.
  - name: Fingerprinted
    expr: "COUNT(DISTINCT source.creative_id) FILTER (WHERE source.fingerprint_model IS NOT NULL)"
    display_name: Fingerprinted
    comment: Creatives the multimodal model has read (they have a Creative Fingerprint).
  - name: Vertical Share
    expr: "AVG(CASE WHEN source.orientation = 'vertical' THEN 1.0 ELSE 0.0 END)"
    display_name: Vertical share
    comment: Share of creatives that are vertical.
    format: {type: percentage, decimal_places: {type: exact, places: 0}}
  - name: Avg Duration
    expr: AVG(source.duration_s)
    display_name: Average length (s)
    comment: Average video length in seconds (images have no length and are left out).
    format: {type: number, decimal_places: {type: exact, places: 1}}
  - name: Human Labelled Share
    expr: "AVG(CASE WHEN source.has_human_labels THEN 1.0 ELSE 0.0 END)"
    display_name: Labelled by people
    comment: Share of creatives that people labelled in the MLflow labeling session.
    format: {type: percentage, decimal_places: {type: exact, places: 0}}
  - name: Talks To Camera Share
    expr: "AVG(CASE WHEN source.direct_camera_engagement THEN 1.0 ELSE 0.0 END)"
    display_name: Talks to camera
    comment: Share of creatives where someone looks or talks into the camera (model reading).
    format: {type: percentage, decimal_places: {type: exact, places: 0}}
  - name: No Hook Share
    expr: "AVG(CASE WHEN source.hook_style = 'none' THEN 1.0 ELSE 0.0 END)"
    display_name: No opening hook
    comment: Share of creatives with no distinct opening hook (model reading).
    format: {type: percentage, decimal_places: {type: exact, places: 0}}
  - name: No CTA Share
    expr: "AVG(CASE WHEN source.cta_mechanism = 'none' THEN 1.0 ELSE 0.0 END)"
    display_name: No call to action
    comment: Share of creatives with no call to action (model reading).
    format: {type: percentage, decimal_places: {type: exact, places: 0}}
  - name: Low Confidence Features
    expr: AVG(source.n_low_confidence)
    display_name: Low-confidence features per creative
    comment: Average number of judgement features the model was less sure about (confidence below 0.6) per creative.
    format: {type: number, decimal_places: {type: exact, places: 1}}
$$

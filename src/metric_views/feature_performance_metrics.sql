-- Metric view: what each creative feature level goes with, as a lift vs the channel x placement baseline, at any
-- slice (brand, channel, audience, format, week). Source: feature_performance_base (feature_performance_base.sql).
-- Lifts equal creative_intel.insights.feature_lift's (the feature_lift table) when grouped by Feature and Level
-- with no filter; scripts/create_metric_views.py checks that. All performance numbers are SIMULATED.
-- Creative attributes (brand, format, orientation, platform fit) come from creative_catalog, the one creative table.
-- requires: creative_catalog
CREATE OR REPLACE VIEW {catalog}.{schema}.feature_performance_metrics
WITH METRICS
LANGUAGE YAML
AS $$
version: 1.1
source: {catalog}.{schema}.feature_performance_base
comment: >-
  SIMULATED data (not real campaign results). Creative feature performance: for each feature level of the model
  fingerprint (hook style = product reveal, CTA = none, ...), the KPI of the creatives that carry it vs what the same
  delivery would get at the channel x placement baseline (lift 1.25 = 25% above; for CPA a lift above 1 is a higher,
  worse CPA). Ratios of sums, so they stay correct for any brand / channel / audience / format / week slice; the
  baseline is always the all-audience channel x placement rate (CVR, CPA, ROAS also adjusted for product category).
  ALWAYS group or filter by Feature: each delivery row appears once per feature, so Spend, Impressions and lifts
  summed across features mix them. Creatives is a distinct count per cell (not summable). CTR, CVR, CPA, ROAS exclude
  CTV; VCR counts video placements only. Associations in simulated data with planted effects, not causes.
joins:
  - name: dim_creative
    source: {catalog}.{schema}.creative_catalog
    'on': source.creative_id = dim_creative.creative_id
  - name: dim_segment
    source: {catalog}.{schema}.audience_segments
    'on': source.segment_id = dim_segment.segment_id
dimensions:
  - name: Feature
    expr: source.feature_name
    display_name: Feature
    comment: Taxonomy feature name (one of the 18 in creative_intel/taxonomy.py), e.g. hook_style, cta_mechanism. Always group or filter by it.
    synonyms: [feature name, creative feature, property]
  - name: Feature Label
    expr: source.feature_label
    display_name: Feature label
    comment: Human label of the feature, e.g. First 3-Second Hook Style.
  - name: Feature Group
    expr: source.feature_group
    display_name: Feature group
    comment: "Taxonomy group: Visual and Pacing, Brand and Product, Talent, Messaging and Copy, Audio and Voice."
    synonyms: [feature category]
  - name: Level
    expr: source.feature_value
    display_name: Level
    comment: "The feature's level on the creative: a category label (product_reveal, none), true/false, or a numeric band (fast, medium, slow; early, mid, late)."
    synonyms: [feature value, value, band]
  - name: Level Label
    expr: "REPLACE(source.feature_value, '_', ' ')"
    display_name: Level label
    comment: The level with spaces instead of underscores, for display.
  - name: Creative ID
    expr: source.creative_id
    display_name: Creative ID
    comment: Creative id such as CR-0005 (creative_manifest.creative_id).
    synonyms: [creative, ad]
  - name: Brand
    expr: dim_creative.brand
    display_name: Brand
    comment: Advertiser shown in the creative (creative_catalog.brand).
    synonyms: [advertiser]
  - name: Product Category
    expr: source.product_category
    display_name: Product category
    comment: Product category of the creative's campaign.
    synonyms: [category, vertical]
  - name: Media Type
    expr: dim_creative.media_type
    display_name: Media type
    comment: "video or image."
  - name: Format
    expr: dim_creative.format
    display_name: Format
    comment: "Ad format from the manifest, e.g. story_vertical, feed_square, instream_landscape, banner_landscape."
  - name: Orientation
    expr: dim_creative.orientation
    display_name: Orientation
    comment: "vertical, square or landscape (creative_catalog.orientation, from width / height)."
    synonyms: [aspect, vertical or horizontal]
  - name: Platform Fit
    expr: dim_creative.platform_fit
    display_name: Platform fit
    comment: "Where the creative's shape fits: TikTok / Reels / Shorts / Stories, social feed, in-stream / CTV, display banner."
    synonyms: [platform]
  - name: Channel
    expr: source.channel
    display_name: Channel
    comment: "ctv, olv (online video), social or display. CTV has no clicks, so it has no CTR, CVR, CPA or ROAS lift."
  - name: Placement
    expr: source.placement
    display_name: Placement
    comment: "instream, feed, story or banner."
  - name: Segment ID
    expr: source.segment_id
    display_name: Segment ID
    comment: Audience segment id (audience_segments.segment_id).
  - name: Segment Name
    expr: dim_segment.segment_name
    display_name: Audience segment
    comment: Simulated audience segment. Filtering by it keeps the all-audience baseline; for "especially for this segment vs others" use audience_feature_affinity.
    synonyms: [audience, segment, persona]
  - name: Week
    expr: source.week
    display_name: Week
    comment: Monday of the delivery week.
  - name: Month
    expr: "DATE_TRUNC('MONTH', source.week)"
    display_name: Month
    comment: Month of the delivery week (by its Monday).
  - name: Quarter
    expr: source.quarter
    display_name: Quarter
    comment: "Calendar quarter of the delivery day, e.g. 2026-Q3; the simulated delivery waves are quarters (2026-Q3, 2026-Q4)."
    synonyms: [wave, delivery wave]
  - name: Model
    expr: source.model
    display_name: Fingerprint model
    comment: The multimodal model whose fingerprint gave the levels.
measures:
  - name: Creatives
    expr: COUNT(DISTINCT source.creative_id)
    display_name: Creatives
    comment: Number of distinct creatives in the cell. A distinct count, so it does not add up across cells.
    synonyms: [number of creatives, n creatives]
  - name: Spend
    expr: SUM(source.spend)
    display_name: Spend (SIMULATED)
    comment: SIMULATED spend in USD of the creatives in the cell, all channels. Correct only within one Feature.
    format: {type: currency, currency_code: USD, decimal_places: {type: exact, places: 0}}
  - name: Impressions
    expr: SUM(source.impressions)
    display_name: Impressions (SIMULATED)
    comment: SIMULATED impressions of the creatives in the cell, all channels. Correct only within one Feature.
    format: {type: number, abbreviation: compact}
  - name: CTR
    expr: SUM(source.ctr_obs) / NULLIF(SUM(source.ctr_den), 0)
    display_name: CTR (SIMULATED)
    comment: SIMULATED click-through rate of the creatives with this level (clicks / impressions, CTV excluded). A fraction.
    format: {type: percentage, decimal_places: {type: exact, places: 2}}
  - name: Baseline CTR
    expr: SUM(source.ctr_exp) / NULLIF(SUM(source.ctr_den), 0)
    display_name: Baseline CTR (SIMULATED)
    comment: The CTR the same delivery would get at the channel x placement baseline. A fraction.
    format: {type: percentage, decimal_places: {type: exact, places: 2}}
  - name: CTR Lift
    expr: SUM(source.ctr_obs) / NULLIF(SUM(source.ctr_exp), 0)
    display_name: CTR lift vs channel baseline (SIMULATED)
    comment: SIMULATED CTR vs baseline as a ratio (1.25 = 25% above the channel x placement baseline). Higher is better.
    synonyms: [ctr index, click-through lift]
    format: {type: number, decimal_places: {type: exact, places: 2}}
  - name: VCR
    expr: SUM(source.vcr_obs) / NULLIF(SUM(source.vcr_den), 0)
    display_name: VCR (SIMULATED)
    comment: SIMULATED video completion rate of the creatives with this level (completes / starts, video placements). A fraction.
    format: {type: percentage, decimal_places: {type: exact, places: 1}}
  - name: Baseline VCR
    expr: SUM(source.vcr_exp) / NULLIF(SUM(source.vcr_den), 0)
    display_name: Baseline VCR (SIMULATED)
    comment: The VCR the same delivery would get at the channel x placement baseline. A fraction.
    format: {type: percentage, decimal_places: {type: exact, places: 1}}
  - name: VCR Lift
    expr: SUM(source.vcr_obs) / NULLIF(SUM(source.vcr_exp), 0)
    display_name: VCR lift (SIMULATED)
    comment: SIMULATED VCR vs baseline as a ratio. Higher is better.
    synonyms: [completion lift]
    format: {type: number, decimal_places: {type: exact, places: 2}}
  - name: CVR
    expr: SUM(source.cvr_obs) / NULLIF(SUM(source.cvr_den), 0)
    display_name: CVR (SIMULATED)
    comment: SIMULATED conversion rate of the creatives with this level (conversions / clicks, CTV excluded). A fraction.
    format: {type: percentage, decimal_places: {type: exact, places: 2}}
  - name: Baseline CVR
    expr: SUM(source.cvr_exp) / NULLIF(SUM(source.cvr_den), 0)
    display_name: Baseline CVR (SIMULATED)
    comment: The CVR expected at the channel x placement baseline, adjusted for product category. A fraction.
    format: {type: percentage, decimal_places: {type: exact, places: 2}}
  - name: CVR Lift
    expr: SUM(source.cvr_obs) / NULLIF(SUM(source.cvr_exp), 0)
    display_name: CVR lift (SIMULATED)
    comment: SIMULATED CVR vs its category-adjusted baseline as a ratio. Higher is better.
    synonyms: [conversion lift]
    format: {type: number, decimal_places: {type: exact, places: 2}}
  - name: CPA
    expr: SUM(source.cpa_den) / NULLIF(SUM(source.cpa_obs), 0)
    display_name: CPA (SIMULATED)
    comment: SIMULATED cost per acquisition in USD of the creatives with this level (spend / conversions, CTV excluded). Lower is better.
    format: {type: currency, currency_code: USD, decimal_places: {type: exact, places: 2}}
  - name: Baseline CPA
    expr: SUM(source.cpa_den) / NULLIF(SUM(source.cpa_exp), 0)
    display_name: Baseline CPA (SIMULATED)
    comment: The CPA expected at the channel x placement baseline, adjusted for product category, in USD.
    format: {type: currency, currency_code: USD, decimal_places: {type: exact, places: 2}}
  - name: CPA Lift
    expr: SUM(source.cpa_exp) / NULLIF(SUM(source.cpa_obs), 0)
    display_name: CPA lift (SIMULATED)
    comment: SIMULATED CPA vs its baseline as a ratio, in KPI terms (1.25 = a 25% HIGHER, worse CPA). Lower is better.
    synonyms: [cost per acquisition lift]
    format: {type: number, decimal_places: {type: exact, places: 2}}
  - name: ROAS
    expr: SUM(source.roas_obs) / NULLIF(SUM(source.roas_den), 0)
    display_name: ROAS (SIMULATED)
    comment: SIMULATED return on ad spend of the creatives with this level (revenue / spend, CTV excluded).
    format: {type: number, decimal_places: {type: exact, places: 2}}
  - name: Baseline ROAS
    expr: SUM(source.roas_exp) / NULLIF(SUM(source.roas_den), 0)
    display_name: Baseline ROAS (SIMULATED)
    comment: The ROAS expected at the channel x placement baseline, adjusted for product category.
    format: {type: number, decimal_places: {type: exact, places: 2}}
  - name: ROAS Lift
    expr: SUM(source.roas_obs) / NULLIF(SUM(source.roas_exp), 0)
    display_name: ROAS lift (SIMULATED)
    comment: SIMULATED ROAS vs its category-adjusted baseline as a ratio. Higher is better.
    synonyms: [return on ad spend lift]
    format: {type: number, decimal_places: {type: exact, places: 2}}
  - name: CTR Lift vs Audience
    expr: SUM(source.ctr_obs) / NULLIF(SUM(source.ctr_exp_seg), 0)
    display_name: CTR lift vs the audience's baseline (SIMULATED)
    comment: "SIMULATED CTR of the creatives with this level vs what the same delivery gets at the AUDIENCE's own channel x placement rate (audience_feature_affinity.lift), as a ratio. Group by Segment Name. Higher is better."
    synonyms: [ctr lift vs segment, ctr vs audience baseline]
    format: {type: number, decimal_places: {type: exact, places: 2}}
  - name: CTR Volume
    expr: SUM(source.ctr_den)
    display_name: CTR volume (SIMULATED)
    comment: "SIMULATED denominator behind the CTR numbers (impressions): the evidence volume. Correct only within one Feature."
  - name: VCR Lift vs Audience
    expr: SUM(source.vcr_obs) / NULLIF(SUM(source.vcr_exp_seg), 0)
    display_name: VCR lift vs the audience's baseline (SIMULATED)
    comment: "SIMULATED VCR of the creatives with this level vs what the same delivery gets at the AUDIENCE's own channel x placement rate (audience_feature_affinity.lift), as a ratio. Group by Segment Name. Higher is better."
    synonyms: [vcr lift vs segment, vcr vs audience baseline]
    format: {type: number, decimal_places: {type: exact, places: 2}}
  - name: VCR Volume
    expr: SUM(source.vcr_den)
    display_name: VCR volume (SIMULATED)
    comment: "SIMULATED denominator behind the VCR numbers (video starts): the evidence volume. Correct only within one Feature."
  - name: CVR Lift vs Audience
    expr: SUM(source.cvr_obs) / NULLIF(SUM(source.cvr_exp_seg), 0)
    display_name: CVR lift vs the audience's baseline (SIMULATED)
    comment: "SIMULATED CVR of the creatives with this level vs what the same delivery gets at the AUDIENCE's own channel x placement rate (audience_feature_affinity.lift), as a ratio. Group by Segment Name. Higher is better."
    synonyms: [cvr lift vs segment, cvr vs audience baseline]
    format: {type: number, decimal_places: {type: exact, places: 2}}
  - name: CVR Volume
    expr: SUM(source.cvr_den)
    display_name: CVR volume (SIMULATED)
    comment: "SIMULATED denominator behind the CVR numbers (clicks): the evidence volume. Correct only within one Feature."
  - name: CPA Lift vs Audience
    expr: SUM(source.cpa_exp_seg) / NULLIF(SUM(source.cpa_obs), 0)
    display_name: CPA lift vs the audience's baseline (SIMULATED)
    comment: "SIMULATED CPA of the creatives with this level vs what the same delivery gets at the AUDIENCE's own channel x placement rate (audience_feature_affinity.lift), as a ratio. Group by Segment Name. Lower is better: above 1 is a higher, worse CPA."
    synonyms: [cpa lift vs segment, cpa vs audience baseline]
    format: {type: number, decimal_places: {type: exact, places: 2}}
  - name: CPA Volume
    expr: SUM(source.cpa_den)
    display_name: CPA volume (SIMULATED)
    comment: "SIMULATED denominator behind the CPA numbers (spend (USD)): the evidence volume. Correct only within one Feature."
  - name: ROAS Lift vs Audience
    expr: SUM(source.roas_obs) / NULLIF(SUM(source.roas_exp_seg), 0)
    display_name: ROAS lift vs the audience's baseline (SIMULATED)
    comment: "SIMULATED ROAS of the creatives with this level vs what the same delivery gets at the AUDIENCE's own channel x placement rate (audience_feature_affinity.lift), as a ratio. Group by Segment Name. Higher is better."
    synonyms: [roas lift vs segment, roas vs audience baseline]
    format: {type: number, decimal_places: {type: exact, places: 2}}
  - name: ROAS Volume
    expr: SUM(source.roas_den)
    display_name: ROAS volume (SIMULATED)
    comment: "SIMULATED denominator behind the ROAS numbers (spend (USD)): the evidence volume. Correct only within one Feature."
$$

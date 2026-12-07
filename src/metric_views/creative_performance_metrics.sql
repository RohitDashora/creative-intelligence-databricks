-- Metric view: each creative's KPI vs what the same delivery would get at the channel x placement baseline, at any
-- slice (brand, channel, audience, format, quarter). Source: creative_performance_base (one row per delivery cell, no
-- fan-out). Used by the app's "Creatives that need attention". All performance numbers are SIMULATED.
-- requires: creative_catalog
CREATE OR REPLACE VIEW {catalog}.{schema}.creative_performance_metrics
WITH METRICS
LANGUAGE YAML
AS $$
version: 1.1
source: {catalog}.{schema}.creative_performance_base
comment: >-
  SIMULATED data (not real campaign results). Creative performance against expectation: for each creative, its KPI
  vs what the same delivery (same channel x placement mix) would get at the all-creative baseline, so creatives on
  expensive or cheap placements compare fairly. Lift 1.25 = 25% above expectation; for CPA a lift above 1 is a
  higher, worse CPA. Ratios of sums, correct at any slice; one row per delivery cell, so Spend and Impressions add
  up. CTR, CVR, CPA, ROAS exclude CTV; VCR counts video placements only; CVR, CPA, ROAS baselines are adjusted for
  product category. Simulated with planted effects: shows the method, not real results.
joins:
  - name: dim_creative
    source: {catalog}.{schema}.creative_catalog
    'on': source.creative_id = dim_creative.creative_id
  - name: dim_segment
    source: {catalog}.{schema}.audience_segments
    'on': source.segment_id = dim_segment.segment_id
dimensions:
  - name: Creative ID
    expr: source.creative_id
    display_name: Creative ID
    comment: Creative id such as CR-0005.
    synonyms: [creative, ad]
  - name: Creative Title
    expr: dim_creative.title
    display_name: Creative title
    comment: Title of the creative.
    synonyms: [ad name]
  - name: Brand
    expr: dim_creative.brand
    display_name: Brand
    comment: Advertiser shown in the creative.
    synonyms: [advertiser]
  - name: Product Category
    expr: source.product_category
    display_name: Product category
    comment: Product category of the creative's campaign.
  - name: Media Type
    expr: dim_creative.media_type
    display_name: Media type
    comment: "video or image."
  - name: Format
    expr: dim_creative.format
    display_name: Format
    comment: "Ad format, e.g. story_vertical, feed_square, instream_landscape."
  - name: Orientation
    expr: dim_creative.orientation
    display_name: Orientation
    comment: "vertical, square or landscape (creative_catalog.orientation)."
  - name: Platform Fit
    expr: dim_creative.platform_fit
    display_name: Platform fit
    comment: "Where the shape fits: TikTok / Reels / Shorts / Stories, social feed, in-stream / CTV, display banner."
  - name: Channel
    expr: source.channel
    display_name: Channel
    comment: "ctv, olv (online video), social or display."
  - name: Placement
    expr: source.placement
    display_name: Placement
    comment: "instream, feed, story or banner."
  - name: Segment ID
    expr: source.segment_id
    display_name: Segment ID
    comment: Audience segment id.
  - name: Segment Name
    expr: dim_segment.segment_name
    display_name: Audience segment
    comment: Simulated audience segment (filtering keeps the all-audience baseline).
    synonyms: [audience, segment]
  - name: Week
    expr: source.week
    display_name: Week
    comment: Monday of the delivery week.
  - name: Quarter
    expr: source.quarter
    display_name: Quarter
    comment: "Calendar quarter of the delivery day (the simulated waves: 2026-Q3, 2026-Q4)."
    synonyms: [wave]
measures:
  - name: Spend
    expr: SUM(source.spend)
    display_name: Spend (SIMULATED)
    comment: SIMULATED spend in USD, all channels.
    format: {type: currency, currency_code: USD, decimal_places: {type: exact, places: 0}}
  - name: Impressions
    expr: SUM(source.impressions)
    display_name: Impressions (SIMULATED)
    comment: SIMULATED impressions, all channels.
    format: {type: number, abbreviation: compact}
  - name: CTR
    expr: SUM(source.ctr_obs) / NULLIF(SUM(source.ctr_den), 0)
    display_name: CTR (SIMULATED)
    comment: SIMULATED click-through rate (CTV excluded). A fraction.
    format: {type: percentage, decimal_places: {type: exact, places: 2}}
  - name: Expected CTR
    expr: SUM(source.ctr_exp) / NULLIF(SUM(source.ctr_den), 0)
    display_name: Expected CTR (SIMULATED)
    comment: The CTR the same delivery would get at the channel x placement baseline. A fraction.
    format: {type: percentage, decimal_places: {type: exact, places: 2}}
  - name: CTR Lift
    expr: SUM(source.ctr_obs) / NULLIF(SUM(source.ctr_exp), 0)
    display_name: CTR vs expected (SIMULATED)
    comment: SIMULATED CTR vs expected as a ratio (1.25 = 25% above). Higher is better.
    format: {type: number, decimal_places: {type: exact, places: 2}}
  - name: VCR
    expr: SUM(source.vcr_obs) / NULLIF(SUM(source.vcr_den), 0)
    display_name: VCR (SIMULATED)
    comment: SIMULATED video completion rate (video placements). A fraction.
    format: {type: percentage, decimal_places: {type: exact, places: 1}}
  - name: Expected VCR
    expr: SUM(source.vcr_exp) / NULLIF(SUM(source.vcr_den), 0)
    display_name: Expected VCR (SIMULATED)
    comment: The VCR expected at the channel x placement baseline. A fraction.
    format: {type: percentage, decimal_places: {type: exact, places: 1}}
  - name: VCR Lift
    expr: SUM(source.vcr_obs) / NULLIF(SUM(source.vcr_exp), 0)
    display_name: VCR vs expected (SIMULATED)
    comment: SIMULATED VCR vs expected as a ratio. Higher is better.
    format: {type: number, decimal_places: {type: exact, places: 2}}
  - name: CVR
    expr: SUM(source.cvr_obs) / NULLIF(SUM(source.cvr_den), 0)
    display_name: CVR (SIMULATED)
    comment: SIMULATED conversion rate (CTV excluded). A fraction.
    format: {type: percentage, decimal_places: {type: exact, places: 2}}
  - name: Expected CVR
    expr: SUM(source.cvr_exp) / NULLIF(SUM(source.cvr_den), 0)
    display_name: Expected CVR (SIMULATED)
    comment: The CVR expected at the channel x placement baseline, adjusted for product category. A fraction.
    format: {type: percentage, decimal_places: {type: exact, places: 2}}
  - name: CVR Lift
    expr: SUM(source.cvr_obs) / NULLIF(SUM(source.cvr_exp), 0)
    display_name: CVR vs expected (SIMULATED)
    comment: SIMULATED CVR vs expected as a ratio. Higher is better.
    format: {type: number, decimal_places: {type: exact, places: 2}}
  - name: CPA
    expr: SUM(source.cpa_den) / NULLIF(SUM(source.cpa_obs), 0)
    display_name: CPA (SIMULATED)
    comment: SIMULATED cost per acquisition in USD (CTV excluded). Lower is better.
    format: {type: currency, currency_code: USD, decimal_places: {type: exact, places: 2}}
  - name: Expected CPA
    expr: SUM(source.cpa_den) / NULLIF(SUM(source.cpa_exp), 0)
    display_name: Expected CPA (SIMULATED)
    comment: The CPA expected at the channel x placement baseline, adjusted for product category, in USD.
    format: {type: currency, currency_code: USD, decimal_places: {type: exact, places: 2}}
  - name: CPA Lift
    expr: SUM(source.cpa_exp) / NULLIF(SUM(source.cpa_obs), 0)
    display_name: CPA vs expected (SIMULATED)
    comment: SIMULATED CPA vs expected as a ratio, in KPI terms (1.25 = a 25% higher, worse CPA). Lower is better.
    format: {type: number, decimal_places: {type: exact, places: 2}}
  - name: ROAS
    expr: SUM(source.roas_obs) / NULLIF(SUM(source.roas_den), 0)
    display_name: ROAS (SIMULATED)
    comment: SIMULATED return on ad spend (CTV excluded).
    format: {type: number, decimal_places: {type: exact, places: 2}}
  - name: Expected ROAS
    expr: SUM(source.roas_exp) / NULLIF(SUM(source.roas_den), 0)
    display_name: Expected ROAS (SIMULATED)
    comment: The ROAS expected at the channel x placement baseline, adjusted for product category.
    format: {type: number, decimal_places: {type: exact, places: 2}}
  - name: ROAS Lift
    expr: SUM(source.roas_obs) / NULLIF(SUM(source.roas_exp), 0)
    display_name: ROAS vs expected (SIMULATED)
    comment: SIMULATED ROAS vs expected as a ratio. Higher is better.
    format: {type: number, decimal_places: {type: exact, places: 2}}
$$

-- Metric view: the campaign KPIs, defined once for Genie, the dashboard and SQL.
-- Applied by scripts/create_metric_views.py ({catalog} and {schema} are filled in there).
-- KPI definitions match src/creative_intel/insights.py KPIS: every KPI is a ratio of sums (volume weighted), and
-- CTR, CVR, CPA and ROAS exclude CTV (not a click channel). All performance numbers are SIMULATED.
CREATE OR REPLACE VIEW {catalog}.{schema}.campaign_kpis
WITH METRICS
LANGUAGE YAML
AS $$
version: 1.1
source: {catalog}.{schema}.campaign_performance
comment: >-
  SIMULATED data (not real campaign results). Campaign KPIs over campaign_performance (one row per day x campaign x
  creative x channel x placement x audience segment), joined to campaigns, audience_segments and creative_manifest.
  Query with MEASURE(): KPIs are ratios of sums, so they stay correct at any grouping. CTR, CVR, CPA and ROAS exclude
  CTV (not a click channel); VCR counts video placements only. The numbers come from planted effects on the reference
  labels (synthetic_truth_effects): they show the method, not real-world results.
joins:
  - name: dim_campaign
    source: {catalog}.{schema}.campaigns
    'on': source.campaign_id = dim_campaign.campaign_id
  - name: dim_segment
    source: {catalog}.{schema}.audience_segments
    'on': source.segment_id = dim_segment.segment_id
  - name: dim_creative
    source: {catalog}.{schema}.creative_manifest
    'on': source.creative_id = dim_creative.creative_id
dimensions:
  - name: Date
    expr: source.date
    display_name: Date
    comment: Day of the simulated delivery (July to December 2026, two waves).
  - name: Week
    expr: "DATE_TRUNC('WEEK', source.date)"
    display_name: Week
    comment: Monday of the delivery week.
  - name: Month
    expr: "DATE_TRUNC('MONTH', source.date)"
    display_name: Month
    comment: First day of the delivery month.
  - name: Wave
    expr: source.wave
    display_name: Wave (quarter)
    comment: "Simulated delivery wave: 2026-Q3 (Jul-Sep) or 2026-Q4 (Oct-Dec). Each wave has its own campaigns; four audience segments only exist from 2026-Q4."
    synonyms: [quarter, flight, period]
  - name: Campaign ID
    expr: source.campaign_id
    display_name: Campaign ID
    comment: Simulated campaign id (campaigns.campaign_id).
  - name: Brand
    expr: dim_creative.brand
    display_name: Brand
    comment: Advertiser shown in the creative (creative_manifest.brand). Use this for "which brand" questions.
    synonyms: [advertiser, creative brand]
  - name: Campaign Brand
    expr: dim_campaign.brand
    display_name: Campaign lead brand
    comment: Lead brand of the simulated campaign the creative ran in (campaigns.brand); a campaign can carry creatives of several advertisers, so prefer Brand.
  - name: Objective
    expr: dim_campaign.objective
    display_name: Campaign objective
    comment: Simulated campaign objective.
  - name: Product Category
    expr: source.product_category
    display_name: Product category
    comment: Product category of the campaign; conversion KPIs differ by category, so compare like with like.
    synonyms: [category, vertical]
  - name: Creative ID
    expr: source.creative_id
    display_name: Creative ID
    comment: "Creative id such as CR-0005 (creative_manifest.creative_id). Use creative_profile(creative_id) for what the creative is about."
    synonyms: [creative, ad, asset]
  - name: Creative Title
    expr: dim_creative.title
    display_name: Creative title
    comment: Title of the creative from its open-licensed source.
    synonyms: [ad name, creative name]
  - name: Media Type
    expr: source.media_type
    display_name: Media type
    comment: "video or image."
    synonyms: [format, asset type]
  - name: Channel
    expr: source.channel
    display_name: Channel
    comment: "ctv, olv (online video), social or display. CTV has no clicks, so it is excluded from CTR, CVR, CPA and ROAS."
    synonyms: [media channel]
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
    comment: Name of the simulated audience segment, for example Gen Z Urban Trendsetters.
    synonyms: [audience, segment, persona]
  - name: Age Bracket
    expr: dim_segment.age_bracket
    display_name: Age bracket
    comment: Age bracket of the audience segment.
    synonyms: [age]
  - name: Income Tier
    expr: dim_segment.income_tier
    display_name: Income tier
    comment: Income tier of the audience segment.
  - name: Region
    expr: dim_segment.region
    display_name: Region
    comment: Region of the audience segment.
  - name: Lifestyle
    expr: dim_segment.lifestyle
    display_name: Lifestyle
    comment: Lifestyle descriptor of the audience segment.
measures:
  - name: Spend
    expr: SUM(source.spend)
    display_name: Spend (SIMULATED)
    comment: SIMULATED media spend in USD, all channels.
    synonyms: [cost, media cost, budget spent]
    format: {type: currency, currency_code: USD, decimal_places: {type: exact, places: 0}}
  - name: Impressions
    expr: SUM(source.impressions)
    display_name: Impressions (SIMULATED)
    comment: SIMULATED impressions, all channels.
    synonyms: [views served]
    format: {type: number, abbreviation: compact}
  - name: Clicks
    expr: SUM(source.clicks)
    display_name: Clicks (SIMULATED)
    comment: SIMULATED clicks, all channels (CTV clicks are near zero).
  - name: Conversions
    expr: SUM(source.conversions)
    display_name: Conversions (SIMULATED)
    comment: SIMULATED conversions, all channels.
  - name: Revenue
    expr: SUM(source.revenue)
    display_name: Revenue (SIMULATED)
    comment: SIMULATED attributed revenue in USD, all channels.
    format: {type: currency, currency_code: USD, decimal_places: {type: exact, places: 0}}
  - name: Video Starts
    expr: SUM(source.video_starts)
    display_name: Video starts (SIMULATED)
    comment: SIMULATED video starts (video placements only).
  - name: Video Completes
    expr: SUM(source.video_completes)
    display_name: Video completes (SIMULATED)
    comment: SIMULATED video completes (video placements only).
  - name: Click Channel Impressions
    expr: SUM(source.impressions) FILTER (WHERE source.channel <> 'ctv')
    display_name: Impressions excl. CTV (SIMULATED)
    comment: SIMULATED impressions outside CTV; the denominator of CTR.
  - name: Click Channel Clicks
    expr: SUM(source.clicks) FILTER (WHERE source.channel <> 'ctv')
    display_name: Clicks excl. CTV (SIMULATED)
    comment: SIMULATED clicks outside CTV; the numerator of CTR and denominator of CVR.
  - name: Click Channel Conversions
    expr: SUM(source.conversions) FILTER (WHERE source.channel <> 'ctv')
    display_name: Conversions excl. CTV (SIMULATED)
    comment: SIMULATED conversions outside CTV; used by CVR and CPA.
  - name: Click Channel Spend
    expr: SUM(source.spend) FILTER (WHERE source.channel <> 'ctv')
    display_name: Spend excl. CTV (SIMULATED)
    comment: SIMULATED spend in USD outside CTV; used by CPA and ROAS.
    format: {type: currency, currency_code: USD, decimal_places: {type: exact, places: 0}}
  - name: Click Channel Revenue
    expr: SUM(source.revenue) FILTER (WHERE source.channel <> 'ctv')
    display_name: Revenue excl. CTV (SIMULATED)
    comment: SIMULATED revenue in USD outside CTV; the numerator of ROAS.
    format: {type: currency, currency_code: USD, decimal_places: {type: exact, places: 0}}
  - name: CTR
    expr: "MEASURE(`Click Channel Clicks`) / NULLIF(MEASURE(`Click Channel Impressions`), 0)"
    display_name: CTR (SIMULATED)
    comment: SIMULATED click-through rate = clicks / impressions, CTV excluded. A fraction (0.012 = 1.2%). Higher is better.
    synonyms: [click through rate, click-through rate]
    format: {type: percentage, decimal_places: {type: exact, places: 2}}
  - name: VCR
    expr: "MEASURE(`Video Completes`) / NULLIF(MEASURE(`Video Starts`), 0)"
    display_name: VCR (SIMULATED)
    comment: SIMULATED video completion rate = completes / starts, video placements only. A fraction. Higher is better.
    synonyms: [video completion rate, completion rate]
    format: {type: percentage, decimal_places: {type: exact, places: 1}}
  - name: CVR
    expr: "MEASURE(`Click Channel Conversions`) / NULLIF(MEASURE(`Click Channel Clicks`), 0)"
    display_name: CVR (SIMULATED)
    comment: SIMULATED conversion rate = conversions / clicks, CTV excluded. A fraction. Higher is better.
    synonyms: [conversion rate]
    format: {type: percentage, decimal_places: {type: exact, places: 2}}
  - name: CPA
    expr: "MEASURE(`Click Channel Spend`) / NULLIF(MEASURE(`Click Channel Conversions`), 0)"
    display_name: CPA (SIMULATED)
    comment: SIMULATED cost per acquisition in USD = spend / conversions, CTV excluded. Lower is better.
    synonyms: [cost per acquisition, cost per conversion]
    format: {type: currency, currency_code: USD, decimal_places: {type: exact, places: 2}}
  - name: ROAS
    expr: "MEASURE(`Click Channel Revenue`) / NULLIF(MEASURE(`Click Channel Spend`), 0)"
    display_name: ROAS (SIMULATED)
    comment: SIMULATED return on ad spend = revenue / spend, CTV excluded (2.5 = 2.50 USD per USD spent). Higher is better.
    synonyms: [return on ad spend]
    format: {type: number, decimal_places: {type: exact, places: 2}}
  - name: CPM
    expr: "1000 * MEASURE(`Spend`) / NULLIF(MEASURE(`Impressions`), 0)"
    display_name: CPM (SIMULATED)
    comment: SIMULATED cost per thousand impressions in USD, all channels.
    synonyms: [cost per mille, cost per thousand]
    format: {type: currency, currency_code: USD, decimal_places: {type: exact, places: 2}}
$$

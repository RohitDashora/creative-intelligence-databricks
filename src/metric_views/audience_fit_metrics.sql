-- Metric view: the audience-fit model's batch scores (notebook 12_score_audience_fit, the @champion model registered
-- in Unity Catalog) by audience, KPI, creative attributes and model version. Source: audience_fit_scores.
-- requires: audience_fit_scores, creative_catalog
CREATE OR REPLACE VIEW {catalog}.{schema}.audience_fit_metrics
WITH METRICS
LANGUAGE YAML
AS $$
version: 1.1
source: {catalog}.{schema}.audience_fit_scores
comment: >-
  SIMULATED data (not real campaign results). Audience fit predicted by the audience-fit model (XGBoost, MLflow,
  Unity Catalog alias @champion) for every library creative x audience segment x KPI. Predicted lift compares the
  creative with this audience vs with its other audiences, so it also carries the audience's own level; compare
  creatives within one audience, or audiences within one creative. Filter Model Alias = 'champion' for the model the
  app serves. Trained on simulated delivery with planted effects: it shows the method, not real results.
joins:
  - name: dim_creative
    source: {catalog}.{schema}.creative_catalog
    'on': source.creative_id = dim_creative.creative_id
dimensions:
  - name: KPI
    expr: source.kpi
    display_name: KPI
    comment: "The KPI the fit is predicted for: ctr, cvr or vcr (video only)."
  - name: Segment ID
    expr: source.segment_id
    display_name: Segment ID
    comment: Audience segment id.
  - name: Segment Name
    expr: source.segment_name
    display_name: Audience segment
    comment: Simulated audience segment.
    synonyms: [audience, segment]
  - name: Creative ID
    expr: source.creative_id
    display_name: Creative ID
    comment: Creative id such as CR-0005.
    synonyms: [creative, ad]
  - name: Creative Title
    expr: dim_creative.title
    display_name: Creative title
    comment: Title of the creative.
  - name: Brand
    expr: dim_creative.brand
    display_name: Brand
    comment: Advertiser shown in the creative.
  - name: Media Type
    expr: dim_creative.media_type
    display_name: Media type
    comment: "video or image."
  - name: Orientation
    expr: dim_creative.orientation
    display_name: Orientation
    comment: "vertical, square or landscape."
  - name: Segment Rank
    expr: source.`rank`
    display_name: Rank for the creative
    comment: The audience's rank for this creative and KPI (1 = the creative's best-fit audience).
  - name: Model Version
    expr: source.model_version
    display_name: Model version
    comment: Unity Catalog model version that produced the score.
  - name: Model Alias
    expr: source.model_alias
    display_name: Model alias
    comment: "Alias the scores were made with (champion)."
measures:
  - name: Scores
    expr: COUNT(1)
    display_name: Scores
    comment: Number of creative x audience x KPI scores.
  - name: Creatives
    expr: COUNT(DISTINCT source.creative_id)
    display_name: Creatives
    comment: Distinct creatives scored (not summable).
  - name: Avg Predicted Lift
    expr: AVG(source.predicted_lift_pct)
    display_name: Average predicted lift vs other audiences (%) (SIMULATED)
    comment: Average predicted lift in percent of the creative with this audience vs its other audiences. Read per KPI.
    format: {type: number, decimal_places: {type: exact, places: 1}}
  - name: Avg Predicted Value
    expr: AVG(source.predicted_value)
    display_name: Average predicted KPI (SIMULATED)
    comment: Average predicted KPI value (a fraction for CTR, CVR, VCR). Read per KPI only.
    format: {type: percentage, decimal_places: {type: exact, places: 2}}
  - name: Best Fit Count
    expr: "COUNT(1) FILTER (WHERE source.`rank` = 1)"
    display_name: Creatives for which this is the best-fit audience
    comment: Number of creatives (per KPI) whose top-ranked audience this is.
$$

-- Metric view: how far the model fingerprint can be trusted, per feature, reference source, media type and prompt
-- version. Source: fingerprint_quality_base. Grouped by feature x media type x reference source it equals the
-- fingerprint_eval table (notebook 03); scripts/create_metric_views.py checks that.
-- requires: creative_catalog
CREATE OR REPLACE VIEW {catalog}.{schema}.fingerprint_quality_metrics
WITH METRICS
LANGUAGE YAML
AS $$
version: 1.1
source: {catalog}.{schema}.fingerprint_quality_base
comment: >-
  Fingerprint quality: the multimodal model's reading of each creative compared with reference labels, one source at
  a time (measured by tools, labelled by people in the MLflow labeling session, or shipped with an open dataset).
  Keep Reference Source in the query: blending measured and human agreement hides which one you trust. Accuracy is for
  category / true-false features, Within Tolerance and MAE for numeric ones (MAE is in the feature's own unit, so read
  it per Feature only). Features without reference labels are not here: they are not yet evaluated
  (fingerprint_eval_coverage). Real creatives and real labels; nothing here is simulated.
joins:
  - name: dim_creative
    source: {catalog}.{schema}.creative_catalog
    'on': source.creative_id = dim_creative.creative_id
dimensions:
  - name: Feature
    expr: source.feature_name
    display_name: Feature
    comment: Taxonomy feature name, e.g. hook_style, speech_rate.
    synonyms: [feature name, property]
  - name: Feature Label
    expr: source.feature_label
    display_name: Feature label
    comment: Human label of the feature.
  - name: Feature Group
    expr: source.feature_group
    display_name: Feature group
    comment: "Taxonomy group: Visual and Pacing, Brand and Product, Talent, Messaging and Copy, Audio and Voice."
  - name: Output Type
    expr: source.output_type
    display_name: Output type
    comment: "category, boolean, or a numeric unit (score, seconds, percent, wpm, bpm_energy)."
  - name: Reference Source
    expr: source.reference_source
    display_name: Reference source
    comment: "measured (tools: ffmpeg, audio analysis, colour pixels, speech-to-text), human (labeling session) or dataset."
    synonyms: [label source, ground truth source]
  - name: Media Type
    expr: source.media_type
    display_name: Media type
    comment: "video or image."
  - name: Creative ID
    expr: source.creative_id
    display_name: Creative ID
    comment: Creative id such as CR-0005.
  - name: Brand
    expr: dim_creative.brand
    display_name: Brand
    comment: Advertiser shown in the creative.
  - name: Orientation
    expr: dim_creative.orientation
    display_name: Orientation
    comment: "vertical, square or landscape (creative_catalog.orientation)."
  - name: Model
    expr: source.model
    display_name: Fingerprint model
    comment: The multimodal model that read the creative (null when it returned no row for the feature).
  - name: Prompt Version
    expr: source.prompt_version
    display_name: Prompt version
    comment: The MLflow Prompt Registry version name the fingerprint was made with (fp-v1 ...).
  - name: Filled By
    expr: COALESCE(source.model_filled_by, 'model')
    display_name: Value filled by
    comment: "How the model's value was made: model (read from the media) or transcript (judged from the tools' transcript and audio facts, frames mode). Values the audio tools filled are not in this view: they are not model accuracy."
    synonyms: [provenance, from transcript]
measures:
  - name: Comparisons
    expr: COUNT(1)
    display_name: Reference labels compared
    comment: Number of reference labels compared with the model.
    synonyms: [n, labels]
  - name: Creatives
    expr: COUNT(DISTINCT source.creative_id)
    display_name: Creatives
    comment: Distinct creatives with a reference label in the cell (not summable).
  - name: Applicability Agreement
    expr: AVG(CASE WHEN source.applicability_match THEN 1.0 ELSE 0.0 END)
    display_name: Applicability agreement
    comment: Share of labels where the model agrees whether the feature applies (applicable / not applicable / unknown). Catches guessing, e.g. a speech rate for a silent ad.
    format: {type: percentage, decimal_places: {type: exact, places: 1}}
  - name: Coverage
    expr: "SUM(CASE WHEN source.applicability_reference = 'applicable' AND source.applicability_model = 'applicable' THEN 1 ELSE 0 END) / NULLIF(SUM(CASE WHEN source.applicability_reference = 'applicable' THEN 1 ELSE 0 END), 0)"
    display_name: Coverage
    comment: Of the labels where the feature applies, the share the model also read as applicable.
    format: {type: percentage, decimal_places: {type: exact, places: 1}}
  - name: Labels Scored
    expr: COUNT(source.correct) + COUNT(source.abs_error)
    display_name: Labels scored
    comment: Labels where both sides apply, so a value comparison was possible.
  - name: Accuracy
    expr: SUM(CASE WHEN source.correct THEN 1 ELSE 0 END) / NULLIF(COUNT(source.correct), 0)
    display_name: Accuracy
    comment: Category and true/false features, both sides applicable - share of labels where the model gave the same label.
    synonyms: [agreement, accuracy rate]
    format: {type: percentage, decimal_places: {type: exact, places: 1}}
  - name: Within Tolerance
    expr: SUM(CASE WHEN source.within_tolerance THEN 1 ELSE 0 END) / NULLIF(COUNT(source.within_tolerance), 0)
    display_name: Within tolerance
    comment: Numeric features, both sides applicable - share of labels where the model's number is within the feature's tolerance (score 0.2, seconds 1.5, percent 15, wpm 25, energy 0.25).
    format: {type: percentage, decimal_places: {type: exact, places: 1}}
  - name: Tempo Within 10 BPM
    expr: SUM(CASE WHEN source.bpm_abs_error <= 10 THEN 1 ELSE 0 END) / NULLIF(COUNT(source.bpm_abs_error), 0)
    display_name: Tempo within 10 BPM
    comment: Acoustic energy and tempo only - share of labels where the model's tempo is within 10 beats per minute of the measured tempo.
    synonyms: [bpm accuracy, tempo accuracy]
    format: {type: percentage, decimal_places: {type: exact, places: 1}}
  - name: MAE
    expr: AVG(source.abs_error)
    display_name: Mean absolute error
    comment: Numeric features - mean |reference - model| in the feature's own unit. Read it per Feature only; units differ across features.
    format: {type: number, decimal_places: {type: exact, places: 2}}
$$

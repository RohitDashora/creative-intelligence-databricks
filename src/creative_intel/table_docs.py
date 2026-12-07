"""Table and column comments for every table in the demo schema: one source, applied after every job.

Notebooks overwrite several tables on every run, which drops column comments. Notebook 09 (the last task of
the pipeline, refresh and prompt-iteration jobs) and ``scripts/document_tables.py`` re-apply these comments, so
Catalog Explorer, Genie and anyone reading the tables always see what each table and column means::

    stmts, undocumented = statements("<catalog>", "creative_intelligence_demo", existing)

Rules for the text: what the table is and its grain; who writes it (notebook, job) and when; where the data comes
from (open-licensed, model-generated, tool-measured, human-labelled, dataset, or SIMULATED); joins; caveats.
Every table built on simulated performance starts with ``SIMULATED`` (the same phrase notebooks 04 / 05 and
``scripts/tag_and_certify.py`` check for).
"""

from __future__ import annotations

from typing import Iterable, Mapping, Optional

from . import taxonomy as tx

SIM = "SIMULATED data (not real campaign results). "
MAX_TABLE = 1000
MAX_COLUMN = 300
FEATURES = ", ".join(f.name for f in tx.FEATURES[:4]) + ", …"
CATS = "Visual and Pacing, Brand and Product, Talent, Messaging and Copy, Audio and Voice"
KPI = "KPI: ctr (clicks / impressions), vcr (video_completes / video_starts), cvr (conversions / clicks), cpa (spend / conversions) or roas (revenue / spend); lowercase."
CID = "Creative id, e.g. CR-0011. Joins creative_manifest.creative_id."
SEG = "Audience segment id, e.g. SEG-GENZ. Joins audience_segments.segment_id."
FP_SOURCE = "Which fingerprint the row was computed from: model (the multimodal model's reading, the default) or reference (the simulation reference that drove the simulated KPIs, see creative_simulation_reference)."
MODEL_SVC = "Model service that produced the fingerprint used here, e.g. system.ai.gemini-4-carbon (null for rows computed from the simulation reference)."
LEVEL = "Feature level: a category label, 'true'/'false', or a numeric band (thresholds in feature_bands); not_applicable = the feature does not exist for the creative, unknown = it applies but has no usable value."

# ---- the long-format fingerprint row (taxonomy.FINGERPRINT_DDL), shared by five tables --------------------------
FP_COLS: dict[str, str] = {
    "creative_id": CID,
    "media_type": "image or video. Decides which of the 18 features apply (a feature outside its media type is not_applicable).",
    "feature_name": f"Taxonomy feature in snake_case, one of 18 ({FEATURES}); defined once in creative_intel/taxonomy.py.",
    "feature_category": f"Taxonomy group of the feature: {CATS}.",
    "applicability": "applicable (has a value), not_applicable (the feature does not exist here: audio on an image, no talent, no speech) or unknown (it applies but no usable value). Never 0 for a missing value.",
    "raw_value": "Value as text: a category label, 'true'/'false', or a number; acoustic_energy is JSON {\"energy\": 0-1, \"bpm\": number or null}. Null unless applicability = applicable.",
    "numeric_value": "The number for numeric features, in unit (seconds, % of runtime or canvas, words per minute, 0-1 score; acoustic_energy: energy 0-1). Null for category and yes/no features.",
    "normalized_score": "numeric_value scaled to 0-1 with the feature's taxonomy range (clipped); null when the feature is not numeric or has no value.",
    "unit": "Unit of numeric_value for this media type, e.g. seconds, seconds per shot, % of runtime, % of canvas area, words per minute.",
    "is_approximate": "True for features a model can only estimate (timestamps, shares of runtime, words per minute, tempo); such values are estimates, not measurements.",
    "confidence": "The model's self-reported probability (0-1) that the value is correct; 1.0 for tool measurements. Not a calibrated accuracy: see fingerprint_eval.",
    "evidence": "Short justification for the value: timestamps or quoted on-screen text from the model, or how a tool measured it.",
    "source": "Who produced the row: model (multimodal model), measured (deterministic tool), human (labeling session), dataset (open-dataset annotation) or reference (simulation reference).",
    "model": "Model service or tool that produced the row, e.g. system.ai.gemini-4-carbon, a measure.py method version, or the labeling session.",
    "prompt_version": "Prompt version used for a model row, e.g. fp-v1: the variant tag of a version in the MLflow Prompt Registry (fingerprint_prompt). Null for tool and human rows.",
    "extracted_at": "UTC time the row was produced (one timestamp per extraction batch).",
    "filled_by": "Model rows only: model (read from the media), transcript (judged from the tools' transcript and audio facts, frames mode) or tools (copied from the audio measurement in frames mode; left out of model accuracy). Null on reference rows.",
}
RUN_COLS: dict[str, str] = {
    "creative_id": CID,
    "model": "Model service called through Unity Gateway, e.g. system.ai.gemini-4-carbon.",
    "status": "ok (18 feature rows were written) or failed (no rows; the reason is in error). Values are never fabricated for a failed call.",
    "error": "Why the call failed (exception type and message, truncated to 2000 characters); null when status = ok.",
    "latency_s": "Wall-clock seconds for the creative, including loading the file, retries and backoff.",
    "started_at": "UTC time the extraction of this creative started.",
    "video_mode": "How a video was sent: native (the MP4 with its audio) or frames (still frames for an image-only model, with the tools' transcript and audio facts as text in hybrid frames mode); null for images.",
    "prompt_tokens": "Input tokens reported by the model service (prompt plus media); null if not reported.",
    "completion_tokens": "Output tokens reported by the model service (thinking plus answer); null if not reported.",
    "total_tokens": "Total tokens reported by the model service; null if not reported. Multiply by your rate card for cost.",
    "prompt_version": "Prompt version sent, e.g. fp-v1 (the variant tag in the MLflow Prompt Registry, fingerprint_prompt).",
    "prompt_hash": "12-character hash of the prompt text (image and video forms): the same hash means the same text was sent.",
}


def _fp(**over: Optional[str]) -> dict[str, str]:
    """The fingerprint row's column comments with per-table overrides (None drops a column the table does not have)."""
    return {k: v for k, v in {**FP_COLS, **over}.items() if v is not None}


TABLES: dict[str, dict] = {
    # ------------------------------------------------------------------ ingest
    "creative_manifest": {
        "comment": "One row per creative in the demo library: real, openly licensed ads (images and short videos with sound) and their "
                   "rights metadata. Written by notebook 00_setup (pipeline job, overwritten each run) from assets/manifest.json, which "
                   "scripts/fetch_assets.py builds after checking each item's license field at its source. The files live in the UC volume "
                   "creatives (volume_path). Every other table joins on creative_id. Brands and campaigns are fictional groupings for the "
                   "simulated performance; titles, sources and licenses are real.",
        "columns": {
            "creative_id": "Creative id, e.g. CR-0011, assigned in catalog order (stable across rebuilds). Primary key of the demo.",
            "brand": "Advertiser or maker shown in the creative, from its source, e.g. Wonder, Sanka, Klear; 'Unbranded (stock ...)' when none. Campaign grouping is campaign_id.",
            "product_category": "Product category used by the simulation, e.g. food, home, mobility; sets base conversion rates and order values.",
            "campaign_id": "Simulated campaign the creative belongs to. Joins campaigns.campaign_id.",
            "campaign_name": "Name of the simulated campaign.",
            "media_type": "image or video.",
            "format": "Ad format derived from shape and kind, e.g. feed_square, story_vertical, instream_landscape, banner_landscape; decides the simulated placements.",
            "width": "Width of the stored file in pixels.",
            "height": "Height of the stored file in pixels.",
            "duration_s": "Video length in seconds (at most 60); null for images.",
            "file_name": "File name in the creatives volume.",
            "mime_type": "MIME type of the stored file, e.g. video/mp4, image/jpeg.",
            "size_bytes": "Size of the stored file in bytes.",
            "title": "Title of the creative at its source (archive, museum or dataset).",
            "description": "Description of the creative from its source, where given.",
            "collection": "Source collection, e.g. Prelinger Archives (Internet Archive), Wikimedia Commons, Library of Congress, Contra Labs dataset.",
            "source_url": "Page of the creative at its source: where the license can be checked.",
            "download_url": "URL the original file was downloaded from.",
            "license": "License as checked at the source, e.g. Public Domain, CC0 1.0, CC BY 3.0 / 4.0, or a free stock licence (Pexels License, Pixabay Content License). license_url has the terms.",
            "license_url": "URL of the license text.",
            "license_check": "The raw license field read from the source (e.g. archive.org licenseurl, Commons extmetadata), kept as evidence of the check.",
            "attribution": "Required attribution line for CC BY items; null when not required.",
            "credit": "Credit line shown with the creative (author or institution).",
            "rights_notes": "Notes on rights and edits, e.g. that only an excerpt is used or that a mark is a trademark of its owner.",
            "excerpt_start_s": "Start of the excerpt in the original video, in seconds, when only part of it is used; null otherwise.",
            "has_captions": "True if the source publishes captions for the video.",
            "captions_file": "Captions file (SRT, time-shifted to the excerpt) shipped with the bundle, if any.",
            "sha256": "SHA-256 of the stored file, to detect changes.",
            "volume_path": "Path of the file in the Unity Catalog volume, e.g. /Volumes/<catalog>/<schema>/creatives/<file>.",
            "registered_at": "UTC time notebook 00 registered the creative.",
        },
    },
    "creative_catalog": {
        "comment": "One row per creative: what it is and what it shows, in one place for Genie, the app and people. Built by notebook "
                   "10_creative_catalog (pipeline and refresh jobs) from creative_manifest (metadata, licence), creative_fingerprint "
                   "(the 18 features wide: latest model reading, @production prompt), creative_transcripts and creative_reference_labels, "
                   "plus derived layout: orientation, nearest aspect ratio (9:16, 1:1, 16:9 ...), platform_fit and duration_bucket. "
                   "creative_fingerprint (long) stays the taxonomy's source of truth; both join on creative_id (primary key here, "
                   "foreign key to creative_manifest). Category features hold not_applicable when a feature does not apply; numeric "
                   "and boolean ones are NULL then. Model output: check fingerprint_eval before trusting a feature. No campaign "
                   "performance here (it is SIMULATED: campaign_kpis).",
        "columns": {
            "creative_id": "Creative id, e.g. CR-0011. Primary key; joins creative_manifest, creative_fingerprint and campaign_kpis.`Creative ID`.",
            "title": "Title of the creative at its source.",
            "description": "Description of the creative from its source, where given.",
            "brand": "Advertiser or maker shown in the creative, from its source, e.g. Wonder, Sanka; 'Unbranded (stock ...)' when none.",
            "product_category": "Fine-grained product category, e.g. food, bakery, coffee, household, skincare.",
            "category_group": "Broad category from product_category: food & beverage, home & household, beauty & personal care, fashion & accessories, tech & electronics, travel & outdoor, health & wellness, auto & mobility, kids & family, pets, media & culture, lifestyle & other.",
            "campaign_id": "Simulated campaign the creative is grouped into (campaigns.campaign_id).",
            "campaign_name": "Name of the simulated campaign.",
            "media_type": "image or video.",
            "format": "Ad format from creative_manifest, e.g. feed_square, story_vertical, instream_landscape, banner_landscape.",
            "width": "Width of the stored file in pixels.",
            "height": "Height of the stored file in pixels.",
            "aspect_ratio_value": "width / height, e.g. 0.563 for 9:16, 1.0 for square, 1.778 for 16:9.",
            "aspect_ratio": "Nearest standard aspect ratio: 9:16, 2:3, 3:4, 4:5, 1:1, 5:4, 4:3, 3:2, 16:9, 1.91:1 or 2:1+.",
            "orientation": "vertical (width/height < 0.9), square (0.9 to 1.1) or landscape (> 1.1).",
            "platform_fit": "Where this shape and media type usually run, e.g. 'TikTok / Reels / Shorts / Stories' (vertical video), 'Social feed (square image)', 'In-stream / CTV (landscape)', 'Display banner (landscape image)'.",
            "duration_s": "Video length in seconds; null for images.",
            "duration_bucket": "still image, up to 6 s (bumper), 7-15 s, 16-30 s or over 30 s.",
            "has_audio": "True for a video whose soundtrack is not silent (audio_architecture); false for images.",
            "has_speech": "True for a video with speech: a transcript of 5+ words, or voice-over / dialogue in the fingerprint.",
            "has_captions": "True if the source publishes captions for the video.",
            "hook_style": "Opening device (first 3 s of a video, dominant element of an image): product_reveal, talent_face, bold_text, question_or_problem, action_motion, brand_logo or none.",
            "hook_style_confidence": "Model confidence in hook_style, 0 to 1 (below 0.6 is low).",
            "hook_style_evidence": "The model's evidence for hook_style (timestamps, quoted on-screen text).",
            "scene_cut_velocity_s": "Average shot length in seconds per shot (videos; lower = faster pacing). NULL when not applicable.",
            "visual_complexity": "How busy the composition is, 0 (one subject, plain background) to 1 (cluttered).",
            "dominant_color_tone": "Colour mood: warm, cool, neutral, dark_moody, vibrant_multicolor or pastel.",
            "first_brand_mention_s": "Second at which the brand first appears or is spoken (videos). NULL when not applicable.",
            "brand_exposure_share_pct": "Share of runtime (video) or canvas area (image) showing the logo or brand name, in percent.",
            "hero_product_presence_pct": "Share of runtime (video) or canvas area (image) showing the advertised product, in percent.",
            "brand_prominence": "How prominent the brand assets are, 0 (none visible) to 1 (brand dominates).",
            "talent_presence": "People in the creative: none, single_person, multiple_people, hands_only or illustrated_character.",
            "talent_presence_confidence": "Model confidence in talent_presence, 0 to 1.",
            "direct_camera_engagement": "True if a person looks straight at the camera (talking to camera); NULL when no talent appears.",
            "direct_camera_engagement_confidence": "Model confidence in direct_camera_engagement, 0 to 1.",
            "context_setting": "Setting: studio_plain, home_indoor, outdoor_urban, outdoor_nature, workplace, retail_store or abstract_graphic.",
            "context_setting_confidence": "Model confidence in context_setting, 0 to 1.",
            "core_message_appeal": "Main persuasion lever: value_price, functional_benefit, emotional, social_proof, urgency_scarcity or aspirational_lifestyle.",
            "core_message_appeal_confidence": "Model confidence in core_message_appeal, 0 to 1.",
            "core_message_appeal_evidence": "The model's evidence for core_message_appeal.",
            "on_screen_text_presence_pct": "Share of runtime (video) or canvas area (image) with on-screen text (logo excluded), in percent.",
            "cta_timing_s": "Second at which the call to action first appears (videos). NULL when there is no CTA or for images.",
            "cta_mechanism": "How the viewer is asked to act: none, button, url_text, promo_code, qr_code, swipe_up or verbal.",
            "cta_mechanism_confidence": "Model confidence in cta_mechanism, 0 to 1.",
            "cta_mechanism_evidence": "The model's evidence for cta_mechanism.",
            "audio_architecture": "Soundtrack structure (videos): silent, music_only, voiceover_music, voiceover_only, dialogue or sfx_driven; not_applicable for images.",
            "audio_architecture_confidence": "Model confidence in audio_architecture, 0 to 1.",
            "speech_rate_wpm": "Words per minute of speech (videos with speech). NULL when not applicable.",
            "acoustic_energy": "Loudness and intensity of the soundtrack, 0 (calm) to 1 (loud). NULL for images.",
            "music_tempo_bpm": "Music tempo in beats per minute as estimated by the model; NULL without music.",
            "n_features_applicable": "How many of the 18 features apply to this creative (12 for images, up to 18 for videos).",
            "n_low_confidence": "How many judgement features have confidence below 0.6.",
            "fingerprint_model": "Model service that read the creative, e.g. system.ai.gemini-4-carbon.",
            "prompt_version": "Prompt version of the reading, e.g. fp-v1 (the MLflow Prompt Registry alias @production).",
            "fingerprinted_at": "UTC time of the model reading.",
            "transcript": "Speech-to-text transcript (faster-whisper) for videos with speech; null otherwise.",
            "transcript_language": "Language detected in the transcript.",
            "transcript_words": "Number of words in the transcript.",
            "speech_seconds": "Seconds of speech in the transcript.",
            "n_measured_labels": "Reference labels measured by tools (shots, colour, audio, speech) for this creative.",
            "n_human_labels": "Reference labels given by people in the MLflow labeling session for this creative.",
            "n_dataset_labels": "Reference labels from an open dataset's annotations for this creative.",
            "has_human_labels": "True if people labelled this creative (n_human_labels > 0).",
            "license": "License as checked at the source (see creative_manifest.license).",
            "license_url": "URL of the license text.",
            "attribution": "Required attribution line for CC BY items; null when not required.",
            "credit": "Credit line shown with the creative (author or institution).",
            "collection": "Source collection, e.g. Prelinger Archives, Wikimedia Commons, Contra Labs dataset.",
            "source_url": "Page of the creative at its source.",
            "file_name": "File name in the creatives volume.",
            "mime_type": "MIME type of the stored file.",
            "size_bytes": "Size of the stored file in bytes.",
            "volume_path": "Path of the file in the Unity Catalog volume creatives (Genie can show the file).",
            "catalog_built_at": "UTC time notebook 10 built this row.",
        },
    },
    # ------------------------------------------------------------------ the fingerprint
    "creative_fingerprint": {
        "comment": "The Creative Fingerprint: one row per creative x feature (18 features, long format) as read by the multimodal model. "
                   "Written by notebook 02_extract_fingerprint (pipeline job): rows for a model are replaced each run; one model call per "
                   "creative through Unity Gateway, with the prompt version the MLflow Prompt Registry alias @production points to "
                   "(prompt_version). Model output, not ground truth: check fingerprint_eval before trusting a feature. not_applicable and "
                   "unknown are explicit answers, never zero; is_approximate marks estimates.",
        "columns": _fp(source="Always model in this table (the multimodal model's reading).",
                       model="Model service that read the creative, e.g. system.ai.gemini-4-carbon. Filter on it when several models were run."),
    },
    "fingerprint_runs": {
        "comment": "One row per fingerprint extraction attempt (creative x model call): status, error, latency, tokens and the prompt "
                   "version and hash sent. Written by notebook 02_extract_fingerprint (pipeline job), appended every run, so it is the run "
                   "log. Use it for reliability (failed calls write no fingerprint rows), latency and token cost; join to creative_fingerprint "
                   "on creative_id and model.",
        "columns": dict(RUN_COLS),
    },
    "app_runtime_config": {
        "comment": "Ids and names the setup job creates after the app is deployed (the Genie space, the audience-fit serving "
                   "endpoint, the dashboard, the labeling session URL, this deployment's MLflow experiment prefix), one row "
                   "per key. The app resource is deployed before setup runs, so these cannot be app resources; setup writes "
                   "them here (creative_intel.runtime_config, merged per key) and the app reads them at start when the "
                   "matching environment variable is empty. Teardown deletes only the Genie space recorded here. "
                   "Configuration, not data.",
        "columns": {
            "key": "Setting name: genie_space_id, audience_fit_endpoint, dashboard_id, labeling_url or experiment_prefix "
                   "(creative_intel.runtime_config.KEYS).",
            "value": "The id, name or URL the setup job recorded for the key.",
            "updated_at": "When the setup job last wrote this key.",
        },
    },
    "app_fingerprints": {
        "comment": "Creative Fingerprint rows from live runs in the Databricks App: one row per run x feature, for files people upload or "
                   "library creatives they re-run, with the prompt version they picked (default @production). Appended by the app's service "
                   "principal; the table is created by scripts/grant_app_permissions.py. Not reviewed and not used by the pipeline: "
                   "uploads can be anything. run_id identifies the live run.",
        "columns": _fp(creative_id="Creative id: CR-xxxx for a library re-run, or the run's own id (UP-...) for an upload, which has no manifest row.",
                       source="Always model (a live model call in the app).",
                       prompt_version="Prompt version used by the live run: @production by default, or a candidate picked in the app (e.g. fp-v4).",
                       run_id="Live run id in the app (LR-... for a library re-run, UP-... for an upload); one run writes 18 rows.",
                       uploaded_by="Email of the signed-in user who started the run (from the app's forwarded identity header)."),
    },
    # ------------------------------------------------------------------ reference labels and evaluation
    "creative_reference_labels": {
        "comment": "Reference labels the fingerprint is evaluated against, in the fingerprint's row shape. source says where each label "
                   "comes from: measured (deterministic tools in notebook 01_measure_reference: shot cuts, colour, loudness/tempo, speech "
                   "rate), dataset (open-dataset annotations) or human (MLflow labeling session, imported by notebook 07 by majority vote). "
                   "Measured and dataset rows are rewritten by the pipeline job; human rows by the refresh job. Only some features have a "
                   "reference: see fingerprint_eval_coverage. A reference can itself be wrong.",
        "columns": _fp(source="Origin of the label: measured (tool), dataset (open-dataset annotation) or human (labeling session).",
                       model="Tool and method version for measured rows (e.g. the shot detector), the dataset repository for dataset rows, or the labeler (a single answer) / human (a majority vote) for human rows.",
                       confidence="1.0 for every reference row: measurements and imported labels are taken as given (their quality is a question for the label, not a score).",
                       evidence="How the label was obtained: the tool's measurement, the dataset field, or the labeler's note.",
                       prompt_version="Null for measured and dataset rows; for human rows the label schema version of the labeling session."),
    },
    "creative_transcripts": {
        "comment": "Speech-to-text transcript of each video creative, made with faster-whisper (base model, CPU) in notebook 01_measure_reference "
                   "(pipeline job, overwritten each run). Used to measure speech_rate as a reference label and shown next to the frames in "
                   "the labeling session. Tool output, not reviewed by people.",
        "columns": {
            "creative_id": CID,
            "text": "Transcript of the spoken words in the video.",
            "language": "Language detected by the speech model, e.g. en.",
            "word_count": "Number of words in the transcript.",
            "speech_s": "Seconds of detected speech (voice activity), the denominator of the measured speech rate.",
            "model": "Speech model used, e.g. faster-whisper base.",
        },
    },
    "fingerprint_eval": {
        "comment": "How well the fingerprint agrees with the reference labels: one row per feature x media type x reference source x metric "
                   "for a model. Written by notebook 03_evaluate (pipeline and refresh jobs; a model's rows are replaced each run) and "
                   "logged to the MLflow experiment creative-intelligence-fingerprint-eval (mlflow_run_id). Never blend reference sources: "
                   "measured, dataset and human answer different questions. Always read value with n.",
        "columns": {
            "feature_name": "Taxonomy feature (snake_case).",
            "feature_label": "Readable feature name, e.g. Scene Cut Velocity.",
            "feature_category": f"Taxonomy group: {CATS}.",
            "media_type": "image or video.",
            "reference_source": "Reference the model was compared with: measured, dataset or human. Never average across sources.",
            "output_type": "Feature type: category, boolean, score, seconds, percent, wpm or bpm_energy (decides which metrics apply).",
            "is_approximate": "True if the feature is a model estimate (timestamps, shares, words per minute, tempo).",
            "metric": "accuracy (category and yes/no, both applicable), mae and within_tolerance (numbers), bpm_within_10 (tempo), applicability_agreement (same applicable / not_applicable answer), coverage (share of applicable references the model also found applicable).",
            "value": "Metric value: a 0-1 share for accuracy, within_tolerance, bpm_within_10, applicability_agreement and coverage; mae is in the feature's unit.",
            "n": "Number of creatives scored for this metric: small n means a fragile number.",
            "model": "Model service evaluated, e.g. system.ai.gemini-4-carbon.",
            "mlflow_run_id": "MLflow run (experiment creative-intelligence-fingerprint-eval) with the full comparison.",
            "evaluated_at": "UTC time of the evaluation.",
        },
    },
    "fingerprint_eval_coverage": {
        "comment": "Which of the 18 features can be evaluated at all: per feature, how many creatives have a reference label from each source. "
                   "Written by notebook 03_evaluate (pipeline and refresh jobs; a model's rows replaced each run). status = "
                   "not_yet_evaluated means no reference exists, so no accuracy may be reported for that feature.",
        "columns": {
            "feature_name": "Taxonomy feature (snake_case).",
            "feature_label": "Readable feature name.",
            "feature_category": f"Taxonomy group: {CATS}.",
            "n_creatives": "Creatives in the library at evaluation time (the denominator of coverage).",
            "n_measured": "Creatives with a measured (tool) reference label for this feature.",
            "n_human": "Creatives with a human reference label for this feature.",
            "n_dataset": "Creatives with a dataset reference label for this feature.",
            "status": "evaluated (at least one reference label) or not_yet_evaluated (none: never scored).",
            "model": "Model service the coverage was computed for.",
            "mlflow_run_id": "MLflow run of the evaluation.",
            "evaluated_at": "UTC time of the evaluation.",
        },
    },
    # ------------------------------------------------------------------ human loop and prompt iteration
    "labeling_session_items": {
        "comment": "Which creatives are in each MLflow labeling session and the trace each one is labelled on. Written by notebook "
                   "06_create_labeling_session (rows replaced per session_name; run on demand) and read by notebook 07 to import the "
                   "answers as human reference labels. Operational mapping: the labels themselves live as assessments on the traces.",
        "columns": {
            "creative_id": CID,
            "media_type": "image or video.",
            "collection": "Source collection of the creative (for the stratified sample).",
            "title": "Title of the creative.",
            "trace_id": "MLflow trace the creative is labelled on (an image, or a frame strip plus transcript for a video).",
            "session_name": "Labeling session name, e.g. creative_fingerprint_human_labels_v1.",
            "session_run_id": "MLflow run that backs the labeling session.",
            "labeling_session_id": "Id of the labeling session in the Review App.",
            "experiment_id": "MLflow experiment holding the session's traces (creative-intelligence-human-loop).",
            "session_url": "URL of the labeling session in the Review App.",
            "sample_seed": "Seed of the deterministic, stratified sample that picked the creative (or forced by include_creative_ids).",
            "label_schemas": "Comma-separated label schemas in the session (one per judgment feature, from the taxonomy).",
            "assigned_users": "Comma-separated users assigned to label the session.",
            "created_at": "UTC time the creative was added to the session.",
        },
    },
    "fingerprint_experiments": {
        "comment": "Fingerprint rows from prompt-iteration runs: the labelled creatives re-read with each candidate prompt version (one row "
                   "per iteration x version x creative x feature). Appended by notebook 08_prompt_iteration (prompt-iteration job). "
                   "Candidates only: production rows are in creative_fingerprint and never written here.",
        "columns": _fp(source="Always model.",
                       prompt_version="Prompt version that produced the row (variant tag in the MLflow Prompt Registry, e.g. fp-v4).",
                       variant="Name of the evaluated version in the iteration (same as prompt_version, or <name>@v<N> if two registry versions share a name).",
                       iteration_id="Prompt iteration run, e.g. pi-20261117-200937 (UTC start time). Joins prompt_iteration_results.",
                       run_id="MLflow run of this version in the experiment creative-intelligence-human-loop (creative-intelligence-prompt-iteration before the merge)."),
    },
    "fingerprint_experiment_runs": {
        "comment": "One row per creative x candidate prompt version extraction attempt in a prompt iteration: status, latency, tokens, prompt "
                   "version and hash. Appended by notebook 08_prompt_iteration (prompt-iteration job). The run log for fingerprint_experiments.",
        "columns": {**RUN_COLS,
                    "variant": "Name of the evaluated version in the iteration.",
                    "iteration_id": "Prompt iteration run id, e.g. pi-20261117-200937.",
                    "run_id": "MLflow run of this version in the experiment creative-intelligence-human-loop (creative-intelligence-prompt-iteration before the merge)."},
    },
    "prompt_iteration_results": {
        "comment": "How each prompt version agrees with the reference labels, per prompt iteration: one row per iteration x version x "
                   "reference source x scope x feature x metric, with the change vs the baseline version. Appended by notebook "
                   "08_prompt_iteration (prompt-iteration job). scope = held_out counts only human-labelled creatives no evaluated version "
                   "was written from: the honest number. Small samples: one label can move a metric by several points.",
        "columns": {
            "iteration_id": "Prompt iteration run, e.g. pi-20261117-200937 (UTC start time).",
            "variant": "Version evaluated, e.g. fp-v1, fp-v4, or fp-v1@prod (the stored production rows, scored without a model call).",
            "baseline_variant": "Version the deltas are computed against (the fresh @production run when present).",
            "model": "Model service used, e.g. system.ai.gemini-4-carbon.",
            "prompt_hash": "12-character hash of the version's prompt text.",
            "reference_source": "Reference labels compared with: human, dataset or measured.",
            "scope": "all (every labelled creative) or held_out (human-labelled creatives no evaluated version's rules were written from).",
            "feature": "Taxonomy feature, or ALL for the roll-up across features.",
            "metric": "agreement (share of labels the version matches), applicability_agreement, accuracy (categories), within_tolerance and mae (numbers).",
            "value": "Metric value: a 0-1 share, or mae in the feature's unit.",
            "n": "Number of labels behind the value.",
            "delta_vs_baseline": "value minus the baseline version's value for the same scope, source, feature and metric (null for the baseline).",
            "mlflow_run_id": "MLflow run of the version in the experiment creative-intelligence-human-loop (creative-intelligence-prompt-iteration before the merge).",
            "evaluated_at": "UTC time the results were written.",
            "prompt_uri": "Registry URI of the version, e.g. prompts:/<catalog>.<schema>.fingerprint_prompt/5.",
        },
    },
    "fingerprint_eval_dataset": {
        "comment": "MLflow evaluation dataset for prompt iteration: one record per labelled creative with its reference labels as "
                   "expectations. Rebuilt by notebook 08_prompt_iteration on every run (mlflow.genai.datasets) and read by "
                   "mlflow.genai.evaluate. Managed by MLflow: query it through the MLflow APIs rather than writing to it.",
        "columns": {
            "dataset_record_id": "Record id assigned by MLflow.",
            "create_time": "When the record was created.",
            "created_by": "Identity that created the record.",
            "last_update_time": "When the record was last updated.",
            "last_updated_by": "Identity that last updated the record.",
            "source": "Where MLflow recorded the record came from.",
            "inputs": "JSON: what identifies the creative (creative_id, media_type, title). The file is read at evaluation time, never stored here.",
            "expectations": "JSON: one readable label per reference (<source>.<feature>, e.g. human.hook_style) plus reference_rows, the exact rows the scorer compares.",
            "tags": "held_out (true if no evaluated version was written from this creative) and sources (reference sources present).",
        },
    },
    # ------------------------------------------------------------------ features for the analysis
    "creative_feature_levels": {
        "comment": "Each creative's fingerprint reduced to one level per feature (category label, true/false, or a numeric band), the "
                   "input of the lift and affinity analysis. Written by notebook 05_insights (pipeline and refresh jobs, overwritten). "
                   "Rows exist for both the model's fingerprint and the simulation reference (fingerprint_source). Band thresholds are in "
                   "feature_bands.",
        "columns": {
            "creative_id": CID,
            "media_type": "image or video.",
            "feature_name": "Taxonomy feature (snake_case).",
            "output_type": "category, boolean, score, seconds, percent, wpm or bpm_energy.",
            "status": "applicable, not_applicable (the feature does not exist for the creative) or unknown (applies, no usable value).",
            "feature_value": LEVEL,
            "numeric_value": "Raw number behind a banded numeric level, in the feature's unit; null for categories.",
            "fingerprint_source": FP_SOURCE,
            "model": MODEL_SVC,
        },
    },
    "feature_bands": {
        "comment": "Thresholds that turn numeric features into levels (e.g. first_brand_mention early / mid / late), per media type. Written "
                   "by notebook 05_insights from creative_intel/insights.py (NUMERIC_BANDS); constants, not learned from data. Read it to "
                   "know what a level such as 'fast' or 'heavy' means.",
        "columns": {
            "feature_name": "Numeric taxonomy feature.",
            "media_type": "image or video (shares are % of canvas area on images, % of runtime on videos).",
            "feature_value": "Band label, e.g. fast, late, heavy.",
            "lower_inclusive": "Lower bound of the band (inclusive), in unit.",
            "upper_exclusive": "Upper bound (exclusive), in unit; null = open-ended.",
            "unit": "Unit of the bounds.",
        },
    },
    "creative_patterns": {
        "comment": "Red-flag creative patterns per creative, used by the simulated spend story: no clear hook (hook_style = none), late "
                   "brand mention (first_brand_mention = late), no call to action (cta_mechanism = none) and high visual complexity. "
                   "Written by notebook 04_campaign_data (pipeline and refresh jobs, overwritten) from the simulation reference. A pattern "
                   "is a descriptive flag, not proof of poor performance.",
        "columns": {
            "creative_id": CID,
            "media_type": "image or video.",
            "red_flags": "Semicolon-separated patterns present, as feature=level, e.g. hook_style=none; cta_mechanism=none. Empty if none.",
            "n_red_flags": "Number of red-flag patterns present (0-4).",
            "has_red_flag": "True if at least one pattern is present.",
        },
    },
    # ------------------------------------------------------------------ simulated campaign data
    "campaigns": {
        "comment": SIM + "Fictional campaigns that group the creatives for the simulated delivery: brand, product category, objective, dates "
                   "and budget, one row per campaign and wave (2026-Q3, 2026-Q4: each wave has its own campaigns). Written by notebook "
                   "04_campaign_data (pipeline and refresh jobs, overwritten) from creative_intel/campaign_data.py. Budgets set the "
                   "simulated spend.",
        "columns": {
            "campaign_id": "Simulated campaign id. Joins campaign_performance.campaign_id; first-wave ids also join "
                           "creative_manifest.campaign_id, later waves add a suffix (CMP-03-Q4).",
            "brand": "Fictional brand of the campaign.",
            "product_category": "Product category; sets simulated conversion base rates and order values.",
            "objective": "awareness, consideration or conversion; shifts the simulated placement mix.",
            "start_date": "First simulated delivery day.",
            "end_date": "Last simulated delivery day.",
            "budget": "SIMULATED campaign budget in USD.",
            "n_creatives": "Creatives in the campaign.",
            "wave": "Simulated delivery wave (quarter) of the campaign: 2026-Q3 or 2026-Q4.",
        },
    },
    "campaign_performance": {
        "comment": SIM + "Daily delivery for every creative x channel x placement x audience segment in two waves (2026-Q3 Jul-Sep, "
                   "2026-Q4 Oct-Dec; four segments only from Q4): impressions, clicks, video "
                   "starts and completes, conversions, spend and revenue. Written by notebook 04_campaign_data (pipeline and refresh jobs, "
                   "overwritten). KPIs are driven by the simulation reference fingerprint through planted effects (synthetic_truth_effects) "
                   "plus noise, so the analysis can be checked against a known answer. CTV is bought for completed views: exclude it from "
                   "click KPIs. Compute KPIs as ratios of sums.",
        "columns": {
            "date": "Simulated delivery date (2026-07-01 to 2026-12-31).",
            "wave": "Simulated delivery wave (quarter): 2026-Q3 or 2026-Q4. Each wave has its own campaigns; the second brings "
                    "new campaigns and audience data, which is what calls for re-training the audience-fit model.",
            "campaign_id": "Simulated campaign. Joins campaigns.campaign_id.",
            "product_category": "Product category of the creative.",
            "creative_id": CID,
            "media_type": "image or video.",
            "channel": "social, olv (online video), ctv (connected TV) or display. CTV has near-zero clicks: exclude it from ctr, cvr, cpa and roas.",
            "placement": "feed, story, instream or banner (follows the creative's format).",
            "segment_id": SEG,
            "impressions": "SIMULATED impressions: spend / (placement CPM x segment CPM index) x 1000.",
            "clicks": "SIMULATED clicks: Binomial(impressions, CTR) with CTR = placement base x segment index x planted effects.",
            "video_starts": "SIMULATED video starts (0 for images).",
            "video_completes": "SIMULATED completed views (0 for images); VCR = video_completes / video_starts.",
            "conversions": "SIMULATED conversions: Binomial(clicks, CVR).",
            "spend": "SIMULATED media spend in USD. Allocation ignores creative quality, as before this tool.",
            "revenue": "SIMULATED revenue in USD (conversions x order value with noise).",
        },
    },
    "audience_segments": {
        "comment": SIM + "Fictional audience segments used by the simulated delivery, with the attributes a media planner would use: age bracket, "
                   "income tier, region and lifestyle. Written by notebook 04_campaign_data. Their base-rate differences are documented in "
                   "creative_intel/campaign_data.py and are not creative effects. Four segments (Mobile Gamers, College Students, New "
                   "Parents, Pet Owners) first appear in the 2026-Q4 wave.",
        "columns": {
            "segment_id": "Segment id, e.g. SEG-GENZ. Joins campaign_performance.segment_id and the affinity and recommendation tables.",
            "segment_name": "Readable segment name, e.g. Gen Z Urban Trendsetters, Value Seekers, Affluent Professionals 35-54.",
            "age_bracket": "Age range of the fictional segment, e.g. 18-24.",
            "income_tier": "Income tier of the fictional segment, e.g. low-mid, high.",
            "region": "Region of the fictional segment, e.g. Urban metros, Suburban, National.",
            "lifestyle": "Lifestyle and media habits that motivate the segment's planted effects.",
            "first_wave": "First simulated wave with delivery to this segment: 2026-Q3 (the original eight) or 2026-Q4.",
        },
    },
    "synthetic_truth_effects": {
        "comment": SIM + "The answer key of the simulation: the creative-feature effects planted into the simulated KPIs (which level moves "
                   "which KPI, by how much, for which audience or channel). Written by notebook 04_campaign_data. Used to check that the "
                   "insights recover what was planted; there is no such table for real data.",
        "columns": {
            "effect_id": "Id of the planted effect.",
            "kpi": "KPI the effect acts on: ctr, cvr or vcr.",
            "feature_name": "Feature with the planted effect.",
            "feature_value": "Level that carries the effect.",
            "segment_id": "Segment the effect applies to; null = every audience.",
            "segment_name": "Readable segment name; null = every audience.",
            "channel": "Channel the effect applies to; null = every channel.",
            "multiplier": "Planted multiplier on the KPI rate (ctr, cvr) or on the completion odds VCR/(1-VCR) (vcr).",
            "applies_to": "Scale the multiplier acts on: rate (ctr, cvr) or odds (vcr completion odds).",
            "description": "Why the effect was planted (the story it supports).",
            "first_wave": "First wave in which the effect can show up: the wave its segment starts (2026-Q3 for effects on every "
                          "audience).",
        },
    },
    "creative_simulation_reference": {
        "comment": "The feature values that drive the simulated performance, one row per creative x feature: for each, the best reference "
                   "available by precedence human > dataset > measured > model (a reference model run fills the gaps), with the choice kept "
                   "in reference_source. Written by notebook 04_campaign_data (pipeline and refresh jobs, overwritten). Where the value "
                   "comes from the model itself, comparing the model with it is circular.",
        "columns": _fp(source="Always reference (one consistent source for the simulation).",
                       reference_source="Where the value came from: human, dataset, measured or model (the reference model run).",
                       model="Model service of the reference run when reference_source = model; the tool or session otherwise.",
                       extracted_at=None),
    },
    "campaign_story": {
        "comment": SIM + "Headline numbers of the demo's spend story, one row: how much simulated spend went to creatives with red-flag "
                   "patterns (creative_patterns) and what that cost compared like for like with clean creatives in the same channel x "
                   "placement x product category. Written by notebook 04_campaign_data. Illustrates the method; not a real cost.",
        "columns": {
            "total_spend": "SIMULATED total spend in USD.",
            "red_flag_spend": "SIMULATED spend on creatives with at least one red-flag pattern, USD.",
            "red_flag_spend_share": "red_flag_spend / total_spend (0-1).",
            "red_flag_creatives": "Creatives with at least one red-flag pattern.",
            "creatives": "Creatives in the simulation.",
            "cpa_red_flag": "SIMULATED CPA of red-flag creatives, re-weighted to their channel mix, USD.",
            "cpa_clean": "SIMULATED CPA of clean creatives in the same cells, USD.",
            "cpa_ratio": "cpa_red_flag / cpa_clean (above 1 = flagged creatives cost more per conversion).",
            "excess_cost": "SIMULATED spend above what clean creatives' unit cost would buy, USD (completed views on CTV).",
            "comparable_spend_share": "Share of flagged spend that has clean creatives in the same cells to compare with (0-1).",
            "top20pct_creatives_spend_share": "Share of spend going to the top 20% of creatives by spend (0-1).",
            "headline": "One-sentence summary of the demo story, labelled simulated.",
        },
    },
    "campaign_story_patterns": {
        "comment": SIM + "The spend story per red-flag pattern: creatives carrying it, their simulated spend, like-for-like CPA vs clean "
                   "creatives and excess cost. Written by notebook 04_campaign_data. Patterns overlap, so shares do not add up.",
        "columns": {
            "pattern": "Pattern as feature=level, e.g. hook_style=none.",
            "label": "Readable pattern, e.g. No clear opening hook.",
            "creatives": "Creatives carrying the pattern.",
            "spend": "SIMULATED spend on those creatives, USD.",
            "spend_share": "Share of total simulated spend (0-1; patterns overlap).",
            "cpa_ratio_vs_clean": "Like-for-like CPA vs clean creatives in the same channel x placement x product category.",
            "excess_cost": "SIMULATED spend above the clean-creative unit cost, USD.",
        },
    },
    # ------------------------------------------------------------------ insights on simulated data
    "feature_lift": {
        "comment": SIM + "Which creative feature levels go with better or worse KPIs, overall: per KPI x feature x level, the KPI of creatives "
                   "with the level against what the same impressions would give at their channel x placement baseline (lift = observed / "
                   "expected). Written by notebook 05_insights (pipeline and refresh jobs, overwritten), from the model's fingerprint and "
                   "from the simulation reference (fingerprint_source). Associations in simulated data, not causal effects. Levels with "
                   "fewer than 5 creatives or 50,000 impressions are left out.",
        "columns": {
            "kpi": KPI,
            "feature_name": "Taxonomy feature (snake_case).",
            "feature_value": LEVEL,
            "feature_category": f"Taxonomy group: {CATS}.",
            "lift": "KPI of creatives with the level / the channel x placement baseline for the same volume (1.25 = 25% better; for cpa below 1 is better).",
            "lift_pct": "lift - 1, as a share (0.25 = +25%).",
            "z_score": "Evidence strength with a creative-clustered standard error; positive = helps. |z| >= 2 strong, >= 1 moderate.",
            "effect": "helps or hurts (CPA aware: a lower CPA helps).",
            "kpi_value": "KPI of the creatives with the level (ratio of sums).",
            "baseline_value": "KPI those impressions would have at their channel x placement baseline.",
            "n_creatives": "Creatives with the level (at least 5).",
            "impressions": "SIMULATED impressions behind the lift.",
            "spend": "SIMULATED spend on those creatives, USD.",
            "fingerprint_source": FP_SOURCE,
            "model": MODEL_SVC,
        },
    },
    "audience_feature_affinity": {
        "comment": SIM + "Which feature levels work for which audience: per segment x KPI x feature x level, lift vs the segment's own channel "
                   "x placement baseline, and index_vs_all comparing the same creatives in this segment against all other segments (> 1 = "
                   "works especially well here). conditional_index holds the creative's other features fixed (per-segment ridge, alpha 2). "
                   "Written by notebook 05_insights (pipeline and refresh jobs, overwritten); read by Genie (and its "
                   "function top_features_for_segment) and the recommendations. Associations in simulated data.",
        "columns": {
            "segment_id": SEG,
            "kpi": KPI,
            "feature_name": "Taxonomy feature (snake_case).",
            "feature_value": LEVEL,
            "feature_category": f"Taxonomy group: {CATS}.",
            "lift": "KPI of creatives with the level in this segment / the segment's own channel x placement baseline (for cpa below 1 is better).",
            "lift_pct": "lift - 1, as a share.",
            "z_score": "Evidence strength of lift (creative-clustered); positive = helps. |z| >= 2 strong.",
            "effect": "helps or hurts (CPA aware).",
            "index_vs_all": "The same creatives in this segment vs in all other segments: > 1 = the level works especially well for this audience. Cancels creative quality.",
            "index_z": "Evidence strength of index_vs_all; positive = helps more in this segment.",
            "conditional_index": "Ridge estimate of the level's index holding the creative's other features fixed; used to rank segments for a creative.",
            "group_baseline_index": "The segment's intercept in that ridge model (its general response, independent of creative features).",
            "kpi_value": "KPI of the creatives with the level in the segment.",
            "baseline_value": "KPI at the segment's channel x placement baseline for the same volume.",
            "n_creatives": "Creatives with the level in the segment (at least 5).",
            "impressions": "SIMULATED impressions behind the numbers.",
            "spend": "SIMULATED spend, USD.",
            "segment_name": "Readable segment name, e.g. Gen Z Urban Trendsetters.",
            "fingerprint_source": FP_SOURCE,
            "model": MODEL_SVC,
        },
    },
    "feature_importance": {
        "comment": SIM + "How much each feature level matters for each KPI in a gradient-boosting model (XGBoost, or scikit-learn "
                   "HistGradientBoosting as fallback) trained on creative x channel x placement aggregates with channel x placement as "
                   "controls: mean |SHAP| (or permutation importance) and the direction of the effect. Written by notebook 05_insights "
                   "(pipeline and refresh jobs, overwritten). A second view next to feature_lift; in-sample on simulated data.",
        "columns": {
            "kpi": KPI,
            "feature": "Model input column: feature=level for categories, the feature name for numbers.",
            "feature_name": "Taxonomy feature (snake_case).",
            "feature_value": "Level for category features; null for numeric features.",
            "importance": "Mean |SHAP| value (or permutation importance) of the column for the KPI.",
            "direction": "+ or -: partial-dependence sign on the KPI (level present vs absent; 75th vs 25th percentile for numbers).",
            "effect": "helps, hurts or none (CPA aware).",
            "partial_effect": "Weighted mean change in the model's prediction (log of KPI / baseline) between level present and absent (75th vs 25th percentile for numbers).",
            "method": "Model and importance method: xgboost+shap, or sklearn_hgb+permutation when XGBoost / SHAP are unavailable.",
            "n_obs": "Training rows (creative x channel x placement cells).",
            "importance_share": "importance / the KPI's total importance (0-1).",
            "feature_category": f"Taxonomy group: {CATS}.",
            "fingerprint_source": FP_SOURCE,
            "model": MODEL_SVC,
        },
    },
    "creative_segment_recommendations": {
        "comment": SIM + "Top audience segments for each creative and KPI (ctr, cvr, vcr), ranked by the creative's feature levels through the "
                   "conditional indices in audience_feature_affinity, with the drivers behind each score. Written by notebook 05_insights "
                   "(pipeline and refresh jobs, overwritten) from the model's fingerprint. Read by Genie (segments_for_creative). A recommendation "
                   "from associations in simulated data, not a forecast.",
        "columns": {
            "creative_id": CID,
            "kpi": "KPI: ctr, cvr or vcr.",
            "segment_id": SEG,
            "score": "Log-scale score behind the ranking (sum of the levels' log conditional indices plus the segment baseline).",
            "expected_index": "Implied KPI multiple vs the same creative in the other segments (1.09 = 9% better).",
            "n_levels": "Applicable feature levels used in the score.",
            "top_drivers": "Feature levels contributing most to the score, with their effect.",
            "rank": "1 = best segment for this creative and KPI.",
            "fingerprint_source": "Always model: recommendations use the model's fingerprint.",
            "model": "Model service whose fingerprint was used.",
        },
    },
    "audience_fit_scores": {
        "comment": SIM + "Audience fit from the trained model: for every library creative x audience segment x KPI (ctr, cvr, and vcr for "
                   "videos), the KPI the audience-fit model (XGBoost, Unity Catalog audience_fit_model@champion) predicts, the channel x "
                   "placement baseline, the lift against the creative's other audiences and the rank (1 = best fit). Placements are "
                   "weighted by the creative's own delivery. Written by notebook 12_score_audience_fit (job Creative Intelligence - "
                   "audience-fit training, overwritten) after each training run; uploads are scored live by the serving endpoint "
                   "creative-intel-audience-fit with the same model. Trained on simulated delivery with planted effects: a "
                   "recommendation to discuss, not a forecast. creative_segment_recommendations is the statistics-based "
                   "alternative from notebook 05.",
        "columns": {
            "creative_id": CID,
            "segment_id": SEG,
            "segment_name": "Readable segment name, e.g. Value Seekers.",
            "kpi": "KPI: ctr, cvr or vcr (vcr for videos only). ctr and cvr leave out CTV.",
            "predicted_value": "SIMULATED: the KPI the model predicts for this creative in this segment (a fraction: 0.012 = 1.2%), "
                               "averaged over the creative's channels and placements, weighted by its delivery.",
            "baseline_value": "The channel x placement baseline of the KPI over the same placements and weights (what an average "
                              "creative gets there).",
            "predicted_lift_pct": "Predicted KPI vs the mean of the creative's other segments, in percent (+12.5 = 12.5% better). "
                                  "The ranking metric.",
            "rank": "1 = the segment the model ranks best for this creative and KPI.",
            "model_name": "Unity Catalog registered model that produced the score (catalog.schema.audience_fit_model).",
            "model_version": "Version of the model that produced the score (the @champion at scoring time).",
            "model_alias": "Alias the version was loaded by: champion.",
            "scored_at": "When the score was computed (UTC).",
            "simulated": "Always true: the model is trained on simulated performance.",
        },
    },
}


# Base views of the metric-view layer (src/metric_views/*_base.sql, creative_intel/metric_views.py). Plain views, so
# they are documented here like tables (COMMENT ON works for views); the metric views themselves carry their comments
# in their YAML and are skipped by notebook 09.
_KPI_ROW = {
    "ctr": ("CTR", "impressions", "clicks", "CTV rows are NULL (no clicks)"),
    "vcr": ("VCR", "video starts", "video completes", "only placements with video starts"),
    "cvr": ("CVR", "clicks", "conversions", "CTV rows are NULL; expected scaled by the product category index"),
    "cpa": ("CPA", "spend (USD)", "conversions", "CTV rows are NULL; expected scaled by the product category index"),
    "roas": ("ROAS", "spend (USD)", "revenue (USD)", "CTV rows are NULL; expected scaled by the product category index"),
}
_KPI_COLS = {}
for _k, (_label, _den, _num, _note) in _KPI_ROW.items():
    _KPI_COLS[f"{_k}_den"] = f"SIMULATED {_label} denominator of the row: {_den}. {_note}."
    _KPI_COLS[f"{_k}_obs"] = f"SIMULATED {_label} actual numerator of the row: {_num}. {_note}."
    _KPI_COLS[f"{_k}_exp"] = (f"SIMULATED {_label} numerator expected at the channel x placement baseline: the row's {_den} x "
                              f"the pooled rate (insights.feature_lift). {_note}.")
for _k, (_label, _den, _num, _note) in _KPI_ROW.items():
    _KPI_COLS[f"{_k}_exp_seg"] = (f"SIMULATED {_label} numerator expected at the AUDIENCE's own channel x placement "
                                  f"baseline: the row's {_den} x the audience x channel x placement pooled rate "
                                  f"(insights.feature_lift by segment, i.e. audience_feature_affinity.lift). {_note}.")
_DELIVERY_COLS = {
    "creative_id": "Creative id (creative_manifest.creative_id / creative_catalog.creative_id).",
    "channel": "Delivery channel: ctv, olv, social or display (SIMULATED delivery).",
    "placement": "Delivery placement: instream, feed, story or banner.",
    "product_category": "Product category of the creative's campaign (the category index groups by it).",
    "segment_id": "Audience segment id (audience_segments.segment_id).",
    "week": "Monday of the delivery week (DATE_TRUNC('WEEK', campaign_performance.date)).",
    "quarter": "Calendar quarter of the delivery day, e.g. 2026-Q3 (equals the simulated delivery wave).",
    "impressions": SIM + "Impressions of the row, all channels.",
    "clicks": SIM + "Clicks of the row, all channels.",
    "video_starts": SIM + "Video starts of the row.",
    "video_completes": SIM + "Video completes of the row.",
    "conversions": SIM + "Conversions of the row, all channels.",
    "spend": SIM + "Spend of the row in USD, all channels.",
    "revenue": SIM + "Attributed revenue of the row in USD, all channels.",
    **_KPI_COLS,
}
METRIC_VIEW_BASES: dict[str, dict] = {
    "creative_performance_base": {
        "comment": SIM + "Companion view of the metric views creative_performance_metrics and feature_performance_metrics "
                   "(query those instead): one row per creative x channel x placement x audience segment x week x "
                   "quarter, with the actual KPI counts and the counts expected at the channel x placement baseline "
                   "(insights.feature_lift; CVR, CPA and ROAS adjusted for product category, leaving the creative out) "
                   "and at the audience's own channel x placement baseline (*_exp_seg, audience_feature_affinity.lift). "
                   "Defined in src/metric_views/creative_performance_base.sql; reads campaign_performance live. One "
                   "row per delivery cell: every measure adds up.",
        "columns": dict(_DELIVERY_COLS),
    },
    "feature_performance_base": {
        "comment": SIM + "Companion view of the metric view feature_performance_metrics (query that instead): "
                   "creative_performance_base joined to the model fingerprint's applicable feature levels "
                   "(creative_feature_levels): one row per creative x feature level x delivery cell, with the actual "
                   "and expected KPI counts. Defined in src/metric_views/feature_performance_base.sql. Each delivery "
                   "row appears once per feature: sum within one feature.",
        "columns": {
            "feature_name": "Taxonomy feature (creative_feature_levels.feature_name). Sum measures within one feature only.",
            "feature_label": "Human label of the feature, from creative_intel/taxonomy.py.",
            "feature_group": "Taxonomy group of the feature (Visual and Pacing, Brand and Product, Talent, Messaging and "
                             "Copy, Audio and Voice).",
            "feature_value": "The creative's level on the feature: a category label, true/false, or a numeric band.",
            "output_type": "Feature output type: category, boolean, or a numeric unit (score, seconds, percent, wpm, "
                           "bpm_energy).",
            "model": "Multimodal model whose fingerprint gave the level (creative_feature_levels.model).",
            **_DELIVERY_COLS,
        },
    },
    "fingerprint_quality_base": {
        "comment": "Companion view of the metric view fingerprint_quality_metrics (query that instead): one row per "
                   "reference label (creative x feature x reference source: measured, human or dataset) next to the "
                   "model fingerprint, scored with the rules of creative_intel.evaluate.compare. Defined in "
                   "src/metric_views/fingerprint_quality_base.sql; reads creative_reference_labels and "
                   "creative_fingerprint live. Real creatives and real labels; nothing simulated.",
        "columns": {
            "creative_id": "Creative id of the reference label.",
            "feature_name": "Taxonomy feature the label is for.",
            "media_type": "video or image (from the reference label).",
            "reference_source": "Where the label comes from: measured (tools), human (MLflow labeling session) or dataset.",
            "applicability_reference": "applicable, not_applicable or unknown, according to the reference.",
            "applicability_model": "The model's applicability for the feature; 'missing' when it returned no row.",
            "reference_value": "The reference's raw value (label, or JSON for compound numeric features).",
            "model_value": "The model's raw value for the same creative and feature.",
            "reference_number": "The reference's numeric value (numeric features).",
            "model_number": "The model's numeric value (numeric features).",
            "model_confidence": "The model's self-reported confidence (0 to 1) for the feature.",
            "model": "Multimodal model that read the creative (creative_fingerprint.model).",
            "prompt_version": "Prompt Registry version name of the fingerprint (fp-v1 ...).",
            "model_filled_by": "creative_fingerprint.filled_by of the model row: model or transcript (judged from the tools' transcript, frames mode). Tool-filled rows are left out: they are not model accuracy.",
            "feature_label": "Human label of the feature, from creative_intel/taxonomy.py.",
            "feature_group": "Taxonomy group of the feature.",
            "output_type": "Feature output type: category, boolean, or a numeric unit.",
            "tolerance": "Numeric features: the 'close enough' tolerance in the feature's unit (creative_intel.evaluate."
                         "TOLERANCE: score 0.2, seconds 1.5, percent 15, wpm 25, bpm_energy 0.25); NULL for categories.",
            "applicability_match": "True when the model's applicability equals the reference's.",
            "correct": "Category / boolean features with both sides applicable: true when the labels match "
                       "(case-insensitive); NULL otherwise.",
            "abs_error": "Numeric features with both sides applicable: |reference_number - model_number| in the "
                         "feature's unit; NULL otherwise.",
            "within_tolerance": "Numeric features with both numbers present: abs_error <= tolerance; NULL otherwise.",
            "bpm_abs_error": "Acoustic energy with both sides applicable: |reference tempo - model tempo| in beats per "
                             "minute (the bpm inside the JSON value); NULL otherwise or when a tempo is missing.",
        },
    },
}
TABLES.update(METRIC_VIEW_BASES)


def _q(text: str) -> str:
    return "'" + text.replace("\\", "\\\\").replace("'", "\\'") + "'"


def _ident(name: str) -> str:
    return "`" + name.replace("`", "``") + "`"


# Tables in the schema that another service owns and documents: the Databricks Apps telemetry tables (OpenTelemetry
# logs, spans, metrics, annotations; the platform's own fixed schema and names). Skipped by notebook 09 and
# scripts/document_tables.py; tagged, not certified, by scripts/tag_and_certify.py. An app resource with
# telemetry_export_destinations writes plain otel_logs / otel_spans / otel_metrics / otel_annotations.
MANAGED_ELSEWHERE_PREFIXES = ("app_telemetery_otel_", "app_telemetry_otel_", "otel_")


def managed_elsewhere(table: str) -> bool:
    return table.startswith(MANAGED_ELSEWHERE_PREFIXES)


def statements(catalog: str, schema: str, existing: Mapping[str, Iterable[str]]) -> tuple[list[str], dict[str, list[str]]]:
    """SQL to apply the comments to the tables / columns that exist, and the columns that exist but are not documented
    (per table; a table missing from TABLES lists all its columns)."""
    out, undocumented = [], {}
    for table, cols in existing.items():
        if managed_elsewhere(table):
            continue
        doc = TABLES.get(table)
        fq = f"{_ident(catalog)}.{_ident(schema)}.{_ident(table)}"
        if doc is None:
            undocumented[table] = list(cols)
            continue
        out.append(f"COMMENT ON TABLE {fq} IS {_q(doc['comment'])}")
        missing = []
        for c in cols:
            text = doc["columns"].get(c)
            if text:
                # COMMENT ON COLUMN works for tables and views alike (the metric-view base views are views)
                out.append(f"COMMENT ON COLUMN {fq}.{_ident(c)} IS {_q(text)}")
            else:
                missing.append(c)
        if missing:
            undocumented[table] = missing
    return out, undocumented


def table_comment(table: str) -> Optional[str]:
    doc = TABLES.get(table)
    return doc["comment"] if doc else None


__all__ = ["MANAGED_ELSEWHERE_PREFIXES", "MAX_COLUMN", "MAX_TABLE", "SIM", "TABLES", "managed_elsewhere", "statements",
           "table_comment"]

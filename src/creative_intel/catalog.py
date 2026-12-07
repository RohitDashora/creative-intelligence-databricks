"""``creative_catalog``: one row per creative, everything Genie and people ask about a creative in one place.

    sql = catalog.build_sql("<catalog>", "creative_intelligence_demo")    # CREATE OR REPLACE TABLE ... AS
    spark.sql(sql)                                    # notebook 10 (pipeline job), or a SQL warehouse: same statement
    for s in catalog.constraint_sql(catalog_name, schema): spark.sql(s)            # primary / foreign keys

What it holds (one SQL statement over the tables that already exist, nothing recomputed):

* the creative's metadata from ``creative_manifest`` (title, brand, campaign, format, size, licence, credit, file);
* derived layout fields: ``orientation`` (vertical / square / landscape), ``aspect_ratio`` (nearest standard ratio,
  e.g. ``9:16``), ``platform_fit`` (where that shape runs: TikTok / Reels / Shorts / Stories, feed, in-stream, display)
  and ``duration_bucket``;
* the 18-feature Creative Fingerprint WIDE (one column per feature, the latest model reading per creative x feature),
  with confidence and evidence for the judgement features. ``creative_fingerprint`` (long, one row per creative x
  feature) stays the taxonomy's source of truth: join on ``creative_id`` for every feature's applicability, unit and
  evidence;
* the speech-to-text transcript (``creative_transcripts``) and which reference labels exist
  (``creative_reference_labels``: measured, human, dataset).

Not applicable is explicit: category columns hold ``not_applicable``; numeric and boolean columns are NULL when the
feature does not apply (``*_applies`` says which). No campaign performance here: that is SIMULATED and lives in
``campaign_kpis`` / ``campaign_performance`` (join on ``creative_id``).
"""

from __future__ import annotations

from typing import Optional

TABLE = "creative_catalog"

# feature -> (column, kind). kind: cat (label), num (number), bool. Units are in the column names.
FEATURE_COLUMNS: dict[str, tuple[str, str]] = {
    "hook_style": ("hook_style", "cat"),
    "scene_cut_velocity": ("scene_cut_velocity_s", "num"),
    "visual_complexity": ("visual_complexity", "num"),
    "dominant_color_tone": ("dominant_color_tone", "cat"),
    "first_brand_mention": ("first_brand_mention_s", "num"),
    "brand_exposure_share": ("brand_exposure_share_pct", "num"),
    "hero_product_presence": ("hero_product_presence_pct", "num"),
    "brand_prominence": ("brand_prominence", "num"),
    "talent_presence": ("talent_presence", "cat"),
    "direct_camera_engagement": ("direct_camera_engagement", "bool"),
    "context_setting": ("context_setting", "cat"),
    "core_message_appeal": ("core_message_appeal", "cat"),
    "on_screen_text_presence": ("on_screen_text_presence_pct", "num"),
    "cta_timing": ("cta_timing_s", "num"),
    "cta_mechanism": ("cta_mechanism", "cat"),
    "audio_architecture": ("audio_architecture", "cat"),
    "speech_rate": ("speech_rate_wpm", "num"),
    "acoustic_energy": ("acoustic_energy", "num"),
}
# judgement features: their confidence (and, for three, the model's evidence) is a column too
CONFIDENCE = ("hook_style", "talent_presence", "direct_camera_engagement", "context_setting", "core_message_appeal",
              "cta_mechanism", "audio_architecture")
EVIDENCE = ("hook_style", "core_message_appeal", "cta_mechanism")
LOW_CONFIDENCE = 0.6

# nearest standard aspect ratio (width / height); thresholds are the geometric midpoints between neighbours
_RATIOS = [(0.6124, "9:16"), (0.7071, "2:3"), (0.7746, "3:4"), (0.8944, "4:5"), (1.1180, "1:1"), (1.2910, "5:4"),
           (1.4142, "4:3"), (1.6330, "3:2"), (1.8430, "16:9"), (1.9500, "1.91:1")]


# broad category for questions like "food brands": product_category is fine-grained (food, bakery, coffee ...)
CATEGORY_GROUPS: dict[str, tuple[str, ...]] = {
    "food & beverage": ("food", "bakery", "coffee", "confectionery", "beverages", "nutrition", "supplements"),
    "home & household": ("household", "home_furnishings", "homeware", "bedding", "home_textiles", "home_appliances",
                         "laundry", "building_materials", "sewing_supplies"),
    "beauty & personal care": ("beauty", "skincare", "cosmetics", "personal_care", "fragrance"),
    "fashion & accessories": ("fashion", "footwear", "jewelry", "watches", "leather_goods"),
    "tech & electronics": ("electronics", "audio", "computer_accessories", "cameras", "office_equipment"),
    "travel & outdoor": ("travel", "outdoor", "bicycles", "leisure"),
    "health & wellness": ("fitness", "wellness", "public_health"),
    "auto & mobility": ("automotive",),
    "kids & family": ("toys", "kids", "baby"),
    "pets": ("pets",),
    "media & culture": ("film", "theatre", "books", "magazines", "libraries", "science_outreach"),
    "lifestyle & other": ("lifestyle", "conservation", "industrial"),
}


def _category_case(col: str) -> str:
    whens = " ".join(f"WHEN {col} IN ({', '.join(repr(v) for v in vals)}) THEN '{g}'" for g, vals in CATEGORY_GROUPS.items())
    return f"CASE {whens} ELSE 'lifestyle & other' END"


def _aspect_case(r: str) -> str:
    whens = " ".join(f"WHEN {r} < {t} THEN '{label}'" for t, label in _RATIOS)
    return f"CASE WHEN {r} IS NULL THEN NULL {whens} ELSE '2:1+' END"


def _feature_selects() -> list[str]:
    out = []
    for feat, (col, kind) in FEATURE_COLUMNS.items():
        is_f = f"f.feature_name = '{feat}'"
        app = f"f.applicability = 'applicable'"
        if kind == "cat":
            out.append(f"MAX(CASE WHEN {is_f} THEN CASE WHEN {app} THEN f.raw_value ELSE f.applicability END END) AS {col}")
        elif kind == "bool":
            out.append(f"MAX(CASE WHEN {is_f} AND {app} THEN lower(f.raw_value) = 'true' END) AS {col}")
        else:
            out.append(f"MAX(CASE WHEN {is_f} AND {app} THEN f.numeric_value END) AS {col}")
        if feat in CONFIDENCE:
            out.append(f"MAX(CASE WHEN {is_f} THEN f.confidence END) AS {col}_confidence")
        if feat in EVIDENCE:
            out.append(f"MAX(CASE WHEN {is_f} AND {app} THEN f.evidence END) AS {col}_evidence")
    # tempo comes inside acoustic_energy's raw JSON ({"energy": 0.55, "bpm": 113})
    out.append("MAX(CASE WHEN f.feature_name = 'acoustic_energy' AND f.applicability = 'applicable' "
               "THEN try_cast(get_json_object(f.raw_value, '$.bpm') AS DOUBLE) END) AS music_tempo_bpm")
    return out


def build_sql(catalog: str, schema: str, comment: Optional[str] = None) -> str:
    """The ``CREATE OR REPLACE TABLE <catalog>.<schema>.creative_catalog ... AS SELECT`` statement."""
    fq = f"`{catalog}`.`{schema}`"
    ratio = "CAST(m.width AS DOUBLE) / NULLIF(m.height, 0)"
    feats = ",\n    ".join(_feature_selects())
    applies = " + ".join(f"CASE WHEN fw.{c} IS NOT NULL AND CAST(fw.{c} AS STRING) <> 'not_applicable' THEN 1 ELSE 0 END"
                         for c, _ in FEATURE_COLUMNS.values())
    low = " + ".join(f"CASE WHEN fw.{FEATURE_COLUMNS[f][0]}_confidence < {LOW_CONFIDENCE} THEN 1 ELSE 0 END"
                     for f in CONFIDENCE)
    comment_sql = f"\nCOMMENT '{comment}'" if comment else ""
    return f"""CREATE OR REPLACE TABLE {fq}.{TABLE}{comment_sql} AS
WITH fp AS (  -- the latest model reading per creative x feature (the pipeline writes the @production prompt's run)
  SELECT * FROM (
    SELECT f.*, ROW_NUMBER() OVER (PARTITION BY f.creative_id, f.feature_name ORDER BY f.extracted_at DESC) AS rn
    FROM {fq}.creative_fingerprint f WHERE f.source = 'model') WHERE rn = 1
),
fw AS (
  SELECT f.creative_id,
    {feats},
    MAX(f.model) AS fingerprint_model,
    MAX(f.prompt_version) AS prompt_version,
    MAX(f.extracted_at) AS fingerprinted_at
  FROM fp f GROUP BY f.creative_id
),
refs AS (
  SELECT creative_id,
    COUNT_IF(source = 'measured') AS n_measured_labels,
    COUNT_IF(source = 'human') AS n_human_labels,
    COUNT_IF(source = 'dataset') AS n_dataset_labels
  FROM {fq}.creative_reference_labels GROUP BY creative_id
),
base AS (
  SELECT m.*, {ratio} AS aspect_ratio_value FROM {fq}.creative_manifest m
)
SELECT
  m.creative_id,
  m.title,
  m.description,
  m.brand,
  m.product_category,
  {_category_case('m.product_category')} AS category_group,
  m.campaign_id,
  m.campaign_name,
  m.media_type,
  m.format,
  m.width,
  m.height,
  ROUND(m.aspect_ratio_value, 3) AS aspect_ratio_value,
  {_aspect_case('m.aspect_ratio_value')} AS aspect_ratio,
  CASE WHEN m.aspect_ratio_value IS NULL THEN NULL WHEN m.aspect_ratio_value < 0.9 THEN 'vertical'
       WHEN m.aspect_ratio_value <= 1.1 THEN 'square' ELSE 'landscape' END AS orientation,
  CASE
    WHEN m.media_type = 'video' AND m.aspect_ratio_value < 0.65 THEN 'TikTok / Reels / Shorts / Stories'
    WHEN m.media_type = 'video' AND m.aspect_ratio_value < 0.9 THEN 'Social feed video (portrait)'
    WHEN m.media_type = 'video' AND m.aspect_ratio_value <= 1.1 THEN 'Social feed video (square)'
    WHEN m.media_type = 'video' THEN 'In-stream / CTV (landscape)'
    WHEN m.aspect_ratio_value < 0.65 THEN 'Stories (vertical image)'
    WHEN m.aspect_ratio_value < 0.9 THEN 'Social feed (portrait image) / print'
    WHEN m.aspect_ratio_value <= 1.1 THEN 'Social feed (square image)'
    ELSE 'Display banner (landscape image)'
  END AS platform_fit,
  m.duration_s,
  CASE WHEN m.media_type <> 'video' OR m.duration_s IS NULL THEN 'still image'
       WHEN m.duration_s <= 6.5 THEN 'up to 6 s (bumper)' WHEN m.duration_s <= 15.5 THEN '7-15 s'
       WHEN m.duration_s <= 30.5 THEN '16-30 s' ELSE 'over 30 s' END AS duration_bucket,
  CASE WHEN m.media_type = 'video' THEN coalesce(fw.audio_architecture NOT IN ('silent', 'not_applicable'), false)
       ELSE false END AS has_audio,
  CASE WHEN m.media_type = 'video' THEN coalesce(t.word_count >= 5, false)
         OR coalesce(fw.audio_architecture IN ('voiceover_music', 'voiceover_only', 'dialogue'), false)
       ELSE false END AS has_speech,
  coalesce(m.has_captions, false) AS has_captions,
  fw.hook_style, fw.hook_style_confidence, fw.hook_style_evidence,
  fw.scene_cut_velocity_s, fw.visual_complexity, fw.dominant_color_tone,
  fw.first_brand_mention_s, fw.brand_exposure_share_pct, fw.hero_product_presence_pct, fw.brand_prominence,
  fw.talent_presence, fw.talent_presence_confidence,
  fw.direct_camera_engagement, fw.direct_camera_engagement_confidence,
  fw.context_setting, fw.context_setting_confidence,
  fw.core_message_appeal, fw.core_message_appeal_confidence, fw.core_message_appeal_evidence,
  fw.on_screen_text_presence_pct,
  fw.cta_timing_s, fw.cta_mechanism, fw.cta_mechanism_confidence, fw.cta_mechanism_evidence,
  fw.audio_architecture, fw.audio_architecture_confidence,
  fw.speech_rate_wpm, fw.acoustic_energy, fw.music_tempo_bpm,
  ({applies}) AS n_features_applicable,
  ({low}) AS n_low_confidence,
  fw.fingerprint_model,
  fw.prompt_version,
  fw.fingerprinted_at,
  t.text AS transcript,
  t.language AS transcript_language,
  t.word_count AS transcript_words,
  t.speech_s AS speech_seconds,
  coalesce(r.n_measured_labels, 0) AS n_measured_labels,
  coalesce(r.n_human_labels, 0) AS n_human_labels,
  coalesce(r.n_dataset_labels, 0) AS n_dataset_labels,
  coalesce(r.n_human_labels, 0) > 0 AS has_human_labels,
  m.license,
  m.license_url,
  m.attribution,
  m.credit,
  m.collection,
  m.source_url,
  m.file_name,
  m.mime_type,
  m.size_bytes,
  m.volume_path,
  current_timestamp() AS catalog_built_at
FROM base m
LEFT JOIN fw ON fw.creative_id = m.creative_id
LEFT JOIN {fq}.creative_transcripts t ON t.creative_id = m.creative_id
LEFT JOIN refs r ON r.creative_id = m.creative_id"""


# Informational keys (Unity Catalog PRIMARY KEY / FOREIGN KEY, not enforced): Catalog Explorer draws the relationships
# and Genie reads them as join paths. Re-applied after every rebuild because CREATE OR REPLACE / overwrite drops them.
# (table, column) pairs that reference creative_manifest.creative_id:
CHILDREN = (("creative_catalog", "creative_id"), ("creative_fingerprint", "creative_id"),
            ("creative_feature_levels", "creative_id"), ("creative_transcripts", "creative_id"),
            ("creative_reference_labels", "creative_id"))


def constraint_sql(catalog: str, schema: str, existing: Optional[set] = None) -> list[str]:
    """NOT NULL + PRIMARY KEY on creative_manifest and creative_catalog, then a FOREIGN KEY from every creative table
    to creative_manifest. ``existing`` (table names present) skips missing tables. Each statement is idempotent when
    run with the DROP that precedes it."""
    fq = f"`{catalog}`.`{schema}`"
    have = existing if existing is not None else {"creative_manifest", *(t for t, _ in CHILDREN)}
    out = []
    for t in ("creative_manifest", "creative_catalog"):
        if t in have:
            out += [f"ALTER TABLE {fq}.{t} ALTER COLUMN creative_id SET NOT NULL",
                    f"ALTER TABLE {fq}.{t} DROP CONSTRAINT IF EXISTS {t}_pk CASCADE",
                    f"ALTER TABLE {fq}.{t} ADD CONSTRAINT {t}_pk PRIMARY KEY (creative_id)"]
    if "creative_manifest" in have:
        for t, col in CHILDREN:
            if t in have:
                out += [f"ALTER TABLE {fq}.{t} DROP CONSTRAINT IF EXISTS {t}_manifest_fk",
                        f"ALTER TABLE {fq}.{t} ADD CONSTRAINT {t}_manifest_fk FOREIGN KEY ({col}) "
                        f"REFERENCES {fq}.creative_manifest (creative_id)"]
    return out


def columns() -> list[str]:
    """The table's column names in order (kept in step with build_sql; tested)."""
    out = ["creative_id", "title", "description", "brand", "product_category", "category_group", "campaign_id", "campaign_name",
           "media_type", "format", "width", "height", "aspect_ratio_value", "aspect_ratio", "orientation",
           "platform_fit", "duration_s", "duration_bucket", "has_audio", "has_speech", "has_captions",
           "hook_style", "hook_style_confidence", "hook_style_evidence", "scene_cut_velocity_s", "visual_complexity",
           "dominant_color_tone", "first_brand_mention_s", "brand_exposure_share_pct", "hero_product_presence_pct",
           "brand_prominence", "talent_presence", "talent_presence_confidence", "direct_camera_engagement",
           "direct_camera_engagement_confidence", "context_setting", "context_setting_confidence",
           "core_message_appeal", "core_message_appeal_confidence", "core_message_appeal_evidence",
           "on_screen_text_presence_pct", "cta_timing_s", "cta_mechanism", "cta_mechanism_confidence",
           "cta_mechanism_evidence", "audio_architecture", "audio_architecture_confidence", "speech_rate_wpm",
           "acoustic_energy", "music_tempo_bpm", "n_features_applicable", "n_low_confidence", "fingerprint_model",
           "prompt_version", "fingerprinted_at", "transcript", "transcript_language", "transcript_words",
           "speech_seconds", "n_measured_labels", "n_human_labels", "n_dataset_labels", "has_human_labels",
           "license", "license_url", "attribution", "credit", "collection", "source_url", "file_name", "mime_type",
           "size_bytes", "volume_path", "catalog_built_at"]
    return out


__all__ = ["CATEGORY_GROUPS", "CHILDREN", "CONFIDENCE", "EVIDENCE", "FEATURE_COLUMNS", "TABLE", "build_sql", "columns", "constraint_sql"]

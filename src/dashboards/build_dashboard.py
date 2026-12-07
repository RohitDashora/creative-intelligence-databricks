"""Build ``creative_intelligence.lvdash.json`` (AI/BI dashboard) from readable SQL and widget helpers.

    python src/dashboards/build_dashboard.py                        # rewrite the .lvdash.json
    python src/dashboards/build_dashboard.py --genie-space-id <id>  # ... and add the "Ask Genie" button

The JSON is the deployed artifact (``resources/creative_intel.dashboard.yml``); edit SQL / layout here and
regenerate. Dataset queries use bare table names: the bundle sets ``dataset_catalog`` / ``dataset_schema``
(``${var.catalog}`` / ``${var.schema}``) at deploy time.

Pages
-----
1. Creative Fingerprint  asset counts, per-feature level distribution, applicability / unknown shares, model
                         confidence, approximate-feature badge (≈), creative browser
2. Evaluation            headline accuracy tiles, per-feature metrics by reference source, reference coverage,
                         numeric MAE, model runs and latency
3. Audience × Creative   SIMULATED performance: spend story, feature lifts per KPI, audience × feature affinity
                         heatmap, segment recommendations, model-vs-reference agreement

Insights tables carry ``fingerprint_source`` ('model' | 'reference'); the dashboard defaults to 'model'.
"""

from __future__ import annotations

import argparse
import json
import os
import textwrap

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "creative_intelligence.lvdash.json")

# ---------------------------------------------------------------------------------------------
# Colors: one family; semantic colors pinned as literal hex
# ---------------------------------------------------------------------------------------------
BLUE, AMBER, TEAL, MAGENTA, VIOLET, SKY, SAND, SLATE = (
    "#1F6FB2", "#F2A541", "#2A9D8F", "#B5548C", "#6C5B9E", "#7FB8D8", "#E9C46A", "#8D99AE")
GOOD, BAD, GREY, LIGHT_GREY = "#2A9D8F", "#E76F51", "#9AA5B1", "#D5DBE3"

MEDIA_COLORS = [{"value": "video", "color": BLUE}, {"value": "image", "color": AMBER}]
STATUS_COLORS = [{"value": "Applicable", "color": BLUE}, {"value": "Unknown", "color": AMBER},
                 {"value": "Not applicable", "color": LIGHT_GREY}]
SOURCE_COLORS = [{"value": "measured", "color": BLUE}, {"value": "human", "color": MAGENTA},
                 {"value": "dataset", "color": AMBER}]
COVERAGE_COLORS = [{"value": "Measured", "color": BLUE}, {"value": "Human", "color": MAGENTA},
                   {"value": "Dataset", "color": AMBER}, {"value": "Not yet evaluated", "color": LIGHT_GREY}]
EFFECT_COLORS = [{"value": "helps", "color": GOOD}, {"value": "hurts", "color": BAD}]
BASIS_COLORS = [{"value": "Independent reference (measured / human / dataset)", "color": BLUE},
                {"value": "Reference = same model run (agreement expected)", "color": GREY}]

THEME = {
    "canvasBackgroundColor": {"light": "#F6F7F9", "dark": "#1B2128"},
    "widgetBackgroundColor": {"light": "#FFFFFF", "dark": "#11171C"},
    "widgetBorderColor": {"light": "#FFFFFF", "dark": "#11171C"},
    "fontColor": {"light": "#1B2430", "dark": "#E8ECF0"},
    "selectionColor": {"light": "#2272B4", "dark": "#8ACAFF"},
    "visualizationColors": [BLUE, AMBER, TEAL, MAGENTA, VIOLET, SKY, SAND, SLATE],
    "widgetHeaderAlignment": "LEFT",
}

# ---------------------------------------------------------------------------------------------
# Value formats
# ---------------------------------------------------------------------------------------------
PCT = {"type": "number-percent", "decimalPlaces": {"type": "max", "places": 1}}
USD = {"type": "number-currency", "currencyCode": "USD", "abbreviation": "compact",
       "decimalPlaces": {"type": "max", "places": 2}}
NUM2 = {"type": "number", "decimalPlaces": {"type": "max", "places": 2}}
NUM1 = {"type": "number", "decimalPlaces": {"type": "max", "places": 1}}
PLAIN2 = {"type": "number-plain", "decimalPlaces": {"type": "exact", "places": 2}}
PLAIN1 = {"type": "number-plain", "decimalPlaces": {"type": "max", "places": 1}}
PLAIN0 = {"type": "number-plain", "decimalPlaces": {"type": "max", "places": 0}}

# =============================================================================================
# Shared SQL fragments (substituted after dedent, so the stored SQL stays neatly indented)
# =============================================================================================
# Labels for all 18 taxonomy features (fingerprint_eval_coverage has one row per feature) and the
# taxonomy's approximate flag (carried on every fingerprint row).
META = """\
meta AS (
  SELECT feature_name, max(feature_label) AS feature_label, max(feature_category) AS feature_category
  FROM fingerprint_eval_coverage
  GROUP BY feature_name
),
approx AS (
  SELECT feature_name, max(CASE WHEN is_approximate THEN 1 ELSE 0 END) = 1 AS is_approximate
  FROM creative_fingerprint
  GROUP BY feature_name
)"""

# Broad planted effects (all audiences) of the simulation, shown for transparency.
PLANTED = """\
planted AS (
  SELECT kpi, feature_name, feature_value,
         max(multiplier) AS planted_multiplier, max(description) AS planted_description
  FROM synthetic_truth_effects
  WHERE segment_id IS NULL
  GROUP BY kpi, feature_name, feature_value
)"""

DATASETS: list[dict] = []


def dataset(name: str, display: str, sql: str, columns: list[dict] | None = None, **subs: str) -> str:
    """Register a dataset. ``sql`` is dedented first, then ``{key}`` placeholders are substituted;
    each line keeps its newline because Lakeview concatenates ``queryLines`` verbatim."""
    text = textwrap.dedent(sql).strip("\n")
    for key, value in subs.items():
        text = text.replace("{" + key + "}", value)
    d = {"name": name, "displayName": display, "queryLines": [ln + "\n" for ln in text.splitlines()]}
    if columns:
        d["columns"] = columns
    DATASETS.append(d)
    return name


def measure(display: str, expression: str, description: str) -> dict:
    """Dataset-level measure, used in widgets as MEASURE(`display`)."""
    return {"displayName": display, "description": description, "expression": expression}


# ---------------------------------------------------------------- page 1: Creative Fingerprint
_LEVEL = "max(CASE WHEN feature_name = '{f}' THEN nullif(feature_value, 'not_applicable') END) AS {alias}"
_LEVELS = ",\n         ".join(_LEVEL.format(f=f, alias=a) for f, a in (
    ("hook_style", "hook_style"), ("core_message_appeal", "message_appeal"), ("cta_mechanism", "cta_mechanism"),
    ("talent_presence", "talent_presence"), ("dominant_color_tone", "color_tone"),
    ("scene_cut_velocity", "pacing"), ("first_brand_mention", "brand_timing"), ("audio_architecture", "audio")))

DS_CREATIVES = dataset("ds_creatives", "Creatives (manifest + model fingerprint summary)", """
    -- One row per creative x model: the manifest plus a summary of the model's Creative Fingerprint.
    WITH fp AS (
      SELECT creative_id, model,
             sum(CASE WHEN applicability = 'applicable' THEN 1 ELSE 0 END) AS n_applicable,
             sum(CASE WHEN applicability = 'not_applicable' THEN 1 ELSE 0 END) AS n_not_applicable,
             sum(CASE WHEN applicability = 'unknown' THEN 1 ELSE 0 END) AS n_unknown,
             avg(CASE WHEN applicability = 'applicable' THEN confidence END) AS avg_confidence,
             max(extracted_at) AS extracted_at
      FROM creative_fingerprint
      WHERE source = 'model'
      GROUP BY creative_id, model
    ),
    lv AS (  -- headline feature levels; blank = not applicable to this creative
      SELECT creative_id, model,
             {levels}
      FROM creative_feature_levels
      WHERE fingerprint_source = 'model'
      GROUP BY creative_id, model
    )
    SELECT m.creative_id, m.brand, m.product_category, m.campaign_id, m.campaign_name,
           m.media_type, m.format, m.duration_s,
           coalesce(m.title, m.file_name) AS title,
           coalesce(m.collection, 'Unspecified') AS collection,
           coalesce(m.license, 'Unspecified') AS license,
           m.source_url, m.credit, m.volume_path,
           fp.model,
           CASE WHEN fp.creative_id IS NOT NULL THEN m.creative_id END AS fingerprinted_id,
           CASE WHEN m.media_type = 'video' THEN m.creative_id END AS video_id,
           CASE WHEN m.media_type = 'image' THEN m.creative_id END AS image_id,
           fp.n_applicable, fp.n_not_applicable, fp.n_unknown, fp.avg_confidence, fp.extracted_at,
           lv.hook_style, lv.message_appeal, lv.cta_mechanism, lv.talent_presence, lv.color_tone,
           lv.pacing, lv.brand_timing, lv.audio
    FROM creative_manifest m
    LEFT JOIN fp ON fp.creative_id = m.creative_id
    LEFT JOIN lv ON lv.creative_id = fp.creative_id AND lv.model = fp.model
    ORDER BY m.creative_id
    """, columns=[
    measure("Unknown share", "TRY_DIVIDE(SUM(`n_unknown`), SUM(`n_applicable`) + SUM(`n_unknown`))",
            "Share of applicable creative x feature cells where the model could not determine a value"),
], levels=_LEVELS)

_FEATURE_ROWS = """
    -- {comment}
    WITH {meta}
    SELECT l.creative_id, l.model, l.media_type, l.feature_name,
           coalesce(meta.feature_label, l.feature_name) AS feature_label,
           coalesce(meta.feature_category, f.feature_category) AS feature_category,
           coalesce(approx.is_approximate, false) AS is_approximate,
           concat(coalesce(meta.feature_label, l.feature_name),
                  CASE WHEN approx.is_approximate THEN ' ≈' ELSE '' END) AS feature_display,
           l.status,
           CASE l.status WHEN 'applicable' THEN 'Applicable' WHEN 'not_applicable' THEN 'Not applicable'
                ELSE 'Unknown' END AS status_label,
           l.feature_value,
           CASE WHEN l.status = 'applicable' THEN l.numeric_value END AS numeric_value,
           CASE WHEN l.status = 'applicable' THEN f.confidence END AS confidence,
           f.unit
    FROM creative_feature_levels l
    LEFT JOIN creative_fingerprint f
      ON f.creative_id = l.creative_id AND f.feature_name = l.feature_name
     AND f.model = l.model AND f.source = 'model'
    LEFT JOIN meta ON meta.feature_name = l.feature_name
    LEFT JOIN approx ON approx.feature_name = l.feature_name
    WHERE l.fingerprint_source = 'model'{extra}
    """

DS_FEATURE_DIST = dataset(
    "ds_feature_dist", "Feature levels where the feature applies (model)", _FEATURE_ROWS, meta=META,
    comment="One row per creative x feature where the feature applies (categories, yes/no, numeric bands).",
    extra="\n  AND l.status <> 'not_applicable'")

DS_FEATURE_STATUS = dataset(
    "ds_feature_status", "Applicability and confidence, all 18 features (model)", _FEATURE_ROWS, meta=META,
    comment="One row per creative x feature (all 18): applicability status and model confidence.", extra="")

DS_BANDS = dataset("ds_bands", "Numeric feature bands", """
    -- How numeric features are banded into levels (insights.NUMERIC_BANDS).
    WITH meta AS (
      SELECT feature_name, max(feature_label) AS feature_label FROM fingerprint_eval_coverage GROUP BY feature_name
    )
    SELECT b.feature_name, coalesce(meta.feature_label, b.feature_name) AS feature_label, b.media_type,
           b.feature_value AS band, b.lower_inclusive, b.upper_exclusive, b.unit,
           CASE WHEN b.upper_exclusive IS NULL
                THEN concat('≥ ', regexp_replace(CAST(b.lower_inclusive AS STRING), '\\\\.0$', ''))
                ELSE concat(regexp_replace(CAST(b.lower_inclusive AS STRING), '\\\\.0$', ''), ' to < ',
                            regexp_replace(CAST(b.upper_exclusive AS STRING), '\\\\.0$', '')) END AS band_range
    FROM feature_bands b
    LEFT JOIN meta ON meta.feature_name = b.feature_name
    ORDER BY b.feature_name, b.media_type, b.lower_inclusive
    """)

# ---------------------------------------------------------------- page 2: Evaluation
_WMEAN = ("TRY_DIVIDE(SUM(CASE WHEN `metric` = '{m}' THEN `value_x_n` END), "
          "SUM(CASE WHEN `metric` = '{m}' THEN `n` END))")

DS_EVAL = dataset("ds_eval", "Fingerprint evaluation metrics", """
    -- fingerprint_eval: one metric per feature x media type x reference source (n = rows scored).
    SELECT model, feature_name, feature_label, feature_category, media_type, reference_source,
           output_type, is_approximate, metric, value, n, value * n AS value_x_n,
           mlflow_run_id, evaluated_at
    FROM fingerprint_eval
    WHERE value IS NOT NULL
    """, columns=[
    measure("Categorical accuracy", _WMEAN.format(m="accuracy"),
            "n-weighted accuracy over category and yes/no features with a reference label"),
    measure("Numeric within tolerance", _WMEAN.format(m="within_tolerance"),
            "n-weighted share of numeric estimates within the feature tolerance"),
    measure("Applicability agreement", _WMEAN.format(m="applicability_agreement"),
            "n-weighted share where applicable / not applicable / unknown matches the reference"),
    measure("Features with a reference", "COUNT(DISTINCT `feature_name`)",
            "Features with at least one reference label"),
])

DS_EVAL_FEATURE = dataset("ds_eval_feature", "Evaluation metric per feature", """
    -- Per-feature metric rows for the bar chart; tempo (BPM) is reported as its own row.
    SELECT model, feature_name,
           CASE WHEN metric = 'bpm_within_10' THEN 'Tempo (BPM, ±10) ≈'
                ELSE concat(feature_label, CASE WHEN is_approximate THEN ' ≈' ELSE '' END) END AS feature_display,
           feature_category, media_type, reference_source,
           CASE WHEN metric IN ('accuracy', 'within_tolerance', 'bpm_within_10') THEN 'Accuracy / within tolerance'
                WHEN metric = 'applicability_agreement' THEN 'Applicability agreement'
                ELSE 'Coverage (model returned a value)' END AS metric_group,
           metric, value, n, value * n AS value_x_n
    FROM fingerprint_eval
    WHERE metric IN ('accuracy', 'within_tolerance', 'bpm_within_10', 'applicability_agreement', 'coverage')
      AND value IS NOT NULL
    """, columns=[measure("Score", "TRY_DIVIDE(SUM(`value_x_n`), SUM(`n`))", "n-weighted metric value")])

DS_EVAL_SOURCES = dataset("ds_eval_sources", "Features by reference source", """
    -- Features per reference source (a feature can have labels from several sources).
    SELECT model, feature_name, 'Measured' AS reference_coverage FROM fingerprint_eval_coverage WHERE n_measured > 0
    UNION ALL
    SELECT model, feature_name, 'Human' FROM fingerprint_eval_coverage WHERE n_human > 0
    UNION ALL
    SELECT model, feature_name, 'Dataset' FROM fingerprint_eval_coverage WHERE n_dataset > 0
    UNION ALL
    SELECT model, feature_name, 'Not yet evaluated' FROM fingerprint_eval_coverage WHERE status = 'not_yet_evaluated'
    """)

DS_EVAL_COVERAGE = dataset("ds_eval_coverage", "Reference coverage per creative x feature", """
    -- Every creative x feature where the feature applies to the creative's media type, with the source of its
    -- reference label (or 'Not yet evaluated'). Media applicability is read from the model fingerprint, where
    -- the taxonomy forces not_applicable outside a feature's media types.
    WITH {meta},
    feature_media AS (
      SELECT feature_name, media_type
      FROM creative_fingerprint
      WHERE source = 'model'
      GROUP BY feature_name, media_type
      HAVING max(CASE WHEN applicability <> 'not_applicable' THEN 1 ELSE 0 END) = 1
    ),
    cells AS (
      SELECT m.creative_id, m.media_type, fm.feature_name
      FROM creative_manifest m JOIN feature_media fm ON fm.media_type = m.media_type
    )
    SELECT c.creative_id, c.media_type, c.feature_name,
           concat(coalesce(meta.feature_label, c.feature_name),
                  CASE WHEN approx.is_approximate THEN ' ≈' ELSE '' END) AS feature_display,
           CASE r.source WHEN 'measured' THEN 'Measured' WHEN 'human' THEN 'Human' WHEN 'dataset' THEN 'Dataset'
                ELSE 'Not yet evaluated' END AS reference_coverage
    FROM cells c
    LEFT JOIN creative_reference_labels r ON r.creative_id = c.creative_id AND r.feature_name = c.feature_name
    LEFT JOIN meta ON meta.feature_name = c.feature_name
    LEFT JOIN approx ON approx.feature_name = c.feature_name
    """, meta=META)

DS_EVAL_NUMERIC = dataset("ds_eval_numeric", "Numeric features: MAE and tolerance", """
    -- Numeric features: mean absolute error (in the feature's own unit) and share within tolerance.
    WITH units AS (
      SELECT feature_name, media_type, max(unit) AS unit FROM creative_fingerprint GROUP BY feature_name, media_type
    )
    SELECT e.model, e.feature_name, e.feature_label, e.media_type, e.reference_source, u.unit,
           max(CASE WHEN e.metric = 'mae' THEN e.value END) AS mae,
           max(CASE WHEN e.metric = 'within_tolerance' THEN e.value END) AS within_tolerance,
           max(CASE WHEN e.metric = 'bpm_within_10' THEN e.value END) AS tempo_within_10_bpm,
           max(CASE WHEN e.metric = 'applicability_agreement' THEN e.value END) AS applicability_agreement,
           max(CASE WHEN e.metric = 'mae' THEN e.n END) AS n_scored
    FROM fingerprint_eval e
    LEFT JOIN units u ON u.feature_name = e.feature_name AND u.media_type = e.media_type
    WHERE e.output_type NOT IN ('category', 'boolean')
    GROUP BY e.model, e.feature_name, e.feature_label, e.media_type, e.reference_source, u.unit
    HAVING max(CASE WHEN e.metric = 'mae' THEN e.value END) IS NOT NULL
    ORDER BY e.feature_label, e.media_type
    """)

DS_RUNS = dataset("ds_runs", "Fingerprint extraction runs (latest attempt)", """
    -- Latest extraction attempt per creative x model (fingerprint_runs keeps every attempt).
    WITH r AS (
      SELECT fr.*,
             row_number() OVER (PARTITION BY fr.creative_id, fr.model ORDER BY fr.started_at DESC) AS rn,
             count(*) OVER (PARTITION BY fr.creative_id, fr.model) AS attempts
      FROM fingerprint_runs fr
    )
    SELECT r.creative_id, r.model, coalesce(m.media_type, 'unknown') AS media_type, m.brand,
           r.status, CASE WHEN r.status = 'ok' THEN 1 ELSE 0 END AS is_ok,
           CASE WHEN r.status = 'ok' THEN 0 ELSE 1 END AS is_failed,
           r.error, r.latency_s, r.started_at,
           CASE WHEN m.media_type = 'image' THEN 'n/a (image)' ELSE coalesce(r.video_mode, 'unknown') END AS video_mode,
           r.attempts
    FROM r
    LEFT JOIN creative_manifest m ON m.creative_id = r.creative_id
    WHERE r.rn = 1
    ORDER BY is_failed DESC, r.latency_s DESC
    """, columns=[
    measure("Median latency (s)", "PERCENTILE(`latency_s`, 0.5)", "Median wall time per creative, incl. retries"),
    measure("p95 latency (s)", "PERCENTILE(`latency_s`, 0.95)", "95th percentile wall time per creative"),
])

# ---------------------------------------------------------------- page 3: Audience x Creative (SIMULATED)
DS_STORY = dataset("ds_story", "Spend story headline (SIMULATED)", """
    -- One row: how much simulated spend went to creatives with known weak patterns, like for like.
    SELECT total_spend, red_flag_spend, red_flag_spend_share, red_flag_creatives, creatives,
           cpa_red_flag, cpa_clean, cpa_ratio, excess_cost, comparable_spend_share, headline
    FROM campaign_story
    """)

DS_STORY_PATTERNS = dataset("ds_story_patterns", "Spend per weak pattern (SIMULATED)", """
    -- Spend and like-for-like CPA per weak creative pattern (a creative can carry several patterns).
    SELECT label, pattern, creatives, spend, spend_share, cpa_ratio_vs_clean, excess_cost
    FROM campaign_story_patterns
    ORDER BY excess_cost DESC
    """)

_LIFT = """
    -- {comment}
    WITH {meta},
    {planted},
    l AS (
      SELECT fl.*,
             row_number() OVER (PARTITION BY fl.kpi, fl.fingerprint_source ORDER BY abs(ln(fl.lift)) DESC) AS lift_rank
      FROM feature_lift fl
      WHERE fl.lift > 0
    )
    SELECT upper(l.kpi) AS kpi_label, l.kpi, l.fingerprint_source, l.model,
           l.feature_name, coalesce(meta.feature_label, l.feature_name) AS feature_label, l.feature_value,
           concat(coalesce(meta.feature_label, l.feature_name), ': ', l.feature_value) AS level,
           l.feature_category, l.lift, l.lift_pct, l.z_score, l.effect,
           CASE WHEN abs(l.z_score) >= 2 THEN 'strong' WHEN abs(l.z_score) >= 1 THEN 'moderate'
                ELSE 'weak' END AS evidence,
           l.kpi_value, l.baseline_value, l.n_creatives, l.impressions, l.spend, l.lift_rank,
           p.planted_multiplier, p.planted_description
    FROM l
    LEFT JOIN planted p ON p.kpi = l.kpi AND p.feature_name = l.feature_name AND p.feature_value = l.feature_value
    LEFT JOIN meta ON meta.feature_name = l.feature_name{where}
    ORDER BY l.kpi, l.fingerprint_source, l.lift_rank
    """

DS_LIFT_TOP = dataset(
    "ds_lift_top", "Top feature lifts per KPI (SIMULATED)", _LIFT, meta=META, planted=PLANTED,
    comment="The 12 feature levels with the largest |log lift| per KPI and fingerprint source.",
    where="\nWHERE l.lift_rank <= 12")

DS_LIFT = dataset(
    "ds_lift", "All feature lifts per KPI (SIMULATED)", _LIFT, meta=META, planted=PLANTED,
    comment="Every feature level per KPI and fingerprint source: lift vs the channel x placement baseline.",
    where="")

DS_AFFINITY = dataset("ds_affinity", "Audience x feature affinity (SIMULATED)", """
    -- Segment x feature level lift vs the segment's own channel x placement baseline. perf_index is in the
    -- good direction (> 1 = better; CPA inverted). The 14 levels with the strongest evidence per KPI are kept.
    WITH {meta},
    a AS (
      SELECT x.*, CASE WHEN x.kpi = 'cpa' THEN 1 / x.lift ELSE x.lift END AS perf_index
      FROM audience_feature_affinity x
      WHERE x.lift > 0
    ),
    top_levels AS (
      SELECT kpi, fingerprint_source, feature_name, feature_value,
             row_number() OVER (PARTITION BY kpi, fingerprint_source ORDER BY max(abs(z_score)) DESC) AS level_rank
      FROM a
      GROUP BY kpi, fingerprint_source, feature_name, feature_value
    )
    SELECT upper(a.kpi) AS kpi_label, a.kpi, a.fingerprint_source, a.segment_id,
           coalesce(a.segment_name, a.segment_id) AS segment_name,
           a.feature_name, a.feature_value,
           concat(coalesce(meta.feature_label, a.feature_name), ': ', a.feature_value) AS level,
           a.lift, a.lift_pct, a.perf_index, a.index_vs_all, a.z_score, a.effect,
           a.n_creatives, a.impressions, a.spend, t.level_rank
    FROM a
    JOIN top_levels t
      ON t.kpi = a.kpi AND t.fingerprint_source = a.fingerprint_source
     AND t.feature_name = a.feature_name AND t.feature_value = a.feature_value
    LEFT JOIN meta ON meta.feature_name = a.feature_name
    WHERE t.level_rank <= 14
    """, meta=META)

DS_RECOS = dataset("ds_recos", "Segment recommendations per creative (SIMULATED)", """
    -- Top 3 audience segments per creative and KPI, scored from the model fingerprint's levels.
    SELECT r.creative_id, m.brand, coalesce(m.title, m.file_name) AS title, m.media_type, m.format,
           upper(r.kpi) AS kpi_label, r.kpi, r.rank,
           coalesce(s.segment_name, r.segment_id) AS segment_name, r.segment_id,
           r.expected_index, r.expected_index - 1 AS expected_lift_pct, r.score, r.n_levels, r.top_drivers,
           r.fingerprint_source, r.model
    FROM creative_segment_recommendations r
    LEFT JOIN audience_segments s ON s.segment_id = r.segment_id
    LEFT JOIN creative_manifest m ON m.creative_id = r.creative_id
    ORDER BY r.creative_id, r.kpi, r.rank
    """)

DS_AGREEMENT = dataset("ds_agreement", "Model vs reference lift agreement (SIMULATED)", """
    -- The same lift computed from the model fingerprint and from the simulation reference, per level.
    -- reference_basis: is the reference for the feature independent (measured / human / dataset labels) or the
    -- same model run (judgment features until human labels exist, where agreement is expected)?
    WITH {meta},
    {planted},
    basis AS (
      SELECT feature_name, avg(CASE WHEN reference_source <> 'model' THEN 1.0 ELSE 0.0 END) AS independent_share
      FROM creative_simulation_reference
      GROUP BY feature_name
    ),
    g AS (SELECT * FROM feature_lift WHERE fingerprint_source = 'reference' AND lift > 0),
    mo AS (SELECT * FROM feature_lift WHERE fingerprint_source = 'model' AND lift > 0)
    SELECT upper(g.kpi) AS kpi_label, g.kpi, g.feature_name, g.feature_value,
           concat(coalesce(meta.feature_label, g.feature_name), ': ', g.feature_value) AS level,
           g.lift AS lift_reference, mo.lift AS lift_model,
           ln(g.lift) AS log_lift_reference, ln(mo.lift) AS log_lift_model,
           CASE WHEN (g.lift > 1) = (mo.lift > 1) THEN 1 ELSE 0 END AS same_direction,
           CASE WHEN coalesce(b.independent_share, 0) >= 0.5
                THEN 'Independent reference (measured / human / dataset)'
                ELSE 'Reference = same model run (agreement expected)' END AS reference_basis,
           b.independent_share, g.n_creatives AS n_creatives_reference, mo.n_creatives AS n_creatives_model,
           p.planted_multiplier,
           CASE WHEN p.planted_multiplier IS NOT NULL THEN 1 ELSE 0 END AS is_planted,
           CASE WHEN p.planted_multiplier IS NOT NULL AND (mo.lift > 1) = (p.planted_multiplier > 1)
                THEN 1 ELSE 0 END AS planted_recovered_model
    FROM g
    JOIN mo ON mo.kpi = g.kpi AND mo.feature_name = g.feature_name AND mo.feature_value = g.feature_value
    LEFT JOIN basis b ON b.feature_name = g.feature_name
    LEFT JOIN planted p ON p.kpi = g.kpi AND p.feature_name = g.feature_name AND p.feature_value = g.feature_value
    LEFT JOIN meta ON meta.feature_name = g.feature_name
    """, columns=[
    measure("Same-direction share", "AVG(`same_direction`)",
            "Share of levels where model and reference lifts point the same way"),
    measure("Lift correlation", "CORR(`log_lift_reference`, `log_lift_model`)",
            "Pearson correlation of log lifts, model vs reference"),
    measure("Planted effects recovered", "TRY_DIVIDE(SUM(`planted_recovered_model`), SUM(`is_planted`))",
            "Broad planted effects whose direction the model-fingerprint lift recovers"),
], meta=META, planted=PLANTED)


# =============================================================================================
# Widget helpers
# =============================================================================================
def pos(x: int, y: int, w: int, h: int) -> dict:
    return {"x": x, "y": y, "width": w, "height": h}


def frame(title: str, description: str | None = None) -> dict:
    f = {"showTitle": True, "title": title}
    if description:
        f.update(showDescription=True, description=description)
    return f


def text(name: str, md: str, x: int, y: int, w: int, h: int) -> dict:
    """Markdown text widget; each source line becomes one ``lines`` entry ending in a newline."""
    lines = [ln + "\n" for ln in textwrap.dedent(md).strip("\n").split("\n")]
    return {"widget": {"name": name, "multilineTextboxSpec": {"lines": lines}}, "position": pos(x, y, w, h)}


def field(name: str, expression: str | None = None) -> dict:
    return {"name": name, "expression": expression or f"`{name}`"}


def agg(fn: str, col: str) -> dict:
    """agg('sum', 'spend') -> {name: sum(spend), expression: SUM(`spend`)}."""
    fn = fn.lower()
    if fn == "countdistinct":
        return field(f"countdistinct({col})", f"COUNT(DISTINCT `{col}`)")
    if col == "*":
        return field("count(*)", "COUNT(`*`)")
    return field(f"{fn}({col})", f"{fn.upper()}(`{col}`)")


def mfield(display: str) -> dict:
    return field(f"measure({display})", f"MEASURE(`{display}`)")


def _query(ds: str, fields: list[dict], disaggregated: bool) -> list[dict]:
    return [{"name": "main_query", "query": {"datasetName": ds, "fields": fields, "disaggregated": disaggregated}}]


def counter(name: str, ds: str, value: dict, title: str, x: int, y: int, w: int, h: int, *,
            fmt: dict | None = None, template: str | None = None, description: str | None = None,
            disaggregated: bool = False) -> dict:
    enc = {"fieldName": value["name"], "displayName": title}
    if fmt:
        enc["format"] = fmt
    if template:
        enc["formatTemplate"] = template
    spec = {"version": 2, "widgetType": "counter", "encodings": {"value": enc}, "frame": frame(title, description)}
    return {"widget": {"name": name, "queries": _query(ds, [value], disaggregated), "spec": spec},
            "position": pos(x, y, w, h)}


def cat(fieldname: str, display: str, sort: dict | None = None, hide_title: bool = False) -> dict:
    scale = {"type": "categorical"}
    if sort:
        scale["sort"] = sort
    e = {"fieldName": fieldname, "scale": scale, "displayName": display}
    if hide_title:
        e["axis"] = {"hideTitle": True}
    return e


def quant(fieldname: str, display: str, fmt: dict | None = None) -> dict:
    e = {"fieldName": fieldname, "scale": {"type": "quantitative"}, "displayName": display}
    if fmt:
        e["format"] = fmt
    return e


def color(fieldname: str, display: str, mappings: list[dict] | None = None) -> dict:
    scale = {"type": "categorical"}
    if mappings:
        scale["mappings"] = mappings
    return {"fieldName": fieldname, "scale": scale, "displayName": display}


def chart(name: str, kind: str, ds: str, fields: list[dict], encodings: dict, title: str,
          x: int, y: int, w: int, h: int, *, version: int = 3, description: str | None = None,
          disaggregated: bool = False, mark: dict | None = None, annotations: list | None = None) -> dict:
    spec = {"version": version, "widgetType": kind, "encodings": encodings, "frame": frame(title, description)}
    if mark:
        spec["mark"] = mark
    if annotations:
        spec["annotations"] = annotations
    return {"widget": {"name": name, "queries": _query(ds, fields, disaggregated), "spec": spec},
            "position": pos(x, y, w, h)}


def column(fieldname: str, display: str, fmt: dict | None = None, link_to: str | None = None) -> dict:
    """Table column; ``link_to`` = another column holding the URL (rendered as a link on this column)."""
    c = {"fieldName": fieldname, "displayName": display}
    if fmt:
        c["format"] = fmt
    if link_to:
        c.update(displayAs="link", linkUrlTemplate="{{ " + link_to + " }}", linkTextTemplate="{{ @ }}",
                 linkTitleTemplate="Open the source page", linkOpenInNewTab=True)
    return c


def table(name: str, ds: str, columns: list[dict], title: str, x: int, y: int, w: int, h: int, *,
          description: str | None = None, items_per_page: int = 25, extra_fields: tuple[str, ...] = ()) -> dict:
    fields = [field(c["fieldName"]) for c in columns] + [field(f) for f in extra_fields]
    spec = {"version": 2, "widgetType": "table", "encodings": {"columns": columns},
            "frame": frame(title, description), "itemsPerPage": items_per_page, "condensed": True,
            "withRowNumber": False}
    return {"widget": {"name": name, "queries": _query(ds, fields, True), "spec": spec}, "position": pos(x, y, w, h)}


def filt(name: str, kind: str, title: str, bindings: list[tuple[str, str]], x: int, y: int, w: int, h: int, *,
         default: str | None = None, match_mode: str | None = None) -> dict:
    """Field-based page filter: filters only the listed (dataset, column) pairs."""
    queries, enc_fields = [], []
    for ds, col in bindings:
        qn = f"{name}__{ds}"
        queries.append({"name": qn, "query": {"datasetName": ds, "fields": [field(col)], "disaggregated": False}})
        enc_fields.append({"fieldName": col, "displayName": title, "queryName": qn})
    spec = {"version": 2, "widgetType": kind, "encodings": {"fields": enc_fields}, "frame": frame(title)}
    if default is not None:
        spec["selection"] = {"defaultSelection": {"values": {"dataType": "STRING", "values": [{"value": default}]}}}
    if match_mode:
        spec.update(matchMode=match_mode, isCaseSensitive=False)
    return {"widget": {"name": name, "queries": queries, "spec": spec}, "position": pos(x, y, w, h)}


SORT_BY_X_DESC = {"by": "x-reversed"}  # horizontal bars: largest first


def page(name: str, display: str, layout: list[dict]) -> dict:
    return {"name": name, "displayName": display, "pageType": "PAGE_TYPE_CANVAS", "layoutVersion": "GRID_V1",
            "layout": layout}


# =============================================================================================
# Page 1: Creative Fingerprint
# =============================================================================================
def page_fingerprint() -> dict:
    L = [text("p1_header", """
        ## Creative Fingerprint
        Real, openly licensed ad creatives (images and short videos with audio) stored in a Unity Catalog volume and fingerprinted by a multimodal model through Unity Gateway into **18 features**. A feature that does not exist for a creative is *not applicable* (never zero, never a guess); a value the model could not determine is *unknown*. **≈ marks approximate features**: timestamps, shares of runtime, words per minute and tempo are model estimates, not measurements.
        """, 0, 0, 12, 3)]
    L += [
        filt("p1_filter_model", "filter-multi-select", "Model",
             [(DS_CREATIVES, "model"), (DS_FEATURE_DIST, "model"), (DS_FEATURE_STATUS, "model")], 0, 3, 3, 2),
        filt("p1_filter_media", "filter-multi-select", "Media type",
             [(DS_CREATIVES, "media_type"), (DS_FEATURE_DIST, "media_type"), (DS_FEATURE_STATUS, "media_type"),
              (DS_BANDS, "media_type")], 3, 3, 3, 2),
        filt("p1_filter_feature", "filter-single-select", "Feature",
             [(DS_FEATURE_DIST, "feature_label"), (DS_BANDS, "feature_label")], 6, 3, 3, 2,
             default="Scene Cut Velocity"),
        filt("p1_filter_creative", "filter-text-entry", "Creative ID",
             [(DS_CREATIVES, "creative_id")], 9, 3, 3, 2, match_mode="contains"),
    ]
    y = 5
    L += [
        counter("p1_kpi_creatives", DS_CREATIVES, agg("countdistinct", "creative_id"), "Creatives", 0, y, 2, 3,
                description="In the Unity Catalog volume"),
        counter("p1_kpi_videos", DS_CREATIVES, agg("countdistinct", "video_id"), "Videos", 2, y, 2, 3,
                description="Short videos with audio"),
        counter("p1_kpi_images", DS_CREATIVES, agg("countdistinct", "image_id"), "Images", 4, y, 2, 3,
                description="Posters, banners, feed and story ads"),
        counter("p1_kpi_fingerprinted", DS_CREATIVES, agg("countdistinct", "fingerprinted_id"), "Fingerprinted",
                6, y, 2, 3, description="Creatives with model fingerprint rows"),
        counter("p1_kpi_confidence", DS_CREATIVES, agg("avg", "avg_confidence"), "Avg model confidence",
                8, y, 2, 3, fmt=PCT, description="Self-reported, applicable features"),
        counter("p1_kpi_unknown", DS_CREATIVES, mfield("Unknown share"), "Unknown share", 10, y, 2, 3,
                fmt=PCT, description="Applicable features with no usable value"),
    ]
    y = 8
    for i, (col, label) in enumerate([("collection", "collection"), ("license", "license"), ("format", "format")]):
        L.append(chart(f"p1_by_{col}", "bar", DS_CREATIVES,
                       [field(col), field("media_type"), agg("countdistinct", "creative_id")],
                       {"x": quant("countdistinct(creative_id)", "Creatives"),
                        "y": cat(col, label.capitalize(), SORT_BY_X_DESC, hide_title=True),
                        "color": color("media_type", "Media type", MEDIA_COLORS),
                        "label": {"show": True}},
                       f"Creatives by {label}", i * 4, y, 4, 6))
    y = 14
    L.append(text("p1_sec_features", """
        ### Feature distribution
        Pick a feature in the **Feature** filter. Levels are the taxonomy categories, yes / no, or business bands for numeric features (thresholds on the right). *Unknown* = the feature applies but the model returned no usable value.
        """, 0, y, 12, 2))
    y = 16
    L += [
        chart("p1_feature_levels", "bar", DS_FEATURE_DIST,
              [field("feature_value"), field("media_type"), agg("countdistinct", "creative_id")],
              {"x": quant("countdistinct(creative_id)", "Creatives"),
               "y": cat("feature_value", "Level", SORT_BY_X_DESC, hide_title=True),
               "color": color("media_type", "Media type", MEDIA_COLORS),
               "label": {"show": True}},
              "Level distribution of the selected feature (model)", 0, y, 5, 7,
              description="Creatives where the feature applies"),
        chart("p1_feature_spread", "box", DS_FEATURE_DIST,
              [field("media_type"), field("numeric_value")],
              {"x": {"fieldName": "media_type", "displayName": "Media type"},
               "y": {"fieldName": "numeric_value", "displayName": "Value (feature unit)",
                     "scale": {"type": "quantitative"}}},
              "Value spread (numeric features)", 5, y, 4, 7, version=1, disaggregated=True,
              description="Raw model estimates in the feature's own unit"),
        table("p1_bands", DS_BANDS,
              [column("media_type", "Media"), column("band", "Band"), column("band_range", "Range"),
               column("unit", "Unit")],
              "Band thresholds", 9, y, 3, 7, description="Numeric features only"),
    ]
    y = 23
    L.append(text("p1_sec_status", "### Applicability, unknowns and confidence across all 18 features", 0, y, 12, 1))
    y = 24
    L += [
        chart("p1_applicability", "bar", DS_FEATURE_STATUS,
              [field("feature_display"), field("status_label"), agg("count", "creative_id")],
              {"x": quant("count(creative_id)", "Creative x feature rows"),
               "y": cat("feature_display", "Feature", hide_title=True),
               "color": color("status_label", "Status", STATUS_COLORS)},
              "Applicable / not applicable / unknown per feature", 0, y, 6, 9, mark={"layout": "stack-100"},
              description="Not applicable is forced by media type (audio on an image) or stated by the model (no speech)"),
        chart("p1_confidence", "bar", DS_FEATURE_STATUS,
              [field("feature_display"), field("media_type"), agg("avg", "confidence")],
              {"x": quant("avg(confidence)", "Avg confidence", PCT),
               "y": cat("feature_display", "Feature", hide_title=True),
               "color": color("media_type", "Media type", MEDIA_COLORS)},
              "Model confidence per feature", 6, y, 6, 9, mark={"layout": "group"},
              description="Self-reported probability that the value is correct (applicable values). ≈ = approximate"),
    ]
    y = 33
    L.append(text("p1_sec_browser", """
        ### Creative browser
        One row per creative. Click a title to open its open-licensed source page; narrow down with **Creative ID**. A blank level means not applicable (e.g. pacing on an image).
        """, 0, y, 12, 2))
    y = 35
    L.append(table("p1_browser", DS_CREATIVES, [
        column("creative_id", "Creative"), column("brand", "Brand"),
        column("title", "Title", link_to="source_url"), column("collection", "Collection"),
        column("media_type", "Media"), column("format", "Format"), column("duration_s", "Duration (s)", NUM1),
        column("hook_style", "Hook"), column("message_appeal", "Message appeal"), column("cta_mechanism", "CTA"),
        column("talent_presence", "Talent"), column("color_tone", "Color tone"), column("pacing", "Pacing"),
        column("brand_timing", "First brand mention"), column("audio", "Audio"),
        column("avg_confidence", "Avg confidence", PCT), column("n_unknown", "Unknown features"),
        column("license", "License"), column("credit", "Credit"), column("model", "Model"),
    ], "Creatives and their fingerprint (model)", 0, y, 12, 10, extra_fields=("source_url",)))
    return page("creative_fingerprint", "Creative Fingerprint", L)


# =============================================================================================
# Page 2: Evaluation
# =============================================================================================
def page_evaluation() -> dict:
    L = [text("p2_header", """
        ## Evaluation: how good is the fingerprint?
        Real creatives have no answer key, so the model is compared with **reference labels** that record their source: **measured** with tools (ffmpeg scene detection, pixel statistics, audio analysis, speech-to-text), **human** labels (MLflow labeling session) and **dataset** annotations shipped with an open dataset. Features without a reference are *not yet evaluated*, never scored. Every evaluation run is logged to MLflow.
        """, 0, 0, 12, 3)]
    L += [
        filt("p2_filter_model", "filter-multi-select", "Model",
             [(DS_EVAL, "model"), (DS_EVAL_FEATURE, "model"), (DS_EVAL_SOURCES, "model"),
              (DS_EVAL_NUMERIC, "model"), (DS_RUNS, "model")], 0, 3, 3, 2),
        filt("p2_filter_source", "filter-multi-select", "Reference source",
             [(DS_EVAL, "reference_source"), (DS_EVAL_FEATURE, "reference_source"),
              (DS_EVAL_NUMERIC, "reference_source")], 3, 3, 3, 2),
        filt("p2_filter_media", "filter-multi-select", "Media type",
             [(DS_EVAL, "media_type"), (DS_EVAL_FEATURE, "media_type"), (DS_EVAL_COVERAGE, "media_type"),
              (DS_EVAL_NUMERIC, "media_type"), (DS_RUNS, "media_type")], 6, 3, 3, 2),
        filt("p2_filter_metric", "filter-single-select", "Metric (per-feature chart)",
             [(DS_EVAL_FEATURE, "metric_group")], 9, 3, 3, 2, default="Accuracy / within tolerance"),
    ]
    y = 5
    L += [
        counter("p2_kpi_accuracy", DS_EVAL, mfield("Categorical accuracy"), "Categorical accuracy", 0, y, 3, 3,
                fmt=PCT, description="Category and yes / no features, n-weighted"),
        counter("p2_kpi_tolerance", DS_EVAL, mfield("Numeric within tolerance"), "Numeric within tolerance",
                3, y, 3, 3, fmt=PCT,
                description="±1.5 s timestamps · ±15 pts shares · ±0.2 scores · ±25 wpm · ±0.25 energy"),
        counter("p2_kpi_applicability", DS_EVAL, mfield("Applicability agreement"), "Applicability agreement",
                6, y, 3, 3, fmt=PCT, description="Not applicable where the reference says so (e.g. no speech)"),
        counter("p2_kpi_features", DS_EVAL, mfield("Features with a reference"), "Features evaluated",
                9, y, 3, 3, fmt=PLAIN0, template="{{ @formatted }} of 18",
                description="The rest are not yet evaluated"),
    ]
    y = 8
    L += [
        chart("p2_by_feature", "bar", DS_EVAL_FEATURE,
              [field("feature_display"), field("reference_source"), mfield("Score")],
              {"x": quant("measure(Score)", "Score", PCT),
               "y": cat("feature_display", "Feature", SORT_BY_X_DESC, hide_title=True),
               "color": color("reference_source", "Reference source", SOURCE_COLORS),
               "label": {"show": True}},
              "Per-feature metric by reference source", 0, y, 6, 9, mark={"layout": "group"},
              description="Metric from the filter above: accuracy (categories) or within tolerance (numbers). ≈ = approximate"),
        chart("p2_coverage", "bar", DS_EVAL_COVERAGE,
              [field("feature_display"), field("reference_coverage"), agg("count", "creative_id")],
              {"x": quant("count(creative_id)", "Applicable creatives"),
               "y": cat("feature_display", "Feature", hide_title=True),
               "color": color("reference_coverage", "Reference", COVERAGE_COLORS)},
              "Reference coverage per feature", 6, y, 6, 9, mark={"layout": "stack-100"},
              description="Share of applicable creatives with a measured / human / dataset label"),
    ]
    y = 17
    L += [
        chart("p2_sources", "bar", DS_EVAL_SOURCES,
              [field("reference_coverage"), agg("countdistinct", "feature_name")],
              {"x": cat("reference_coverage", "Reference",
                        {"by": "custom-order", "orderedValues": ["Measured", "Human", "Dataset", "Not yet evaluated"]},
                        hide_title=True),
               "y": quant("countdistinct(feature_name)", "Features"),
               "color": color("reference_coverage", "Reference", COVERAGE_COLORS),
               "label": {"show": True}},
              "Features by reference source", 0, y, 4, 6, description="Of the 18 taxonomy features"),
        table("p2_numeric", DS_EVAL_NUMERIC, [
            column("feature_label", "Feature"), column("media_type", "Media"),
            column("reference_source", "Reference"), column("unit", "Unit"), column("mae", "MAE", NUM2),
            column("within_tolerance", "Within tolerance", PCT),
            column("tempo_within_10_bpm", "Tempo within ±10 BPM", PCT),
            column("applicability_agreement", "Applicability agreement", PCT), column("n_scored", "Scored"),
        ], "Numeric features: mean absolute error", 4, y, 8, 6,
            description="MAE in the feature's own unit (seconds per shot, words per minute, energy 0-1, % of runtime)"),
    ]
    y = 23
    L.append(text("p2_sec_runs", "### Model runs: Unity Gateway extraction, latest attempt per creative", 0, y, 12, 1))
    y = 24
    L += [
        counter("p2_kpi_ok", DS_RUNS, agg("sum", "is_ok"), "Runs OK", 0, y, 3, 3,
                description="18 feature rows written per creative"),
        counter("p2_kpi_failed", DS_RUNS, agg("sum", "is_failed"), "Runs failed", 3, y, 3, 3,
                description="No feature rows are written for a failed creative"),
        counter("p2_kpi_p50", DS_RUNS, mfield("Median latency (s)"), "Median latency", 6, y, 3, 3,
                fmt=PLAIN1, template="{{ @formatted }} s", description="Per creative, incl. retries"),
        counter("p2_kpi_p95", DS_RUNS, mfield("p95 latency (s)"), "p95 latency", 9, y, 3, 3,
                fmt=PLAIN1, template="{{ @formatted }} s"),
    ]
    y = 27
    L += [
        chart("p2_latency", "histogram", DS_RUNS,
              [field("bin(latency_s, binWidth=5)", "BIN_FLOOR(`latency_s`, 5)"), field("media_type"),
               agg("count", "*")],
              {"x": quant("bin(latency_s, binWidth=5)", "Latency (s)"),
               "y": quant("count(*)", "Creatives"),
               "color": color("media_type", "Media type", MEDIA_COLORS)},
              "Extraction latency", 0, y, 5, 7, description="5-second bins"),
        table("p2_runs", DS_RUNS, [
            column("creative_id", "Creative"), column("media_type", "Media"), column("status", "Status"),
            column("latency_s", "Latency (s)", NUM1), column("attempts", "Attempts"),
            column("video_mode", "Video mode"), column("started_at", "Started"), column("error", "Error"),
            column("model", "Model"),
        ], "Extraction runs (failures first)", 5, y, 7, 7),
    ]
    return page("evaluation", "Evaluation", L)


# =============================================================================================
# Page 3: Audience × Creative insights (SIMULATED)
# =============================================================================================
def page_insights() -> dict:
    L = [text("p3_header", """
        ## Audience × Creative insights: SIMULATED performance
        **The creatives and their fingerprints are real; campaign delivery, audiences and spend are SIMULATED** from documented planted effects (`synthetic_truth_effects`). Lifts are KPI ratios vs the channel × placement baseline (1.25 = +25%; for CPA lower is better); they are associations in simulated data, not causal real-world findings. CTR = clicks / impressions · VCR = completes / starts · CVR = conversions / clicks · CPA = spend / conversions · ROAS = revenue / spend · CTV is excluded from click KPIs.
        """, 0, 0, 12, 3)]
    L += [
        filt("p3_filter_kpi", "filter-single-select", "KPI",
             [(DS_LIFT_TOP, "kpi_label"), (DS_LIFT, "kpi_label"), (DS_AFFINITY, "kpi_label"),
              (DS_RECOS, "kpi_label"), (DS_AGREEMENT, "kpi_label")], 0, 3, 3, 2, default="CTR"),
        filt("p3_filter_segment", "filter-multi-select", "Audience segment",
             [(DS_AFFINITY, "segment_name"), (DS_RECOS, "segment_name")], 3, 3, 3, 2),
        filt("p3_filter_source", "filter-single-select", "Fingerprint source",
             [(DS_LIFT_TOP, "fingerprint_source"), (DS_LIFT, "fingerprint_source"),
              (DS_AFFINITY, "fingerprint_source")], 6, 3, 3, 2, default="model"),
        filt("p3_filter_creative", "filter-multi-select", "Creative (recommendations)",
             [(DS_RECOS, "creative_id")], 9, 3, 3, 2),
    ]
    y = 5
    L.append(text("p3_sec_story", """
        ### Spend story (SIMULATED): what weak creative patterns cost
        Weak patterns: no clear opening hook, brand appears late (5 s+), no call to action, cluttered layout. Flagged creatives are compared like for like with clean creatives in the same channel × placement × product category.
        """, 0, y, 12, 2))
    y = 7
    L += [
        counter("p3_kpi_weak_spend", DS_STORY, field("red_flag_spend"), "Spend on weak patterns", 0, y, 3, 3,
                fmt=USD, disaggregated=True, description="SIMULATED spend"),
        counter("p3_kpi_weak_share", DS_STORY, field("red_flag_spend_share"), "Share of total spend", 3, y, 3, 3,
                fmt=PCT, disaggregated=True, description="SIMULATED"),
        counter("p3_kpi_cpa_ratio", DS_STORY, field("cpa_ratio"), "CPA: weak vs clean creatives", 6, y, 3, 3,
                fmt=PLAIN2, template="{{ @formatted }}×", disaggregated=True,
                description="Like for like, click channels (SIMULATED)"),
        counter("p3_kpi_excess", DS_STORY, field("excess_cost"), "Excess cost", 9, y, 3, 3, fmt=USD,
                disaggregated=True, description="Spend above the clean-creative unit cost (SIMULATED)"),
    ]
    y = 10
    L += [
        table("p3_patterns", DS_STORY_PATTERNS, [
            column("label", "Weak pattern"), column("pattern", "Feature level"), column("creatives", "Creatives"),
            column("spend", "Spend", USD), column("spend_share", "Share of spend", PCT),
            column("cpa_ratio_vs_clean", "CPA vs clean (×)", NUM2), column("excess_cost", "Excess cost", USD),
        ], "Per weak pattern (SIMULATED)", 0, y, 7, 6,
            description="Patterns overlap (a creative can carry several), so shares do not add up"),
        chart("p3_excess_by_pattern", "bar", DS_STORY_PATTERNS,
              [field("label"), agg("sum", "excess_cost")],
              {"x": quant("sum(excess_cost)", "Excess cost", USD),
               "y": cat("label", "Weak pattern", SORT_BY_X_DESC, hide_title=True),
               "label": {"show": True}},
              "Excess cost by weak pattern (SIMULATED)", 7, y, 5, 6, mark={"colors": [BAD]}),
    ]
    y = 16
    L.append(text("p3_sec_lift", """
        ### What works: feature lifts per KPI (SIMULATED)
        Lift = KPI of creatives with a feature level vs the channel × placement baseline, volume weighted. **Fingerprint source** switches between the model's fingerprint (default) and the simulation reference.
        """, 0, y, 12, 2))
    y = 18
    L += [
        chart("p3_top_lifts", "bar", DS_LIFT_TOP,
              [field("level"), field("effect"), agg("avg", "lift_pct")],
              {"x": quant("avg(lift_pct)", "Lift vs baseline", PCT),
               "y": cat("level", "Feature level", SORT_BY_X_DESC, hide_title=True),
               "color": color("effect", "Effect", EFFECT_COLORS),
               "label": {"show": True}},
              "Top 12 feature lifts for the selected KPI (SIMULATED)", 0, y, 7, 8,
              description="Largest |lift| first. For CPA a negative lift helps (lower cost)"),
        table("p3_lift_table", DS_LIFT, [
            column("level", "Feature level"), column("effect", "Effect"), column("lift_pct", "Lift", PCT),
            column("z_score", "z", NUM1), column("evidence", "Evidence"), column("n_creatives", "Creatives"),
            column("spend", "Spend", USD), column("planted_multiplier", "Planted ×", NUM2),
        ], "All levels (SIMULATED)", 7, y, 5, 8,
            description="Planted × = broad effect built into the simulation (shown for transparency)"),
    ]
    y = 26
    L.append(text("p3_sec_affinity", """
        ### For whom: audience × feature affinity (SIMULATED)
        Performance index of each feature level within each segment vs that segment's own channel × placement baseline (> 1 = better; CPA is inverted so > 1 always means better). The 14 levels with the strongest evidence for the KPI are shown.
        """, 0, y, 12, 2))
    y = 28
    L.append(chart("p3_heatmap", "heatmap", DS_AFFINITY,
                   [field("segment_name"), field("level"), agg("avg", "perf_index")],
                   {"x": cat("segment_name", "Audience segment", hide_title=True),
                    "y": cat("level", "Feature level", hide_title=True),
                    "color": {"fieldName": "avg(perf_index)", "displayName": "Performance index",
                              "scale": {"type": "quantitative",
                                        "colorRamp": {"mode": "custom-sequential",
                                                      "colors": {"start": BAD, "end": GOOD}}},
                              "format": NUM2},
                    "label": {"show": True}},
                   "Audience × feature affinity for the selected KPI (SIMULATED)", 0, y, 12, 10))
    y = 38
    L.append(text("p3_sec_recos", """
        ### Which segments for which creative (SIMULATED)
        Top 3 segments per creative for CTR, CVR and VCR, scored from the creative's fingerprint levels with the affinity model; a new creative only needs its fingerprint. Expected lift = KPI vs the same creative in the other audiences.
        """, 0, y, 12, 2))
    y = 40
    L.append(table("p3_recos", DS_RECOS, [
        column("creative_id", "Creative"), column("brand", "Brand"), column("title", "Title"),
        column("media_type", "Media"), column("kpi_label", "KPI"), column("rank", "Rank"),
        column("segment_name", "Recommended segment"), column("expected_lift_pct", "Expected lift", PCT),
        column("top_drivers", "Top drivers"), column("n_levels", "Levels used"),
    ], "Recommended audience segments per creative (SIMULATED)", 0, y, 12, 8, items_per_page=30))
    y = 48
    L.append(text("p3_sec_agree", """
        ### Does the model's fingerprint tell the same story as the reference? (SIMULATED)
        Each point is a feature level: lift from the simulation reference (x) vs from the model's fingerprint (y), on the same simulated performance. Grey points are features whose reference is the same model run (judgment features until human labels exist): agreement there is expected and is not evidence of accuracy.
        """, 0, y, 12, 2))
    y = 50
    ones = [{"type": "horizontal-line", "encodings": {"y": {"dataValue": "1", "dataType": "DOUBLE"},
                                                     "color": {"value": GREY}}},
            {"type": "vertical-line", "encodings": {"x": {"dataValue": "1", "dataType": "DOUBLE"},
                                                   "color": {"value": GREY}}}]
    L += [
        chart("p3_agreement", "scatter", DS_AGREEMENT,
              [field("lift_reference"), field("lift_model"), field("reference_basis"), field("level")],
              {"x": quant("lift_reference", "Lift from the simulation reference", NUM2),
               "y": quant("lift_model", "Lift from the model fingerprint", NUM2),
               "color": color("reference_basis", "Reference basis", BASIS_COLORS),
               "extra": [{"fieldName": "level", "displayName": "Feature level"}]},
              "Model vs reference lift for the selected KPI (SIMULATED)", 0, y, 8, 9,
              disaggregated=True, annotations=ones),
        counter("p3_kpi_same_dir", DS_AGREEMENT, mfield("Same-direction share"), "Same direction", 8, y, 4, 3,
                fmt=PCT, description="Levels where both lifts agree on helps / hurts"),
        counter("p3_kpi_corr", DS_AGREEMENT, mfield("Lift correlation"), "Lift correlation", 8, y + 3, 4, 3,
                fmt=PLAIN2, description="Pearson r on log lift, model vs reference"),
        counter("p3_kpi_planted", DS_AGREEMENT, mfield("Planted effects recovered"), "Planted effects recovered",
                8, y + 6, 4, 3, fmt=PCT, description="Broad planted effects whose direction the model recovers"),
    ]
    return page("audience_insights", "Audience × Creative (SIMULATED)", L)


# =============================================================================================
# Build + static checks
# =============================================================================================
def build(genie_space_id: str | None = None) -> dict:
    ui = {"theme": THEME}
    if genie_space_id:
        ui["genieSpace"] = {"isEnabled": True, "overrideId": genie_space_id, "enablementMode": "ENABLED"}
    return {"datasets": DATASETS, "pages": [page_fingerprint(), page_evaluation(), page_insights()],
            "uiSettings": ui}


def check(dash: dict) -> None:
    """Unique names, valid widget names, encodings bound to query fields, every dataset used, rows within 12."""
    import re

    names = [d["name"] for d in dash["datasets"]]
    assert len(names) == len(set(names)), "duplicate dataset names"
    measures = {d["name"]: {c["displayName"] for c in d.get("columns", [])} for d in dash["datasets"]}
    used = set()
    for p in dash["pages"]:
        wnames = [item["widget"]["name"] for item in p["layout"]]
        assert len(wnames) == len(set(wnames)), f"duplicate widget names on {p['name']}"
        for item in p["layout"]:
            w, at = item["widget"], item["position"]
            assert re.fullmatch(r"[A-Za-z0-9_-]{1,60}", w["name"]), w["name"]
            assert at["x"] + at["width"] <= 12, f"{w['name']} overflows the 12-column grid"
            for q in w.get("queries", []):
                ds = q["query"]["datasetName"]
                assert ds in names, f"{w['name']}: unknown dataset {ds}"
                used.add(ds)
                for f in q["query"]["fields"]:
                    for m in re.findall(r"MEASURE\(`([^`]+)`\)", f["expression"]):
                        assert m in measures[ds], f"{w['name']}: measure {m!r} not defined on {ds}"
            spec = w.get("spec")
            if not spec or spec["widgetType"].startswith("filter"):
                continue
            qfields = {f["name"] for q in w["queries"] for f in q["query"]["fields"]}
            enc = spec["encodings"]
            refs = [c["fieldName"] for c in enc.get("columns", [])]
            for k, v in enc.items():
                if isinstance(v, dict) and "fieldName" in v:
                    refs.append(v["fieldName"])
                if k == "extra":
                    refs += [e["fieldName"] for e in v]
            missing = set(refs) - qfields
            assert not missing, f"{w['name']}: encodings reference {missing} not in query fields"
    assert not set(names) - used, f"unused datasets: {set(names) - used}"


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--genie-space-id", help="link the Genie space (adds the 'Ask Genie' button)")
    ap.add_argument("--out", default=OUT)
    args = ap.parse_args()
    dash = build(args.genie_space_id)
    check(dash)
    with open(args.out, "w", encoding="utf-8") as fh:
        json.dump(dash, fh, indent=2, ensure_ascii=False)
        fh.write("\n")
    n_w = sum(len(p["layout"]) for p in dash["pages"])
    print(f"wrote {os.path.relpath(args.out)}: {len(dash['datasets'])} datasets, {len(dash['pages'])} pages, "
          f"{n_w} widgets")


if __name__ == "__main__":
    main()

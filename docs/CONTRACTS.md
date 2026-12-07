# Data contracts

Shared shapes between modules. The feature taxonomy itself lives in
`src/creative_intel/taxonomy.py` and is the single source of truth for feature
names, allowed category values, units, ranges and applicability.

Creatives are **real, openly licensed** images and short videos (public domain, CC0, CC BY),
with attribution in `assets/ATTRIBUTION.md`. Campaign performance, audiences and spend are
**synthetic**: simulated from planted effects on the reference labels, so the pipeline's ability to
recover them can be shown.

### Reference labels (how the fingerprint is evaluated)

Real assets have no answer key, so each reference label records where it came from:

| `source` | Features | When |
|---|---|---|
| `measured` | scene cut velocity (ffmpeg scene detection), dominant color tone (pixel statistics), acoustic energy + tempo (audio analysis), speech rate (speech-to-text) | iteration 1 |
| `human` | judgment features — hook style, message appeal, CTA mechanism, talent, context, … — for 22 creatives so far (28 in the session) via an MLflow labeling session | iteration 2 |
| `dataset` | any labels shipped with an open dataset | where available |

A feature with no reference label is reported as *not yet evaluated*, never scored.

## 1. Creative manifest — `assets/manifest.json` → table `creative_manifest`

One record per creative.

| field | type | notes |
|---|---|---|
| creative_id | string | `CR-0001` … stable, joins everything |
| brand | string | advertiser or brand as shown (real vintage brands, government agencies, Blender Foundation, fictional Contra Labs brands) |
| product_category | string | e.g. `coffee`, `fintech`, `skincare` |
| campaign_id | string | `CMP-01` … one campaign per brand × objective |
| media_type | string | `image` or `video` |
| format | string | e.g. `feed_square`, `story_vertical`, `instream_landscape`, `banner_landscape` |
| width, height | int | pixels |
| duration_s | double / null | null for images |
| file_name | string | relative to `assets/creatives/` |
| mime_type | string | `image/png`, `image/jpeg`, `video/mp4` |
| size_bytes | int | |
| license | string | e.g. `Public Domain`, `CC0 1.0`, `CC BY 3.0`, `CC BY 4.0`; plus `source_url`, `attribution`, `rights_notes` |

## 2. Reference labels — table `creative_reference_labels`

Long format, one record per creative × feature **for the features that have a reference**.
Columns follow `taxonomy.FINGERPRINT_COLUMNS`, with `source` = `measured` / `human` / `dataset`,
`model` = tool or labeler, `confidence = 1.0`, `is_approximate = false`.

The **simulation reference** used to drive synthetic campaign performance needs a value for every
feature, so it is assembled per creative × feature by precedence: human → dataset → measured →
reference model run (`source = "model"`). The `source` column says which one was used.

* `raw_value` is the canonical string: category label, `"true"`/`"false"`,
  or the number formatted as a string.
* `numeric_value` is set for numeric features (`score`, `seconds`, `percent`,
  `wpm`); for `acoustic_energy`, `numeric_value` is energy 0–1 and `raw_value` is
  JSON `{"energy": 0.7, "bpm": 120}` (bpm may be null).
* Measurable values (text coverage, logo area, cut times, dominant tone, tempo)
  are computed from what was actually rendered, not from intent.

## 3. Model fingerprint — table `creative_fingerprint`

Same long format as the reference labels, with `source = "model"`, `model` = model
service name, `confidence` from the model (0–1), `evidence` = short justification
(timestamps, visible text), `is_approximate` from the taxonomy.
Failed extractions are not written as feature rows; they go to
`fingerprint_runs` (`creative_id, model, status, error, latency_s, started_at`).

## 4. Synthetic campaign data

| table | grain | key columns |
|---|---|---|
| `audience_segments` | segment | segment_id, segment_name, age_bracket, income_tier, region, lifestyle |
| `campaigns` | campaign | campaign_id, brand, objective, start_date, end_date, budget |
| `campaign_performance` | date × creative × channel × placement × segment | impressions, clicks, video_starts, video_completes, conversions, spend, revenue |
| `synthetic_truth_effects` | effect | kpi, feature_name, feature_value, segment_id (nullable), multiplier — the planted effects, published for transparency |

Derived KPIs: CTR = clicks / impressions, VCR = video_completes / video_starts,
CPA = spend / conversions, ROAS = revenue / spend.

## 5. Insights

| table | grain |
|---|---|
| `feature_importance` | kpi × feature (× level for categories): importance, direction, method |
| `audience_feature_affinity` | segment × feature × level: kpi lift vs segment baseline, impressions, creatives |
| `fingerprint_eval` | feature: metric name, value, n, by media type |

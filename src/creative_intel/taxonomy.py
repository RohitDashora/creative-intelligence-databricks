"""Creative Fingerprint feature taxonomy: the shared contract for the whole demo.

Every module (asset generator, model extraction, evaluation, insights) reads
feature definitions from here. Do not hardcode feature names elsewhere.

Applicability rules
-------------------
* ``media`` lists the media types a feature is defined for. A feature outside its
  media type is recorded as ``not_applicable`` (never zero, never a guess).
* ``unit`` may differ by media type: for a static image, "share" features are
  measured as a share of canvas area instead of a share of runtime.
* ``approximate`` marks features a multimodal model can only *estimate* (timestamps,
  shares of runtime, words per minute, BPM). They are flagged in the output so the
  demo never presents an estimate as a measurement.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal, Optional

MediaType = Literal["image", "video"]
OutputType = Literal["category", "boolean", "score", "seconds", "percent", "wpm", "bpm_energy"]
Applicability = Literal["applicable", "not_applicable", "unknown"]

APPLICABLE: Applicability = "applicable"
NOT_APPLICABLE: Applicability = "not_applicable"
UNKNOWN: Applicability = "unknown"

PROMPT_VERSION = "fp-v1"


@dataclass(frozen=True)
class Feature:
    name: str
    label: str
    category: str
    output_type: OutputType
    media: tuple[MediaType, ...]
    definition: str
    rubric: str
    values: tuple[str, ...] = ()  # allowed labels for category features
    unit: dict[str, str] = field(default_factory=dict)  # media type -> unit
    value_range: Optional[tuple[float, float]] = None  # used to normalize numeric values to 0-1
    approximate: bool = False

    def applies_to(self, media_type: str) -> bool:
        return media_type in self.media


FEATURES: tuple[Feature, ...] = (
    # ---------------- Visual and Pacing ----------------
    Feature(
        name="hook_style",
        label="First 3-Second Hook Style",
        category="Visual and Pacing",
        output_type="category",
        media=("image", "video"),
        definition="The main device used to capture attention: the first 3 seconds of a video, "
        "or the dominant attention-grabbing element of a static image.",
        rubric="Pick the single device that dominates the opening. product_reveal: the product is "
        "the first focal point. talent_face: a person or face leads. bold_text: large headline or "
        "offer text leads. question_or_problem: opens on a question, pain point or problem. "
        "action_motion: fast motion or dynamic action leads. brand_logo: the logo leads. none: no "
        "clear hook.",
        values=("product_reveal", "talent_face", "bold_text", "question_or_problem", "action_motion",
                "brand_logo", "none"),
    ),
    Feature(
        name="scene_cut_velocity",
        label="Scene Cut Velocity",
        category="Visual and Pacing",
        output_type="seconds",
        media=("video",),
        definition="Average shot length: total runtime divided by the number of distinct shots.",
        rubric="Count hard cuts between distinct shots or scenes and return runtime / shots in "
        "seconds per shot. Lower means faster pacing.",
        unit={"video": "seconds per shot"},
        value_range=(0.0, 10.0),
        approximate=True,
    ),
    Feature(
        name="visual_complexity",
        label="Visual Composition Complexity",
        category="Visual and Pacing",
        output_type="score",
        media=("image", "video"),
        definition="How visually busy the composition is.",
        rubric="0.0-0.2: one subject on a plain background. 0.3-0.5: a few elements with clear "
        "hierarchy. 0.6-0.8: many elements competing (text blocks, badges, multiple products). "
        "0.9-1.0: cluttered, no clear focal point.",
        value_range=(0.0, 1.0),
    ),
    Feature(
        name="dominant_color_tone",
        label="Dominant Color Tone",
        category="Visual and Pacing",
        output_type="category",
        media=("image", "video"),
        definition="The overall color temperature and mood of the creative.",
        rubric="warm: reds, oranges, yellows dominate. cool: blues, greens, purples dominate. "
        "neutral: whites, greys, beiges dominate. dark_moody: mostly dark or black. "
        "vibrant_multicolor: several saturated hues with none dominant. pastel: soft, light, low "
        "saturation hues.",
        values=("warm", "cool", "neutral", "dark_moody", "vibrant_multicolor", "pastel"),
    ),
    # ---------------- Brand and Product ----------------
    Feature(
        name="first_brand_mention",
        label="First Brand Mention Timestamp",
        category="Brand and Product",
        output_type="seconds",
        media=("video",),
        definition="Time at which the brand first appears visually (logo or name) or is spoken.",
        rubric="Return the earliest second at which the brand name or logo is first visible or "
        "audible.",
        unit={"video": "seconds"},
        value_range=(0.0, 30.0),
        approximate=True,
    ),
    Feature(
        name="brand_exposure_share",
        label="Total Brand Exposure Share",
        category="Brand and Product",
        output_type="percent",
        media=("image", "video"),
        definition="How much of the creative shows the brand logo or name.",
        rubric="Video: percent of runtime during which the logo or brand name is visible. Image: "
        "percent of the canvas area covered by the logo and brand name.",
        unit={"video": "% of runtime", "image": "% of canvas area"},
        value_range=(0.0, 100.0),
        approximate=True,
    ),
    Feature(
        name="hero_product_presence",
        label="Hero Product Screen Presence",
        category="Brand and Product",
        output_type="percent",
        media=("image", "video"),
        definition="How much of the creative shows the advertised product.",
        rubric="Video: percent of runtime during which the hero product is on screen. Image: "
        "percent of the canvas area occupied by the product.",
        unit={"video": "% of runtime", "image": "% of canvas area"},
        value_range=(0.0, 100.0),
        approximate=True,
    ),
    Feature(
        name="brand_prominence",
        label="Brand Asset Prominence",
        category="Brand and Product",
        output_type="score",
        media=("image", "video"),
        definition="How visually prominent the brand assets (logo, name, brand colors) are.",
        rubric="0.0: no brand asset visible. 0.2-0.4: small logo in a corner. 0.5-0.7: clearly "
        "visible logo plus brand colors. 0.8-1.0: brand dominates the frame.",
        value_range=(0.0, 1.0),
    ),
    # ---------------- Talent ----------------
    Feature(
        name="talent_presence",
        label="Talent Presence",
        category="Talent",
        output_type="category",
        media=("image", "video"),
        definition="Whether and how people appear.",
        rubric="none: no people. single_person: one person. multiple_people: two or more people. "
        "hands_only: only hands or partial bodies. illustrated_character: drawn, animated or "
        "mascot characters rather than real people.",
        values=("none", "single_person", "multiple_people", "hands_only", "illustrated_character"),
    ),
    Feature(
        name="direct_camera_engagement",
        label="Direct Camera Engagement",
        category="Talent",
        output_type="boolean",
        media=("image", "video"),
        definition="Whether a person or character looks directly at the viewer.",
        rubric="true if any person or character faces and looks straight at the camera; false if "
        "talent is present but not looking at the camera. Not applicable when no talent appears.",
    ),
    Feature(
        name="context_setting",
        label="Context Setting",
        category="Talent",
        output_type="category",
        media=("image", "video"),
        definition="The environment the creative is set in.",
        rubric="studio_plain: plain or seamless background. home_indoor: home interior. "
        "outdoor_urban: streets or city. outdoor_nature: parks, beaches, mountains. workplace: "
        "office or work site. retail_store: shop or point of sale. abstract_graphic: graphic "
        "shapes or gradients rather than a real place.",
        values=("studio_plain", "home_indoor", "outdoor_urban", "outdoor_nature", "workplace",
                "retail_store", "abstract_graphic"),
    ),
    # ---------------- Messaging and Copy ----------------
    Feature(
        name="core_message_appeal",
        label="Core Message Appeal",
        category="Messaging and Copy",
        output_type="category",
        media=("image", "video"),
        definition="The primary persuasion lever of the copy and visuals.",
        rubric="value_price: price, discount or deal. functional_benefit: what the product does "
        "or a feature. emotional: feelings, family, joy, nostalgia. social_proof: ratings, "
        "reviews, popularity, testimonials. urgency_scarcity: limited time or stock. "
        "aspirational_lifestyle: status, identity or an ideal lifestyle.",
        values=("value_price", "functional_benefit", "emotional", "social_proof",
                "urgency_scarcity", "aspirational_lifestyle"),
    ),
    Feature(
        name="on_screen_text_presence",
        label="On-Screen Text Presence",
        category="Messaging and Copy",
        output_type="percent",
        media=("image", "video"),
        definition="How much of the creative carries on-screen text.",
        rubric="Video: percent of runtime during which on-screen text (excluding the logo) is "
        "visible. Image: percent of the canvas area covered by text (excluding the logo).",
        unit={"video": "% of runtime", "image": "% of canvas area"},
        value_range=(0.0, 100.0),
        approximate=True,
    ),
    Feature(
        name="cta_timing",
        label="CTA Timing",
        category="Messaging and Copy",
        output_type="seconds",
        media=("video",),
        definition="Time at which the call to action first appears.",
        rubric="Return the earliest second at which the call to action (button, offer code, URL, "
        "spoken instruction) appears. Not applicable when there is no CTA.",
        unit={"video": "seconds"},
        value_range=(0.0, 30.0),
        approximate=True,
    ),
    Feature(
        name="cta_mechanism",
        label="CTA Mechanism",
        category="Messaging and Copy",
        output_type="category",
        media=("image", "video"),
        definition="How the viewer is asked to act.",
        rubric="none: no call to action. button: a button-style graphic (e.g. 'Shop now'). "
        "url_text: a written web address. promo_code: a code to redeem. qr_code: a QR code. "
        "swipe_up: a swipe or tap gesture prompt. verbal: spoken instruction only.",
        values=("none", "button", "url_text", "promo_code", "qr_code", "swipe_up", "verbal"),
    ),
    # ---------------- Audio and Voice ----------------
    Feature(
        name="audio_architecture",
        label="Audio Architecture",
        category="Audio and Voice",
        output_type="category",
        media=("video",),
        definition="The structure of the soundtrack.",
        rubric="silent: no audio. music_only: music without speech. voiceover_music: narration "
        "over music. voiceover_only: narration without music. dialogue: on-screen people talking. "
        "sfx_driven: sound effects dominate.",
        values=("silent", "music_only", "voiceover_music", "voiceover_only", "dialogue",
                "sfx_driven"),
    ),
    Feature(
        name="speech_rate",
        label="Speech Rate",
        category="Audio and Voice",
        output_type="wpm",
        media=("video",),
        definition="Words spoken per minute of speech.",
        rubric="Estimate words per minute from the spoken transcript. Not applicable when there is "
        "no speech.",
        unit={"video": "words per minute"},
        value_range=(60.0, 220.0),
        approximate=True,
    ),
    Feature(
        name="acoustic_energy",
        label="Acoustic Energy and Tempo",
        category="Audio and Voice",
        output_type="bpm_energy",
        media=("video",),
        definition="Perceived loudness and intensity of the soundtrack, plus music tempo.",
        rubric="energy: 0.0 silent or calm, 0.5 moderate, 1.0 loud and intense. bpm: the music "
        "tempo in beats per minute, null if there is no music.",
        unit={"video": "energy 0-1; tempo in BPM"},
        value_range=(0.0, 1.0),
        approximate=True,
    ),
)

FEATURES_BY_NAME: dict[str, Feature] = {f.name: f for f in FEATURES}
FEATURE_NAMES: tuple[str, ...] = tuple(f.name for f in FEATURES)
CATEGORIES: tuple[str, ...] = tuple(dict.fromkeys(f.category for f in FEATURES))

assert len(FEATURES) == 18, "The brief defines exactly 18 features"


def features_for(media_type: str) -> tuple[Feature, ...]:
    return tuple(f for f in FEATURES if f.applies_to(media_type))


def normalize(feature: Feature, value: Optional[float]) -> Optional[float]:
    """Map a numeric value into 0-1 using the feature's range (clipped)."""
    if value is None or feature.value_range is None:
        return None
    lo, hi = feature.value_range
    if hi == lo:
        return None
    return max(0.0, min(1.0, (float(value) - lo) / (hi - lo)))


# Long-format Creative Fingerprint row schema (Spark DDL). Shared by extraction,
# ground truth and evaluation so the tables line up column for column.
FINGERPRINT_DDL = (
    "creative_id STRING, media_type STRING, feature_name STRING, feature_category STRING, "
    "applicability STRING, raw_value STRING, numeric_value DOUBLE, normalized_score DOUBLE, "
    "unit STRING, is_approximate BOOLEAN, confidence DOUBLE, evidence STRING, "
    "source STRING, model STRING, prompt_version STRING, extracted_at TIMESTAMP, filled_by STRING"
)
# filled_by (last, nullable, so older tables take it with ALTER TABLE ADD COLUMNS / mergeSchema): on model-fingerprint
# rows, who produced the value: model (read from the media), transcript (judged by the model from the tools' transcript
# and audio facts, hybrid frames mode) or tools (copied from the audio measurement, hybrid frames mode: never scored as
# model accuracy). Null on reference rows (measured / human / dataset) and on rows written before the column existed.
FILLED_BY_COLUMN = "filled_by"
FINGERPRINT_COLUMNS: tuple[str, ...] = tuple(c.strip().split(" ")[0] for c in FINGERPRINT_DDL.split(","))

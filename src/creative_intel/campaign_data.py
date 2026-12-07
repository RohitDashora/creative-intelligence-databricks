"""Synthetic campaign, audience and performance data with planted creative-feature effects.

Everything here is synthetic: fictional brands, simulated delivery and outcomes. KPIs are
driven by the *ground-truth* Creative Fingerprint through the small, explicit ``EFFECTS``
table below (returned as ``synthetic_truth_effects``), so the insights module can show that
the pipeline recovers what was planted.

How a performance row is simulated (date x creative x channel x placement x segment)
-----------------------------------------------------------------------------------------
* spend:        campaign budget x creative weight (log-normal, skewed) x placement weight
                (by objective) x segment weight (log-normal) x daily profile (weekday, ramp,
                gamma noise). Allocation ignores creative quality, as it did before this tool.
* impressions:  spend / (placement CPM x segment CPM index) x 1000
* clicks:       Binomial(impressions, CTR); CTR = placement base x segment index x effects
* video:        starts = Binomial(impressions, start rate); completes = Binomial(starts, VCR).
                VCR multipliers act on the completion *odds* VCR/(1-VCR), so CTV stays 90%+.
* conversions:  Binomial(clicks, CVR); CVR = product-category base x segment index x effects
* revenue:      conversions x AOV (product category x segment index) with noise
* noise:        per-creative unobserved execution quality (log-normal, per KPI) plus per-row
                daily noise, so recovery is realistic rather than exact.

Placements follow the format (``placements_for``): landscape video -> CTV, online video
instream, social feed; vertical video (story / reels / TikTok / 4:5 portrait) -> social story, social
feed, online video instream; square video -> social feed, online video instream; images -> social
feed / social story / display banner depending on shape.

Delivery runs in two waves (``WAVES``): 2026-Q3 (the original 90 days) and 2026-Q4 (new campaigns for
every creative, plus four audience segments that only exist from Q4, with their own planted effects).

CTV is bought for completed views; its clicks are near zero, so CTR/CVR/CPA are not
meaningful there (the insights module excludes CTV for click-based KPIs).

Public API: ``generate`` (tables), ``story_summary`` (the demo's headline numbers),
``effects_table`` (= ``synthetic_truth_effects``), ``example_inputs`` (an offline manifest +
ground truth sampled from the taxonomy). ``generate`` also returns ``creative_patterns``
(red-flag patterns per creative), which ``story_summary`` uses.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Optional

import numpy as np
import pandas as pd

from . import taxonomy as tx
from .insights import feature_levels

# ---------------------------------------------------------------------------
# Audience segments. The *_index columns are base-rate differences between segments
# (not creative effects); they are documented here and not exported as effects.
# ---------------------------------------------------------------------------
SEGMENTS = pd.DataFrame([
    # id, name, age, income, region, lifestyle, cpm_index, ctr_index, cvr_index, aov_index, reach
    ("SEG-GENZ", "Gen Z Urban Trendsetters", "18-24", "low-mid", "Urban metros",
     "mobile-first, social video, trend-driven", 0.90, 1.25, 0.80, 0.75, 1.2),
    ("SEG-FAMILY", "Young Families", "28-40", "middle", "Suburban",
     "time-poor parents, convenience and safety", 1.00, 1.00, 1.05, 1.10, 1.1),
    ("SEG-AFFLUENT", "Affluent Professionals 35-54", "35-54", "high", "Metro cores",
     "premium, research-led, low tolerance for clutter", 1.45, 0.80, 1.15, 1.60, 0.9),
    ("SEG-VALUE", "Value Seekers", "25-54", "lower-middle", "National",
     "deal-driven, coupon and promo users", 0.80, 1.10, 0.95, 0.80, 1.3),
    ("SEG-RETIREE", "Active Retirees 65+", "65+", "middle-upper", "Sunbelt",
     "travel and health, heavy CTV viewers", 1.10, 0.70, 1.10, 1.20, 0.8),
    ("SEG-FITNESS", "Fitness Enthusiasts", "22-40", "middle-upper", "Urban and suburban",
     "gym, wearables, nutrition", 1.05, 1.10, 1.00, 1.00, 0.9),
    ("SEG-SMB", "Small Business Owners", "30-60", "upper-middle", "National",
     "efficiency tools, peer recommendations", 1.30, 0.85, 1.10, 1.40, 0.7),
    ("SEG-COMMUTER", "Suburban Commuters", "25-50", "middle", "Suburban rail and road corridors",
     "on-the-go mobile, sound-off viewing", 0.95, 0.95, 0.95, 1.00, 1.0),
    # new audience data in the second wave (2026-Q4): these segments have no delivery before October
    ("SEG-GAMER", "Mobile Gamers", "18-34", "low-mid", "National",
     "mobile games and streaming, short attention, sound-on", 0.85, 1.15, 0.85, 0.70, 1.1),
    ("SEG-STUDENT", "College Students", "18-24", "low", "College towns",
     "budget-conscious, discovery on social, vertical video", 0.75, 1.20, 0.75, 0.60, 1.0),
    ("SEG-NEWPARENT", "New Parents", "26-38", "middle", "Suburban",
     "baby gear, safety-first, reads reviews before buying", 1.05, 0.95, 1.15, 1.25, 0.8),
    ("SEG-PETS", "Pet Owners", "25-55", "middle", "National",
     "pet food and care, outdoors, community recommendations", 0.95, 1.05, 1.05, 0.95, 0.9),
], columns=["segment_id", "segment_name", "age_bracket", "income_tier", "region", "lifestyle",
            "cpm_index", "ctr_index", "cvr_index", "aov_index", "reach_weight"])
SEGMENTS["first_wave"] = np.where(SEGMENTS["segment_id"].isin(
    ["SEG-GAMER", "SEG-STUDENT", "SEG-NEWPARENT", "SEG-PETS"]), "2026-Q4", "2026-Q3")
SEGMENT_COLUMNS = ["segment_id", "segment_name", "age_bracket", "income_tier", "region", "lifestyle", "first_wave"]

# Simulated delivery waves: (label, start date, days). Each wave has its own campaigns (wave 1 keeps the manifest's
# campaign ids; later waves add a suffix such as "-Q4"), and a wave only delivers to the segments that exist by then.
# Wave 1 is generated exactly as before the second wave existed (same random stream), so its numbers do not move.
WAVES: tuple[tuple[str, str, int], ...] = (("2026-Q3", "2026-07-01", 90), ("2026-Q4", "2026-10-01", 92))

# (channel, placement) -> CPM $, CTR, VCR (video), video start rate, weekend delivery factor
PLACEMENTS = {
    ("social", "feed"): dict(cpm=8.5, ctr=0.0115, vcr=0.35, start=0.95, weekend=1.10),
    ("social", "story"): dict(cpm=7.0, ctr=0.0060, vcr=0.28, start=0.97, weekend=1.15),
    ("ctv", "instream"): dict(cpm=32.0, ctr=0.0002, vcr=0.955, start=0.99, weekend=1.25),
    ("olv", "instream"): dict(cpm=14.0, ctr=0.0035, vcr=0.68, start=0.90, weekend=1.05),
    ("display", "banner"): dict(cpm=3.2, ctr=0.0017, vcr=0.0, start=0.0, weekend=0.90),
}
# Placement weight by campaign objective (budget mix).
OBJECTIVE_MIX = {
    "awareness": {"ctv": 1.6, "olv": 1.3, "story": 1.0, "feed": 0.8, "banner": 0.7},
    "consideration": {"ctv": 1.0, "olv": 1.1, "story": 1.1, "feed": 1.0, "banner": 0.9},
    "conversion": {"ctv": 0.5, "olv": 0.7, "story": 1.0, "feed": 1.5, "banner": 1.2},
}
OBJECTIVES = tuple(OBJECTIVE_MIX)

# product category -> (conversions per click, average order value $)
CATEGORY_ECONOMICS = {
    "coffee": (0.045, 24.0), "snacks": (0.040, 18.0), "grocery": (0.050, 65.0),
    "food_delivery": (0.050, 35.0), "beverages": (0.040, 22.0), "skincare": (0.035, 58.0),
    "beauty": (0.035, 45.0), "fashion": (0.030, 70.0), "athleisure": (0.030, 85.0),
    "fitness": (0.025, 60.0), "fintech": (0.020, 140.0), "insurance": (0.015, 220.0),
    "telecom": (0.020, 90.0), "travel": (0.012, 380.0), "mobility": (0.010, 450.0),
    "home": (0.020, 160.0), "gaming": (0.030, 30.0), "pets": (0.040, 45.0),
}
DEFAULT_ECONOMICS = (0.030, 60.0)


# ---------------------------------------------------------------------------
# Planted effects: the synthetic truth. multiplier applies to the KPI rate (ctr, cvr) or to
# the completion odds (vcr). segment_id / channel = None means "all".
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Effect:
    kpi: str
    feature_name: str
    feature_value: str
    multiplier: float
    segment_id: Optional[str] = None
    channel: Optional[str] = None
    description: str = ""


EFFECTS: tuple[Effect, ...] = (
    # Broad effects (all audiences)
    Effect("vcr", "hook_style", "none", 0.60, description="No clear opening hook: viewers drop early"),
    Effect("ctr", "hook_style", "none", 0.75, description="No clear hook: fewer clicks"),
    Effect("vcr", "first_brand_mention", "late", 0.60,
           description="Brand first appears at 5s or later: lower completion"),
    Effect("cvr", "first_brand_mention", "late", 0.80,
           description="Late branding weakens brand linkage, fewer conversions"),
    Effect("ctr", "cta_mechanism", "none", 0.65, description="No call to action: fewer clicks"),
    Effect("ctr", "visual_complexity", "high", 0.85, description="Cluttered layout: mild click penalty"),
    Effect("vcr", "on_screen_text_presence", "heavy", 0.40, channel="ctv",
           description="Heavy on-screen text is hard to read on the TV screen"),
    # Gen Z Urban Trendsetters
    Effect("ctr", "scene_cut_velocity", "fast", 1.35, "SEG-GENZ", description="Fast cuts (<1.5s/shot)"),
    Effect("vcr", "scene_cut_velocity", "fast", 1.50, "SEG-GENZ", description="Fast cuts hold attention"),
    Effect("ctr", "direct_camera_engagement", "true", 1.30, "SEG-GENZ",
           description="Talent speaking straight to camera"),
    Effect("ctr", "cta_mechanism", "swipe_up", 1.50, "SEG-GENZ", description="Native swipe-up CTA"),
    # Value Seekers
    Effect("cvr", "core_message_appeal", "value_price", 1.55, "SEG-VALUE", description="Price / deal message"),
    Effect("ctr", "core_message_appeal", "value_price", 1.20, "SEG-VALUE", description="Price / deal message"),
    Effect("cvr", "cta_mechanism", "promo_code", 1.45, "SEG-VALUE", description="Redeemable promo code"),
    # Affluent Professionals 35-54
    Effect("cvr", "core_message_appeal", "functional_benefit", 1.35, "SEG-AFFLUENT",
           description="What the product does, not hype"),
    Effect("vcr", "scene_cut_velocity", "slow", 1.40, "SEG-AFFLUENT", description="Calm pacing (>=3.5s/shot)"),
    Effect("ctr", "visual_complexity", "high", 0.70, "SEG-AFFLUENT", description="Clutter turns them off"),
    Effect("cvr", "visual_complexity", "high", 0.85, "SEG-AFFLUENT", description="Clutter turns them off"),
    # Young Families
    Effect("ctr", "core_message_appeal", "emotional", 1.30, "SEG-FAMILY", description="Emotional, family story"),
    Effect("cvr", "talent_presence", "multiple_people", 1.20, "SEG-FAMILY", description="Groups / families on screen"),
    # Active Retirees 65+
    Effect("cvr", "core_message_appeal", "social_proof", 1.30, "SEG-RETIREE", description="Ratings and reviews build trust"),
    Effect("vcr", "acoustic_energy", "high", 0.70, "SEG-RETIREE", description="Loud, intense soundtrack"),
    # Fitness Enthusiasts
    Effect("ctr", "hook_style", "action_motion", 1.35, "SEG-FITNESS", description="Opens on dynamic action"),
    Effect("vcr", "acoustic_energy", "high", 1.40, "SEG-FITNESS", description="High-energy soundtrack"),
    # Small Business Owners
    Effect("cvr", "core_message_appeal", "social_proof", 1.30, "SEG-SMB", description="Peer proof and testimonials"),
    Effect("ctr", "core_message_appeal", "urgency_scarcity", 0.80, "SEG-SMB", description="Pressure tactics backfire"),
    # Suburban Commuters
    Effect("vcr", "on_screen_text_presence", "heavy", 1.40, "SEG-COMMUTER", channel="social",
           description="Sound-off viewing: on-screen text carries the story"),
    # Second wave (2026-Q4) segments. Each uses a (kpi, feature level) that no first-wave segment uses, so every
    # planted story stays separable: an effect shared by two segments would cancel in a "vs other audiences" index.
    Effect("ctr", "audio_architecture", "sfx_driven", 1.30, "SEG-GAMER", description="Sound-effect driven, sound-on"),
    Effect("vcr", "hook_style", "action_motion", 1.35, "SEG-GAMER", description="Opens on action: a gaming pace"),
    Effect("ctr", "hook_style", "question_or_problem", 1.30, "SEG-STUDENT",
           description="Opens on a relatable question or problem"),
    Effect("cvr", "cta_mechanism", "qr_code", 1.35, "SEG-STUDENT", description="Scan for a student discount"),
    Effect("cvr", "context_setting", "home_indoor", 1.30, "SEG-NEWPARENT", description="Real life at home"),
    Effect("ctr", "core_message_appeal", "functional_benefit", 1.20, "SEG-NEWPARENT",
           description="Safety and what the product does"),
    Effect("vcr", "context_setting", "outdoor_nature", 1.30, "SEG-PETS", description="Outdoors, walks and parks"),
    Effect("ctr", "hook_style", "talent_face", 1.20, "SEG-PETS", description="Opens on a face (person or pet)"),
)

# Creative patterns that underperform across audiences (used for the spend story).
RED_FLAGS: tuple[tuple[str, str], ...] = (
    ("hook_style", "none"),
    ("first_brand_mention", "late"),
    ("cta_mechanism", "none"),
    ("visual_complexity", "high"),
)

KPI_SCALE = {"ctr": "rate", "cvr": "rate", "vcr": "odds"}


def effects_table() -> pd.DataFrame:
    """``synthetic_truth_effects``: the planted effects, published for transparency."""
    names = SEGMENTS.set_index("segment_id")["segment_name"]
    waves = SEGMENTS.set_index("segment_id")["first_wave"]
    rows = [{
        "effect_id": f"EFF-{i:02d}", "kpi": e.kpi, "feature_name": e.feature_name,
        "feature_value": e.feature_value, "segment_id": e.segment_id,
        "segment_name": names.get(e.segment_id) if e.segment_id else None, "channel": e.channel,
        "multiplier": e.multiplier, "applies_to": KPI_SCALE[e.kpi], "description": e.description,
        "first_wave": waves.get(e.segment_id, WAVES[0][0]) if e.segment_id else WAVES[0][0],
    } for i, e in enumerate(EFFECTS, start=1)]
    return pd.DataFrame(rows)


def placements_for(media_type: str, fmt: Optional[str], width=None, height=None) -> list[tuple[str, str]]:
    """Channels / placements a creative can run in, consistent with its media type and format."""
    fmt = (fmt or "").lower()
    try:
        tall = float(height) > 1.2 * float(width)
    except (TypeError, ValueError):
        tall = False
    try:
        square = 0.8 <= float(height) / float(width) <= 1.2
    except (TypeError, ValueError, ZeroDivisionError):
        square = False
    # vertical formats: story_vertical, reels_vertical, tiktok_vertical, feed_portrait (4:5) or any tall frame
    vertical = any(k in fmt for k in ("story", "vertical", "reel", "tiktok", "portrait")) or tall
    square = not vertical and ("square" in fmt or square)
    if media_type == "video":  # vertical: stories / reels; square: social feeds; landscape: TV screen and pre-roll
        if vertical:
            return [("social", "story"), ("social", "feed"), ("olv", "instream")]
        if square:
            return [("social", "feed"), ("olv", "instream")]
        return [("ctv", "instream"), ("olv", "instream"), ("social", "feed")]
    if "banner" in fmt:
        return [("display", "banner"), ("social", "feed")]
    if vertical:
        return [("social", "story"), ("social", "feed")]
    return [("social", "feed"), ("display", "banner"), ("social", "story")]


# ---------------------------------------------------------------------------
# Offline fixture: a manifest + ground truth sampled from the taxonomy (tests, local runs).
# ---------------------------------------------------------------------------
FIXTURE_BRANDS = (
    ("Brewhaven", "coffee"), ("Nimbus Pay", "fintech"), ("Lumiere Skin", "skincare"),
    ("Trailforge", "athleisure"), ("Pantry Pal", "grocery"), ("VoltRide", "mobility"),
    ("Harbor Home Insurance", "insurance"), ("Sprout Snacks", "snacks"), ("Orbit Mobile", "telecom"),
)
_FORMATS = {
    "video": (("instream_landscape", 1920, 1080, 0.6), ("story_vertical", 1080, 1920, 0.4)),
    "image": (("feed_square", 1080, 1080, 0.45), ("story_vertical", 1080, 1920, 0.25),
              ("banner_landscape", 1200, 628, 0.30)),
}
_CATEGORY_WEIGHTS = {
    "hook_style": (0.16, 0.16, 0.14, 0.12, 0.14, 0.10, 0.18),
    "talent_presence": (0.22, 0.32, 0.22, 0.12, 0.12),
    "cta_mechanism": (0.13, 0.21, 0.13, 0.17, 0.08, 0.17, 0.11),
    "audio_architecture": (0.08, 0.25, 0.30, 0.10, 0.15, 0.12),
}
# band weights for numeric features drawn band-first (low / medium / high)
_BAND_WEIGHTS = {"visual_complexity": (0.35, 0.45, 0.20), "scene_cut_velocity": (0.30, 0.40, 0.30),
                 "first_brand_mention": (0.35, 0.30, 0.35)}
_FIXTURE_CATEGORIES = ("hook_style", "dominant_color_tone", "talent_presence", "context_setting",
                       "core_message_appeal", "cta_mechanism")


def _quota(rng: np.random.Generator, values, weights, n: int) -> list:
    """n draws with counts proportional to weights (largest remainder), shuffled: a designed
    asset set rather than iid luck, so every planted level has support."""
    w = np.asarray(weights, dtype=float) / np.sum(weights)
    counts = np.floor(w * n).astype(int)
    for i in np.argsort(-(w * n - counts), kind="stable")[: n - counts.sum()]:
        counts[i] += 1
    out = [v for v, c in zip(values, counts) for _ in range(c)]
    return list(rng.permutation(np.array(out, dtype=object)))


def _fixture_picks(rng: np.random.Generator, media: str, n: int) -> list[dict]:
    cols = {}
    for name in _FIXTURE_CATEGORIES + (("audio_architecture",) if media == "video" else ()):
        f = tx.FEATURES_BY_NAME[name]
        w = list(_CATEGORY_WEIGHTS.get(name, [1.0] * len(f.values)))
        if media == "image" and name == "cta_mechanism":
            w[f.values.index("verbal")] = 0.0  # no spoken CTA on a still image
        cols[name] = _quota(rng, f.values, w, n)
    for name, w in _BAND_WEIGHTS.items():
        if media == "video" or name == "visual_complexity":
            cols[name] = _quota(rng, (0, 1, 2), w, n)
    return [{k: v[i] for k, v in cols.items()} for i in range(n)]


def _sample_fingerprint(rng: np.random.Generator, media: str, duration: Optional[float], picks: dict) -> dict:
    """Plausible, internally consistent ground-truth values for one creative."""
    v: dict = {n: picks[n] for n in _FIXTURE_CATEGORIES}
    v["direct_camera_engagement"] = (None if v["talent_presence"] in ("none", "hands_only")
                                     else bool(rng.random() < 0.5))
    lo, hi = [(0.05, 0.34), (0.35, 0.64), (0.65, 0.95)][picks["visual_complexity"]]
    v["visual_complexity"] = round(float(rng.uniform(lo, hi)), 2)
    v["brand_prominence"] = round(float(rng.uniform(0.1, 0.95)), 2)
    if media == "image":
        v["brand_exposure_share"] = round(float(rng.uniform(1, 18)), 1)
        v["hero_product_presence"] = round(float(rng.uniform(5, 60)), 1)
        v["on_screen_text_presence"] = round(float(rng.uniform(2, 35)), 1)
        return v
    d = float(duration)
    v["brand_exposure_share"] = round(float(rng.uniform(5, 70)), 1)
    v["hero_product_presence"] = round(float(rng.uniform(10, 90)), 1)
    v["on_screen_text_presence"] = round(float(rng.uniform(5, 95)), 1)
    lo, hi = [(0.6, 1.45), (1.5, 3.45), (3.5, 7.0)][picks["scene_cut_velocity"]]
    v["scene_cut_velocity"] = round(float(rng.uniform(lo, hi)), 2)
    lo, hi = [(0.0, 1.9), (2.0, 4.9), (5.0, max(5.5, min(12, d - 0.5)))][picks["first_brand_mention"]]
    v["first_brand_mention"] = round(float(rng.uniform(lo, hi)), 1)
    v["cta_timing"] = None if v["cta_mechanism"] == "none" else round(float(rng.uniform(0.5, d - 0.2)), 1)
    v["audio_architecture"] = picks["audio_architecture"]
    speech = v["audio_architecture"] in ("voiceover_music", "voiceover_only", "dialogue")
    v["speech_rate"] = round(float(rng.uniform(110, 200))) if speech else None
    music = v["audio_architecture"] in ("music_only", "voiceover_music", "sfx_driven")
    energy = 0.0 if v["audio_architecture"] == "silent" else round(float(rng.uniform(0.1, 0.95)), 2)
    v["acoustic_energy"] = (energy, int(rng.integers(80, 150)) if music else None)
    return v


def _gt_rows(cid: str, media: str, values: dict, extracted_at) -> list[dict]:
    rows = []
    for f in tx.FEATURES:
        val = values.get(f.name) if f.applies_to(media) else None
        raw = num = None
        if val is not None:
            if f.output_type == "bpm_energy":
                num = float(val[0])
                raw = json.dumps({"energy": val[0], "bpm": val[1]})
            elif f.output_type == "boolean":
                raw = "true" if val else "false"
            elif f.output_type == "category":
                raw = val
            else:
                num = float(val)
                raw = f"{num:g}"
        rows.append({
            "creative_id": cid, "media_type": media, "feature_name": f.name,
            "feature_category": f.category,
            "applicability": tx.APPLICABLE if val is not None else tx.NOT_APPLICABLE,
            "raw_value": raw, "numeric_value": num, "normalized_score": tx.normalize(f, num),
            "unit": f.unit.get(media), "is_approximate": False, "confidence": 1.0, "evidence": None,
            "source": "generator", "model": None, "prompt_version": tx.PROMPT_VERSION,
            "extracted_at": extracted_at, "filled_by": None,
        })
    return rows


def example_inputs(n_creatives: int = 54, seed: int = 11) -> tuple[pd.DataFrame, pd.DataFrame]:
    """A synthetic (manifest, ground_truth) pair sampled from the taxonomy, shaped like
    ``assets/manifest.json`` / ``assets/ground_truth.json`` (CONTRACTS sections 1-2).
    Brands get two campaigns each and creatives are spread round-robin across campaigns.
    Key levels are allocated by quota per media type (a designed set), values within a band
    are random."""
    rng = np.random.default_rng(seed)
    n_campaigns = 2 * len(FIXTURE_BRANDS)
    ts = pd.Timestamp("2026-06-15 09:00:00")
    manifest, gt = [], []
    medias = _quota(rng, ("video", "image"), (0.5, 0.5), n_creatives)
    picks = {m: iter(_fixture_picks(rng, m, medias.count(m))) for m in ("video", "image")}
    for i in range(n_creatives):
        cid, k = f"CR-{i + 1:04d}", i % n_campaigns
        brand, category = FIXTURE_BRANDS[k // 2]
        media = medias[i]
        fmts = _FORMATS[media]
        fmt, w, h, _ = fmts[rng.choice(len(fmts), p=[x[3] for x in fmts])]
        duration = float(rng.choice([6, 10, 15, 15, 20, 30])) if media == "video" else None
        ext = "mp4" if media == "video" else "png"
        manifest.append({
            "creative_id": cid, "brand": brand, "product_category": category,
            "campaign_id": f"CMP-{k + 1:02d}", "media_type": media, "format": fmt,
            "width": w, "height": h, "duration_s": duration,
            "file_name": f"{cid.lower()}_{fmt}.{ext}", "mime_type": "video/mp4" if media == "video" else "image/png",
            "size_bytes": int(rng.integers(150_000, 9_000_000)), "license": "synthetic — generated by this demo",
        })
        gt += _gt_rows(cid, media, _sample_fingerprint(rng, media, duration, next(picks[media])), ts)
    return pd.DataFrame(manifest), pd.DataFrame(gt)


# ---------------------------------------------------------------------------
# Generator
# ---------------------------------------------------------------------------
def _campaign_table(man: pd.DataFrame, rng: np.random.Generator, start: pd.Timestamp, days: int) -> pd.DataFrame:
    camp = (man.groupby("campaign_id", sort=True)
            .agg(brand=("brand", "first"), product_category=("product_category", "first"),
                 n_creatives=("creative_id", "nunique"))
            .reset_index())
    if "objective" in man.columns and man["objective"].notna().all():
        camp["objective"] = man.groupby("campaign_id", sort=True)["objective"].first().to_numpy()
    else:  # rotate objectives within each brand so a brand's campaigns differ
        brand_idx = camp["brand"].astype("category").cat.codes.to_numpy()
        nth = camp.groupby("brand").cumcount().to_numpy()
        camp["objective"] = [OBJECTIVES[(b + k) % len(OBJECTIVES)] for b, k in zip(brand_idx, nth)]
    n = len(camp)
    max_offset = max(1, days // 9)  # mostly always-on flights across the window
    offset = rng.integers(0, max_offset, n)
    length = np.minimum(rng.integers(max(1, int(days * 0.85)), days + 1, n), days - offset)
    camp["flight_offset"], camp["flight_days"] = offset, length
    camp["start_date"] = start + pd.to_timedelta(offset, unit="D")
    camp["end_date"] = camp["start_date"] + pd.to_timedelta(length - 1, unit="D")
    camp["spend_target"] = rng.lognormal(np.log(150_000), 0.5, n) * np.sqrt(camp["n_creatives"] / 3.0)
    camp["budget"] = (camp["spend_target"] / rng.uniform(0.88, 0.99, n) / 1000).round() * 1000
    return camp


def _creative_levels(ground_truth: pd.DataFrame, creative_ids) -> pd.DataFrame:
    """creative x feature level matrix from the ground truth; creatives without ground truth
    rows (or with unknown values) simply match no effect."""
    lv = feature_levels(ground_truth)
    wide = lv.pivot(index="creative_id", columns="feature_name", values="feature_value")
    return wide.reindex(index=list(creative_ids), columns=list(tx.FEATURE_NAMES)).fillna("unknown")


def creative_patterns(levels_wide: pd.DataFrame, media: pd.Series) -> pd.DataFrame:
    """Which red-flag patterns each creative carries (a helper table for the demo story)."""
    flags = pd.DataFrame({f"{f}={v}": levels_wide[f].eq(v) for f, v in RED_FLAGS}, index=levels_wide.index)
    out = pd.DataFrame({
        "creative_id": levels_wide.index,
        "media_type": media.reindex(levels_wide.index).to_numpy(),
        "red_flags": flags.apply(lambda r: "; ".join(c for c, x in r.items() if x), axis=1).to_numpy(),
        "n_red_flags": flags.sum(axis=1).to_numpy(),
    })
    out["has_red_flag"] = out["n_red_flags"] > 0
    return out.reset_index(drop=True)


def generate(manifest: pd.DataFrame, ground_truth: pd.DataFrame, seed: int = 7,
             start_date: Optional[str] = None, days: Optional[int] = None,
             waves: Optional[tuple[tuple[str, str, int], ...]] = None) -> dict[str, pd.DataFrame]:
    """Simulate campaigns, audiences and daily performance driven by the planted ``EFFECTS``.

    Returns ``audience_segments``, ``campaigns``, ``campaign_performance``,
    ``synthetic_truth_effects`` (CONTRACTS section 4) plus ``creative_patterns`` (red-flag
    patterns per creative, used by ``story_summary``). Deterministic for a given seed.

    Delivery runs in ``waves`` (default ``WAVES``: 2026-Q3 and 2026-Q4). Each wave has its own campaigns for every
    creative in the manifest and delivers to the segments whose ``first_wave`` has started, so the second wave brings
    new campaigns, new audience data and (when the library grew) new creatives: the inputs that call for re-training
    the audience-fit model. ``start_date`` / ``days`` without ``waves`` simulate one wave (the original behaviour).
    """
    if waves is None:
        waves = WAVES if start_date is None else ((WAVES[0][0], start_date, int(days or 90)),)
    man = manifest.copy()
    man["media_type"] = man["media_type"].str.lower()
    man = man.sort_values("creative_id").reset_index(drop=True)
    levels = _creative_levels(ground_truth, man["creative_id"])
    perfs, camps, quality = [], [], None
    for w, (label, start_s, n_days) in enumerate(waves):
        # wave 1 uses the original stream (its numbers do not change when later waves are added)
        rng = np.random.default_rng(seed if w == 0 else [seed, w])
        segs = SEGMENTS[SEGMENTS["first_wave"] <= label].reset_index(drop=True)
        suffix = "" if w == 0 else "-" + label.split("-")[-1]
        perf, camp, quality = _simulate_wave(man, levels, segs, rng, pd.Timestamp(start_s).normalize(), int(n_days),
                                             suffix, quality)
        perf.insert(1, "wave", label)
        camp["wave"] = label
        perfs.append(perf)
        camps.append(camp)
    last = waves[-1][0]
    return {
        "audience_segments": SEGMENTS.loc[SEGMENTS["first_wave"] <= last, SEGMENT_COLUMNS].reset_index(drop=True),
        "campaigns": pd.concat(camps, ignore_index=True),
        "campaign_performance": pd.concat(perfs, ignore_index=True),
        "synthetic_truth_effects": effects_table(),
        "creative_patterns": creative_patterns(levels, man.set_index("creative_id")["media_type"]),
    }


def _simulate_wave(man: pd.DataFrame, levels: pd.DataFrame, segments: pd.DataFrame, rng: np.random.Generator,
                   start: pd.Timestamp, days: int, suffix: str, quality_cr: Optional[dict] = None
                   ) -> tuple[pd.DataFrame, pd.DataFrame, dict]:
    """One wave of delivery: (campaign_performance rows, campaigns, per-creative quality). Random draws happen in a
    fixed order; ``quality_cr`` (per creative and KPI) is drawn when not given."""
    camp = _campaign_table(man, rng, start, days)
    camp_pos = pd.Series(np.arange(len(camp)), index=camp["campaign_id"])
    n_cr = len(man)
    # ---- cells: creative x (channel, placement) x segment ----
    plc = [(i, ch, pl) for i, r in enumerate(man.itertuples(index=False))
           for ch, pl in placements_for(r.media_type, getattr(r, "format", None),
                                        getattr(r, "width", None), getattr(r, "height", None))]
    plc = pd.DataFrame(plc, columns=["c", "channel", "placement"])
    n_seg = len(segments)
    cells = plc.loc[plc.index.repeat(n_seg)].reset_index(drop=True)
    cells["s"] = np.tile(np.arange(n_seg), len(plc))
    c, s = cells["c"].to_numpy(), cells["s"].to_numpy()
    k = camp_pos[man["campaign_id"]].to_numpy()[c]  # campaign index per cell
    pkey = list(zip(cells["channel"], cells["placement"]))
    base = {m: np.array([PLACEMENTS[p][m] for p in pkey]) for m in ("cpm", "ctr", "vcr", "start", "weekend")}
    seg = {m: segments[m].to_numpy()[s] for m in ("cpm_index", "ctr_index", "cvr_index", "aov_index")}

    # ---- planted effects, applied once per cell ----
    mult = {kpi: np.ones(len(cells)) for kpi in KPI_SCALE}
    seg_ids, channels = segments["segment_id"].to_numpy()[s], cells["channel"].to_numpy()
    for e in EFFECTS:
        hit = levels[e.feature_name].to_numpy()[c] == e.feature_value
        if e.segment_id:
            hit &= seg_ids == e.segment_id
        if e.channel:
            hit &= channels == e.channel
        mult[e.kpi][hit] *= e.multiplier
    # unobserved execution quality per creative (noise the fingerprint cannot explain)
    # drawn once, in wave 1, and kept: execution quality belongs to the creative, not to the quarter
    if quality_cr is None:
        quality_cr = {kpi: rng.lognormal(0.0, sd, n_cr) for kpi, sd in (("ctr", 0.12), ("vcr", 0.12), ("cvr", 0.10))}
    quality = {kpi: v[c] for kpi, v in quality_cr.items()}

    # ---- spend allocation (ignores creative quality) ----
    creative_w = rng.lognormal(0.0, 0.9, n_cr)[c]
    mix_key = np.where(np.isin(cells["channel"], ["ctv", "olv"]), cells["channel"], cells["placement"])
    objective = camp["objective"].to_numpy()[k]
    placement_w = np.array([OBJECTIVE_MIX[o][m] for o, m in zip(objective, mix_key)])
    placement_w *= rng.lognormal(0.0, 0.3, len(plc)).repeat(n_seg)
    segment_w = (segments["reach_weight"].to_numpy()[None, :]
                 * rng.lognormal(0.0, 0.5, (len(camp), n_seg)))[k, s]
    w = creative_w * placement_w * segment_w
    cell_spend = camp["spend_target"].to_numpy()[k] * w / np.bincount(k, w, minlength=len(camp))[k]

    # ---- expand to days ----
    offset, length = camp["flight_offset"].to_numpy()[k], camp["flight_days"].to_numpy()[k]
    cell = np.repeat(np.arange(len(cells)), length)
    day = offset[cell] + (np.arange(len(cell)) - np.repeat(np.cumsum(length) - length, length))
    weekend = ((start.weekday() + day) % 7) >= 5
    ramp = np.minimum(1.0, 0.5 + 0.5 * (day - offset[cell]) / 7.0)
    dw = np.where(weekend, base["weekend"][cell], 1.0) * ramp * rng.gamma(8.0, 1 / 8.0, len(cell))
    spend = cell_spend[cell] * dw / np.bincount(cell, dw, minlength=len(cells))[cell]
    n = len(cell)

    def noise(sd):
        return rng.lognormal(0.0, sd, n)

    cpm = base["cpm"][cell] * seg["cpm_index"][cell] * noise(0.08)
    impressions = np.floor(spend / cpm * 1000 + 0.5).astype(np.int64)
    ctr = base["ctr"][cell] * seg["ctr_index"][cell] * mult["ctr"][cell] * quality["ctr"][cell] * noise(0.12)
    clicks = rng.binomial(impressions, np.clip(ctr, 0, 0.5))
    is_video = (man["media_type"].to_numpy()[c] == "video")[cell]
    starts = np.where(is_video, rng.binomial(impressions, base["start"][cell]), 0)
    v0 = np.clip(base["vcr"][cell], 1e-6, 0.999)
    odds = v0 / (1 - v0) * mult["vcr"][cell] * quality["vcr"][cell] * noise(0.10)
    completes = rng.binomial(starts, odds / (1 + odds))
    econ = np.array([CATEGORY_ECONOMICS.get(str(x).lower(), DEFAULT_ECONOMICS) for x in camp["product_category"]])
    cvr = (econ[k, 0][cell] * seg["cvr_index"][cell] * mult["cvr"][cell] * quality["cvr"][cell] * noise(0.12))
    conversions = rng.binomial(clicks, np.clip(cvr, 0, 0.6))
    aov = econ[k, 1][cell] * seg["aov_index"][cell]
    revenue = conversions * aov * np.exp(rng.normal(0, 0.25, n) / np.sqrt(np.maximum(conversions, 1)))

    perf = pd.DataFrame({
        "date": start + pd.to_timedelta(day, unit="D"),
        "campaign_id": camp["campaign_id"].to_numpy()[k][cell],
        "product_category": camp["product_category"].to_numpy()[k][cell],
        "creative_id": man["creative_id"].to_numpy()[c][cell],
        "media_type": man["media_type"].to_numpy()[c][cell],
        "channel": cells["channel"].to_numpy()[cell],
        "placement": cells["placement"].to_numpy()[cell],
        "segment_id": seg_ids[cell],
        "impressions": impressions, "clicks": clicks.astype(np.int64),
        "video_starts": starts.astype(np.int64), "video_completes": completes.astype(np.int64),
        "conversions": conversions.astype(np.int64),
        "spend": spend.round(2), "revenue": revenue.round(2),
    })
    perf = perf[perf["impressions"] > 0].reset_index(drop=True)

    campaigns = camp[["campaign_id", "brand", "product_category", "objective", "start_date", "end_date",
                      "budget", "n_creatives"]].copy()
    if suffix:
        perf["campaign_id"] = perf["campaign_id"] + suffix
        campaigns["campaign_id"] = campaigns["campaign_id"] + suffix
    return perf, campaigns, quality_cr


# ---------------------------------------------------------------------------
# The demo story: headline numbers
# ---------------------------------------------------------------------------
RED_FLAG_LABELS = {
    "hook_style=none": "No clear opening hook",
    "first_brand_mention=late": "Brand appears late (5s+)",
    "cta_mechanism=none": "No call to action",
    "visual_complexity=high": "Cluttered layout",
}


def _like_for_like(perf: pd.DataFrame, target: pd.Series, clean: pd.Series) -> dict:
    """Compare ``target`` creatives with clean ones inside the same channel x placement x product
    category cells: excess cost = target spend - target outcomes x clean unit cost (outcome =
    conversions; completed views on CTV), and CPA vs clean CPA re-weighted to the target's mix."""
    cells = [c for c in ("channel", "placement", "product_category") if c in perf.columns]
    outcome = np.where(perf["channel"].eq("ctv"), perf["video_completes"], perf["conversions"])
    grp = np.select([target.to_numpy(), clean.to_numpy()], ["target", "clean"], "other")
    d = perf.assign(outcome=outcome, grp=grp)
    g = (d[d["grp"] != "other"].groupby(cells + ["grp"], observed=True)[["spend", "outcome"]].sum()
         .unstack("grp", fill_value=0))
    if ("spend", "target") not in g.columns or ("spend", "clean") not in g.columns:
        return {"excess_cost": 0.0, "cpa": float("nan"), "cpa_clean": float("nan"), "comparable_share": 0.0}
    unit = g[("spend", "clean")] / g[("outcome", "clean")].where(g[("outcome", "clean")] > 0)
    s_t, o_t = g[("spend", "target")], g[("outcome", "target")]
    ok = unit.notna() & (s_t > 0)
    click = ok & (g.index.get_level_values("channel") != "ctv")
    return {"excess_cost": float((s_t - o_t * unit)[ok].sum()),
            "cpa": float(s_t[click].sum() / max(o_t[click].sum(), 1)),
            "cpa_clean": float(s_t[click].sum() / (s_t[click] / unit[click]).sum()),
            "comparable_share": float(s_t[ok].sum() / max(s_t.sum(), 1e-9))}


def story_summary(tables: dict[str, pd.DataFrame]) -> dict:
    """Headline numbers for the demo story: how much spend went to creatives carrying red-flag
    patterns (``RED_FLAGS``) and what that cost, like for like: flagged creatives are compared
    with clean creatives in the same channel x placement x product category (CPA on click
    channels; completed views on CTV for the excess cost)."""
    perf = tables["campaign_performance"]
    pat = tables["creative_patterns"].set_index("creative_id")
    flag = perf["creative_id"].map(pat["has_red_flag"]).fillna(False).astype(bool)
    total, flagged = float(perf["spend"].sum()), float(perf.loc[flag, "spend"].sum())
    overall = _like_for_like(perf, flag, ~flag)
    by_creative = perf.groupby("creative_id")["spend"].sum().sort_values(ascending=False)
    top20 = float(by_creative.head(max(1, round(len(by_creative) * 0.2))).sum() / by_creative.sum())

    patterns = []
    for f, v in RED_FLAGS:
        key = f"{f}={v}"
        ids = pat.index[pat["red_flags"].str.contains(key, regex=False)]
        m = perf["creative_id"].isin(ids)
        cmp_ = _like_for_like(perf, m, ~flag)
        patterns.append({"pattern": key, "label": RED_FLAG_LABELS[key], "creatives": int(len(ids)),
                         "spend": round(float(perf.loc[m, "spend"].sum()), 2),
                         "spend_share": round(float(perf.loc[m, "spend"].sum()) / total, 4),
                         "cpa_ratio_vs_clean": round(cmp_["cpa"] / cmp_["cpa_clean"], 3) if m.any() else None,
                         "excess_cost": round(cmp_["excess_cost"], 2)})
    cpa_flag, cpa_clean = overall["cpa"], overall["cpa_clean"]
    out = {
        "total_spend": round(total, 2),
        "red_flag_spend": round(flagged, 2),
        "red_flag_spend_share": round(flagged / total, 4),
        "red_flag_creatives": int(pat["has_red_flag"].sum()),
        "creatives": int(len(pat)),
        "cpa_red_flag": round(cpa_flag, 2),
        "cpa_clean": round(cpa_clean, 2),
        "cpa_ratio": round(cpa_flag / cpa_clean, 3),
        "excess_cost": round(overall["excess_cost"], 2),
        "comparable_spend_share": round(overall["comparable_share"], 4),
        "top20pct_creatives_spend_share": round(top20, 4),
        "patterns": patterns,
    }
    out["headline"] = (
        f"${flagged / 1e6:.2f}M of ${total / 1e6:.2f}M ({flagged / total:.0%}) went to creatives with "
        f"known weak patterns. Like for like, their CPA was ${cpa_flag:,.2f} vs ${cpa_clean:,.2f} "
        f"({cpa_flag / cpa_clean - 1:+.0%}): about ${overall['excess_cost'] / 1e3:,.0f}K of excess cost "
        f"(synthetic data).")
    return out

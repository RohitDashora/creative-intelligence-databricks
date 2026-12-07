import json
import os
import sys

import pandas as pd

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from creative_intel import evaluate, taxonomy as tx  # noqa: E402


def _row(cid, media, feature, applicability, raw=None, num=None):
    return {"creative_id": cid, "media_type": media, "feature_name": feature,
            "applicability": applicability, "raw_value": raw, "numeric_value": num,
            "confidence": 0.9, "model": "m"}


def test_compare_and_summarize():
    truth = pd.DataFrame([
        _row("C1", "video", "dominant_color_tone", "applicable", "warm"),
        _row("C1", "video", "scene_cut_velocity", "applicable", "2.0", 2.0),
        _row("C1", "video", "speech_rate", "not_applicable"),
        _row("C1", "video", "acoustic_energy", "applicable", json.dumps({"energy": 0.7, "bpm": 120}), 0.7),
        _row("C2", "image", "dominant_color_tone", "applicable", "cool"),
    ])
    model = pd.DataFrame([
        _row("C1", "video", "dominant_color_tone", "applicable", "warm"),
        _row("C1", "video", "scene_cut_velocity", "applicable", "3.0", 3.0),
        _row("C1", "video", "speech_rate", "applicable", "140", 140.0),  # guessed: wrong applicability
        _row("C1", "video", "acoustic_energy", "applicable", json.dumps({"energy": 0.6, "bpm": 125}), 0.6),
        # C2 missing entirely -> "missing"
    ])
    cmp_ = evaluate.compare(truth, model)
    assert len(cmp_) == 5
    s = evaluate.summarize(cmp_)
    get = lambda f, m, metric: s[(s.feature_name == f) & (s.media_type == m) & (s.metric == metric)]["value"].iloc[0]
    assert get("dominant_color_tone", "video", "accuracy") == 1.0
    assert get("scene_cut_velocity", "video", "mae") == 1.0
    assert get("scene_cut_velocity", "video", "within_tolerance") == 1.0
    assert get("speech_rate", "video", "applicability_agreement") == 0.0
    assert get("dominant_color_tone", "image", "coverage") == 0.0
    assert get("acoustic_energy", "video", "bpm_within_10") == 1.0
    h = evaluate.headline(s)
    assert h["categorical_accuracy"] == 1.0
    assert 0 < h["applicability_agreement"] < 1


def test_tolerances_cover_numeric_types():
    numeric = {f.output_type for f in tx.FEATURES if f.output_type not in ("category", "boolean")}
    assert numeric <= set(evaluate.TOLERANCE)

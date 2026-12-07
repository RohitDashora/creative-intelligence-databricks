import os
import sys

import pandas as pd
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from creative_intel import reference, taxonomy as tx  # noqa: E402


def _row(cid, feature, source, raw, num=None):
    return {"creative_id": cid, "media_type": "video", "feature_name": feature, "applicability": "applicable",
            "raw_value": raw, "numeric_value": num, "source": source}


def test_simulation_reference_precedence():
    model = pd.DataFrame([_row("C1", "scene_cut_velocity", "model", "3.0", 3.0),
                          _row("C1", "hook_style", "model", "bold_text"),
                          _row("C1", "dominant_color_tone", "model", "warm")])
    labels = pd.DataFrame([_row("C1", "scene_cut_velocity", "measured", "2.1", 2.1),
                           _row("C1", "hook_style", "human", "talent_face"),
                           _row("C1", "hook_style", "measured", "product_reveal")])
    full = reference.simulation_reference(model, labels)
    assert list(full.columns[: len(tx.FINGERPRINT_COLUMNS)]) == list(tx.FINGERPRINT_COLUMNS)
    ref = full.set_index("feature_name")
    assert ref.loc["scene_cut_velocity", "numeric_value"] == 2.1
    assert ref.loc["scene_cut_velocity", "reference_source"] == "measured"
    assert ref.loc["hook_style", "raw_value"] == "talent_face"
    assert ref.loc["dominant_color_tone", "reference_source"] == "model"
    assert set(ref["source"]) == {"reference"}


def test_reference_labels_and_coverage():
    labels = reference.reference_labels(
        pd.DataFrame([_row("C1", "speech_rate", "measured", "150", 150.0)]),
        pd.DataFrame([_row("C1", "speech_rate", "human", "140", 140.0), _row("C2", "hook_style", "human", "none")]),
    )
    assert len(labels) == 2
    assert labels.set_index("feature_name").loc["speech_rate", "source"] == "human"
    cov = reference.coverage(labels, ["C1", "C2"]).set_index("feature_name")
    assert cov.loc["speech_rate", "status"] == "evaluated"
    assert cov.loc["cta_mechanism", "status"] == "not_yet_evaluated"
    with pytest.raises(ValueError):
        reference.reference_labels(pd.DataFrame([_row("C1", "hook_style", "generator", "none")]))

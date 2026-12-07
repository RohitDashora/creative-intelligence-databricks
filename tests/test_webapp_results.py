"""Unit tests for the app's shaping and helper code (results, media checks, settings, the ad context for Genie)."""

import json
import os
import sys
from datetime import datetime, timezone

import pandas as pd
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from creative_intel import fingerprint, insights  # noqa: E402
from creative_intel import taxonomy as tx  # noqa: E402
from webapp import media, results  # noqa: E402
from webapp.settings import Settings, volume_parts  # noqa: E402

NOW = datetime(2026, 11, 16, tzinfo=timezone.utc)


def _model_rows(media_type="video", **values):
    parsed = {
        "hook_style": {"value": "product_reveal", "confidence": 0.9, "evidence": "at 0.0s"},
        "dominant_color_tone": {"value": "warm", "confidence": 0.8},
        "scene_cut_velocity": {"value": 2.0, "confidence": 0.6},
        "speech_rate": {"value": 140, "confidence": 0.5},
        "acoustic_energy": {"value": {"energy": 0.6, "bpm": 118}, "confidence": 0.6},
        "cta_mechanism": {"value": "none", "confidence": 0.9},
        "talent_presence": {"value": "none", "confidence": 0.9},
        "direct_camera_engagement": {"applicable": False, "value": None},
    }
    parsed.update(values)
    return fingerprint.to_rows("C1", media_type, parsed, "system.ai.test", NOW, duration_s=20.0)


def _ref(feature, applicability, raw=None, num=None, media_type="video", source="measured"):
    f = tx.FEATURES_BY_NAME[feature]
    r = dict.fromkeys(tx.FINGERPRINT_COLUMNS)
    r.update(creative_id="C1", media_type=media_type, feature_name=feature, feature_category=f.category,
             applicability=applicability, raw_value=raw, numeric_value=num, source=source, model="tool v2",
             evidence="how it was measured")
    return r


def test_format_value_units():
    fv = results.format_value
    assert fv("scene_cut_velocity", "video", "2.4", 2.4) == "2.4 s per shot"
    assert fv("first_brand_mention", "video", "3", 3.0) == "at 3.0 s"
    assert fv("brand_exposure_share", "image", "12", 12.0) == "12% of canvas area"
    assert fv("brand_exposure_share", "video", "12", 12.0) == "12% of runtime"
    assert fv("speech_rate", "video", "151.6", 151.6) == "152 words/min"
    assert fv("acoustic_energy", "video", json.dumps({"energy": 0.62, "bpm": 120}), 0.62) == "energy 0.62 · 120 BPM"
    assert fv("acoustic_energy", "video", json.dumps({"energy": 0.3, "bpm": None}), 0.3) == "energy 0.30 · no clear beat"
    assert fv("direct_camera_engagement", "image", "true", None) == "yes"
    assert fv("hook_style", "image", "bold_text", None) == "bold text"
    assert fv("speech_rate", "image", None, None, "not_applicable") == "not applicable"
    assert fv("cta_timing", "video", None, None, "unknown") == "unknown"


def test_fingerprint_view_groups_and_counts():
    v = results.fingerprint_view(_model_rows("image"), "image")
    assert [g["category"] for g in v["groups"]] == list(tx.CATEGORIES)
    feats = {f["name"]: f for g in v["groups"] for f in g["features"]}
    assert len(feats) == 18
    assert feats["speech_rate"]["applicability"] == "not_applicable" and not feats["speech_rate"]["applies_to_media"]
    assert feats["dominant_color_tone"]["measurable"] and not feats["scene_cut_velocity"]["measurable"]
    assert v["counts"]["applicable"] + v["counts"]["not_applicable"] + v["counts"]["unknown"] == 18
    assert v["model"] == "system.ai.test" and v["prompt_version"] == tx.PROMPT_VERSION


def test_evaluation_verdicts_and_tolerances():
    refs = [
        _ref("dominant_color_tone", "applicable", "warm"),                    # same label
        _ref("scene_cut_velocity", "applicable", "4.0", 4.0),                 # off by 2.0 > 1.5 s
        _ref("speech_rate", "not_applicable"),                                # model guessed a value
        _ref("acoustic_energy", "applicable", json.dumps({"energy": 0.7, "bpm": 121}), 0.7),
    ]
    ev = results.evaluation_view(_model_rows(), refs, "video")
    rows = {r["feature_name"]: r for r in ev["rows"]}
    assert rows["dominant_color_tone"]["verdict"] == "match"
    assert rows["scene_cut_velocity"]["verdict"] == "mismatch" and rows["scene_cut_velocity"]["tolerance"] == "±1.5 s"
    assert rows["speech_rate"]["verdict"] == "mismatch" and "applicability" in rows["speech_rate"]["reason"]
    ae = rows["acoustic_energy"]
    assert ae["verdict"] == "match" and ae["bpm"]["within"] is True and ae["bpm"]["abs_error"] == 3
    assert ev["n_reference"] == 4 and ev["n_agree"] == 2
    assert ev["headline"] == "Model agrees with 2 of 4 references"
    assert ev["coverage_note"].startswith("4 of 18 features have a reference measured live")
    assert [r["feature_name"] for r in ev["rows"]] == ["scene_cut_velocity", "dominant_color_tone", "speech_rate",
                                                       "acoustic_energy"]  # taxonomy order


def test_evaluation_without_references_and_library_metric():
    ev = results.evaluation_view(_model_rows(), [], "video")
    assert ev["n_reference"] == 0 and "all 18 features are model estimates" in ev["headline"]
    lib = pd.DataFrame([{"feature_name": "dominant_color_tone", "media_type": "video", "reference_source": "measured",
                         "metric": "accuracy", "value": 0.69, "n": 29}])
    ev = results.evaluation_view(_model_rows(), [_ref("dominant_color_tone", "applicable", "cool")], "video", lib)
    assert ev["rows"][0]["verdict"] == "mismatch"
    assert ev["rows"][0]["library_metric"]["text"] == "Library: 69% accurate (n=29 videos)"


def _affinity():
    rows = []
    for seg, base in (("S1", 1.20), ("S2", 0.98), ("S3", 1.0), ("S4", 0.95)):
        for f in tx.FEATURES:
            for lvl in insights.feature_values(f.name):
                ci = 1.0
                if (f.name, lvl) == ("cta_mechanism", "none"):
                    ci = 0.85 if seg == "S1" else 0.97
                if (f.name, lvl) == ("cta_mechanism", "button"):
                    ci = 1.10
                if (f.name, lvl) == ("hook_style", "product_reveal"):
                    ci = 1.04
                for kpi in ("ctr", "cvr", "vcr"):
                    rows.append({"segment_id": seg, "segment_name": f"Segment {seg}", "kpi": kpi, "feature_name": f.name,
                                 "feature_value": lvl, "lift_pct": ci - 1, "z_score": 1.0, "conditional_index": ci,
                                 "group_baseline_index": base, "n_creatives": 12})
    return pd.DataFrame(rows)


def test_insights_view_segments_drivers_and_suggestions():
    v = results.insights_view(_model_rows(), "video", "C1", _affinity(), kpis=("ctr", "cvr", "vcr"), n=3)
    assert [b["kpi"] for b in v["kpis"]] == ["ctr", "cvr", "vcr"]
    ctr = v["kpis"][0]
    assert len(ctr["segments"]) == 3 and ctr["ranking_source"] == "live"
    s1 = next(s for s in ctr["segments"] if s["segment_id"] == "S1")
    assert s1["hurts"][0]["feature_name"] == "cta_mechanism" and s1["hurts"][0]["effect_pct"] == pytest.approx(-0.15)
    assert s1["helps"][0]["feature_name"] == "hook_style"
    # consider changing: the most negative level with its best-backed alternative
    sug = v["consider"][0]
    assert (sug["feature_name"], sug["current"], sug["alternative"]) == ("cta_mechanism", "none", "button")
    assert sug["gain_pct"] == pytest.approx(1.10 / 0.85 - 1)
    assert len({s["feature_name"] for s in v["consider"]}) == len(v["consider"])  # deduplicated by feature
    levels = {x["feature_name"]: x for x in v["levels"]}
    assert levels["scene_cut_velocity"]["level"] == "medium" and levels["scene_cut_velocity"]["banded"]
    assert "SIMULATED" in v["note"] and "not causal" in v["note"]
    img = results.insights_view(_model_rows("image"), "image", "C1", _affinity())
    assert [b["kpi"] for b in img["kpis"]] == ["ctr", "cvr"]


def test_insights_view_uses_precomputed_ranking_when_given():
    recs = pd.DataFrame([{"creative_id": "C1", "kpi": "ctr", "segment_id": "S4", "score": 0.1, "expected_index": 1.1,
                          "n_levels": 3, "top_drivers": "", "rank": 1}])
    v = results.insights_view(_model_rows(), "video", "C1", _affinity(), kpis=("ctr",), recs=recs)
    assert v["kpis"][0]["ranking_source"] == "table"
    assert [s["segment_id"] for s in v["kpis"][0]["segments"]] == ["S4"]


def _view():
    rows = _model_rows()
    return {"fingerprint": results.fingerprint_view(rows, "video"),
            "insights": results.insights_view(rows, "video", "C1", _affinity(), kpis=("ctr",))}


def test_ask_context_for_an_upload_carries_levels_audiences_and_the_question():
    m = results.ask_context("Which segments?", {"title": "ad.mp4", "media_type": "video", "duration_s": 20.0,
                                                "creative_id": "UP-1"}, _view())
    assert m.startswith(results.ASK_CONTEXT_HEADER)
    assert "cta_mechanism=none" in m and "NEW upload" in m and "use only this profile" in m
    assert "Top audiences for CTR" in m and "SIMULATED" in m
    assert m.rstrip().endswith("Question: Which segments?")
    assert len(m) < 2500  # compact: Genie gets the profile, not the whole view


def test_ask_context_for_a_library_creative_names_its_id():
    m = results.ask_context("What should we change?", {"title": "Halo", "media_type": "image", "creative_id": "CR-0005",
                                                       "library_id": "CR-0005"}, _view())
    assert "library creative_id CR-0005" in m and "NEW upload" not in m
    m2 = results.ask_context("q?", {"title": "Halo", "media_type": "image", "creative_id": "CR-0005"}, _view())
    assert "library creative_id CR-0005" in m2


def test_sniff_and_check_upload():
    s = Settings()
    assert media.sniff(b"\xff\xd8\xff\xe0") == ("image", "image/jpeg")
    assert media.sniff(b"RIFF\x00\x00\x00\x00WEBPVP8 ") == ("image", "image/webp")
    assert media.sniff(b"\x00\x00\x00\x18ftypmp42") == ("video", "video/mp4")
    assert media.sniff(b"\x00\x00\x00\x14ftypqt  ") == ("video", "video/quicktime")
    assert media.check_upload("a.MOV", 100, b"\x00\x00\x00\x14ftypqt  ", s).mime_type == "video/quicktime"
    with pytest.raises(media.UploadRejected) as e:
        media.check_upload("a.mp4", 25 * 2**20, b"\x00\x00\x00\x18ftypisom", s)
    assert e.value.status == 413
    assert media.safe_filename("../../etc/My Ad (final).PNG") == "My_Ad_final.png"


def test_settings_volume_parts_and_tables():
    assert volume_parts("cat.sch.uploads") == ("cat", "sch", "uploads")
    assert volume_parts("/Volumes/cat/sch/uploads/x") == ("cat", "sch", "uploads")
    assert volume_parts("bad") is None
    s = Settings(uploads_volume="rd.demo.uploads", creatives_volume="rd.demo.creatives")
    assert (s.catalog, s.schema, s.uploads_dir) == ("rd", "demo", "/Volumes/rd/demo/uploads")
    assert s.table("creative_manifest") == "`rd`.`demo`.`creative_manifest`"
    with pytest.raises(RuntimeError):
        Settings().table("x")

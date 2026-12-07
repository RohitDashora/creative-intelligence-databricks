"""Hybrid frames mode: an image-only model gets still frames plus the tools' audio facts as text.

What the tools measure (energy, tempo, speech rate) is copied into the fingerprint (``filled_by = "tools"``) and never
scored as model accuracy; what the model judges from the transcript is tagged ``transcript``. The native-video and image
prompts must not change (registered prompt versions are matched by hash). No network: fake model client, mock backend.
"""

from __future__ import annotations

import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
os.environ.setdefault("DBDEMOS_TRACKER_DISABLED", "1")

from creative_intel import evaluate, prompt_variants  # noqa: E402
from creative_intel import fingerprint as fp  # noqa: E402
from creative_intel import taxonomy as tx  # noqa: E402

NOW = datetime(2026, 11, 30, 12, 0, tzinfo=timezone.utc)

# The production prompt text is matched by hash with the MLflow Prompt Registry: hybrid frames mode must not move it.
NATIVE_HASHES = {"fp-v1": "4a9d409cd04b", "fp-v2": "ee743cb91668", "fp-v2-fewshot": "7745adade878",
                 "fp-v3": "1eb1481742d6"}
PLAIN_FRAMES_HASH = "01c38f74ea44"  # frames without audio facts, 16 s, 8 frames: unchanged too


def measured_row(name, num=None, raw=None, applicable=True, evidence="measured", model="tool x"):
    f = tx.FEATURES_BY_NAME[name]
    if not applicable:
        return {"feature_name": name, "applicability": tx.NOT_APPLICABLE, "raw_value": None, "numeric_value": None,
                "normalized_score": None, "confidence": 1.0, "evidence": evidence, "model": model, "source": "measured"}
    return {"feature_name": name, "applicability": tx.APPLICABLE, "raw_value": raw if raw is not None else f"{num:g}",
            "numeric_value": num, "normalized_score": tx.normalize(f, num), "confidence": 1.0, "evidence": evidence,
            "model": model, "source": "measured"}


def facts_for(kind: str) -> dict:
    """speech_music | music_only | silent | no_audio, shaped like measure.measure_creative output."""
    seg = [{"start": 1.0, "end": 2.6, "text": "Run further with Halo."},
           {"start": 4.0, "end": 6.0, "text": "Shop now at halo dot com."}]
    if kind == "speech_music":
        rows = [measured_row("acoustic_energy", 0.56, json.dumps({"energy": 0.56, "bpm": 120.0})),
                measured_row("speech_rate", 150.0, evidence="faster-whisper (en): 10 words")]
        det = {"probe": {"has_audio": True}, "audio": {"energy": 0.56, "bpm": 120.0, "silent": False},
               "transcript": {"text": "Run further with Halo. Shop now at halo dot com.", "language": "en",
                              "word_count": 10, "speech_s": 4.0, "segments": seg}}
    elif kind == "music_only":
        rows = [measured_row("acoustic_energy", 0.7, json.dumps({"energy": 0.7, "bpm": 128.0})),
                measured_row("speech_rate", applicable=False, evidence="faster-whisper found no speech (0 words)")]
        det = {"probe": {"has_audio": True}, "audio": {"energy": 0.7, "bpm": 128.0, "silent": False},
               "transcript": {"text": "", "word_count": 0, "speech_s": 0.0, "segments": []}}
    elif kind == "silent":
        rows = [measured_row("acoustic_energy", 0.0, json.dumps({"energy": 0.0, "bpm": None}),
                             evidence="silent track (peak -90.0 dBFS < -60) -> energy 0, bpm null"),
                measured_row("speech_rate", applicable=False, evidence="silent track -> no speech")]
        det = {"probe": {"has_audio": True}, "audio": {"energy": 0.0, "bpm": None, "silent": True}}
    else:  # no audio stream
        rows = [measured_row("acoustic_energy", 0.0, json.dumps({"energy": 0.0, "bpm": None}),
                             evidence="no audio stream -> silent: energy 0, bpm null"),
                measured_row("speech_rate", applicable=False, evidence="no audio stream -> no speech")]
        det = {"probe": {"has_audio": False}}
    return fp.audio_facts(rows, det)


def frames_prompt(facts=None):
    return fp.build_prompt("video", 16.0, frame_times=fp.frame_times(16.0), audio_facts=facts)


def answer(**over):
    """A model answer for every feature the hybrid prompt can ask for (the tools' features are answered too:
    they must be ignored)."""
    vals = {"category": None, "boolean": True, "score": 0.5, "percent": 40, "seconds": 2.5, "wpm": 199,
            "bpm_energy": {"energy": 0.99, "bpm": 60}}
    out = {}
    for f in tx.features_for("video"):
        v = vals[f.output_type] if f.output_type != "category" else f.values[1]
        out[f.name] = {"applicable": True, "value": v, "confidence": 0.9, "evidence": f"at 1.0s {f.name}"}
    out["audio_architecture"]["value"] = "voiceover_music"
    out.update(over)
    return out


# ---------------------------------------------------------------------------------------------
# Prompt
# ---------------------------------------------------------------------------------------------
def test_native_and_image_prompts_are_byte_identical():
    for name, h in NATIVE_HASHES.items():
        k = prompt_variants.get(name).extract_kwargs()
        assert fp.prompt_hash(k.get("rubric_overrides"), k.get("exemplars")) == h, name
    import hashlib

    assert hashlib.sha256(frames_prompt().encode()).hexdigest()[:12] == PLAIN_FRAMES_HASH
    assert "Audio, measured by tools" not in fp.build_prompt("video", 16.0)
    with pytest.raises(ValueError):  # the native video has its sound: facts only apply to frames
        fp.build_prompt("video", 16.0, audio_facts=facts_for("speech_music"))


def test_prompt_block_carries_the_measurements_and_the_transcript():
    p = frames_prompt(facts_for("speech_music"))
    block = p[p.index("## Audio, measured by tools"):p.index("## Rules")]
    assert "Audio track: present" in block and "0.56" in block and "about 120 BPM" in block
    assert "10 words in 4.0 s of speech" in block and "150 words per minute" in block and "language en" in block
    assert '[1.0-2.6 s] "Run further with Halo."' in block and '[4.0-6.0 s] "Shop now at halo dot com."' in block
    assert "YOU CANNOT HEAR THE VIDEO" in p and "AUDIO IS NOT AVAILABLE" not in p
    # judged from the transcript: audio_architecture is requested, and a spoken call to action is allowed
    assert "### audio_architecture" in p and '"verbal"' in p
    # measured by the tools: never requested from the model
    assert "### speech_rate" not in p and "### acoustic_energy" not in p
    keys = p[p.index("Use exactly these keys:"):].split("\n")[0]
    assert "audio_architecture" in keys and "speech_rate" not in keys and "acoustic_energy" not in keys


def test_prompt_block_for_music_only_silent_and_no_audio():
    assert "Speech (Speech Rate): none detected" in frames_prompt(facts_for("music_only"))
    silent = frames_prompt(facts_for("silent"))
    assert "Audio track: present but silent" in silent and "Transcript" not in silent
    none = frames_prompt(facts_for("no_audio"))
    assert "Audio track: none: the file has no audio stream" in none and "Loudness" not in none


def test_long_transcripts_are_truncated():
    f = facts_for("speech_music")
    f["segments"] = [{"start": i, "end": i + 0.5, "text": "word " * 30} for i in range(60)]
    block = frames_prompt(f)
    assert "[... transcript truncated]" in block
    transcript = block[block.index("Transcript with times"):block.index("## Rules")]
    assert len(transcript) < fp.MAX_TRANSCRIPT_CHARS + 300


def test_requested_features():
    names = lambda fs: {f.name for f in fs}  # noqa: E731
    assert names(fp.requested_features("video", True)) & set(fp.AUDIO_FEATURES) == set()
    hybrid = names(fp.requested_features("video", True, audio_facts=True))
    assert hybrid & set(fp.AUDIO_FEATURES) == set(fp.TRANSCRIPT_FEATURES) == {"audio_architecture"}
    assert names(fp.requested_features("video")) >= set(fp.AUDIO_FEATURES)  # native: unchanged


# ---------------------------------------------------------------------------------------------
# Rows: the fill and the provenance
# ---------------------------------------------------------------------------------------------
def by_name(rows):
    return {r["feature_name"]: r for r in rows}


def test_speech_and_music_video_is_filled_by_tools_and_transcript():
    rows = fp.to_rows("CR-1", "video", answer(cta_mechanism={"applicable": True, "value": "verbal", "confidence": 0.8,
                                                             "evidence": "says shop now at 4.0s"}),
                      "system.ai.claude-sonnet-5-5", NOW, video_mode="frames", duration_s=16.0,
                      audio_facts=facts_for("speech_music"))
    assert list(rows[0]) == list(tx.FINGERPRINT_COLUMNS) and len(rows) == 18
    b = by_name(rows)
    ae, sr = b["acoustic_energy"], b["speech_rate"]
    assert ae["filled_by"] == sr["filled_by"] == "tools"
    assert json.loads(ae["raw_value"]) == {"energy": 0.56, "bpm": 120.0} and ae["numeric_value"] == 0.56  # not 0.99
    assert sr["numeric_value"] == 150.0 and sr["applicability"] == "applicable"  # the tools' 150, not the model's 199
    assert ae["is_approximate"] is False and ae["evidence"].startswith("Measured by tools")
    assert ae["source"] == "model"  # still part of the model fingerprint (catalog, dashboard read source = 'model')
    assert b["audio_architecture"]["filled_by"] == "transcript" and b["audio_architecture"]["raw_value"] == "voiceover_music"
    assert b["cta_mechanism"]["raw_value"] == "verbal" and b["cta_mechanism"]["filled_by"] == "transcript"
    assert b["hook_style"]["filled_by"] == "model"


def test_music_only_silent_and_image():
    b = by_name(fp.to_rows("CR-2", "video", answer(audio_architecture={"value": "music_only"}), "m", NOW,
                           video_mode="frames", duration_s=16.0, audio_facts=facts_for("music_only")))
    assert b["speech_rate"]["applicability"] == "not_applicable" and b["speech_rate"]["filled_by"] == "tools"
    assert b["speech_rate"]["raw_value"] is None and json.loads(b["acoustic_energy"]["raw_value"])["bpm"] == 128.0
    s = by_name(fp.to_rows("CR-3", "video", answer(audio_architecture={"value": "silent"}), "m", NOW,
                           video_mode="frames", duration_s=16.0, audio_facts=facts_for("silent")))
    assert s["acoustic_energy"]["numeric_value"] == 0.0 and s["audio_architecture"]["raw_value"] == "silent"
    # an image has no soundtrack: the audio features are not applicable whatever the facts say
    img = by_name(fp.to_rows("CR-4", "image", answer(), "m", NOW, video_mode="frames",
                             audio_facts=facts_for("speech_music")))
    assert all(img[n]["applicability"] == "not_applicable" and img[n]["filled_by"] == "model" for n in fp.AUDIO_FEATURES)


def test_without_facts_frames_mode_is_unchanged_and_a_missing_measurement_stays_unknown():
    b = by_name(fp.to_rows("CR-5", "video", answer(), "m", NOW, video_mode="frames", duration_s=16.0))
    assert all(b[n]["applicability"] == "unknown" and b[n]["filled_by"] == "model" for n in fp.AUDIO_FEATURES)
    assert b["cta_mechanism"]["filled_by"] == "model"
    f = facts_for("speech_music")
    f["measured"].pop("speech_rate")  # e.g. faster-whisper not installed
    b = by_name(fp.to_rows("CR-6", "video", answer(), "m", NOW, video_mode="frames", duration_s=16.0, audio_facts=f))
    assert b["speech_rate"]["applicability"] == "unknown" and b["speech_rate"]["filled_by"] == "tools"
    native = by_name(fp.to_rows("CR-7", "video", answer(), "m", NOW, video_mode="native", duration_s=16.0,
                                audio_facts=facts_for("speech_music")))  # native: the model heard it, facts ignored
    assert native["speech_rate"]["numeric_value"] == 199 and native["speech_rate"]["filled_by"] == "model"


def test_extract_one_sends_the_block_and_survives_failing_tools(monkeypatch):
    monkeypatch.setattr(fp, "sample_frames", lambda data, n_frames=8, duration_s=None, **_:
                        [(t, b"\xff\xd8jpg") for t in fp.frame_times(duration_s or 8.0, n_frames)])
    monkeypatch.setattr(fp, "_image_part", lambda data, mime: {"type": "image_url", "image_url": {"url": "x"}})
    calls = []

    def create(**kw):
        calls.append(kw)
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(answer())),
                                                        finish_reason="stop")])

    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    c = {"creative_id": "CR-8", "media_type": "video", "mime_type": "video/mp4", "duration_s": 16.0}
    rows, run = fp.extract_one(client, "system.ai.claude-sonnet-5-5", c, b"mp4", video_mode="auto",
                               audio_facts_for=lambda cr: facts_for("speech_music"))
    assert run["status"] == "ok" and run["video_mode"] == "frames"
    text = calls[0]["messages"][0]["content"][-1]["text"]
    assert "## Audio, measured by tools" in text
    assert by_name(rows)["speech_rate"]["filled_by"] == "tools"

    def broken(cr):
        raise RuntimeError("ffmpeg missing")

    rows, run = fp.extract_one(client, "system.ai.claude-sonnet-5-5", c, b"mp4", video_mode="frames",
                               audio_facts_for=broken)
    assert run["status"] == "ok" and "Audio, measured by tools" not in calls[-1]["messages"][0]["content"][-1]["text"]
    assert by_name(rows)["speech_rate"]["applicability"] == "unknown"


# ---------------------------------------------------------------------------------------------
# Evaluation: a measurement is never scored against itself
# ---------------------------------------------------------------------------------------------
def test_tool_filled_rows_are_left_out_of_model_accuracy():
    model = pd.DataFrame(fp.to_rows("CR-1", "video", answer(), "m", NOW, video_mode="frames", duration_s=16.0,
                                    audio_facts=facts_for("speech_music")))
    truth = pd.DataFrame([
        {**dict.fromkeys(tx.FINGERPRINT_COLUMNS), **measured_row("speech_rate", 150.0), "creative_id": "CR-1",
         "media_type": "video"},
        {**dict.fromkeys(tx.FINGERPRINT_COLUMNS), **measured_row("acoustic_energy", 0.56,
                                                                 json.dumps({"energy": 0.56, "bpm": 120.0})),
         "creative_id": "CR-1", "media_type": "video"},
        {**dict.fromkeys(tx.FINGERPRINT_COLUMNS), "creative_id": "CR-1", "media_type": "video",
         "feature_name": "audio_architecture", "applicability": "applicable", "raw_value": "voiceover_music",
         "source": "human"},
    ])
    comp = evaluate.compare(truth, model)
    assert set(comp["feature_name"]) == {"audio_architecture"}  # the tools' two rows are not model accuracy
    assert comp.iloc[0]["filled_by"] == "transcript" and bool(comp.iloc[0]["correct"])
    assert evaluate.tool_filled_keys(model) == {("CR-1", "acoustic_energy"), ("CR-1", "speech_rate")}
    # tables written before the column existed: nothing is excluded
    assert evaluate.tool_filled_keys(model.drop(columns=["filled_by"])) == set()


def test_quality_view_excludes_tool_rows_like_evaluate():
    sql = (ROOT / "src" / "metric_views" / "fingerprint_quality_base.sql").read_text()
    assert "WHERE NOT (m.filled_by <=> 'tools')" in sql and "m.filled_by AS model_filled_by" in sql


# ---------------------------------------------------------------------------------------------
# App: a live run in frames mode measures first and marks the values
# ---------------------------------------------------------------------------------------------
def test_live_run_in_frames_mode_fills_audio_from_the_measure_step(tmp_path):
    from fastapi.testclient import TestClient

    from webapp import results
    from webapp.main import create_app
    from webapp.mock_backend import MockBackend
    from webapp.settings import Settings

    s = Settings(use_mock=True, work_dir=str(tmp_path / "work"), uploads_volume="cat.sch.uploads",
                 creatives_volume="cat.sch.creatives", genie_space_id="space-test", warehouse_id="wh-1",
                 model="system.ai.claude-sonnet-5-5", video_mode="frames")
    os.makedirs(s.work_dir, exist_ok=True)
    with TestClient(create_app(s, MockBackend(s, delay_s=0.0))) as c:
        lib = c.get("/api/library").json()["items"]
        vid = next(x["creative_id"] for x in lib if x["media_type"] == "video")
        rid = c.post(f"/api/library/{vid}/runs", headers={"x-forwarded-email": "a@example.com"}).json()["run_id"]
        deadline = time.time() + 30
        while time.time() < deadline:
            run = c.get(f"/api/runs/{rid}").json()
            if run["done"]:
                break
            time.sleep(0.05)
        assert run["status"] == "done", run
        fpv = run["view"]["fingerprint"]
        assert fpv["hybrid_frames"] is True
        feats = {f["name"]: f for g in fpv["groups"] for f in g["features"]}
        assert feats["acoustic_energy"]["filled_by"] == "tools" and feats["speech_rate"]["filled_by"] == "tools"
        assert feats["audio_architecture"]["filled_by"] == "transcript" and feats["hook_style"]["filled_by"] == "model"
        fp_step = next(x for x in run["steps"] if x["key"] == "fingerprint")
        assert any("hybrid frames mode" in n for n in fp_step["notes"])
    # native mode: nothing is marked
    view = results.fingerprint_view(fp.to_rows("CR-9", "video", answer(), "m", NOW, duration_s=16.0), "video")
    assert view["hybrid_frames"] is False


def test_pages_mark_tool_and_transcript_values():
    an = (ROOT / "src" / "webapp" / "static" / "js" / "user_analyze.js").read_text()
    assert 'f.filled_by === "tools"' in an and "⚙ measured by tools" in an and "✎ from the transcript" in an
    assert "did not hear the sound" in an
    eng = (ROOT / "src" / "webapp" / "static" / "app.js").read_text()
    assert "Hybrid frames mode." in eng and "TOOLS_FILLED()" in eng and "FROM_TRANSCRIPT()" in eng

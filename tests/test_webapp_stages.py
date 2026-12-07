"""Stage visuals: stage data functions on real (generated) media, and the stage / asset endpoints (mock backend)."""

import io
import json
import os
import subprocess
import sys
import time

import numpy as np
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from fastapi.testclient import TestClient  # noqa: E402
from PIL import Image  # noqa: E402

from creative_intel import fingerprint, measure  # noqa: E402
from webapp import stages  # noqa: E402
from webapp.main import create_app  # noqa: E402
from webapp.mock_backend import MockBackend  # noqa: E402
from webapp.settings import Settings  # noqa: E402


def _video(path, seconds=3.0):
    """Two colour scenes with a hard cut at 1.5 s, plus a tone."""
    half = seconds / 2
    cmd = [measure._ffmpeg(), "-hide_banner", "-v", "error", "-y",
           "-f", "lavfi", "-i", f"color=c=red:size=160x120:rate=15:duration={half}",
           "-f", "lavfi", "-i", f"color=c=blue:size=160x120:rate=15:duration={half}",
           "-f", "lavfi", "-i", f"sine=frequency=440:duration={seconds}",
           "-filter_complex", "[0:v][1:v]concat=n=2:v=1:a=0[v]", "-map", "[v]", "-map", "2:a",
           "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(path)]
    subprocess.run(cmd, check=True, capture_output=True, timeout=120)
    return str(path)


def _png(path, w=2400, h=1200):
    im = Image.new("RGB", (w, h), (230, 120, 40))
    im.paste((30, 60, 200), (0, 0, w // 2, h))
    im.save(path, "PNG")
    return str(path)


def test_pixel_classes_match_measure_colour_stats(tmp_path):
    img = _png(tmp_path / "a.png", 300, 200)
    rgb = measure._image_pixels(img)
    _, stats = measure.color_tone(rgb)
    shares = stages._shares(stages.pixel_classes(rgb))
    assert all(abs(shares[k] - stats[k]) < 1e-3 for k in stages.CLASS_NAMES)
    vid = _video(tmp_path / "v.mp4")
    frames = measure._video_frames(vid, measure.probe(vid)["duration_s"])
    _, vstats = measure.color_tone(frames)
    pooled = stages._shares(np.concatenate([stages.pixel_classes(f).ravel() for f in frames]))
    assert all(abs(pooled[k] - vstats[k]) < 1e-3 for k in stages.CLASS_NAMES)


def test_image_model_input_downscales_and_request_is_truncated(tmp_path):
    data = open(_png(tmp_path / "big.png"), "rb").read()
    stage, assets = stages.image_model_input(data, "image/png")
    assert not stage["passthrough"] and max(stage["after"]["width"], stage["after"]["height"]) <= fingerprint.MAX_IMAGE_SIDE
    assert assets["model_input"][1] == "image/jpeg" and stage["base64_chars"] >= stage["after"]["bytes"]
    req = stages.request_stage("image", data, "image/png", None, "system.ai.x")
    body = json.loads(req["body"])
    parts = body["messages"][0]["content"]
    assert [p["type"] for p in parts] == ["image_url", "text"]
    assert "base64 chars" in parts[0]["image_url"]["url"] and len(parts[0]["image_url"]["url"]) < 200
    assert parts[1]["text"].startswith("<prompt:") and req["prompt"] == fingerprint.build_prompt("image")
    auto = [f["name"] for f in req["features"] if not f["requested"]]
    assert "speech_rate" in auto and "scene_cut_velocity" in auto and req["n_requested"] == 12


def test_video_stage_data(tmp_path):
    vid = _video(tmp_path / "v.mp4")
    c = {"media_type": "video", "duration_s": 3.0, "file_name": "v.mp4", "mime_type": "video/mp4"}
    inp = stages.input_stage(vid, c)
    assert inp["fps"] == 15 and inp["has_audio"] and inp["video_codec"] == "h264"
    mi, assets = stages.video_model_input(vid, c, n_frames=4)
    assert mi["native"]["within_limit"] and len(mi["frames_mode"]["frames"]) == 4 and "frame_0" in assets
    assert "AUDIO IS NOT AVAILABLE" in mi["frames_mode"]["prompt_creative"]
    strip, sassets = stages.filmstrip(vid, 3.0)
    assert len(strip) == len(sassets) >= 10 and all(a[0][:2] == b"\xff\xd8" for a in sassets.values())
    details, errors = {}, []
    rows = measure.measure_creative(vid, "V1", "video", ("scene_cut_velocity", "acoustic_energy"), details=details,
                                    errors=errors)
    by = {r["feature_name"]: r for r in rows}
    shots = stages.shots_stage(3.0, details["transitions"], strip, by["scene_cut_velocity"],
                               {"applicability": "applicable", "numeric_value": 1.5, "confidence": 0.7})
    assert shots["n_shots"] == 2 and abs(shots["shots"][0]["end"] - 1.5) < 0.2 and shots["model"]["implied_shots"] == 2.0
    audio = stages.audio_stage(vid, True, details["audio"], None, by, {})
    assert len(audio["envelope"]) == 60 and audio["measured_acoustic_energy"]["numeric_value"] is not None


def test_response_stage_raw_and_reconstructed():
    parsed = {"hook_style": {"applicable": True, "value": "bold_text", "confidence": 0.9, "evidence": "big headline"}}
    rows = fingerprint.to_rows("C1", "image", parsed, "m", None)
    live = stages.response_stage(rows, "```json\n" + json.dumps(parsed) + "\n```", "stop", {"total_tokens": 10})
    assert not live["reconstructed"] and live["n_keys"] == 1 and len(live["rows"]) == 18
    assert live["usage"]["total_tokens"] == 10
    rec = stages.response_stage(rows)
    assert rec["reconstructed"] and json.loads(rec["parsed_json"])["hook_style"]["value"] == "bold_text"
    assert "speech_rate" not in json.loads(rec["parsed_json"])  # not defined for images


@pytest.fixture
def client(tmp_path):
    s = Settings(use_mock=True, work_dir=str(tmp_path / "w"), uploads_volume="c.s.uploads", creatives_volume="c.s.creatives",
                 warehouse_id="w")
    os.makedirs(s.work_dir, exist_ok=True)
    with TestClient(create_app(s, MockBackend(s, delay_s=0.0))) as c:
        yield c


def _wait(c, url, key="status", timeout=60):
    deadline = time.time() + timeout
    while time.time() < deadline:
        d = c.get(url).json()
        if d.get(key) not in ("computing", "queued", "running") and d.get("done", True):
            return d
        time.sleep(0.1)
    raise AssertionError(d)


def test_live_run_stage_endpoints(client, tmp_path):
    buf = io.BytesIO()
    Image.new("RGB", (400, 300), (200, 30, 30)).save(buf, "PNG")
    run_id = client.post("/api/runs", files={"file": ("a.png", buf.getvalue(), "image/png")}).json()["run_id"]
    run = _wait(client, f"/api/runs/{run_id}", key="status")
    st = client.get(f"/api/runs/{run_id}/stages").json()
    assert {k for k, v in st["stage_status"].items() if v == "ready"} >= {"input", "model_input", "request", "response", "colour"}
    assert st["stages"]["response"]["raw"].startswith("```json") and run["stages_rev"] == st["stages_rev"]
    png = client.get(f"/api/runs/{run_id}/assets/colour_map")
    assert png.status_code == 200 and png.content[:4] == b"\x89PNG"
    assert client.get(f"/api/runs/{run_id}/assets/nope").status_code == 404

    vid = open(_video(tmp_path / "v.mp4"), "rb").read()
    run_id = client.post("/api/runs", files={"file": ("v.mp4", vid, "video/mp4")}).json()["run_id"]
    _wait(client, f"/api/runs/{run_id}", key="status")
    st = client.get(f"/api/runs/{run_id}/stages").json()
    ready = {k for k, v in st["stage_status"].items() if v == "ready"}
    assert ready >= {"input", "model_input", "request", "response", "filmstrip", "colour", "shots", "audio", "timeline"}, st["stage_status"]
    assert st["stages"]["shots"]["model"] is not None  # model estimate overlaid after the join
    assert client.get(f"/api/runs/{run_id}/assets/frame_0").content[:2] == b"\xff\xd8"


def test_library_stages_on_demand(client):
    for cid, keys in (("MK-0001", {"input", "model_input", "request", "response", "colour"}),
                      ("MK-0005", {"input", "model_input", "request", "response", "filmstrip", "shots", "audio", "colour",
                                   "timeline"})):
        first = client.get(f"/api/library/{cid}/stages").json()
        assert first["status"] in ("computing", "ready")
        d = _wait(client, f"/api/library/{cid}/stages")
        assert d["status"] == "ready", d
        assert {k for k, v in d["stage_status"].items() if v == "ready"} == keys, d["stage_status"]
        assert d["stages"]["response"]["reconstructed"] is True
    assert client.get("/api/library/MK-0005/assets/strip_0").content[:2] == b"\xff\xd8"
    assert client.get("/api/library/CR-404/stages").status_code == 404

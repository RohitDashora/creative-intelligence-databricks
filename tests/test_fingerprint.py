"""Tests for creative_intel.fingerprint. No network: every model call goes to a fake client."""

from __future__ import annotations

import base64
import io
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from creative_intel import fingerprint as fp  # noqa: E402
from creative_intel import taxonomy as tx  # noqa: E402

NOW = datetime(2026, 11, 15, 12, 0, tzinfo=timezone.utc)
IMAGE_ONLY_ABSENT = [f.name for f in tx.FEATURES if not f.applies_to("image")]


# ---------------------------------------------------------------------------------------------
# Helpers: media, canned answers, fake client
# ---------------------------------------------------------------------------------------------
def png_bytes(size=(64, 48), mode="RGB", color="red") -> bytes:
    buf = io.BytesIO()
    Image.new(mode, size, color).save(buf, format="PNG")
    return buf.getvalue()


def jpeg_bytes(size=(32, 32)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, "blue").save(buf, format="JPEG")
    return buf.getvalue()


def decode_data_url(url: str) -> tuple[str, bytes]:
    head, b64 = url.split(",", 1)
    return head[len("data:"):].split(";")[0], base64.b64decode(b64)


def valid_value(f: tx.Feature):
    return {"category": f.values[0] if f.values else None, "boolean": True, "score": 0.5,
            "percent": 40, "seconds": 2.5, "wpm": 150,
            "bpm_energy": {"energy": 0.7, "bpm": 120}}[f.output_type]


def good_answer(media_type: str, **overrides) -> dict:
    ans = {f.name: {"applicable": True, "value": valid_value(f), "confidence": 0.9,
                    "evidence": f"at 1.0s {f.name}"} for f in tx.features_for(media_type)}
    ans.update(overrides)
    return ans


def response(content, finish="stop"):
    return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=content),
                                                    finish_reason=finish)])


def gemini_parts(text: str) -> list:
    """Gemini via Unity Gateway: a list of parts, fenced JSON, extra keys."""
    return [{"type": "text", "text": f"```json\n{text}\n```", "thoughtSignature": "abc123=="}]


class FakeClient:
    """OpenAI-compatible: client.chat.completions.create(**kwargs). ``responder(kwargs)`` returns
    message content (str or parts), a full response object, or an exception to raise."""

    def __init__(self, responder):
        self.calls: list[dict] = []
        self.responder = responder
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        self.calls.append(kwargs)
        out = self.responder(kwargs)
        if isinstance(out, BaseException):
            raise out
        return out if hasattr(out, "choices") else response(out)


class HTTPError(Exception):
    def __init__(self, status_code, msg=""):
        super().__init__(f"Error code: {status_code} - {msg}")
        self.status_code = status_code


class APITimeoutError(Exception):  # same name as the openai class, no status code
    pass


def part_types(kwargs) -> list[str]:
    return [p["type"] for p in kwargs["messages"][0]["content"]]


def answer_for_request(kwargs) -> str:
    """Canned answer matching what was sent: image, native video, or frames."""
    types = part_types(kwargs)
    media = "video" if ("video_url" in types or types.count("image_url") > 1) else "image"
    return json.dumps(good_answer(media))


@pytest.fixture
def no_sleep(monkeypatch):
    delays = []
    monkeypatch.setattr(fp.time, "sleep", lambda s: delays.append(s))
    return delays


@pytest.fixture
def fake_frames(monkeypatch):
    def sampler(data, n_frames=8, duration_s=None, **_):
        return [(t, jpeg_bytes()) for t in fp.frame_times(duration_s or 8.0, n_frames)]
    monkeypatch.setattr(fp, "sample_frames", sampler)


@pytest.fixture(scope="module")
def tiny_mp4(tmp_path_factory) -> bytes:
    import imageio_ffmpeg

    out = tmp_path_factory.mktemp("vid") / "tiny.mp4"
    cmd = [imageio_ffmpeg.get_ffmpeg_exe(), "-hide_banner", "-loglevel", "error", "-f", "lavfi",
           "-i", "testsrc=size=320x240:rate=10", "-t", "2", "-c:v", "mpeg4", "-pix_fmt", "yuv420p",
           str(out)]
    subprocess.run(cmd, check=True, capture_output=True, timeout=60)
    return out.read_bytes()


# ---------------------------------------------------------------------------------------------
# Prompt
# ---------------------------------------------------------------------------------------------
def test_prompt_image_lists_only_image_features():
    p = fp.build_prompt("image")
    for f in tx.features_for("image"):
        assert f"### {f.name} " in p and f.definition in p
        for v in f.values:
            assert f'"{v}"' in p
    for name in IMAGE_ONLY_ABSENT:
        assert name not in p
    assert "% of canvas area" in p and "% of runtime" not in p
    assert '"applicable"' in p and "ONE JSON object" in p


def test_prompt_video_native_has_all_features_units_and_rules():
    p = fp.build_prompt("video", duration_s=15.0)
    for f in tx.FEATURES:
        assert f"### {f.name} " in p
        if f.unit.get("video"):
            assert f.unit["video"] in p
        assert ("[APPROXIMATE]" in p.split(f"### {f.name} ")[1].split("\n")[0]) == f.approximate
    assert "15.0 s" in p and "audio track" in p
    assert '"bpm"' in p and '"energy"' in p
    assert '"applicable": false' in p  # use not-applicable rather than guessing
    assert "best numeric estimate" in p  # approximate features
    assert "AUDIO IS NOT AVAILABLE" not in p


def test_prompt_frames_mode_states_audio_unavailable():
    times = fp.frame_times(16.0, 8)
    p = fp.build_prompt("video", 16.0, frame_times=times)
    assert "AUDIO IS NOT AVAILABLE" in p
    assert "1.0s, 3.0s" in p and "15.0s" in p
    for name in fp.AUDIO_FEATURES:
        assert name not in p
    assert '"verbal"' not in p  # audio-only label not offered
    assert len(fp.requested_features("video", frames_mode=True)) == 18 - len(fp.AUDIO_FEATURES)
    with pytest.raises(ValueError):
        fp.build_prompt("image", frame_times=[1.0])


# ---------------------------------------------------------------------------------------------
# Messages and media
# ---------------------------------------------------------------------------------------------
def test_messages_image_small_png_passes_through():
    data = png_bytes()
    msgs = fp.build_messages("image", data, "image/png")
    assert len(msgs) == 1 and msgs[0]["role"] == "user"
    parts = msgs[0]["content"]
    assert [p["type"] for p in parts] == ["image_url", "text"]
    mime, raw = decode_data_url(parts[0]["image_url"]["url"])
    assert mime == "image/png" and raw == data


def test_messages_large_image_is_downscaled_to_jpeg():
    data = png_bytes(size=(3000, 1200), mode="RGBA", color=(10, 200, 30, 128))
    msgs = fp.build_messages("image", data, "image/png")
    mime, raw = decode_data_url(msgs[0]["content"][0]["image_url"]["url"])
    assert mime == "image/jpeg"
    with Image.open(io.BytesIO(raw)) as im:
        assert im.format == "JPEG" and max(im.size) <= fp.MAX_IMAGE_SIDE
        assert im.size == (1568, 627)
    assert len(raw) <= fp.MAX_IMAGE_BYTES


def test_messages_native_video(monkeypatch):
    data = b"\x00\x00\x00\x18ftypmp42fake"
    parts = fp.build_messages("video", data, "video/mp4", 12.0)[0]["content"]
    assert [p["type"] for p in parts] == ["video_url", "text"]
    mime, raw = decode_data_url(parts[0]["video_url"]["url"])
    assert mime == "video/mp4" and raw == data
    assert "12.0 s" in parts[1]["text"]
    monkeypatch.setattr(fp, "MAX_VIDEO_BYTES", 4)
    with pytest.raises(ValueError, match="frames"):
        fp.build_messages("video", data, "video/mp4", 12.0)


def test_messages_frames_mode_structure(fake_frames):
    parts = fp.build_messages("video", b"mp4", "video/mp4", 16.0, video_mode="frames",
                              n_frames=4)[0]["content"]
    assert [p["type"] for p in parts] == ["text", "image_url"] * 4 + ["text"]
    labels = [p["text"] for p in parts[:-1:2]]
    assert labels == [f"Frame {i} of 4 at t={t:.1f}s:" for i, t in enumerate([2.0, 6.0, 10.0, 14.0], 1)]
    for p in parts[1:-1:2]:
        assert decode_data_url(p["image_url"]["url"])[0] == "image/jpeg"
    assert "AUDIO IS NOT AVAILABLE" in parts[-1]["text"]
    assert "video_url" not in json.dumps(parts)


def test_sample_frames_with_bundled_ffmpeg(tiny_mp4, tmp_path):
    frames = fp.sample_frames(tiny_mp4, n_frames=4, duration_s=2.0)
    assert [t for t, _ in frames] == [0.25, 0.75, 1.25, 1.75]
    for _, jpg in frames:
        with Image.open(io.BytesIO(jpg)) as im:
            assert im.format == "JPEG" and im.size == (320, 240)
    path = tmp_path / "v.mp4"
    path.write_bytes(tiny_mp4)
    assert fp.probe_duration(str(path)) == pytest.approx(2.0, abs=0.1)
    assert len(fp.sample_frames(tiny_mp4, n_frames=3)) == 3  # duration probed


# ---------------------------------------------------------------------------------------------
# Response parsing
# ---------------------------------------------------------------------------------------------
OBJ = {"hook_style": {"applicable": True, "value": "bold_text", "confidence": 0.8,
                      "evidence": "Headline {SALE} at 0.5s"}}
OBJ_TEXT = json.dumps(OBJ, indent=2)


@pytest.mark.parametrize("text", [
    OBJ_TEXT,
    f"```json\n{OBJ_TEXT}\n```",
    f"```\n{OBJ_TEXT}\n```",
    f"Here is the fingerprint:\n{OBJ_TEXT}\nLet me know if you need more.",
    f"Notes {{draft}} first.\n```json\n{OBJ_TEXT}\n```\ntrailing prose",
    f"I considered {{a, b}} carefully. {OBJ_TEXT}",
    OBJ_TEXT.replace('"evidence": "Headline {SALE} at 0.5s"', '"evidence": "Headline {SALE} at 0.5s",')
    .replace("}\n}", "},\n}"),
    json.dumps({"features": OBJ}),
])
def test_parse_response_is_tolerant(text):
    assert fp.parse_response(text) == OBJ


@pytest.mark.parametrize("text", ["", "   ", "Sorry, I cannot analyse this video.",
                                  '{"hook_style": ', '{"answer": 42}'])
def test_parse_response_rejects_non_fingerprints(text):
    with pytest.raises(ValueError):
        fp.parse_response(text)


def test_message_text_accepts_both_provider_shapes():
    # Claude: plain string
    assert fp.message_text("```json\n{}\n```") == "```json\n{}\n```"
    # Gemini: list of dict parts with extra keys
    assert fp.message_text(gemini_parts("{}")) == "```json\n{}\n```"
    # objects instead of dicts, non-text and thought parts ignored
    parts = [SimpleNamespace(type="text", text="A", thought=True),
             SimpleNamespace(type="text", text="B"),
             {"type": "image_url", "image_url": {"url": "x"}},
             {"type": "text", "text": "C"}]
    assert fp.message_text(parts) == "BC"
    assert fp.message_text(None) == ""


# ---------------------------------------------------------------------------------------------
# Rows
# ---------------------------------------------------------------------------------------------
def rows_by_name(rows):
    return {r["feature_name"]: r for r in rows}


def test_rows_image_schema_and_applicability():
    # model also (wrongly) answers audio and other video-only features for an image
    parsed = good_answer("video")
    rows = fp.to_rows("CR-0001", "image", parsed, "system.ai.gemini-4-carbon", NOW)
    assert len(rows) == 18 and [r["feature_name"] for r in rows] == list(tx.FEATURE_NAMES)
    for r in rows:
        assert tuple(r) == tx.FINGERPRINT_COLUMNS
        f = tx.FEATURES_BY_NAME[r["feature_name"]]
        assert r["source"] == "model" and r["model"] == "system.ai.gemini-4-carbon"
        assert r["prompt_version"] == tx.PROMPT_VERSION and r["extracted_at"] == NOW
        assert r["is_approximate"] is f.approximate
        assert r["feature_category"] == f.category and r["media_type"] == "image"
        if f.applies_to("image"):
            assert r["applicability"] == "applicable"
            assert r["unit"] == f.unit.get("image")
        else:
            assert r["applicability"] == "not_applicable"
            assert r["raw_value"] is None and r["numeric_value"] is None and r["unit"] is None
    by = rows_by_name(rows)
    assert by["brand_exposure_share"]["unit"] == "% of canvas area"
    assert by["hook_style"]["raw_value"] == "product_reveal" and by["hook_style"]["numeric_value"] is None


def test_rows_missing_null_and_not_applicable():
    parsed = good_answer("video")
    del parsed["hook_style"]
    parsed["visual_complexity"] = {"applicable": True, "value": None, "confidence": 0}
    parsed["direct_camera_engagement"] = {"applicable": False, "value": None, "confidence": 0.95,
                                          "evidence": "no people appear"}
    parsed["speech_rate"] = {"applicable": "false", "value": None}
    parsed["cta_timing"] = {"value": "not_applicable"}
    by = rows_by_name(fp.to_rows("CR-0002", "video", parsed, "m", NOW))
    assert by["hook_style"]["applicability"] == "unknown"
    assert by["hook_style"]["evidence"] == "missing from model response"
    assert by["visual_complexity"]["applicability"] == "unknown"
    assert by["visual_complexity"]["numeric_value"] is None
    dce = by["direct_camera_engagement"]
    assert dce["applicability"] == "not_applicable" and dce["confidence"] == 0.95
    assert dce["evidence"] == "no people appear" and dce["raw_value"] is None
    assert by["speech_rate"]["applicability"] == "not_applicable"
    assert by["cta_timing"]["applicability"] == "not_applicable"
    assert all(r["applicability"] == "unknown" for r in fp.to_rows("CR-0002", "video", None, "m", NOW))


def test_rows_invalid_category_label_is_unknown_with_raw_label():
    parsed = good_answer("image", hook_style={"applicable": True, "value": "giant_explosion",
                                              "confidence": 0.7, "evidence": "boom at 0s"},
                         dominant_color_tone={"value": "Dark Moody", "confidence": 0.6})
    by = rows_by_name(fp.to_rows("CR-0003", "image", parsed, "m", NOW))
    hs = by["hook_style"]
    assert hs["applicability"] == "unknown" and hs["raw_value"] is None and hs["confidence"] is None
    assert "giant_explosion" in hs["evidence"] and "boom at 0s" in hs["evidence"]
    assert by["dominant_color_tone"]["raw_value"] == "dark_moody"  # case/space normalised


def test_rows_numbers_clamped_and_normalized():
    parsed = good_answer(
        "video",
        on_screen_text_presence={"value": 140, "confidence": 85},
        brand_prominence={"value": -0.3, "confidence": 0.5},
        visual_complexity={"value": "0.65"},
        hero_product_presence={"value": "45%"},
        first_brand_mention={"value": 40},
        scene_cut_velocity={"value": 1.5},
        speech_rate={"value": 140},
        cta_timing={"value": "about twelve seconds"},
    )
    by = rows_by_name(fp.to_rows("CR-0004", "video", parsed, "m", NOW, duration_s=15.0))
    ost = by["on_screen_text_presence"]
    assert ost["numeric_value"] == 100.0 and ost["raw_value"] == "100"
    assert ost["normalized_score"] == 1.0 and ost["confidence"] == 0.85
    assert "clamped from 140" in ost["evidence"]
    assert by["brand_prominence"]["numeric_value"] == 0.0
    assert by["visual_complexity"]["numeric_value"] == 0.65
    assert by["visual_complexity"]["normalized_score"] == pytest.approx(0.65)
    assert by["hero_product_presence"]["numeric_value"] == 45.0
    assert by["hero_product_presence"]["normalized_score"] == pytest.approx(0.45)
    assert by["first_brand_mention"]["numeric_value"] == 15.0  # clamped to the runtime
    assert by["scene_cut_velocity"]["normalized_score"] == pytest.approx(0.15)
    assert by["speech_rate"]["normalized_score"] == pytest.approx(0.5)  # (140-60)/(220-60)
    assert by["speech_rate"]["unit"] == "words per minute"
    assert by["cta_timing"]["applicability"] == "unknown"
    for r in by.values():
        f = tx.FEATURES_BY_NAME[r["feature_name"]]
        if r["numeric_value"] is not None:
            assert r["normalized_score"] == tx.normalize(f, r["numeric_value"])


def test_rows_booleans_are_canonical():
    for value, expected in [(True, "true"), (False, "false"), ("yes", "true"), ("False", "false")]:
        parsed = good_answer("image", direct_camera_engagement={"value": value})
        r = rows_by_name(fp.to_rows("CR", "image", parsed, "m", NOW))["direct_camera_engagement"]
        assert r["applicability"] == "applicable" and r["raw_value"] == expected
        assert r["numeric_value"] is None
    parsed = good_answer("image", direct_camera_engagement={"value": "maybe"})
    r = rows_by_name(fp.to_rows("CR", "image", parsed, "m", NOW))["direct_camera_engagement"]
    assert r["applicability"] == "unknown" and "maybe" in r["evidence"]


def test_rows_acoustic_energy():
    def ae(value):
        parsed = good_answer("video", acoustic_energy={"value": value, "confidence": 0.6})
        return rows_by_name(fp.to_rows("CR", "video", parsed, "m", NOW))["acoustic_energy"]

    r = ae({"energy": 0.72, "bpm": 118.4})
    assert r["numeric_value"] == 0.72 and r["normalized_score"] == pytest.approx(0.72)
    assert json.loads(r["raw_value"]) == {"energy": 0.72, "bpm": 118}
    assert r["unit"] == "energy 0-1; tempo in BPM" and r["is_approximate"] is True
    assert json.loads(ae({"energy": 1.4, "bpm": None})["raw_value"]) == {"energy": 1.0, "bpm": None}
    assert json.loads(ae(0.3)["raw_value"]) == {"energy": 0.3, "bpm": None}
    assert ae({"bpm": 120})["applicability"] == "unknown"


def test_rows_frames_mode_forces_audio_unknown():
    parsed = good_answer("video", cta_mechanism={"value": "verbal", "confidence": 0.9})
    rows = fp.to_rows("CR-0005", "video", parsed, "m", NOW, video_mode="frames")
    by = rows_by_name(rows)
    for name in fp.AUDIO_FEATURES:
        assert by[name]["applicability"] == "unknown"
        assert by[name]["raw_value"] is None and by[name]["numeric_value"] is None
        assert by[name]["evidence"] == fp.AUDIO_UNAVAILABLE
    assert by["cta_mechanism"]["applicability"] == "unknown"
    assert by["hook_style"]["applicability"] == "applicable"
    native = rows_by_name(fp.to_rows("CR-0005", "video", parsed, "m", NOW, video_mode="native"))
    assert native["audio_architecture"]["applicability"] == "applicable"
    assert native["cta_mechanism"]["raw_value"] == "verbal"


# ---------------------------------------------------------------------------------------------
# Inference: extract_one / extract_batch
# ---------------------------------------------------------------------------------------------
CREATIVES = [
    {"creative_id": "CR-0001", "media_type": "image", "mime_type": "image/png", "duration_s": None},
    {"creative_id": "CR-0002", "media_type": "video", "mime_type": "video/mp4", "duration_s": 15.0},
    {"creative_id": "CR-0003", "media_type": "image", "mime_type": "image/jpeg", "duration_s": None},
]


def load_bytes(c):
    return png_bytes() if c["media_type"] == "image" else b"fake-mp4"


def test_extract_batch_ok_with_gemini_parts_and_claude_strings():
    for shape in (lambda t: gemini_parts(t), lambda t: f"```json\n{t}\n```"):
        client = FakeClient(lambda kw, shape=shape: shape(answer_for_request(kw)))
        rows, runs = fp.extract_batch(client, "system.ai.gemini-4-carbon", CREATIVES, load_bytes,
                                      max_workers=3, extracted_at=NOW)
        assert len(rows) == 54 and len(client.calls) == 3
        assert [r["creative_id"] for r in runs] == ["CR-0001", "CR-0002", "CR-0003"]
        for run in runs:
            assert tuple(run) == fp.RUN_COLUMNS
            assert run["status"] == "ok" and run["error"] is None and run["latency_s"] >= 0
            assert run["model"] == "system.ai.gemini-4-carbon"
            assert isinstance(run["started_at"], datetime)
        assert [r["video_mode"] for r in runs] == [None, "native", None]
        assert {r["extracted_at"] for r in rows} == {NOW}
        assert [r["creative_id"] for r in rows[::18]] == ["CR-0001", "CR-0002", "CR-0003"]
        video = [r for r in rows if r["creative_id"] == "CR-0002"]
        assert all(r["applicability"] == "applicable" for r in video)


def test_request_kwargs_defaults_and_flags():
    client = FakeClient(answer_for_request)
    fp.extract_one(client, "m", CREATIVES[0], png_bytes())
    kw = client.calls[0]
    assert kw["model"] == "m" and kw["max_tokens"] == fp.DEFAULT_MAX_TOKENS
    assert "temperature" not in kw and "response_format" not in kw
    fp.extract_one(client, "m", CREATIVES[0], png_bytes(), json_mode=True, temperature=0.0,
                   max_tokens=2000)
    kw = client.calls[1]
    assert kw["response_format"] == {"type": "json_object"}
    assert kw["temperature"] == 0.0 and kw["max_tokens"] == 2000


def test_flaky_client_is_retried_with_backoff(no_sleep):
    errors = [HTTPError(429, "rate limited"), HTTPError(503, "unavailable"), APITimeoutError("t/o")]

    def flaky(kw):
        return errors.pop(0) if errors else answer_for_request(kw)

    client = FakeClient(flaky)
    rows, run = fp.extract_one(client, "m", CREATIVES[1], b"mp4", retries=3, backoff_s=1.0)
    assert run["status"] == "ok" and len(rows) == 18 and len(client.calls) == 4
    assert len(no_sleep) == 3
    for attempt, delay in enumerate(no_sleep):  # exponential base + jitter in [0, backoff_s]
        assert 2 ** attempt <= delay <= 2 ** attempt + 1.0


def test_retries_exhausted_produce_failed_run_and_no_rows(no_sleep):
    client = FakeClient(lambda kw: HTTPError(503, "unavailable"))
    rows, runs = fp.extract_batch(client, "m", CREATIVES[:1], load_bytes, retries=2, backoff_s=0.0)
    assert rows == [] and len(client.calls) == 3
    assert runs[0]["status"] == "failed" and "503" in runs[0]["error"]


def test_bad_request_is_not_retried(no_sleep):
    msg = ("INVALID_PARAMETER_VALUE: Content type in user messages can only be 'text', "
           "'image_url', or 'document'")
    client = FakeClient(lambda kw: HTTPError(400, msg))
    rows, run = fp.extract_one(client, "system.ai.claude-sonnet-4-5", CREATIVES[1], b"mp4",
                               video_mode="native")
    assert rows == [] and len(client.calls) == 1 and no_sleep == []
    assert run["status"] == "failed" and "INVALID_PARAMETER_VALUE" in run["error"]
    assert run["video_mode"] == "native"


def test_is_transient():
    assert fp.is_transient(HTTPError(429)) and fp.is_transient(HTTPError(502))
    assert fp.is_transient(APITimeoutError()) and fp.is_transient(TimeoutError())
    assert fp.is_transient(SimpleNamespace(response=SimpleNamespace(status_code=504)))
    assert not fp.is_transient(HTTPError(400)) and not fp.is_transient(HTTPError(403))
    assert not fp.is_transient(ValueError("bad json"))


def test_invalid_label_client_keeps_run_ok_but_row_unknown():
    bad = good_answer("image", hook_style={"applicable": True, "value": "explosion", "confidence": 1})
    client = FakeClient(lambda kw: json.dumps(bad))
    rows, run = fp.extract_one(client, "m", CREATIVES[0], png_bytes())
    hs = rows_by_name(rows)["hook_style"]
    assert run["status"] == "ok" and hs["applicability"] == "unknown" and "explosion" in hs["evidence"]


def test_token_usage_recorded_in_run():
    ans = json.dumps(good_answer("image"))

    def with_usage(kw):
        r = response(ans)
        r.usage = SimpleNamespace(prompt_tokens=1800, completion_tokens=900, total_tokens=2700)
        return r

    _, run = fp.extract_one(FakeClient(with_usage), "m", CREATIVES[0], png_bytes())
    assert (run["prompt_tokens"], run["completion_tokens"], run["total_tokens"]) == (1800, 900, 2700)
    _, run = fp.extract_one(FakeClient(lambda kw: ans), "m", CREATIVES[0], png_bytes())
    assert run["status"] == "ok" and run["total_tokens"] is None  # provider didn't report usage
    assert set(fp.RUN_COLUMNS) == set(run)


def test_unparseable_and_truncated_responses_fail_without_rows():
    client = FakeClient(lambda kw: "I'm sorry, I can't analyse this creative.")
    rows, run = fp.extract_one(client, "m", CREATIVES[0], png_bytes())
    assert rows == [] and run["status"] == "failed" and "ValueError" in run["error"]

    half = json.dumps(good_answer("image"))[:300]
    client = FakeClient(lambda kw: response(half, finish="length"))
    rows, run = fp.extract_one(client, "m", CREATIVES[0], png_bytes(), max_tokens=100)
    assert rows == [] and "max_tokens=100" in run["error"]

    client = FakeClient(lambda kw: response([], finish="stop"))
    rows, run = fp.extract_one(client, "m", CREATIVES[0], png_bytes())
    assert rows == [] and run["status"] == "failed"


def test_load_bytes_failure_is_a_failed_run():
    def boom(c):
        raise FileNotFoundError(c["creative_id"])

    client = FakeClient(answer_for_request)
    rows, runs = fp.extract_batch(client, "m", CREATIVES, boom)
    assert rows == [] and client.calls == []
    assert all(r["status"] == "failed" and "FileNotFoundError" in r["error"] for r in runs)


def test_frames_mode_batch_sends_frames_and_forces_audio_unknown(fake_frames):
    # the model answers audio features anyway: they must still come out unknown
    client = FakeClient(lambda kw: json.dumps(good_answer("video")))
    rows, runs = fp.extract_batch(client, "system.ai.claude-sonnet-4-5", CREATIVES[1:2],
                                  load_bytes, video_mode="frames", n_frames=6)
    assert runs[0]["status"] == "ok" and runs[0]["video_mode"] == "frames"
    types = part_types(client.calls[0])
    assert "video_url" not in types and types.count("image_url") == 6
    by = rows_by_name(rows)
    assert all(by[n]["applicability"] == "unknown" for n in fp.AUDIO_FEATURES)
    assert by["hook_style"]["applicability"] == "applicable"


def test_auto_video_mode(fake_frames):
    assert fp.resolve_video_mode("auto", "system.ai.gemini-4-carbon") == "native"
    assert fp.resolve_video_mode("auto", "system.ai.claude-sonnet-4-5") == "frames"
    with pytest.raises(ValueError):
        fp.resolve_video_mode("audio", "m")
    client = FakeClient(answer_for_request)
    _, runs = fp.extract_batch(client, "system.ai.claude-sonnet-4-5", CREATIVES, load_bytes,
                               video_mode="auto")
    assert [r["video_mode"] for r in runs] == [None, "frames", None]
    assert all(r["status"] == "ok" for r in runs)

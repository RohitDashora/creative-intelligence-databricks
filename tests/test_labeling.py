import base64
import io
import json
import os
import subprocess
import sys
from types import SimpleNamespace

import pandas as pd
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from creative_intel import labeling as lb, reference, taxonomy as tx  # noqa: E402

PIL = pytest.importorskip("PIL")
from PIL import Image  # noqa: E402


# ------------------------------------------------------------------ label schemas
def test_label_schema_specs_follow_taxonomy():
    specs = lb.label_schema_specs()
    assert [s.name for s in specs] == list(lb.LABEL_FEATURES)
    by = {s.name: s for s in specs}
    for s in specs:
        f = tx.FEATURES_BY_NAME[s.name]
        assert s.type == "expectation" and s.enable_comment
        assert s.options[-1] == lb.CANT_TELL and len(set(s.options)) == len(s.options)
        if f.output_type == "category":
            assert s.options[: len(f.values)] == f.values
            for v in f.values:  # every option is explained in the instruction
                assert f"`{v}`" in s.instruction
        assert f.label in s.title
    assert by["direct_camera_engagement"].options == ("true", "false", "not_applicable", "cant_tell")
    assert "not_applicable" not in by["hook_style"].options
    assert "videos only" in by["audio_architecture"].title and by["audio_architecture"].media == ("video",)
    assert "talent_face`: a person or face leads." in by["hook_style"].instruction


def test_label_schema_specs_reject_numeric_features():
    with pytest.raises(ValueError):
        lb.label_schema_specs(("scene_cut_velocity",))


def test_option_descriptions_do_not_match_inside_other_values():
    pre, desc = lb.option_descriptions(tx.FEATURES_BY_NAME["audio_architecture"])
    d = dict(desc)
    assert d["music_only"] == "music without speech."
    assert d["voiceover_only"] == "narration without music."
    assert pre == ""


# ------------------------------------------------------------------ sampling
def _manifest():
    rows = []
    for coll, n, media in [("Prelinger", 18, "video"), ("CDC", 5, "video"), ("Blender", 4, "video"),
                           ("Navy", 1, "video"), ("NASA", 1, "video"), ("Contra", 35, "image"),
                           ("Wikimedia", 5, "image"), ("LoC", 3, "image"), ("Unsplash", 3, "image"),
                           ("AIC", 2, "image")]:
        for _ in range(n):
            rows.append({"creative_id": f"CR-{len(rows) + 1:04d}", "media_type": media, "collection": coll})
    return rows


def test_allocate():
    assert lb.allocate({"a": 18, "b": 5, "c": 4, "d": 1, "e": 1}, 10) == {"a": 4, "b": 2, "c": 2, "d": 1, "e": 1}
    assert lb.allocate({"a": 10, "b": 1}, 5) == {"a": 4, "b": 1}
    assert sum(lb.allocate({"a": 2, "b": 2, "c": 2}, 2).values()) == 2
    assert lb.allocate({"a": 2, "b": 1}, 10) == {"a": 2, "b": 1}  # capped by what exists
    assert lb.allocate({"a": 3}, 0) == {"a": 0}


def test_sample_creatives_is_stratified_and_deterministic():
    m = _manifest()
    s1, s2 = lb.sample_creatives(m), lb.sample_creatives(list(reversed(m)))
    assert [c["creative_id"] for c in s1] == [c["creative_id"] for c in s2]
    assert sum(c["media_type"] == "video" for c in s1) == 10
    assert sum(c["media_type"] == "image" for c in s1) == 10
    assert {c["collection"] for c in s1} == {r["collection"] for r in m}  # every collection represented
    assert [c["media_type"] for c in s1] == ["video"] * 10 + ["image"] * 10
    other = lb.sample_creatives(m, seed="another-seed")
    assert [c["creative_id"] for c in other] != [c["creative_id"] for c in s1]


def test_sample_creatives_include_and_unknown():
    m = _manifest()
    s = lb.sample_creatives(m, n_videos=3, n_images=2, include=["CR-0002"])
    ids = [c["creative_id"] for c in s]
    assert "CR-0002" in ids and len(ids) == 5
    with pytest.raises(ValueError):
        lb.sample_creatives(m, include=["CR-9999"])


# ------------------------------------------------------------------ media
def test_strip_times_hook_window_then_even():
    times = lb.strip_times(30.0, n_frames=12)
    assert len(times) == 12
    assert [t for t, hook in times if hook] == [0.5, 1.5, 2.5]
    ts = [t for t, _ in times]
    assert ts == sorted(ts) and ts[-1] < 30.0 and ts[3] > 3.0
    short = lb.strip_times(2.0, n_frames=12)
    assert len(short) == 4 and all(hook for _, hook in short)
    with pytest.raises(ValueError):
        lb.strip_times(0)


def test_fmt_time():
    assert lb.fmt_time(2.5) == "2.5s"
    assert lb.fmt_time(75.5) == "1:15.5"


def _frames(n, size=(640, 480)):
    return [(t, Image.new("RGB", size, (20 * i % 255, 100, 150))) for i, (t, _) in
            enumerate(lb.strip_times(20.0, n))]


def test_render_frame_strip_is_a_small_jpeg_grid():
    jpg = lb.render_frame_strip(_frames(12), header="CR-0001 - test", columns=4, tile_width=360)
    assert jpg[:2] == b"\xff\xd8" and len(jpg) <= 750_000
    with Image.open(io.BytesIO(jpg)) as im:
        assert im.width == 4 * (360 + 6) + 6
        assert im.height == 34 + 3 * (270 + 6) + 6
    with pytest.raises(ValueError):
        lb.render_frame_strip([])


def test_unicode_header_is_safe_with_any_font():
    from PIL import ImageFont

    assert lb.render_frame_strip(_frames(2), header="Flu – “serious”")[:2] == b"\xff\xd8"
    assert lb._drawable("Tears – 4:51–5:09", lb._font(16)) == "Tears - 4:51-5:09"
    if hasattr(ImageFont, "load_default_imagefont"):  # bitmap font of old Pillow: latin-1 only
        assert lb._drawable("Flu – “x” ☃", ImageFont.load_default_imagefont()) == 'Flu - "x" ?'


def test_image_data_uri_downscales_and_reencodes():
    buf = io.BytesIO()
    Image.new("RGBA", (3000, 2000), (255, 0, 0, 128)).save(buf, format="PNG")
    uri = lb.image_data_uri(buf.getvalue(), max_side=1280, max_bytes=200_000)
    assert uri.startswith("data:image/jpeg;base64,")
    data = base64.b64decode(uri.split(",", 1)[1])
    assert len(data) <= 200_000
    with Image.open(io.BytesIO(data)) as im:
        assert max(im.size) == 1280


def test_extract_frames_with_bundled_ffmpeg(tmp_path):
    imageio_ffmpeg = pytest.importorskip("imageio_ffmpeg")
    path = str(tmp_path / "t.mp4")
    out = subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-hide_banner", "-loglevel", "error", "-f", "lavfi",
                          "-i", "testsrc=duration=4:size=320x240:rate=10", "-pix_fmt", "yuv420p", path],
                         capture_output=True, timeout=60)
    assert out.returncode == 0, out.stderr
    times = [t for t, _ in lb.strip_times(4.0, n_frames=6)]
    frames = lb.extract_frames(path, times)
    assert [t for t, _ in frames] == times and frames[0][1].size == (320, 240)
    assert lb.render_frame_strip(frames, header="x")[:2] == b"\xff\xd8"


def test_volume_browser_url():
    url = lb.volume_browser_url("https://my-workspace.example.com/", "/Volumes/cat/sch/creatives/a.mp4", "123")
    assert url == "https://my-workspace.example.com/explore/data/volumes/cat/sch/creatives?o=123"
    assert lb.volume_browser_url("https://h", "not/a/volume") is None


# ------------------------------------------------------------------ trace content
VIDEO = {"creative_id": "CR-0005", "media_type": "video", "title": "Klear Floor Wax Commercial", "brand": "Klear",
         "format": "instream_landscape", "width": 640, "height": 480, "duration_s": 30.0,
         "volume_path": "/Volumes/c/s/creatives/klear.mp4", "source_url": "https://archive.org/details/x",
         "collection": "Prelinger", "excerpt_start_s": 2.0, "description": "should not be shown"}
IMAGE = {"creative_id": "CR-0034", "media_type": "image", "title": "Brill - square social ad", "brand": "Brill",
         "format": "feed_square", "width": 1568, "height": 1568, "volume_path": "/Volumes/c/s/creatives/b.png"}


def test_trace_request_video_has_strip_transcript_and_links_but_no_predictions():
    req = lb.trace_request(VIDEO, "data:image/jpeg;base64,AAAA", transcript=" Use new Klear. ",
                           volume_url="https://h/explore/data/volumes/c/s/creatives", frame_times=[0.5] * 12)
    (msg,) = req["messages"]
    assert msg["role"] == "user" and [p["type"] for p in msg["content"]] == ["text", "image_url", "text"]
    head, img, transcript = msg["content"]
    assert img["image_url"]["url"].startswith("data:image/jpeg;base64,")
    assert "CR-0005" in head["text"] and "30.0 s" in head["text"] and "12 frames" in head["text"]
    assert "/Volumes/c/s/creatives/klear.mp4" in head["text"] and "https://h/explore" in head["text"]
    assert "excerpt starting at 2.0s" in head["text"]
    assert '"Use new Klear."' in transcript["text"]
    blob = json.dumps(req)
    assert "should not be shown" not in blob
    for f in tx.FEATURE_NAMES:  # no feature names / predictions in what the labeler sees
        assert f not in blob
    assert lb.creative_id_from_request(blob) == "CR-0005"


def test_trace_request_image_and_response():
    req = lb.trace_request(IMAGE, "data:image/jpeg;base64,AAAA")
    content = req["messages"][0]["content"]
    assert [p["type"] for p in content] == ["text", "image_url"]
    assert "Transcript" not in json.dumps(req)
    resp = lb.trace_response(IMAGE)["messages"][0]
    assert resp["role"] == "assistant" and "videos only" in resp["content"]
    tags = lb.trace_tags(IMAGE, "sess")
    assert tags["creative_id"] == "CR-0034" and tags["labeling_session"] == "sess"
    assert all(isinstance(v, str) for v in tags.values())


# ------------------------------------------------------------------ assessments -> rows
def _a(name, value, who="ann@x.com", t=1_000, valid=True, source_type="HUMAN", rationale=None):
    return {"name": name, "value": value, "source_id": who, "source_type": source_type, "time_ms": t,
            "valid": valid, "rationale": rationale}


def test_assessments_to_rows_single_labeler():
    items = [{"creative_id": "CR-0005", "media_type": "video", "trace_id": "tr-1", "assessments": [
        _a("hook_style", "Bold Text", rationale="headline first"),
        _a("talent_presence", "single_person"),
        _a("direct_camera_engagement", True),
        _a("context_setting", "cant_tell"),          # -> no row
        _a("cta_mechanism", ["verbal"]),             # list value -> first
        _a("audio_architecture", "voiceover_music"),
        _a("core_message_appeal", "made_up"),        # invalid -> skipped
        _a("visual_complexity", "0.4"),              # not a label feature -> ignored
        _a("hook_style", "none", source_type="LLM_JUDGE"),  # not human -> ignored
    ]}]
    skipped = []
    rows = lb.assessments_to_rows(items, skipped=skipped)
    assert all(list(r) == list(tx.FINGERPRINT_COLUMNS) for r in rows)
    by = {r["feature_name"]: r for r in rows}
    assert set(by) == {"hook_style", "talent_presence", "direct_camera_engagement", "cta_mechanism",
                       "audio_architecture"}
    assert by["hook_style"]["raw_value"] == "bold_text" and "headline first" in by["hook_style"]["evidence"]
    assert by["direct_camera_engagement"]["raw_value"] == "true"
    assert by["cta_mechanism"]["raw_value"] == "verbal"
    r = by["hook_style"]
    assert (r["source"], r["model"], r["confidence"], r["applicability"]) == ("human", "ann@x.com", 1.0, "applicable")
    assert r["is_approximate"] is False and r["feature_category"] == "Visual and Pacing"
    assert r["extracted_at"].year == 1970 and r["prompt_version"] == lb.LABEL_SCHEMA_VERSION
    assert skipped == [{"creative_id": "CR-0005", "feature_name": "core_message_appeal", "value": "made_up",
                        "reason": "not an allowed option"}]


def test_assessments_to_rows_not_applicable_media_and_overrides():
    items = [{"creative_id": "CR-0034", "media_type": "image", "assessments": [
        _a("direct_camera_engagement", "not_applicable"),
        _a("audio_architecture", "music_only"),                     # video-only feature on an image
        _a("hook_style", "bold_text", t=1_000, valid=False),         # overridden
        _a("hook_style", "product_reveal", t=2_000),
        _a("talent_presence", "single_person", t=5_000),             # same labeler: latest wins
        _a("talent_presence", "none", t=3_000),
    ]}]
    by = {r["feature_name"]: r for r in lb.assessments_to_rows(items)}
    assert set(by) == {"direct_camera_engagement", "hook_style", "talent_presence"}
    assert by["direct_camera_engagement"]["applicability"] == "not_applicable"
    assert by["direct_camera_engagement"]["raw_value"] is None
    assert by["hook_style"]["raw_value"] == "product_reveal"
    assert by["talent_presence"]["raw_value"] == "single_person"


def test_assessments_to_rows_majority_vote():
    items = [{"creative_id": "CR-0001", "media_type": "video", "assessments": [
        _a("hook_style", "talent_face", who="a@x", t=1),
        _a("hook_style", "talent_face", who="b@x", t=2),
        _a("hook_style", "bold_text", who="c@x", t=9),
        _a("cta_mechanism", "verbal", who="a@x", t=1),      # 1-1 tie -> most recent answer
        _a("cta_mechanism", "url_text", who="b@x", t=5),
        _a("cta_mechanism", "cant_tell", who="c@x", t=7),   # cant_tell is not a vote
    ]}]
    by = {r["feature_name"]: r for r in lb.assessments_to_rows(items)}
    assert by["hook_style"]["raw_value"] == "talent_face" and by["hook_style"]["model"] == "human"
    assert by["hook_style"]["evidence"].startswith("2/3 labelers agree (a@x, b@x)")
    assert by["cta_mechanism"]["raw_value"] == "url_text"


def test_normalize_assessment_objects_and_dicts():
    obj = SimpleNamespace(name="hook_style", expectation=SimpleNamespace(value="bold_text"), feedback=None,
                          source=SimpleNamespace(source_type=SimpleNamespace(value="HUMAN"), source_id="a@x"),
                          rationale="why", last_update_time_ms=42, valid=None)
    assert lb.normalize_assessment(obj) == {"name": "hook_style", "value": "bold_text", "source_type": "HUMAN",
                                            "source_id": "a@x", "rationale": "why", "time_ms": 42, "valid": True}
    d = {"assessment_name": "cta_mechanism", "feedback": {"value": "button"},
         "source": {"source_type": "HUMAN", "source_id": "b@x"}, "create_time": "2026-11-16T10:00:00Z",
         "valid": False}
    n = lb.normalize_assessment(d)
    assert (n["name"], n["value"], n["source_id"], n["valid"]) == ("cta_mechanism", "button", "b@x", False)
    assert n["time_ms"] == 1794823200000
    # raw objects go straight into assessments_to_rows
    rows = lb.assessments_to_rows([{"creative_id": "CR-1", "media_type": "image", "assessments": [obj]}])
    assert rows[0]["raw_value"] == "bold_text"


def test_human_rows_feed_reference_coverage_and_precedence():
    items = [{"creative_id": "CR-0034", "media_type": "image",
              "assessments": [_a("core_message_appeal", "functional_benefit")]}]
    human = pd.DataFrame(lb.assessments_to_rows(items))
    dataset = pd.DataFrame([{**dict.fromkeys(tx.FINGERPRINT_COLUMNS), "creative_id": "CR-0034", "media_type": "image",
                             "feature_name": "core_message_appeal", "applicability": "applicable",
                             "raw_value": "emotional", "source": "dataset"}])
    labels = reference.reference_labels(dataset, human)
    assert labels.set_index("feature_name").loc["core_message_appeal", "raw_value"] == "functional_benefit"
    cov = reference.coverage(human, ["CR-0034", "CR-0035"]).set_index("feature_name")
    assert cov.loc["core_message_appeal", "n_human"] == 1
    assert cov.loc["hook_style", "status"] == "not_yet_evaluated"

"""Tests for creative_intel.measure on tiny synthetic media generated with the bundled ffmpeg.

No network and no model downloads: faster-whisper is replaced by a fake model. An opt-in real
speech-rate check (macOS ``say`` + faster-whisper) runs with ``MEASURE_REAL_WHISPER=1``.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import sys
import wave
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from creative_intel import evaluate  # noqa: E402
from creative_intel import measure as ms  # noqa: E402
from creative_intel import taxonomy as tx  # noqa: E402

NOW = datetime(2026, 11, 15, 12, 0, tzinfo=timezone.utc)
SR = 16000
SHOT_S = 2.0
# Five visually distinct 2 s shots joined with hard cuts (mandelbrot and testsrc2 move within the shot).
SHOTS = ["testsrc2", "smptebars", "color=c=0x2050c0", "mandelbrot", "rgbtestsrc"]


# ---------------------------------------------------------------------------------------------
# Synthetic media
# ---------------------------------------------------------------------------------------------
def ffmpeg(*args: str) -> None:
    subprocess.run([ms._ffmpeg(), "-hide_banner", "-loglevel", "error", "-y", *args], check=True)


def write_wav(path: Path, y: np.ndarray) -> Path:
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes((np.clip(y, -1, 1) * 32767).astype(np.int16).tobytes())
    return path


def click_track(bpm: float, dur: float) -> np.ndarray:
    y = np.zeros(int(dur * SR), np.float32)
    t = np.arange(int(0.01 * SR)) / SR
    click = 0.8 * np.sin(2 * np.pi * 1000 * t) * np.exp(-t * 300)
    for beat in np.arange(0, dur, 60.0 / bpm):
        i = int(beat * SR)
        y[i:i + len(click)] += click[: len(y) - i]
    return y


def cut_video(path: Path, audio: Path | None, gray: bool = False) -> Path:
    args, chains = [], []
    for i, src in enumerate(SHOTS):
        args += ["-f", "lavfi", "-i", f"{src}:s=320x240:r=25" if "=" in src else f"{src}=s=320x240:r=25"]
        chains.append(f"[{i}:v]trim=duration={SHOT_S},setpts=PTS-STARTPTS[v{i}]")
    graph = ";".join(chains) + ";" + "".join(f"[v{i}]" for i in range(len(SHOTS)))
    graph += f"concat=n={len(SHOTS)}:v=1:a=0,{'hue=s=0,' if gray else ''}format=yuv420p[v]"
    maps = ["-map", "[v]"]
    if audio is not None:
        args += ["-i", str(audio)]
        maps += ["-map", f"{len(SHOTS)}:a", "-c:a", "aac", "-shortest"]
    ffmpeg(*args, "-filter_complex", graph, *maps, "-c:v", "libx264", "-preset", "ultrafast", str(path))
    return path


def still_video(path: Path, audio: Path | None, color: str = "red", dur: float = 6.0) -> Path:
    args = ["-f", "lavfi", "-i", f"color=c={color}:s=160x120:r=25:d={dur}"]
    if audio is not None:
        args += ["-i", str(audio), "-c:a", "aac", "-shortest"]
    ffmpeg(*args, "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(path))
    return path


@pytest.fixture(scope="module")
def media(tmp_path_factory) -> dict[str, Path]:
    d = tmp_path_factory.mktemp("media")
    rng = np.random.default_rng(0)
    dur = SHOT_S * len(SHOTS)
    clicks = write_wav(d / "clicks120.wav", click_track(120, dur))
    silence = write_wav(d / "silence.wav", np.zeros(int(6 * SR), np.float32))
    noise = write_wav(d / "noise.wav", 0.1 * rng.standard_normal(int(8 * SR)).astype(np.float32))
    out = {
        "cuts": cut_video(d / "cuts.mp4", clicks),
        "cuts_bw": cut_video(d / "cuts_bw.mp4", None, gray=True),
        "silent": still_video(d / "silent.mp4", silence),
        "noise": still_video(d / "noise.mp4", noise, color="blue", dur=8.0),
        "no_audio": still_video(d / "no_audio.mp4", None, color="black"),
        "red_png": d / "red.png",
        "grey_png": d / "grey.png",
        "pastel_png": d / "pastel.png",
        "transparent_png": d / "transparent.png",
    }
    Image.new("RGB", (64, 48), (220, 30, 30)).save(out["red_png"])
    Image.new("RGB", (64, 48), (128, 128, 128)).save(out["grey_png"])
    Image.new("RGB", (64, 48), (255, 209, 220)).save(out["pastel_png"])
    Image.new("RGBA", (64, 48), (0, 0, 0, 0)).save(out["transparent_png"])  # fully transparent
    return out


def by_feature(rows: list[dict]) -> dict[str, dict]:
    return {r["feature_name"]: r for r in rows}


# ---------------------------------------------------------------------------------------------
# Fake faster-whisper
# ---------------------------------------------------------------------------------------------
def _segment(start, end, text, no_speech_prob=0.05, avg_logprob=-0.3):
    tokens = text.split()
    step = (end - start) / max(len(tokens), 1)
    words = [SimpleNamespace(word=" " + w, start=start + i * step, end=start + (i + 1) * step)
             for i, w in enumerate(tokens)]
    return SimpleNamespace(start=start, end=end, text=" " + text, words=words,
                           no_speech_prob=no_speech_prob, avg_logprob=avg_logprob)


class FakeWhisper:
    def __init__(self, segments):
        self.segments = segments
        self.calls = 0

    def transcribe(self, audio, **kwargs):
        self.calls += 1
        assert isinstance(audio, np.ndarray) and audio.dtype == np.float32
        assert kwargs.get("vad_filter") is True
        return iter(self.segments), SimpleNamespace(language="en", language_probability=0.99)


@pytest.fixture
def fake_whisper(monkeypatch):
    def install(segments):
        fake = FakeWhisper(segments)
        monkeypatch.setattr(ms, "speech_available", lambda: True)
        monkeypatch.setattr(ms, "_whisper", lambda size: fake)
        return fake
    return install


FIFTEEN = "one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen"


# ---------------------------------------------------------------------------------------------
# probe
# ---------------------------------------------------------------------------------------------
def test_probe_video_and_image(media):
    v = ms.probe(str(media["cuts"]))
    assert v["duration_s"] == pytest.approx(10.0, abs=0.1)
    assert (v["width"], v["height"], v["has_audio"]) == (320, 240, True)
    assert ms.probe(str(media["no_audio"]))["has_audio"] is False
    assert ms.probe(str(media["red_png"])) == {"duration_s": None, "width": 64, "height": 48, "has_audio": False}


def test_probe_unreadable_file_raises(tmp_path):
    bad = tmp_path / "bad.mp4"
    bad.write_bytes(b"not a video")
    with pytest.raises(RuntimeError):
        ms.probe(str(bad))


# ---------------------------------------------------------------------------------------------
# scene cut velocity
# ---------------------------------------------------------------------------------------------
def test_hard_cuts_every_two_seconds(media):
    cuts = ms.detect_cuts(str(media["cuts"]))
    assert cuts == pytest.approx([2.0, 4.0, 6.0, 8.0], abs=0.1)
    row = by_feature(ms.measure_creative(str(media["cuts"]), "C1", "video", ["scene_cut_velocity"],
                                         extracted_at=NOW))["scene_cut_velocity"]
    assert row["numeric_value"] == pytest.approx(SHOT_S, abs=0.1)
    assert row["normalized_score"] == pytest.approx(0.2, abs=0.01)
    assert "4 cuts" in row["evidence"] and "5 shots" in row["evidence"]


def test_cuts_detected_in_black_and_white(media):
    assert len(ms.detect_cuts(str(media["cuts_bw"]))) == 4


def test_single_shot_video(media):
    row = by_feature(ms.measure_creative(str(media["silent"]), "C1", "video", ["scene_cut_velocity"]))
    assert row["scene_cut_velocity"]["numeric_value"] == pytest.approx(6.0, abs=0.1)


def test_hard_cuts_are_reported_as_cuts(media):
    transitions: list = []
    ms.detect_cuts(str(media["cuts"]), transitions=transitions)
    assert [t["kind"] for t in transitions] == ["cut"] * 4
    det: dict = {}
    ms.measure_creative(str(media["cuts"]), "C1", "video", ["scene_cut_velocity"], details=det)
    assert det["transitions"] == transitions and det["shots"] == 5
    assert ms.METHOD_VERSION in by_feature(ms.measure_creative(
        str(media["cuts"]), "C1", "video", ["scene_cut_velocity"]))["scene_cut_velocity"]["model"]


# Gradual transitions and false-positive traps, generated with ffmpeg (xfade = crossfade / wipes).
def _xfade(path: Path, colors: list[str], transitions: list[str], dur: float, offsets: list[float],
           seg: float) -> Path:
    args = []
    for c in colors:
        args += ["-f", "lavfi", "-i", f"color=c={c}:s=320x240:r=25:d={seg}"]
    chain, prev = [], "0:v"
    for k, (tr, off) in enumerate(zip(transitions, offsets), start=1):
        out = f"x{k}"
        chain.append(f"[{prev}][{k}:v]xfade=transition={tr}:duration={dur}:offset={off}[{out}]")
        prev = out
    ffmpeg(*args, "-filter_complex", ";".join(chain) + f";[{prev}]format=yuv420p[v]", "-map", "[v]",
           "-c:v", "libx264", "-preset", "ultrafast", str(path))
    return path


@pytest.fixture(scope="module")
def transitions_media(tmp_path_factory) -> dict[str, Path]:
    d = tmp_path_factory.mktemp("transitions")
    out = {
        # red -> blue -> green, 1 s crossfades at 3-4 s and 7-8 s (centres 3.5 and 7.5)
        "dissolve": _xfade(d / "dissolve.mp4", ["0xc03020", "0x2050c0", "0x30a040"], ["fade", "fade"],
                           1.0, [3.0, 7.0], 5.0),
        # animated graphic transitions, 0.5 s each, centres 3.25, 6.75, 10.25 s
        "wipes": _xfade(d / "wipes.mp4", ["0xf0c020", "0x2050c0", "0xe0e0e0", "0x802080"],
                        ["wipeleft", "circleopen", "slideup"], 0.5, [3.0, 6.5, 10.0], 4.0),
    }
    # textured crossfade: moving test pattern dissolving into colour bars at 3-4 s
    out["dissolve_textured"] = d / "dissolve_textured.mp4"
    ffmpeg("-f", "lavfi", "-i", "testsrc2=s=320x240:r=25:d=4", "-f", "lavfi", "-i", "smptebars=s=320x240:r=25:d=4",
           "-filter_complex", "[0][1]xfade=transition=dissolve:duration=1:offset=3,format=yuv420p[v]",
           "-map", "[v]", "-c:v", "libx264", "-preset", "ultrafast", str(out["dissolve_textured"]))
    # fade from black, fade-out -> 0.6 s black -> fade-in, fade to black at the end: one shot change
    out["fade_black"] = d / "fade_black.mp4"
    ffmpeg("-f", "lavfi", "-i", "smptebars=s=320x240:r=25:d=3", "-f", "lavfi", "-i", "color=c=black:s=320x240:r=25:d=0.6",
           "-f", "lavfi", "-i", "rgbtestsrc=s=320x240:r=25:d=3", "-filter_complex",
           "[0]fade=t=in:st=0:d=0.5,fade=t=out:st=2.5:d=0.5[a];[2]fade=t=in:st=0:d=0.5,fade=t=out:st=2.5:d=0.5[b];"
           "[a][1][b]concat=n=3:v=1:a=0,format=yuv420p[v]", "-map", "[v]", "-c:v", "libx264", "-preset", "ultrafast",
           str(out["fade_black"]))
    # one shot with a 2-frame white flash at 2 s and a 1-frame black frame at 4 s (not cuts)
    out["flash"] = d / "flash.mp4"
    ffmpeg("-f", "lavfi", "-i", "smptebars=s=320x240:r=25:d=6", "-vf",
           "drawbox=c=white:t=fill:enable='between(t,2,2.07)',drawbox=c=black:t=fill:enable='between(t,4,4.03)',"
           "format=yuv420p", "-c:v", "libx264", "-preset", "ultrafast", str(out["flash"]))
    # one shot with heavy temporal grain and strong brightness + contrast flicker (old film)
    out["flicker"] = d / "flicker.mp4"
    ffmpeg("-f", "lavfi", "-i", "smptehdbars=s=320x240:r=25:d=8", "-vf",
           "noise=alls=40:allf=t+u,eq=brightness='0.08*sin(2*PI*t*7)':contrast='1+0.15*sin(2*PI*t*3)':eval=frame,"
           "format=yuv420p", "-c:v", "libx264", "-preset", "ultrafast", str(out["flicker"]))
    out["flicker_bw"] = d / "flicker_bw.mp4"
    ffmpeg("-i", str(out["flicker"]), "-vf", "hue=s=0,format=yuv420p", "-c:v", "libx264", "-preset", "ultrafast",
           str(out["flicker_bw"]))
    # camera moves within one shot: a pan across a textured picture and a slow zoom
    rng = np.random.default_rng(1)
    pic = np.asarray(Image.fromarray((rng.random((45, 160, 3)) * 255).astype(np.uint8)).resize((1280, 360), Image.BICUBIC))
    Image.fromarray(pic).save(d / "picture.png")
    out["pan"] = d / "pan.mp4"
    ffmpeg("-loop", "1", "-framerate", "25", "-i", str(d / "picture.png"), "-t", "8", "-vf",
           "crop=480:360:x='t*100':y=0,scale=320:240,format=yuv420p", "-c:v", "libx264", "-preset", "ultrafast",
           str(out["pan"]))
    out["zoom"] = d / "zoom.mp4"
    ffmpeg("-loop", "1", "-framerate", "25", "-i", str(d / "picture.png"), "-t", "6", "-vf",
           "crop=640:360:x=0:y=0,zoompan=z='1+0.08*on/25':d=1:s=320x240:fps=25,format=yuv420p", "-c:v", "libx264",
           "-preset", "ultrafast", str(out["zoom"]))
    return out


@pytest.mark.parametrize("key, centres", [("dissolve", [3.5, 7.5]), ("dissolve_textured", [3.5]),
                                          ("wipes", [3.25, 6.75, 10.25])])
def test_gradual_transitions_count_once(transitions_media, key, centres):
    transitions: list = []
    cuts = ms.detect_cuts(str(transitions_media[key]), transitions=transitions)
    assert cuts == pytest.approx(centres, abs=0.15)
    assert [t["kind"] for t in transitions] == ["gradual"] * len(centres)


def test_dissolve_row_counts_three_shots(transitions_media):
    det: dict = {}
    row = by_feature(ms.measure_creative(str(transitions_media["dissolve"]), "D1", "video", ["scene_cut_velocity"],
                                         details=det))["scene_cut_velocity"]
    duration = det["probe"]["duration_s"]
    assert det["shots"] == 3 and row["numeric_value"] == pytest.approx(duration / 3, abs=0.01)
    assert "2 cuts (0 hard, 2 gradual" in row["evidence"] and "3 shots" in row["evidence"]


def test_fade_through_black_is_one_shot_change(transitions_media):
    cuts = ms.detect_cuts(str(transitions_media["fade_black"]))  # leader / tail fades are not shots
    assert len(cuts) == 1 and 2.5 <= cuts[0] <= 4.2


@pytest.mark.parametrize("key", ["flash", "flicker", "flicker_bw", "pan", "zoom"])
def test_no_false_cuts_within_one_shot(transitions_media, key):
    assert ms.detect_cuts(str(transitions_media[key])) == []


# ---------------------------------------------------------------------------------------------
# dominant colour tone
# ---------------------------------------------------------------------------------------------
@pytest.mark.parametrize("rgb, label", [
    ((220, 30, 30), "warm"), ((250, 140, 20), "warm"), ((30, 60, 200), "cool"), ((40, 160, 60), "cool"),
    ((128, 128, 128), "neutral"), ((250, 250, 250), "neutral"), ((235, 220, 190), "neutral"),
    ((5, 5, 5), "dark_moody"), ((10, 20, 60), "dark_moody"), ((255, 209, 220), "pastel"),
    ((174, 198, 230), "pastel"),
])
def test_color_tone_swatches(rgb, label):
    assert ms.color_tone(np.full((32, 32, 3), rgb, np.uint8))[0] == label


def _stripes(parts):
    rows = [c for c, n in parts for _ in range(n)]
    return np.array(rows, np.uint8).reshape(-1, 1, 3).repeat(8, axis=1)


def test_color_tone_mixtures():
    rainbow = _stripes([((230, 30, 30), 20), ((240, 200, 30), 20), ((40, 180, 60), 20),
                        ((30, 80, 220), 20), ((160, 40, 180), 20)])
    assert ms.color_tone(rainbow)[0] == "vibrant_multicolor"
    assert ms.color_tone(_stripes([((220, 30, 30), 35), ((250, 250, 250), 65)]))[0] == "warm"
    assert ms.color_tone(_stripes([((220, 30, 30), 10), ((250, 250, 250), 90)]))[0] == "neutral"
    # black-and-white footage: neutral or dark_moody depending on brightness
    assert ms.color_tone(_stripes([((20, 20, 20), 35), ((110, 110, 110), 35), ((200, 200, 200), 30)]))[0] == "neutral"
    assert ms.color_tone(_stripes([((15, 15, 15), 70), ((150, 150, 150), 30)]))[0] == "dark_moody"


@pytest.mark.parametrize("key, label", [("red_png", "warm"), ("grey_png", "neutral"),
                                        ("pastel_png", "pastel"), ("transparent_png", "neutral")])
def test_image_color_rows(media, key, label):
    rows = ms.measure_creative(str(media[key]), "IMG", "image", extracted_at=NOW)
    assert [r["feature_name"] for r in rows] == ["dominant_color_tone"]  # nothing else applies to images
    assert rows[0]["raw_value"] == label and rows[0]["numeric_value"] is None
    assert rows[0]["unit"] is None and "HSV pixel shares" in rows[0]["evidence"]


def test_video_color_aggregates_frames(media):
    assert by_feature(ms.measure_creative(str(media["silent"]), "V", "video", ["dominant_color_tone"]))[
        "dominant_color_tone"]["raw_value"] == "warm"
    assert by_feature(ms.measure_creative(str(media["no_audio"]), "V", "video", ["dominant_color_tone"]))[
        "dominant_color_tone"]["raw_value"] == "dark_moody"
    det: dict = {}
    bw = by_feature(ms.measure_creative(str(media["cuts_bw"]), "V", "video", ["dominant_color_tone"], details=det))
    assert bw["dominant_color_tone"]["raw_value"] in ("neutral", "dark_moody")
    assert det["color"]["warm"] + det["color"]["cool"] < 0.05
    assert "frames" in bw["dominant_color_tone"]["evidence"]


# ---------------------------------------------------------------------------------------------
# acoustic energy and tempo
# ---------------------------------------------------------------------------------------------
def test_click_track_120_bpm(media):
    row = by_feature(ms.measure_creative(str(media["cuts"]), "C1", "video", ["acoustic_energy"]))["acoustic_energy"]
    raw = json.loads(row["raw_value"])
    assert raw["bpm"] == pytest.approx(120, abs=5)
    assert 0.0 < raw["energy"] < 1.0 and row["numeric_value"] == raw["energy"]
    assert "BPM" in row["evidence"] and "dBFS" in row["evidence"]


def test_numpy_tempo_fallback(media, monkeypatch):
    monkeypatch.setattr(ms, "_librosa", lambda: None)
    prof = ms.acoustic_profile(ms.load_audio(str(media["cuts"])))
    assert prof["tempo_method"] == "numpy onset autocorrelation"
    assert prof["bpm"] == pytest.approx(120, abs=5)
    for bpm in (90, 150):
        assert ms.acoustic_profile(click_track(bpm, 10))["bpm"] == pytest.approx(bpm, abs=5)


def test_silent_track_energy_zero_bpm_null(media):
    row = by_feature(ms.measure_creative(str(media["silent"]), "C1", "video", ["acoustic_energy"]))["acoustic_energy"]
    assert json.loads(row["raw_value"]) == {"energy": 0.0, "bpm": None}
    assert row["numeric_value"] == 0.0 and "silent" in row["evidence"]


def test_no_audio_stream_is_silent(media):
    rows = by_feature(ms.measure_creative(str(media["no_audio"]), "C1", "video",
                                          ["acoustic_energy", "speech_rate"]))
    assert json.loads(rows["acoustic_energy"]["raw_value"]) == {"energy": 0.0, "bpm": None}
    assert rows["speech_rate"]["applicability"] == tx.NOT_APPLICABLE
    assert "no audio stream" in rows["speech_rate"]["evidence"]


def test_noise_has_no_clear_beat(media):
    row = by_feature(ms.measure_creative(str(media["noise"]), "C1", "video", ["acoustic_energy"]))["acoustic_energy"]
    raw = json.loads(row["raw_value"])
    assert raw["bpm"] is None and raw["energy"] > 0.3
    assert "no clear beat" in row["evidence"]


def test_energy_row_confidence_follows_pulse_clarity(media):
    clear = by_feature(ms.measure_creative(str(media["cuts"]), "C1", "video", ["acoustic_energy"]))["acoustic_energy"]
    noisy = by_feature(ms.measure_creative(str(media["noise"]), "C1", "video", ["acoustic_energy"]))["acoustic_energy"]
    silent = by_feature(ms.measure_creative(str(media["silent"]), "C1", "video", ["acoustic_energy"]))["acoustic_energy"]
    assert clear["confidence"] == 1.0 and silent["confidence"] == 1.0
    assert noisy["confidence"] == 0.5 and "weak pulse" in noisy["evidence"]
    for row in (clear, noisy):
        assert row["is_approximate"] is False
        assert "RMS loudness" in row["evidence"] and "not perceived intensity" in row["evidence"]
        assert "bpm is low-confidence when speech and music are mixed" in row["evidence"]
    assert [ms.tempo_confidence(c) for c in (0.95, 0.6, 0.45, 0.3, 0.0)] == [1.0, 1.0, 0.75, 0.5, 0.5]


def test_steady_tone_has_no_beat():
    tone = 0.3 * np.sin(2 * np.pi * 440 * np.arange(8 * SR) / SR).astype(np.float32)
    assert ms.acoustic_profile(tone)["bpm"] is None


def test_energy_mapping():
    lo, hi = ms.ENERGY_DB_RANGE
    for db, expected in ((lo - 10, 0.0), (lo, 0.0), ((lo + hi) / 2, 0.5), (hi, 1.0), (hi + 5, 1.0)):
        amp = 10 ** (db / 20) * np.sqrt(2)  # sine with RMS = db
        y = (amp * np.sin(2 * np.pi * 300 * np.arange(SR) / SR)).astype(np.float32)
        assert ms.loudness(y)["energy"] == pytest.approx(expected, abs=0.01)


# ---------------------------------------------------------------------------------------------
# speech rate (mocked faster-whisper)
# ---------------------------------------------------------------------------------------------
def test_speech_time_merges_short_pauses():
    segs = [{"start": 0.0, "end": 5.0}, {"start": 5.5, "end": 10.0}, {"start": 20.0, "end": 22.0}]
    assert ms.speech_time(segs) == pytest.approx(5.0 + 0.5 + 4.5 + 2.0)


def test_speech_rate_from_transcript(media, fake_whisper):
    fake = fake_whisper([
        _segment(0.0, 5.0, FIFTEEN),
        _segment(5.5, 10.0, FIFTEEN),
        _segment(10.0, 12.0, "Thank you.", no_speech_prob=0.9, avg_logprob=-1.5),  # hallucination: dropped
    ])
    det: dict = {}
    row = by_feature(ms.measure_creative(str(media["cuts"]), "C1", "video", ["speech_rate"], details=det))["speech_rate"]
    assert fake.calls == 1
    # 30 words over 5 + 0.5 (pause) + 4.5 s = 10 s -> 180 WPM
    assert row["applicability"] == tx.APPLICABLE
    assert row["numeric_value"] == pytest.approx(180.0)
    assert row["raw_value"] == "180" and row["unit"] == "words per minute"
    assert row["normalized_score"] == pytest.approx((180 - 60) / 160)
    assert row["model"].startswith("faster-whisper")
    t = det["transcript"]
    assert t["word_count"] == 30 and t["speech_s"] == pytest.approx(10.0) and len(t["segments"]) == 2
    assert t["text"].startswith("one two")


def test_no_speech_is_not_applicable(media, fake_whisper):
    fake_whisper([_segment(0.0, 1.0, "Hmm.")])  # a single word is not measurable speech
    row = by_feature(ms.measure_creative(str(media["cuts"]), "C1", "video", ["speech_rate"]))["speech_rate"]
    assert row["applicability"] == tx.NOT_APPLICABLE
    assert row["raw_value"] is None and row["numeric_value"] is None and row["confidence"] == 1.0
    assert "no speech" in row["evidence"]


def test_silent_track_skips_whisper(media, fake_whisper):
    fake = fake_whisper([_segment(0.0, 5.0, FIFTEEN)])
    row = by_feature(ms.measure_creative(str(media["silent"]), "C1", "video", ["speech_rate"]))["speech_rate"]
    assert row["applicability"] == tx.NOT_APPLICABLE and fake.calls == 0


def test_transcribe_helper(media, fake_whisper):
    fake_whisper([_segment(1.0, 4.0, FIFTEEN)])
    t = ms.transcribe(str(media["cuts"]))
    assert t["word_count"] == 15 and t["speech_s"] == pytest.approx(3.0) and t["language"] == "en"


def test_missing_faster_whisper_skips_feature(media, monkeypatch, caplog):
    monkeypatch.setattr(ms, "speech_available", lambda: False)
    monkeypatch.setattr(ms, "_WARNED", set())
    with caplog.at_level(logging.WARNING, logger=ms.log.name):
        rows = ms.measure_creative(str(media["cuts"]), "C1", "video")
    assert "speech_rate" not in by_feature(rows)
    assert set(by_feature(rows)) == {"scene_cut_velocity", "dominant_color_tone", "acoustic_energy"}
    assert "faster-whisper is not installed" in caplog.text


# ---------------------------------------------------------------------------------------------
# rows, batch, evaluation compatibility
# ---------------------------------------------------------------------------------------------
def test_row_schema(media, fake_whisper):
    fake_whisper([_segment(0.0, 5.0, FIFTEEN)])
    rows = ms.measure_creative(str(media["cuts"]), "C1", "video", extracted_at=NOW)
    assert [r["feature_name"] for r in rows] == list(ms.MEASURABLE_FEATURES)
    for r in rows:
        assert tuple(r) == tx.FINGERPRINT_COLUMNS
        assert r["source"] == "measured" and r["confidence"] == 1.0 and r["is_approximate"] is False
        assert r["prompt_version"] is None and r["extracted_at"] == NOW
        assert r["model"] and r["evidence"] and r["creative_id"] == "C1" and r["media_type"] == "video"
        assert r["feature_category"] == tx.FEATURES_BY_NAME[r["feature_name"]].category


def test_measure_batch_collects_errors_and_details(media, fake_whisper):
    fake_whisper([_segment(0.0, 5.0, FIFTEEN)])
    creatives = [
        {"creative_id": "V1", "media_type": "video", "file": media["cuts"]},
        {"creative_id": "I1", "media_type": "image", "file": media["red_png"]},
        {"creative_id": "X1", "media_type": "video", "file": Path("/nonexistent/missing.mp4")},
    ]
    details: dict = {}
    rows, errors = ms.measure_batch(creatives, path_of=lambda c: str(c["file"]), max_workers=3,
                                    extracted_at=NOW, details=details)
    assert [r["creative_id"] for r in rows] == ["V1"] * 4 + ["I1"]
    assert len(errors) == 1 and errors[0]["creative_id"] == "X1" and errors[0]["tool"] == "probe"
    assert details["V1"]["cuts"] == pytest.approx([2.0, 4.0, 6.0, 8.0], abs=0.1)
    assert details["V1"]["transcript"]["word_count"] == 15
    assert details["I1"]["probe"]["duration_s"] is None


def test_tool_failure_is_isolated(media, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("scene detector exploded")
    monkeypatch.setattr(ms, "detect_cuts", boom)
    errors: list = []
    rows = ms.measure_creative(str(media["cuts"]), "C1", "video", ["scene_cut_velocity", "acoustic_energy"],
                               errors=errors)
    assert [r["feature_name"] for r in rows] == ["acoustic_energy"]
    assert errors == [{"creative_id": "C1", "tool": "scene_cut_velocity",
                       "error": "RuntimeError: scene detector exploded"}]
    with pytest.raises(RuntimeError):  # strict without an errors list
        ms.measure_creative(str(media["cuts"]), "C1", "video", ["scene_cut_velocity"])


def test_rejects_unmeasurable_feature(media):
    with pytest.raises(ValueError):
        ms.measure_creative(str(media["cuts"]), "C1", "video", ["hook_style"])


def test_measured_rows_feed_evaluate(media, fake_whisper):
    fake_whisper([_segment(0.0, 5.0, FIFTEEN)])
    truth = pd.DataFrame(ms.measure_creative(str(media["cuts"]), "C1", "video", extracted_at=NOW))
    model = truth.copy()
    model["source"], model["model"] = "model", "fake-model"
    model.loc[model.feature_name == "scene_cut_velocity", "numeric_value"] = 3.0
    s = evaluate.summarize(evaluate.compare(truth, model))
    get = lambda f, metric: s[(s.feature_name == f) & (s.metric == metric)]["value"].iloc[0]  # noqa: E731
    assert get("scene_cut_velocity", "mae") == pytest.approx(1.0, abs=0.1)
    assert get("dominant_color_tone", "accuracy") == 1.0
    assert get("acoustic_energy", "bpm_within_10") == 1.0


# ---------------------------------------------------------------------------------------------
# Opt-in: real faster-whisper on macOS `say` speech (downloads the model on first use)
# ---------------------------------------------------------------------------------------------
@pytest.mark.skipif(not os.environ.get("MEASURE_REAL_WHISPER") or not shutil.which("say"),
                    reason="set MEASURE_REAL_WHISPER=1 on macOS to run faster-whisper for real")
def test_real_speech_rate_with_say(tmp_path):
    pytest.importorskip("faster_whisper")
    text = ("Introducing the all new Brightside coffee maker. Wake up to a perfect cup every morning, "
            "brewed just the way you like it. Fresh beans, rich flavor, and a smooth finish. Order today "
            "and get free shipping on your first bag.")
    aiff = tmp_path / "vo.aiff"
    subprocess.run(["say", "-r", "160", "-o", str(aiff), text], check=True)
    video = still_video(tmp_path / "vo.mp4", aiff, color="gray", dur=60)
    det: dict = {}
    row = by_feature(ms.measure_creative(str(video), "VO", "video", ["speech_rate"], details=det))["speech_rate"]
    expected = len(text.split()) / (ms.probe(str(aiff))["duration_s"] / 60)  # words / audio minutes
    assert row["applicability"] == tx.APPLICABLE
    assert row["numeric_value"] == pytest.approx(expected, abs=25)  # evaluate.TOLERANCE["wpm"]

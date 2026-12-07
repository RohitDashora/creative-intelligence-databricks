"""Per-stage visual data for the pipeline view: what the model receives, what it answers, what the tools measure.

Everything here is derived from the same functions the pipeline uses (``fingerprint.prepare_image``,
``build_messages``, ``build_prompt``, ``requested_features``, ``sample_frames``, ``parse_response`` and the
``details`` filled by ``measure.measure_creative``). Only display-specific extras are computed here from the
same decoded data: an ffmpeg filmstrip, the RMS loudness envelope, beat positions and the HSV pixel-class
map. Images (filmstrip frames, sampled frames, class maps) are returned as ``assets`` {name: (bytes, mime)}.
"""

from __future__ import annotations

import base64
import io
import json
import math
import os
import re
import subprocess
import time
from typing import Any, Optional

import numpy as np

from creative_intel import fingerprint as fpm
from creative_intel import measure
from creative_intel import taxonomy as tx

Assets = dict[str, tuple[bytes, str]]
FILMSTRIP_MAX = 96          # frames decoded for the filmstrip (160 px wide)
FILMSTRIP_FPS = 4.0
ENVELOPE_POINTS = 600       # loudness envelope resolution sent to the browser
ENVELOPE_WIN_S = 0.05
CLASS_NAMES = ("dark", "neutral", "pastel", "warm", "cool")
CLASS_RGB = {"dark": (88, 100, 128), "neutral": (200, 200, 200), "pastel": (246, 198, 220), "warm": (255, 122, 61),
             "cool": (61, 139, 255)}


def _b64_len(n: int) -> int:
    return 4 * math.ceil(n / 3)


def _timed(fn, *a, **kw):
    t0 = time.monotonic()
    out = fn(*a, **kw)
    return out, round(time.monotonic() - t0, 2)


# ---------------------------------------------------------------------------------------------
# 1. Input + probe
# ---------------------------------------------------------------------------------------------
def probe_extra(path: str) -> dict:
    """fps, codecs and audio format from ffmpeg's header dump (``measure.probe`` has duration / size / audio)."""
    out = subprocess.run([measure._ffmpeg(), "-hide_banner", "-nostdin", "-i", path], capture_output=True, timeout=60)
    err = out.stderr.decode(errors="replace")
    v = re.search(r"Stream #\d+:\d+.*?: Video: (\w+)[^\n]*", err)
    a = re.search(r"Stream #\d+:\d+.*?: Audio: (\w+)[^\n]*", err)
    fps = re.search(r"(\d+(?:\.\d+)?) fps", v.group(0)) if v else None
    hz = re.search(r"(\d+) Hz, ([\w.()]+)", a.group(0)) if a else None
    bitrate = re.search(r"bitrate: (\d+) kb/s", err)
    return {"fps": float(fps.group(1)) if fps else None, "video_codec": v.group(1) if v else None,
            "audio_codec": a.group(1) if a else None, "sample_rate": int(hz.group(1)) if hz else None,
            "channels": hz.group(2) if hz else None, "bitrate_kbps": int(bitrate.group(1)) if bitrate else None}


def input_stage(path: str, creative: dict) -> dict:
    media_type = creative["media_type"]
    info = {"media_type": media_type, "file_name": creative.get("file_name"), "bytes": os.path.getsize(path),
            "mime_type": creative.get("mime_type"), "width": creative.get("width"), "height": creative.get("height"),
            "volume_path": creative.get("volume_path")}
    if media_type == "image":
        from PIL import Image

        with Image.open(path) as im:
            info.update(width=im.size[0], height=im.size[1], format=im.format, mode=im.mode)
        info["caption"] = "The original file as stored in the Unity Catalog volume."
    else:
        p = measure.probe(path)
        info.update(duration_s=p["duration_s"], width=p["width"], height=p["height"], has_audio=p["has_audio"],
                    **probe_extra(path))
        info["caption"] = "The original file, probed with the bundled ffmpeg (no ffprobe needed)."
    return info


# ---------------------------------------------------------------------------------------------
# 2. What the model receives
# ---------------------------------------------------------------------------------------------
def image_model_input(data: bytes, mime: Optional[str]) -> tuple[dict, Assets]:
    from PIL import Image

    sent, sent_mime = fpm.prepare_image(data, mime)
    with Image.open(io.BytesIO(data)) as im:
        before = {"width": im.size[0], "height": im.size[1], "format": im.format, "bytes": len(data)}
    with Image.open(io.BytesIO(sent)) as im:
        after = {"width": im.size[0], "height": im.size[1], "mime": sent_mime, "bytes": len(sent)}
    passthrough = sent is data or sent == data
    stage = {"before": before, "after": after, "passthrough": passthrough, "base64_chars": _b64_len(len(sent)),
             "max_side": fpm.MAX_IMAGE_SIDE, "max_bytes": fpm.MAX_IMAGE_BYTES,
             "rule": (f"JPEG / PNG / WebP with long side ≤ {fpm.MAX_IMAGE_SIDE} px and ≤ {fpm.MAX_IMAGE_BYTES // 2**20} MB "
                      "pass through untouched; anything else is downscaled and re-encoded as JPEG."),
             "outcome": "sent unchanged" if passthrough else
             f"downscaled {before['width']}×{before['height']} → {after['width']}×{after['height']} and re-encoded"}
    return stage, {"model_input": (sent, sent_mime)}


def _creative_section(prompt: str) -> str:
    m = re.search(r"## Creative\n(.*?)\n\n## Rules", prompt, re.S)
    return m.group(1).strip() if m else ""


def video_model_input(path: str, creative: dict, n_frames: int = fpm.DEFAULT_N_FRAMES) -> tuple[dict, Assets]:
    with open(path, "rb") as fh:
        data = fh.read()
    dur = creative.get("duration_s")
    native = {"bytes": len(data), "base64_chars": _b64_len(len(data)), "limit_bytes": fpm.MAX_VIDEO_BYTES,
              "within_limit": len(data) <= fpm.MAX_VIDEO_BYTES, "mime": "video/mp4",
              "transcode": creative.get("model_input"),
              "caption": "Native mode: the MP4 itself (pictures and audio) goes inline as one video_url part. "
                         f"Inline limit {fpm.MAX_VIDEO_BYTES // 2**20} MB; MOV / non-H.264 / larger files are transcoded first."}
    frames, secs = _timed(fpm.sample_frames, data, n_frames=n_frames, duration_s=dur)
    assets: Assets = {}
    items = []
    for i, (t, jpg) in enumerate(frames):
        assets[f"frame_{i}"] = (jpg, "image/jpeg")
        items.append({"t": t, "asset": f"frame_{i}", "bytes": len(jpg)})
    times = [t for t, _ in frames]
    alt = {"n": len(frames), "frames": items, "seconds": secs, "max_side": fpm.FRAME_MAX_SIDE,
           "bytes_total": sum(x["bytes"] for x in items), "base64_total": sum(_b64_len(x["bytes"]) for x in items),
           "audio_features_unknown": list(fpm.AUDIO_FEATURES), "banned_labels": {k: list(v) for k, v in fpm.AUDIO_ONLY_LABELS.items()},
           "prompt_creative": _creative_section(fpm.build_prompt("video", dur, frame_times=times)),
           "caption": f"Frames mode (for image-only models such as Claude): {len(frames)} JPEG frames at segment midpoints, "
                      "each preceded by a timestamp label. Audio is lost, so the audio features are recorded as unknown."}
    return {"native": native, "frames_mode": alt}, assets


# ---------------------------------------------------------------------------------------------
# 3. Request shape
# ---------------------------------------------------------------------------------------------
def _truncate_parts(messages: list[dict]) -> list[dict]:
    out = []
    for m in messages:
        parts = []
        for p in m.get("content") or []:
            p = json.loads(json.dumps(p))
            for key in ("image_url", "video_url"):
                if key in p and isinstance(p[key], dict) and str(p[key].get("url", "")).startswith("data:"):
                    url = p[key]["url"]
                    head, _, b64 = url.partition(",")
                    p[key]["url"] = f"{head},{b64[:40]}… ({len(b64):,} base64 chars ≈ {len(b64) * 3 / 4 / 1e6:.2f} MB)"
            if p.get("type") == "text" and len(p.get("text", "")) > 300:
                p["text"] = f"<prompt: {len(p['text']):,} characters, shown below>"
            parts.append(p)
        out.append({**m, "content": parts})
    return out


def request_stage(media_type: str, data: bytes, mime: Optional[str], duration_s: Optional[float], model: str,
                  video_mode: str = "native", prompt: Any = None, audio_facts: Optional[dict] = None) -> dict:
    """``prompt``: the ``prompt_registry.ResolvedPrompt`` the request is built with (default: the taxonomy prompt).
    ``audio_facts``: hybrid frames mode, the tools' soundtrack facts put in the prompt as text."""
    kw = {k: v for k, v in prompt.extract_kwargs().items() if k != "prompt_version"} if prompt is not None else {}
    frames = media_type == "video" and fpm.resolve_video_mode(video_mode, model) == "frames"
    messages = fpm.build_messages(media_type, data, mime, duration_s, video_mode=fpm.resolve_video_mode(video_mode, model)
                                  if media_type == "video" else "native",
                                  audio_facts=audio_facts if frames else None, **kw)
    prompt_text = fpm.build_prompt(media_type, duration_s, **kw)
    requested = {f.name for f in fpm.requested_features(media_type)}
    body = {"model": model, "messages": _truncate_parts(messages), "max_tokens": fpm.DEFAULT_MAX_TOKENS}
    features = [{"name": f.name, "label": f.label, "category": f.category, "requested": f.name in requested,
                 "approximate": f.approximate,
                 "auto": None if f.name in requested else f"defined for {', '.join(f.media)} only → not_applicable automatically"}
                for f in tx.FEATURES]
    return {"endpoint": "POST /ai-gateway/mlflow/v1/chat/completions (Unity Gateway, unified chat completions)",
            "body": json.dumps(body, indent=2, ensure_ascii=False), "prompt": prompt_text,
            "prompt_chars": len(prompt_text), "n_requested": len(requested), "features": features,
            "prompt_version": prompt.variant if prompt is not None else tx.PROMPT_VERSION,
            "prompt_info": prompt.to_dict() if prompt is not None else None,
            "parts": [p.get("type") for p in messages[0]["content"]],
            "caption": "One user message: the media part(s) first, then the prompt generated from the 18-feature "
                       "taxonomy (definitions, rubrics, allowed labels, units)"
                       + (f", plus the {len(prompt.rubric_overrides)} decision rules of prompt version {prompt.variant}"
                          if prompt is not None and prompt.rubric_overrides else "")
                       + ". Only features defined for this media type are requested; the rest are recorded as "
                       "not_applicable without asking."}


# ---------------------------------------------------------------------------------------------
# 4. Model response -> rows
# ---------------------------------------------------------------------------------------------
def _typed(r: dict) -> Any:
    f = tx.FEATURES_BY_NAME[r["feature_name"]]
    raw, num = r.get("raw_value"), r.get("numeric_value")
    if f.output_type == "boolean":
        return {"true": True, "false": False}.get(str(raw).lower())
    if f.output_type == "bpm_energy" and raw:
        try:
            return json.loads(raw)
        except ValueError:
            return raw
    if f.output_type == "category":
        return raw
    return None if num is None or (isinstance(num, float) and math.isnan(num)) else num


def reconstruct(rows: list[dict]) -> dict:
    """The model-answer shape rebuilt from stored long-format rows (precomputed library fingerprints)."""
    out = {}
    for r in rows:
        f = tx.FEATURES_BY_NAME[r["feature_name"]]
        if not f.applies_to(r.get("media_type") or "image"):
            continue
        app = r.get("applicability")
        out[f.name] = {"applicable": app != tx.NOT_APPLICABLE, "value": _typed(r) if app == tx.APPLICABLE else None,
                       "confidence": r.get("confidence"), "evidence": r.get("evidence")}
    return out


def response_stage(rows: list[dict], raw_text: Optional[str] = None, finish_reason: Optional[str] = None,
                   run: Optional[dict] = None) -> dict:
    parsed = None
    if raw_text:
        try:
            parsed = fpm.parse_response(raw_text)
        except ValueError:
            parsed = None
    reconstructed = raw_text is None
    if reconstructed:
        parsed = reconstruct(rows)
    table = []
    for r in rows:
        table.append({k: _jsonable(r.get(k)) for k in ("feature_name", "feature_category", "applicability", "raw_value",
                                                       "numeric_value", "normalized_score", "unit", "is_approximate",
                                                       "confidence", "evidence")})
    run = run or {}
    return {"reconstructed": reconstructed, "raw": (raw_text or "")[:30000], "finish_reason": finish_reason,
            "parsed_json": json.dumps(parsed, indent=2, ensure_ascii=False, default=str) if parsed is not None else None,
            "n_keys": len(parsed or {}), "rows": table,
            "usage": {k: run.get(k) for k in ("prompt_tokens", "completion_tokens", "total_tokens")},
            "latency_s": run.get("latency_s"),
            "caption": ("Precomputed: the raw answer is not stored, so the JSON below is rebuilt from the creative_fingerprint rows."
                        if reconstructed else
                        "The model's raw answer, parsed tolerantly (code fences, prose, trailing commas), then turned into "
                        "exactly 18 long-format rows: invalid labels → unknown, numbers clamped to their range, "
                        "features outside the media type → not_applicable.")}


def _jsonable(v: Any) -> Any:
    if isinstance(v, float) and not math.isfinite(v):
        return None
    if hasattr(v, "isoformat"):
        return v.isoformat()
    if isinstance(v, np.generic):
        return v.item()
    return v


# ---------------------------------------------------------------------------------------------
# 5. Measured reference visuals
# ---------------------------------------------------------------------------------------------
def pixel_classes(rgb: np.ndarray) -> np.ndarray:
    """Per-pixel class index into ``CLASS_NAMES`` with the same constants and precedence as
    ``measure.color_tone`` (dark > neutral/beige > pastel > warm / cool); shares match its stats."""
    h, s, v = measure._hsv(rgb)
    dark = v < measure.DARK_V
    beige = (h >= measure.BEIGE_HUE[0]) & (h < measure.BEIGE_HUE[1]) & (s < measure.BEIGE_S) & (v >= measure.BEIGE_V)
    neutral = ~dark & ((s < measure.NEUTRAL_S) | beige)
    pastel = ~dark & ~neutral & (v >= measure.PASTEL_V) & (s < measure.PASTEL_S)
    colored = ~dark & ~neutral & ~pastel
    warm = colored & ((h < measure.WARM_HUES[0]) | (h >= measure.WARM_HUES[1]))
    cls = np.full(h.shape, 4, np.int8)  # cool
    cls[warm] = 3
    cls[pastel] = 2
    cls[neutral] = 1
    cls[dark] = 0
    return cls.reshape(rgb.shape[:-1])


def _shares(cls: np.ndarray) -> dict:
    counts = np.bincount(cls.ravel().astype(np.int64), minlength=5) / cls.size
    return {n: round(float(c), 3) for n, c in zip(CLASS_NAMES, counts)}


def _class_png(cls: np.ndarray, scale: int = 3) -> bytes:
    from PIL import Image

    pal = np.array([CLASS_RGB[n] for n in CLASS_NAMES], np.uint8)
    im = Image.fromarray(pal[cls]).resize((cls.shape[1] * scale, cls.shape[0] * scale), Image.NEAREST)
    buf = io.BytesIO()
    im.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


def _jpeg(rgb: np.ndarray, side: int) -> bytes:
    from PIL import Image

    buf = io.BytesIO()
    Image.fromarray(rgb).resize((side, side), Image.BICUBIC).save(buf, format="JPEG", quality=85)
    return buf.getvalue()


def colour_rules() -> list[str]:
    return [f"dark: brightness V < {measure.DARK_V}", f"neutral: saturation S < {measure.NEUTRAL_S}, or beige "
            f"(hue {measure.BEIGE_HUE[0]:g}–{measure.BEIGE_HUE[1]:g}°, S < {measure.BEIGE_S}, V ≥ {measure.BEIGE_V})",
            f"pastel: V ≥ {measure.PASTEL_V} and S < {measure.PASTEL_S}",
            f"warm: other coloured pixels with hue < {measure.WARM_HUES[0]:g}° or ≥ {measure.WARM_HUES[1]:g}°; cool: the rest",
            "label: dark share ≥ 50% or mean V < 0.30 → dark_moody; coloured ≥ 30% → warm / cool / vibrant_multicolor; "
            "else pastel vs neutral"]


def colour_stage(path: str, media_type: str, duration_s: Optional[float], color_stats: Optional[dict],
                 label: Optional[str]) -> tuple[dict, Assets]:
    assets: Assets = {}
    stage: dict = {"label": label, "stats": color_stats, "rules": colour_rules(), "classes": list(CLASS_NAMES),
                   "class_colors": {k: "#%02x%02x%02x" % v for k, v in CLASS_RGB.items()}}
    if media_type == "image":
        rgb = measure._image_pixels(path)
        cls = pixel_classes(rgb)
        assets["colour_input"] = (_jpeg(rgb, 288), "image/jpeg")
        assets["colour_map"] = (_class_png(cls), "image/png")
        stage.update(shares=_shares(cls), size=int(rgb.shape[0]),
                     caption=f"The image resized to {measure.COLOR_SIDE}×{measure.COLOR_SIDE}; every pixel is assigned one "
                             "class from its HSV values, and fixed rules turn the class shares into a tone label.")
    else:
        frames = measure._video_frames(path, duration_s)
        from PIL import Image

        k, side = len(frames), 48
        strip = Image.new("RGB", (k * side, 2 * side), (10, 16, 32))
        per = []
        for i, f in enumerate(frames):
            cls = pixel_classes(f)
            per.append({"t": round((duration_s or k) * (i + 0.5) / k, 2), **_shares(cls)})
            strip.paste(Image.fromarray(f).resize((side, side), Image.BICUBIC), (i * side, 0))
            strip.paste(Image.open(io.BytesIO(_class_png(cls, 1))).resize((side, side), Image.NEAREST), (i * side, side))
        buf = io.BytesIO()
        strip.save(buf, format="PNG", optimize=True)
        assets["colour_strip"] = (buf.getvalue(), "image/png")
        all_cls = np.concatenate([pixel_classes(f).ravel() for f in frames])
        stage.update(per_frame=per, shares=_shares(all_cls), n_frames=k,
                     caption=f"{k} frames at evenly spaced segment midpoints, each {measure.COLOR_SIDE}×{measure.COLOR_SIDE}; "
                             "pixel classes are pooled over all frames before the rules pick a tone.")
    return stage, assets


def filmstrip(path: str, duration_s: float, width: int = 160) -> tuple[list[dict], Assets]:
    """Frames at up to ``FILMSTRIP_FPS`` (at most ``FILMSTRIP_MAX``), one ffmpeg call, as JPEG assets."""
    fps = min(FILMSTRIP_FPS, FILMSTRIP_MAX / max(duration_s, 0.1))
    cmd = [measure._ffmpeg(), "-hide_banner", "-nostdin", "-v", "error", "-i", path, "-an", "-sn", "-vf",
           f"fps={fps:.6f},scale={width}:-2", "-q:v", "6", "-f", "image2pipe", "-c:v", "mjpeg", "pipe:1"]
    out = subprocess.run(cmd, capture_output=True, timeout=300)
    if out.returncode != 0:
        raise RuntimeError(f"ffmpeg filmstrip failed: {out.stderr.decode(errors='replace')[-300:]}")
    jpgs = [p + b"\xff\xd9" for p in out.stdout.split(b"\xff\xd9") if p.startswith(b"\xff\xd8")]
    frames, assets = [], {}
    for k, j in enumerate(jpgs):
        assets[f"strip_{k}"] = (j, "image/jpeg")
        frames.append({"t": round(k / fps, 3), "asset": f"strip_{k}"})
    return frames, assets


def shots_stage(duration_s: float, transitions: list[dict], strip: list[dict], measured_row: Optional[dict],
                model_row: Optional[dict]) -> dict:
    bounds = sorted(float(t["t"]) for t in transitions)
    edges = [0.0] + bounds + [float(duration_s)]
    shots = []
    for i in range(len(edges) - 1):
        a, b = edges[i], edges[i + 1]
        mid = (a + b) / 2
        key = min(strip, key=lambda f: abs(f["t"] - mid))["asset"] if strip else None
        shots.append({"i": i + 1, "start": round(a, 2), "end": round(b, 2), "length": round(b - a, 2), "asset": key})
    model_v = None
    if model_row and model_row.get("applicability") == tx.APPLICABLE and model_row.get("numeric_value"):
        v = float(model_row["numeric_value"])
        model_v = {"s_per_shot": v, "implied_shots": round(duration_s / v, 1) if v > 0 else None,
                   "confidence": model_row.get("confidence"), "evidence": model_row.get("evidence")}
    return {"duration_s": duration_s, "transitions": transitions, "shots": shots[:80], "n_shots": len(shots),
            "measured_s_per_shot": (measured_row or {}).get("numeric_value"), "model": model_v,
            "strip": strip, "params": {"fps": measure.SCENE_FPS, "size": list(measure.SCENE_SIZE),
                                       "min_shot_s": measure.MIN_SHOT_S, "cut_min": measure.CUT_MIN},
            "caption": f"measure-v2 shot detector: frames decoded at {measure.SCENE_FPS:g} fps and {measure.SCENE_SIZE[0]}×"
                       f"{measure.SCENE_SIZE[1]} px; a boundary is a one-frame spike (hard cut) or a window change that "
                       "stands out from in-shot motion (dissolve, fade, wipe, animated title). Runtime ÷ shots = s/shot."}


def envelope(y: np.ndarray, sr: int = measure.AUDIO_SR) -> list[list[float]]:
    win = int(sr * ENVELOPE_WIN_S)
    n = len(y) // win
    if n == 0:
        return []
    rms = np.sqrt(np.mean(np.square(y[: n * win].reshape(n, win), dtype=np.float64), axis=1))
    db = np.maximum(20 * np.log10(np.maximum(rms, 1e-7)), -80.0)
    if n > ENVELOPE_POINTS:  # max-pool so peaks survive
        edges = np.linspace(0, n, ENVELOPE_POINTS + 1).astype(int)
        db = np.array([db[a:b].max() for a, b in zip(edges[:-1], edges[1:])])
        t = (edges[:-1] + edges[1:]) / 2 * ENVELOPE_WIN_S
    else:
        t = (np.arange(n) + 0.5) * ENVELOPE_WIN_S
    return [[round(float(a), 3), round(float(b), 1)] for a, b in zip(t, db)]


def beat_times(y: np.ndarray, sr: int = measure.AUDIO_SR) -> Optional[list[float]]:
    """Beat positions from librosa's tracker (same onset envelope settings as ``measure``); None without librosa."""
    lib = measure._librosa()
    if lib is None or len(y) < 2 * sr:
        return None
    env = lib.onset.onset_strength(y=y, sr=sr, hop_length=measure.TEMPO_HOP)
    _, beats = lib.beat.beat_track(onset_envelope=env, sr=sr, hop_length=measure.TEMPO_HOP, units="time")
    return [round(float(b), 3) for b in np.asarray(beats, float)[:600]]


def audio_stage(path: str, has_audio: bool, audio: Optional[dict], transcript: Optional[dict],
                measured: dict, model_rows: dict) -> dict:
    lo, hi = measure.ENERGY_DB_RANGE
    stage: dict = {"has_audio": has_audio, "energy_db_range": [lo, hi], "silent_dbfs": measure.SILENT_DBFS,
                   "profile": audio, "envelope": [], "beats": None, "speech": None,
                   "caption": f"Mono 16 kHz PCM decoded with ffmpeg. Energy = RMS loudness mapped linearly from {lo:g} dBFS "
                              f"(0) to {hi:g} dBFS (1); tempo from onset autocorrelation / librosa beat tracking; speech "
                              "rate from a faster-whisper transcript (words ÷ minutes of speech)."}
    if has_audio:
        y = measure.load_audio(path)
        stage["envelope"] = envelope(y)
        if audio and audio.get("bpm") is not None and (audio.get("tempo_method") or "").startswith("librosa"):
            try:
                stage["beats"] = beat_times(y)
            except Exception:  # display extra only
                stage["beats"] = None
    if transcript:
        stage["speech"] = {"segments": transcript.get("segments") or [], "text": (transcript.get("text") or "")[:3000],
                           "word_count": transcript.get("word_count"), "speech_s": transcript.get("speech_s"),
                           "language": transcript.get("language"), "model": transcript.get("model")}
    for name in ("acoustic_energy", "speech_rate"):
        r = measured.get(name)
        stage[f"measured_{name}"] = {k: _jsonable(r.get(k)) for k in ("applicability", "raw_value", "numeric_value",
                                                                       "confidence", "evidence")} if r else None
        m = model_rows.get(name)
        stage[f"model_{name}"] = {k: _jsonable(m.get(k)) for k in ("applicability", "raw_value", "numeric_value",
                                                                    "confidence", "filled_by")} if m else None
    return stage


def timeline_stage(duration_s: float, model_rows: dict, transitions: list[dict], transcript: Optional[dict]) -> dict:
    """The model's timestamped / share estimates and the measured events on one time axis."""

    def est(name):
        r = model_rows.get(name) or {}
        return {"feature_name": name, "label": tx.FEATURES_BY_NAME[name].label, "applicability": r.get("applicability"),
                "value": _jsonable(r.get("numeric_value")), "raw": r.get("raw_value"), "confidence": _jsonable(r.get("confidence")),
                "evidence": r.get("evidence"), "approximate": tx.FEATURES_BY_NAME[name].approximate}

    return {"duration_s": duration_s, "hook": {**est("hook_style"), "window": [0.0, min(3.0, duration_s)]},
            "events": [est("first_brand_mention"), est("cta_timing")],
            "shares": [est("brand_exposure_share"), est("hero_product_presence"), est("on_screen_text_presence")],
            "scene_cut": est("scene_cut_velocity"), "boundaries": transitions,
            "speech": (transcript or {}).get("segments") or [],
            "caption": "Everything on one time axis: the model's estimates (≈, approximate) next to what the tools measured. "
                       "Shares are % of runtime; the hook is judged on the first 3 seconds."}

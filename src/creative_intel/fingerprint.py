"""Model extraction: send an ad creative to a multimodal model, get Creative Fingerprint rows.

One creative::

    messages = build_messages(media_type, data, mime_type, duration_s)       # prompt + media parts
    text     = client.chat.completions.create(model=..., messages=messages)  # caller's client
    parsed   = parse_response(text)                                           # tolerant JSON
    rows     = to_rows(creative_id, media_type, parsed, model, extracted_at) # 18 rows

Many creatives, concurrently, with retries and run records::

    rows, runs = extract_batch(client, "system.ai.gemini-4-carbon", creatives, load_bytes)

``client`` is any OpenAI-compatible client, e.g. ``openai.OpenAI(base_url=<workspace>/ai-gateway/
mlflow/v1, api_key=<token>)`` for Databricks Unity Gateway. Auth is the caller's responsibility; this
module makes no network calls of its own.

Every feature definition, label, unit and range comes from :mod:`creative_intel.taxonomy`.
A failed creative produces no feature rows, only a run record with ``status="failed"``:
values are never fabricated.
"""

from __future__ import annotations

import base64
import io
import json
import logging
import math
import os
import random
import re
import subprocess
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from typing import Any, Callable, Iterable, Mapping, Optional

from . import taxonomy as tx

log = logging.getLogger(__name__)

# ---------------------------------------------------------------------------------------------
# Limits and defaults
# ---------------------------------------------------------------------------------------------
MAX_IMAGE_SIDE = 1568                 # long side for still images (px)
FRAME_MAX_SIDE = 1024                 # long side for sampled video frames (px): 8 frames add up
MAX_IMAGE_BYTES = 4 * 1024 * 1024     # per image, well under Gemini's 7 MB per-image limit
MAX_VIDEO_BYTES = 20 * 1024 * 1024    # inline native video; above this use frames mode or transcode
DEFAULT_MAX_TOKENS = 8192             # JSON is ~1.5-2.5k tokens; thinking models need headroom
DEFAULT_N_FRAMES = 8
VIDEO_MODES = ("native", "frames", "auto")

# Audio features cannot be observed when only frames are sent: without audio facts they are `unknown` then.
AUDIO_FEATURES: tuple[str, ...] = tuple(f.name for f in tx.FEATURES if f.category == "Audio and Voice")
# Category labels that can only be observed by listening (also `unknown` in frames mode without audio facts).
AUDIO_ONLY_LABELS: dict[str, tuple[str, ...]] = {"cta_mechanism": ("verbal",)}
for _name, _labels in AUDIO_ONLY_LABELS.items():  # fail fast if the taxonomy drifts
    assert set(_labels) <= set(tx.FEATURES_BY_NAME[_name].values), _name

AUDIO_UNAVAILABLE = "audio not available in frames mode"

# Hybrid frames mode (frames + audio facts): deterministic tools (creative_intel.measure: ffmpeg decode, RMS loudness and
# beat detection, faster-whisper) measure the soundtrack; what they measure directly is copied into the fingerprint
# ("tools"), and the transcript and measurements go to the model AS TEXT so it can judge the rest ("transcript").
TOOL_FILLED_FEATURES: tuple[str, ...] = ("acoustic_energy", "speech_rate")
TRANSCRIPT_FEATURES: tuple[str, ...] = tuple(f for f in AUDIO_FEATURES if f not in TOOL_FILLED_FEATURES)
assert set(TOOL_FILLED_FEATURES) <= set(AUDIO_FEATURES)
# filled_by (taxonomy.FINGERPRINT_DDL): who produced the value of a model-fingerprint row
FILLED_BY_MODEL = "model"            # the model read it from the media
FILLED_BY_TRANSCRIPT = "transcript"  # the model judged it from the tools' transcript and audio facts (hybrid frames mode)
FILLED_BY_TOOLS = "tools"            # copied from the tools' measurement: never scored as model accuracy
MAX_TRANSCRIPT_CHARS = 1500

# Run records (table `fingerprint_runs`).
RUN_DDL = (
    "creative_id STRING, model STRING, status STRING, error STRING, latency_s DOUBLE, "
    "started_at TIMESTAMP, video_mode STRING, "
    "prompt_tokens BIGINT, completion_tokens BIGINT, total_tokens BIGINT, "
    "prompt_version STRING, prompt_hash STRING"
)
RUN_COLUMNS: tuple[str, ...] = tuple(c.strip().split(" ")[0] for c in RUN_DDL.split(","))


# ---------------------------------------------------------------------------------------------
# Prompt
# ---------------------------------------------------------------------------------------------
def requested_features(media_type: str, frames_mode: bool = False,
                       audio_facts: bool = False) -> tuple[tx.Feature, ...]:
    """Features the model is asked for: those defined for the media type, minus audio in frames mode.

    With ``audio_facts`` (hybrid frames mode) the model is still asked for the audio features it judges from the
    transcript (``TRANSCRIPT_FEATURES``); the tool-measured ones (``TOOL_FILLED_FEATURES``) are never requested."""
    _check_media_type(media_type)
    feats = tx.features_for(media_type)
    if frames_mode:
        keep = TRANSCRIPT_FEATURES if audio_facts else ()
        feats = tuple(f for f in feats if f.name not in AUDIO_FEATURES or f.name in keep)
    return feats


def audio_facts(measured_rows: Optional[Iterable[Mapping]] = None, details: Optional[Mapping] = None,
                has_audio: Optional[bool] = None) -> dict:
    """The soundtrack as the tools measured it, for hybrid frames mode.

    ``measured_rows`` are :func:`creative_intel.measure.measure_creative` rows (``acoustic_energy`` / ``speech_rate``),
    ``details`` its by-products (``audio`` profile, ``transcript``, ``probe``). Returns a JSON-safe dict:
    ``has_audio``, ``silent``, ``energy``, ``bpm``, ``speech`` (``measured`` / ``none`` / ``not_measured``),
    ``word_count``, ``speech_s``, ``wpm``, ``language``, ``segments`` (start, end, text), ``tool`` and ``measured``
    (feature name -> the measured row's values, copied into the fingerprint by :func:`to_rows`)."""
    d = dict(details or {})
    by = {r["feature_name"]: dict(r) for r in (measured_rows or []) if r.get("feature_name") in TOOL_FILLED_FEATURES}
    prof = d.get("audio") or {}
    t = d.get("transcript") or {}
    probe = d.get("probe") or {}
    if has_audio is None:
        has_audio = probe.get("has_audio")
    if has_audio is None:  # no probe: an acoustic row says whether there was a stream
        ev = str((by.get("acoustic_energy") or {}).get("evidence") or "")
        has_audio = None if not by.get("acoustic_energy") else not ev.startswith("no audio stream")
    sr = by.get("speech_rate")
    if sr is None:
        speech = "not_measured"
    elif sr.get("applicability") == tx.APPLICABLE:
        speech = "measured"
    else:
        speech = "none"
    silent = prof.get("silent")
    if silent is None and has_audio is False:
        silent = True
    segments = [{"start": s.get("start"), "end": s.get("end"), "text": str(s.get("text") or "").strip()}
                for s in (t.get("segments") or []) if str(s.get("text") or "").strip()]
    return {
        "has_audio": has_audio, "silent": silent,
        "energy": prof.get("energy", (by.get("acoustic_energy") or {}).get("numeric_value")),
        "bpm": prof.get("bpm"), "pulse_clarity": prof.get("pulse_clarity"),
        "speech": speech, "word_count": t.get("word_count"), "speech_s": t.get("speech_s"),
        "wpm": (sr or {}).get("numeric_value") if speech == "measured" else None,
        "language": t.get("language"), "segments": segments,
        "tool": "; ".join(dict.fromkeys(str(r.get("model")) for r in by.values() if r.get("model"))) or None,
        "measured": by,
    }


def _audio_block(facts: Mapping) -> list[str]:
    """``## Audio, measured by tools``: the soundtrack as text, labelled with the taxonomy's feature names."""
    lbl = {n: tx.FEATURES_BY_NAME[n].label for n in AUDIO_FEATURES}
    if facts.get("has_audio") is False:
        track = "none: the file has no audio stream"
    elif facts.get("silent"):
        track = "present but silent"
    else:
        track = "present"
    lines = ["## Audio, measured by tools",
             "You cannot hear this video. Its soundtrack was measured by deterministic tools (ffmpeg audio decode, "
             "RMS loudness and beat detection, faster-whisper speech-to-text). Treat the lines below as facts about "
             f"the soundtrack and do not invent sounds they do not mention. {lbl['acoustic_energy']} and "
             f"{lbl['speech_rate']} are recorded from these measurements, so they are not requested from you.",
             f"- Audio track: {track}"]
    if track == "present":
        e = facts.get("energy")
        if e is not None:
            lines.append(f"- Loudness ({lbl['acoustic_energy']}, signal level 0-1): {float(e):.2f}")
        bpm = facts.get("bpm")
        lines.append(f"- Steady beat (a sign of music): yes, about {float(bpm):.0f} BPM" if bpm else
                     "- Steady beat (a sign of music): no clear beat detected")
        speech = facts.get("speech")
        if speech == "measured":
            wpm = facts.get("wpm")
            lang = f", language {facts['language']}" if facts.get("language") else ""
            lines.append(f"- Speech ({lbl['speech_rate']}): {facts.get('word_count')} words in "
                         f"{float(facts.get('speech_s') or 0):.1f} s of speech"
                         + (f", about {float(wpm):.0f} words per minute" if wpm else "") + lang)
        elif speech == "none":
            lines.append(f"- Speech ({lbl['speech_rate']}): none detected")
        else:
            lines.append(f"- Speech ({lbl['speech_rate']}): not measured")
        segs, used, out = facts.get("segments") or [], 0, []
        for s in segs:
            line = f"  [{float(s.get('start') or 0):.1f}-{float(s.get('end') or 0):.1f} s] \"{s['text']}\""
            if used + len(line) > MAX_TRANSCRIPT_CHARS:
                out.append("  [... transcript truncated]")
                break
            out.append(line)
            used += len(line)
        if out:
            lines.append("- Transcript with times (speech-to-text; it may contain recognition errors, and it does not "
                         "say who is speaking: tell on-screen dialogue from a voiceover with the frames):")
            lines.extend(out)
    return lines


def build_prompt(media_type: str, duration_s: Optional[float] = None,
                 frame_times: Optional[list[float]] = None, *,
                 rubric_overrides: Optional[Mapping[str, str]] = None,
                 exemplars: Optional[str] = None,
                 audio_facts: Optional[Mapping] = None) -> str:
    """Instruction text for one creative, generated from the taxonomy.

    Only features applicable to ``media_type`` are described (definition, rubric, allowed labels,
    unit). Passing ``frame_times`` means the video is shown as still frames at those timestamps:
    the prompt then states that audio is unavailable and does not request audio features.

    Hybrid frames mode: ``audio_facts`` (from :func:`audio_facts`, frames mode only) adds an ``## Audio, measured by
    tools`` section with the measurements and the transcript, asks for the audio features the model can judge from
    them (``TRANSCRIPT_FEATURES``) and allows the audio-only labels (``AUDIO_ONLY_LABELS``). The native-video and image
    prompts never change with it.

    Prompt variants (see :mod:`creative_intel.prompt_variants`), both optional; without them the
    prompt is the production ``taxonomy.PROMPT_VERSION`` prompt, unchanged:

    * ``rubric_overrides``: feature name -> decision rule, added as a ``Clarification:`` line under
      that feature's rubric (the taxonomy rubric itself is kept, so the diff is exactly those lines).
      Overrides for features not requested here (e.g. audio for an image) are not rendered.
    * ``exemplars``: worked examples as plain text, added as a section before ``## Output``.
    """
    frames_mode = frame_times is not None
    if frames_mode and media_type != "video":
        raise ValueError("frame_times only makes sense for video")
    if audio_facts is not None and not frames_mode:
        raise ValueError("audio_facts only apply in frames mode (the native video already has its sound)")
    hybrid = audio_facts is not None
    overrides = _check_overrides(rubric_overrides)
    feats = requested_features(media_type, frames_mode, audio_facts=hybrid)
    dur = f" lasting {duration_s:.1f} s" if duration_s else ""

    if media_type == "image":
        creative = ("A single static ad image. There is no audio and no timeline; \"share\" features "
                    "are measured as a percent of the canvas area.")
        senses = "visible"
    elif not frames_mode:
        creative = (f"An ad video{dur}, including its audio track. Cite times in seconds from the "
                    "start; \"share\" features are measured as a percent of runtime.")
        senses = "visible or audible"
    elif hybrid:
        times = ", ".join(f"{t:.1f}s" for t in frame_times)
        step = (duration_s / len(frame_times)) if duration_s and frame_times else None
        judged = ", ".join(TRANSCRIPT_FEATURES)
        spoken = "; ".join(f"{k} \"{'/'.join(v)}\"" for k, v in AUDIO_ONLY_LABELS.items())
        creative = (
            f"{len(frame_times)} still frames sampled from an ad video{dur}, at {times}. Each frame is "
            "preceded by a label with its timestamp. YOU CANNOT HEAR THE VIDEO: its soundtrack was measured by "
            "tools and is described as text in \"Audio, measured by tools\" below. Judge the visual features from "
            f"the frames, and {judged} and spoken calls to action ({spoken}) from the audio measurements and the "
            "transcript. Estimate time-based features and shares of runtime from the frame timestamps"
            + (f"; your time resolution is about {step:.1f} s." if step else ".")
        )
        senses = "visible in the frames or stated in the audio measurements"
    else:
        times = ", ".join(f"{t:.1f}s" for t in frame_times)
        step = (duration_s / len(frame_times)) if duration_s and frame_times else None
        banned = "; ".join(f"{k} must not be {' or '.join(v)}" for k, v in AUDIO_ONLY_LABELS.items())
        creative = (
            f"{len(frame_times)} still frames sampled from an ad video{dur}, at {times}. Each frame is "
            "preceded by a label with its timestamp. AUDIO IS NOT AVAILABLE: you cannot hear speech, "
            "music or sound effects, so do not infer anything about the soundtrack. Audio features are "
            "not requested and will be recorded as unknown. Judge brand mentions and calls to action "
            f"from visible evidence only ({banned}). Estimate time-based features and shares of "
            "runtime from the frame timestamps"
            + (f"; your time resolution is about {step:.1f} s." if step else ".")
        )
        senses = "visible"

    rules = [
        f"Describe only what is actually {senses} in this creative. Do not use outside knowledge "
        "about the brand or product.",
        "Some features only exist under a condition stated in their rubric (for example there must "
        "be talent, speech or a call to action). If the condition is not met, return "
        "\"applicable\": false and \"value\": null. Do not guess a value for something that is "
        "not in the creative.",
        "If a feature applies but you genuinely cannot determine it, return \"applicable\": true, "
        "\"value\": null and \"confidence\": 0.",
        "Features marked APPROXIMATE (timestamps, shares, words per minute, tempo) can only be "
        "estimated: give your best numeric estimate rather than null, and lower the confidence "
        "if unsure.",
        "Category values must be exactly one of the listed labels. Numbers must be plain JSON "
        "numbers without units or % signs.",
        "\"confidence\" is your probability (0-1) that the value is correct.",
        "\"evidence\" is one short sentence (max 25 words) citing timestamps (e.g. \"at 2.5s\") "
        "and/or quoting visible text.",
    ]

    blocks = []
    for f in feats:
        lines = [f"### {f.name} ({f.label})" + ("  [APPROXIMATE]" if f.approximate else ""),
                 f"Definition: {f.definition}",
                 f"Rubric: {f.rubric}"]
        if overrides.get(f.name):
            lines.append(f"Clarification: {overrides[f.name]}")
        lines.append(f"Value: {_value_spec(f, media_type, frames_mode and not hybrid)}")
        blocks.append("\n".join(lines))

    examples = ["## Worked examples", exemplars.strip(), ""] if exemplars and exemplars.strip() else []
    audio = [*_audio_block(audio_facts), ""] if hybrid else []
    keys = ", ".join(f.name for f in feats)
    return "\n".join([
        "You are an expert advertising analyst. Extract a Creative Fingerprint from the ad "
        "creative provided above.",
        "",
        "## Creative",
        creative,
        "",
        *audio,
        "## Rules",
        *[f"{i}. {r}" for i, r in enumerate(rules, 1)],
        "",
        f"## Features ({len(feats)})",
        "\n\n".join(blocks),
        "",
        *examples,
        "## Output",
        "Return ONE JSON object and nothing else: no markdown fences, no commentary.",
        f"Use exactly these keys: {keys}.",
        "Each key maps to an object: {\"applicable\": true|false, \"value\": <see Value above, or "
        "null>, \"confidence\": <0-1>, \"evidence\": \"<short>\"}.",
        "Example entry: \"<feature_name>\": {\"applicable\": true, \"value\": 0.4, "
        "\"confidence\": 0.8, \"evidence\": \"Headline 'SAVE 30%' and one product on a plain "
        "background\"}",
    ])


def prompt_hash(rubric_overrides: Optional[Mapping[str, str]] = None, exemplars: Optional[str] = None) -> str:
    """12 hex chars identifying a prompt version's text: the image and native-video prompts together.

    Same rules and examples on the same taxonomy give the same hash, so a registered prompt version, a code
    variant and the rows' run records can be matched exactly (see :mod:`creative_intel.prompt_registry`).
    Frames mode is not part of the hash: its prompt also depends on the sampled timestamps.
    """
    import hashlib

    kw = {"rubric_overrides": dict(rubric_overrides) if rubric_overrides else None, "exemplars": exemplars or None}
    text = build_prompt("image", **kw) + "\n\x00\n" + build_prompt("video", **kw)
    return hashlib.sha256(text.encode()).hexdigest()[:12]


def _check_overrides(rubric_overrides: Optional[Mapping[str, str]]) -> dict[str, str]:
    """Validate ``rubric_overrides`` (taxonomy feature names only) and return a plain dict."""
    overrides = dict(rubric_overrides or {})
    unknown = sorted(set(overrides) - set(tx.FEATURE_NAMES))
    if unknown:
        raise ValueError(f"rubric_overrides for unknown features: {unknown}")
    return {k: " ".join(str(v).split()) for k, v in overrides.items() if v and str(v).strip()}


def _check_variant(rubric_overrides: Optional[Mapping[str, str]], exemplars: Optional[str],
                   prompt_version: Optional[str]) -> None:
    """A changed prompt must carry its own ``prompt_version`` so rows are never mislabelled."""
    changed = bool(_check_overrides(rubric_overrides)) or bool(exemplars and exemplars.strip())
    if changed and (not prompt_version or prompt_version == tx.PROMPT_VERSION):
        raise ValueError("rubric_overrides / exemplars change the prompt: pass a prompt_version other "
                         f"than {tx.PROMPT_VERSION!r} (e.g. prompt_variants.get('fp-v2').extract_kwargs())")


def _value_spec(f: tx.Feature, media_type: str, frames_mode: bool = False) -> str:
    unit = f.unit.get(media_type)
    t = f.output_type
    if t == "category":
        banned = AUDIO_ONLY_LABELS.get(f.name, ()) if frames_mode else ()
        return "one of " + ", ".join(f'"{v}"' for v in f.values if v not in banned)
    if t == "boolean":
        return "true or false (JSON boolean)"
    if t == "score":
        lo, hi = f.value_range
        return f"number from {lo:g} to {hi:g}"
    if t == "percent":
        lo, hi = f.value_range
        return f"number from {lo:g} to {hi:g} ({unit})"
    if t in ("seconds", "wpm"):
        return f"number ({unit})"
    if t == "bpm_energy":
        return ('object {"energy": number from 0 to 1, "bpm": number, or null if there is no '
                f'music}} ({unit})')
    raise ValueError(f"unhandled output type {t!r}")


# ---------------------------------------------------------------------------------------------
# Messages and media preparation
# ---------------------------------------------------------------------------------------------
def build_messages(media_type: str, data: bytes, mime_type: Optional[str] = None,
                   duration_s: Optional[float] = None, video_mode: str = "native",
                   n_frames: int = DEFAULT_N_FRAMES, *,
                   rubric_overrides: Optional[Mapping[str, str]] = None,
                   exemplars: Optional[str] = None,
                   audio_facts: Optional[Mapping] = None) -> list[dict]:
    """Chat Completions ``messages`` for one creative: media parts first, then the prompt.

    * image: one ``image_url`` part (downscaled / re-encoded if needed).
    * video, ``native``: the file as one ``video_url`` part (Gemini models only).
    * video, ``frames``: ``n_frames`` JPEG frames sampled with ffmpeg, each preceded by a text
      label with its timestamp; the prompt says audio is unavailable. Use for image-only models.
      With ``audio_facts`` (hybrid frames mode) the prompt carries the tools' audio measurements and transcript.

    ``rubric_overrides`` / ``exemplars`` select a prompt variant (see :func:`build_prompt`).
    """
    _check_media_type(media_type)
    variant = {"rubric_overrides": rubric_overrides, "exemplars": exemplars}
    if media_type == "image":
        img, mime = prepare_image(data, mime_type)
        parts = [_image_part(img, mime), _text_part(build_prompt("image", **variant))]
    elif video_mode == "native":
        if len(data) > MAX_VIDEO_BYTES:
            raise ValueError(f"video is {len(data) / 1e6:.1f} MB, above the {MAX_VIDEO_BYTES / 1e6:.0f} "
                             "MB inline limit; use video_mode='frames' or transcode it smaller")
        parts = [{"type": "video_url", "video_url": {"url": _data_url(data, mime_type or "video/mp4")}},
                 _text_part(build_prompt("video", duration_s, **variant))]
    elif video_mode == "frames":
        frames = sample_frames(data, n_frames=n_frames, duration_s=duration_s)
        parts = []
        for i, (t, jpg) in enumerate(frames, 1):
            parts.append(_text_part(f"Frame {i} of {len(frames)} at t={t:.1f}s:"))
            parts.append(_image_part(jpg, "image/jpeg"))
        parts.append(_text_part(build_prompt("video", duration_s, frame_times=[t for t, _ in frames],
                                             audio_facts=audio_facts, **variant)))
    else:
        raise ValueError(f"video_mode must be 'native' or 'frames', got {video_mode!r}")
    return [{"role": "user", "content": parts}]


def resolve_video_mode(video_mode: str, model: str) -> str:
    """``auto`` -> ``native`` for Gemini models (they accept video + audio), else ``frames``."""
    if video_mode not in VIDEO_MODES:
        raise ValueError(f"video_mode must be one of {VIDEO_MODES}, got {video_mode!r}")
    if video_mode == "auto":
        return "native" if "gemini" in (model or "").lower() else "frames"
    return video_mode


_PASSTHROUGH = {"JPEG": "image/jpeg", "PNG": "image/png", "WEBP": "image/webp"}


def prepare_image(data: bytes, mime_type: Optional[str] = None, max_side: int = MAX_IMAGE_SIDE,
                  max_bytes: int = MAX_IMAGE_BYTES) -> tuple[bytes, str]:
    """Return ``(bytes, mime)`` ready to send.

    JPEG/PNG/WebP within limits pass through untouched; anything larger or in another format is
    downscaled to ``max_side`` on the long side and re-encoded as JPEG under ``max_bytes``.
    ``mime_type`` is informational: the real format is read from the bytes.
    """
    from PIL import Image

    with Image.open(io.BytesIO(data)) as im:
        fmt = (im.format or "").upper()
        if fmt in _PASSTHROUGH and max(im.size) <= max_side and len(data) <= max_bytes:
            return data, _PASSTHROUGH[fmt]
        return _to_jpeg(im, max_side, max_bytes), "image/jpeg"


def _to_jpeg(im, max_side: int, max_bytes: int) -> bytes:
    from PIL import Image

    if im.mode in ("RGBA", "LA", "P"):
        rgba = im.convert("RGBA")
        img = Image.new("RGB", rgba.size, "white")
        img.paste(rgba, mask=rgba.getchannel("A"))
    else:
        img = im.convert("RGB")
    img.thumbnail((max_side, max_side), Image.LANCZOS)
    while True:
        for quality in (90, 80, 70, 60):
            buf = io.BytesIO()
            img.save(buf, format="JPEG", quality=quality, optimize=True)
            if buf.tell() <= max_bytes:
                return buf.getvalue()
        if max(img.size) < 64:
            raise ValueError("cannot encode image under the size limit")
        img = img.resize((max(1, int(img.width * 0.75)), max(1, int(img.height * 0.75))), Image.LANCZOS)


def frame_times(duration_s: float, n_frames: int = DEFAULT_N_FRAMES) -> list[float]:
    """Evenly spaced segment midpoints, e.g. 8 frames of a 16 s video -> 1.0, 3.0, ..., 15.0."""
    if not duration_s or duration_s <= 0 or n_frames < 1:
        raise ValueError(f"need duration_s > 0 and n_frames >= 1, got {duration_s}, {n_frames}")
    return [round(duration_s * (i + 0.5) / n_frames, 2) for i in range(n_frames)]


def sample_frames(data: bytes, n_frames: int = DEFAULT_N_FRAMES, duration_s: Optional[float] = None,
                  max_side: int = FRAME_MAX_SIDE) -> list[tuple[float, bytes]]:
    """Grab ``n_frames`` JPEG frames at known timestamps with the bundled ffmpeg.

    Returns ``[(timestamp_s, jpeg_bytes), ...]``. If ``duration_s`` is not given it is probed.
    """
    ffmpeg = _ffmpeg_exe()
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "input.mp4")
        with open(path, "wb") as fh:
            fh.write(data)
        if not duration_s:
            duration_s = probe_duration(path)
        frames = []
        for t in frame_times(duration_s, n_frames):
            cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", "-ss", f"{t:.3f}", "-i", path,
                   "-frames:v", "1", "-f", "image2pipe", "-c:v", "png", "pipe:1"]
            out = subprocess.run(cmd, capture_output=True, timeout=60)
            if out.returncode != 0 or not out.stdout:
                log.warning("no frame at %.2fs: %s", t, out.stderr.decode(errors="replace")[-200:])
                continue
            jpg, _ = prepare_image(out.stdout, "image/png", max_side=max_side)
            if not jpg.startswith(b"\xff\xd8"):  # small PNG passed through: force JPEG
                from PIL import Image
                with Image.open(io.BytesIO(jpg)) as im:
                    jpg = _to_jpeg(im, max_side, MAX_IMAGE_BYTES)
            frames.append((t, jpg))
    if not frames:
        raise RuntimeError("ffmpeg could not extract any frame from the video")
    return frames


def probe_duration(path: str) -> float:
    """Video duration in seconds, read from ffmpeg's header dump."""
    out = subprocess.run([_ffmpeg_exe(), "-hide_banner", "-i", path], capture_output=True, timeout=60)
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", out.stderr.decode(errors="replace"))
    if not m:
        raise RuntimeError("could not read video duration")
    h, mnt, s = m.groups()
    return int(h) * 3600 + int(mnt) * 60 + float(s)


def _ffmpeg_exe() -> str:
    import imageio_ffmpeg

    return imageio_ffmpeg.get_ffmpeg_exe()


def _data_url(data: bytes, mime: str) -> str:
    return f"data:{mime};base64,{base64.b64encode(data).decode('ascii')}"


def _image_part(data: bytes, mime: str) -> dict:
    return {"type": "image_url", "image_url": {"url": _data_url(data, mime)}}


def _text_part(text: str) -> dict:
    return {"type": "text", "text": text}


# ---------------------------------------------------------------------------------------------
# Response parsing
# ---------------------------------------------------------------------------------------------
_FENCE = re.compile(r"```(?:json|JSON)?\s*(.*?)```", re.DOTALL)
_TRAILING_COMMA = re.compile(r",\s*([}\]])")


def parse_response(text: str) -> dict:
    """Extract the fingerprint JSON object from a model answer.

    Tolerates markdown code fences (both Gemini and Claude add them unasked), prose before/after
    the object, trailing commas, and a single wrapper key (e.g. ``{"features": {...}}``).
    Returns the first JSON object that has at least one feature name as a key; raises
    ``ValueError`` if there is none.
    """
    if not text or not text.strip():
        raise ValueError("empty model response")
    candidates = [m.strip() for m in _FENCE.findall(text)] + [text.strip()]
    for cand in candidates:
        for obj_text in (cand, *_balanced_objects(cand)):
            for attempt in (obj_text, _TRAILING_COMMA.sub(r"\1", obj_text)):
                try:
                    obj = json.loads(attempt)
                except json.JSONDecodeError:
                    continue
                if isinstance(obj, dict):
                    obj = _unwrap(obj)
                    if set(obj) & set(tx.FEATURE_NAMES):
                        return obj
                break
    raise ValueError(f"no fingerprint JSON object found in model response: {text[:200]!r}")


def _balanced_objects(s: str) -> Iterable[str]:
    """Each top-level balanced ``{...}`` substring of ``s``, left to right (string-aware)."""
    start = s.find("{")
    while start != -1:
        end = _matching_brace(s, start)
        if end is None:
            start = s.find("{", start + 1)  # unbalanced: try the next brace
        else:
            yield s[start:end + 1]
            start = s.find("{", end + 1)


def _matching_brace(s: str, start: int) -> Optional[int]:
    depth, in_str, esc = 0, False, False
    for i in range(start, len(s)):
        ch = s[i]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
        elif ch == '"':
            in_str = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return i
    return None


def _unwrap(obj: dict) -> dict:
    if not set(obj) & set(tx.FEATURE_NAMES):
        inner = [v for v in obj.values() if isinstance(v, dict) and set(v) & set(tx.FEATURE_NAMES)]
        if len(inner) == 1:
            return inner[0]
    return obj


# ---------------------------------------------------------------------------------------------
# Rows
# ---------------------------------------------------------------------------------------------
def to_rows(creative_id: str, media_type: str, parsed: Optional[dict], model: str,
            extracted_at: datetime, video_mode: str = "native",
            duration_s: Optional[float] = None, *, prompt_version: Optional[str] = None,
            audio_facts: Optional[Mapping] = None) -> list[dict]:
    """Turn a parsed model answer into exactly 18 rows with ``taxonomy.FINGERPRINT_COLUMNS``.

    * feature not defined for the media type -> ``not_applicable`` (whatever the model said)
    * model said ``applicable: false``         -> ``not_applicable``
    * missing, null, unparseable or invalid    -> ``unknown`` (invalid label kept in ``evidence``)
    * ``video_mode="frames"``: audio features and audio-only labels -> ``unknown``
    * ``video_mode="frames"`` with ``audio_facts`` (hybrid): ``TOOL_FILLED_FEATURES`` are copied from the tools'
      measurement (``filled_by = "tools"``, never scored as model accuracy); ``TRANSCRIPT_FEATURES`` and a verbal call
      to action are the model's judgement from the transcript (``filled_by = "transcript"``)
    * numbers are clamped to their valid range (and to ``duration_s`` for timestamps);
      ``normalized_score`` comes from ``taxonomy.normalize``
    * ``prompt_version`` (default ``taxonomy.PROMPT_VERSION``) names the prompt variant used
    * ``filled_by`` is ``"model"`` on every other row
    """
    prompt_version = prompt_version or tx.PROMPT_VERSION
    _check_media_type(media_type)
    parsed = parsed if isinstance(parsed, dict) else {}
    frames_mode = media_type == "video" and video_mode == "frames"
    hybrid = frames_mode and audio_facts is not None
    rows = []
    for f in tx.FEATURES:
        row = dict.fromkeys(tx.FINGERPRINT_COLUMNS)
        row.update(creative_id=creative_id, media_type=media_type, feature_name=f.name,
                   feature_category=f.category, unit=f.unit.get(media_type),
                   is_approximate=f.approximate, source="model", model=model,
                   prompt_version=prompt_version, extracted_at=extracted_at, filled_by=FILLED_BY_MODEL)
        if hybrid and f.name in TOOL_FILLED_FEATURES and f.applies_to(media_type):
            row.update(_tool_values(f, audio_facts))
        else:
            row.update(_feature_values(f, media_type, parsed.get(f.name), frames_mode and not hybrid, duration_s))
            if hybrid and (f.name in TRANSCRIPT_FEATURES or row.get("raw_value") in AUDIO_ONLY_LABELS.get(f.name, ())):
                row["filled_by"] = FILLED_BY_TRANSCRIPT
        rows.append(row)
    return rows


def _tool_values(f: tx.Feature, facts: Mapping) -> dict:
    """A tool-filled fingerprint value (hybrid frames mode): the measurement as is, labelled as such."""
    m = (facts.get("measured") or {}).get(f.name)
    if not m:
        return {**_unknown("not measured by the audio tools (frames mode)"), "filled_by": FILLED_BY_TOOLS}
    out = {"applicability": m.get("applicability") or tx.UNKNOWN, "raw_value": m.get("raw_value"),
           "numeric_value": m.get("numeric_value"), "normalized_score": m.get("normalized_score"),
           "confidence": m.get("confidence"), "is_approximate": False, "filled_by": FILLED_BY_TOOLS,
           "evidence": _join("Measured by tools, not read by the model (frames mode)",
                             _evidence(m.get("evidence")))}
    if out["applicability"] != tx.APPLICABLE:
        out.update(raw_value=None, numeric_value=None, normalized_score=None)
    return out


def _feature_values(f: tx.Feature, media_type: str, entry: Any, frames_mode: bool,
                    duration_s: Optional[float]) -> dict:
    """applicability / raw_value / numeric_value / normalized_score / confidence / evidence.

    ``frames_mode`` here means frames WITHOUT audio facts: audio features and audio-only labels become ``unknown``."""
    if not f.applies_to(media_type):
        return {"applicability": tx.NOT_APPLICABLE}
    if frames_mode and f.name in AUDIO_FEATURES:
        return _unknown(AUDIO_UNAVAILABLE)
    if entry is None:
        return _unknown("missing from model response")
    if not isinstance(entry, dict):  # bare value instead of the object
        entry = {"value": entry}

    evidence = _evidence(entry.get("evidence"))
    confidence = _confidence(entry.get("confidence"))
    value = entry.get("value")
    applicable = _to_bool(entry.get("applicable", True))
    if applicable is False or (isinstance(value, str) and value.strip().lower() in ("not_applicable", "n/a")):
        return {"applicability": tx.NOT_APPLICABLE, "confidence": confidence, "evidence": evidence}
    if value is None:
        return _unknown(evidence or "model returned no value")

    t = f.output_type
    note = None
    if t == "category":
        label = re.sub(r"[\s\-]+", "_", str(value).strip().lower())
        if label not in f.values:
            return _unknown(_join(f"invalid label {value!r}", evidence))
        if frames_mode and label in AUDIO_ONLY_LABELS.get(f.name, ()):
            return _unknown(_join(f"label {label!r} needs audio ({AUDIO_UNAVAILABLE})", evidence))
        raw, num = label, None
    elif t == "boolean":
        b = _to_bool(value)
        if b is None:
            return _unknown(_join(f"invalid boolean {value!r}", evidence))
        raw, num = ("true" if b else "false"), None
    elif t == "bpm_energy":
        v = value if isinstance(value, dict) else {"energy": value}
        energy = _to_float(v.get("energy"))
        if energy is None:
            return _unknown(_join(f"invalid energy {value!r}", evidence))
        num, note = _clamp(energy, *f.value_range)
        bpm = _to_float(v.get("bpm"))
        bpm = int(round(min(bpm, 300.0))) if bpm is not None and bpm > 0 else None
        raw = json.dumps({"energy": round(num, 3), "bpm": bpm})
    else:  # score, percent, seconds, wpm
        x = _to_float(value)
        if x is None:
            return _unknown(_join(f"invalid number {value!r}", evidence))
        lo, hi = _bounds(f, duration_s)
        num, note = _clamp(x, lo, hi)
        raw = _fmt(num)

    return {"applicability": tx.APPLICABLE, "raw_value": raw, "numeric_value": num,
            "normalized_score": tx.normalize(f, num), "confidence": confidence,
            "evidence": _join(note, evidence)}


def _bounds(f: tx.Feature, duration_s: Optional[float]) -> tuple[Optional[float], Optional[float]]:
    if f.output_type in ("score", "percent"):
        return f.value_range
    if f.output_type == "seconds":  # timestamps and shot length cannot exceed the runtime
        return 0.0, (float(duration_s) if duration_s else None)
    return 0.0, None  # wpm


def _clamp(x: float, lo: Optional[float], hi: Optional[float]) -> tuple[float, Optional[str]]:
    y = x
    if lo is not None:
        y = max(lo, y)
    if hi is not None:
        y = min(hi, y)
    return y, (f"clamped from {_fmt(x)}" if y != x else None)


def _unknown(evidence: Optional[str]) -> dict:
    return {"applicability": tx.UNKNOWN, "evidence": evidence}


def _to_float(v: Any) -> Optional[float]:
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        x = float(v)
    elif isinstance(v, str):
        m = re.search(r"-?\d+(?:\.\d+)?", v.replace(",", ""))
        if not m:
            return None
        x = float(m.group())
    else:
        return None
    return x if math.isfinite(x) else None


def _to_bool(v: Any) -> Optional[bool]:
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)) and v in (0, 1):
        return bool(v)
    if isinstance(v, str):
        s = v.strip().lower()
        if s in ("true", "yes", "y", "1"):
            return True
        if s in ("false", "no", "n", "0"):
            return False
    return None


def _confidence(v: Any) -> Optional[float]:
    c = _to_float(v)
    if c is None:
        return None
    if 1.0 < c <= 100.0:  # model answered in percent
        c /= 100.0
    return max(0.0, min(1.0, c))


def _evidence(v: Any) -> Optional[str]:
    if v is None:
        return None
    if isinstance(v, (list, tuple)):
        v = "; ".join(str(x) for x in v)
    s = " ".join(str(v).split())
    return s[:500] or None


def _join(*parts: Optional[str]) -> Optional[str]:
    s = "; ".join(p for p in parts if p)
    return s or None


def _fmt(x: float) -> str:
    return str(int(x)) if float(x).is_integer() else str(round(x, 4))


def _check_media_type(media_type: str) -> None:
    if media_type not in ("image", "video"):
        raise ValueError(f"media_type must be 'image' or 'video', got {media_type!r}")


# ---------------------------------------------------------------------------------------------
# Inference: one creative, batch, retries
# ---------------------------------------------------------------------------------------------
_TRANSIENT_STATUS = {408, 425, 429, 500, 502, 503, 504, 529}
_TRANSIENT_NAMES = ("Timeout", "RateLimit", "Connection", "ServiceUnavailable", "InternalServer")


def is_transient(exc: BaseException) -> bool:
    """429 / 5xx / timeouts / connection errors are worth retrying; everything else is not."""
    status = getattr(exc, "status_code", None)
    if status is None:
        status = getattr(getattr(exc, "response", None), "status_code", None)
    if isinstance(status, int):
        return status in _TRANSIENT_STATUS
    if isinstance(exc, (TimeoutError, ConnectionError)):
        return True
    return any(k in type(exc).__name__ for k in _TRANSIENT_NAMES)


def _with_retries(fn: Callable[[], Any], retries: int, backoff_s: float) -> Any:
    """Call ``fn``; on transient errors retry up to ``retries`` times with exponential backoff + jitter."""
    retries = max(0, int(retries))
    for attempt in range(retries + 1):
        try:
            return fn()
        except Exception as e:
            if attempt >= retries or not is_transient(e):
                raise
            delay = min(backoff_s * 2 ** attempt, 60.0) + random.uniform(0, backoff_s)
            log.warning("transient error (%s), retry %d/%d in %.1fs", e, attempt + 1, retries, delay)
            time.sleep(delay)


def _complete(client: Any, model: str, messages: list[dict], max_tokens: int,
              temperature: Optional[float], json_mode: bool) -> tuple[str, Optional[str], dict]:
    kwargs: dict[str, Any] = {"model": model, "messages": messages, "max_tokens": max_tokens}
    if temperature is not None:
        kwargs["temperature"] = temperature
    if json_mode:
        kwargs["response_format"] = {"type": "json_object"}
    resp = client.chat.completions.create(**kwargs)
    choices = _get(resp, "choices") or []
    if not choices:
        raise ValueError("model response has no choices")
    finish = _get(choices[0], "finish_reason")
    return message_text(_get(_get(choices[0], "message"), "content")), finish, _usage(resp)


def _usage(resp: Any) -> dict:
    """Token usage from an OpenAI-style response (None where the provider doesn't report it)."""
    u = _get(resp, "usage")

    def num(key: str) -> Optional[int]:
        v = _get(u, key) if u is not None else None
        try:
            return int(v) if v is not None else None
        except (TypeError, ValueError):
            return None

    prompt, completion, total = num("prompt_tokens"), num("completion_tokens"), num("total_tokens")
    if total is None and prompt is not None and completion is not None:
        total = prompt + completion
    return {"prompt_tokens": prompt, "completion_tokens": completion, "total_tokens": total}


def message_text(content: Any) -> str:
    """Text of ``choices[0].message.content``.

    Claude returns a string; Gemini (via Unity Gateway) returns a list of parts such as
    ``[{"type": "text", "text": "...", "thoughtSignature": "..."}]``. Parts may be dicts or
    objects; only ``type == "text"`` parts are kept (thought parts and other keys are ignored).
    """
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, (list, tuple)):
        return "".join(str(_get(p, "text") or "") for p in content
                       if _get(p, "type") in (None, "text") and _get(p, "thought") is not True)
    return str(content)


def _get(obj: Any, key: str) -> Any:
    if obj is None:
        return None
    return obj.get(key) if isinstance(obj, dict) else getattr(obj, key, None)


def extract_one(client: Any, model: str, creative: dict, data: Optional[bytes] = None, *,
                load_bytes: Optional[Callable[[dict], bytes]] = None, video_mode: str = "native",
                n_frames: int = DEFAULT_N_FRAMES, max_tokens: int = DEFAULT_MAX_TOKENS,
                temperature: Optional[float] = None, json_mode: bool = False, retries: int = 3,
                backoff_s: float = 2.0,
                extracted_at: Optional[datetime] = None,
                rubric_overrides: Optional[Mapping[str, str]] = None,
                exemplars: Optional[str] = None,
                prompt_version: Optional[str] = None,
                audio_facts: Optional[Mapping] = None,
                audio_facts_for: Optional[Callable[[dict], Optional[Mapping]]] = None) -> tuple[list[dict], dict]:
    """Fingerprint one creative. Never raises.

    Hybrid frames mode: in ``frames`` mode a video's ``audio_facts`` (or ``audio_facts_for(creative)``, see
    :func:`audio_facts`) put the tools' audio measurements and transcript in the prompt and fill the tool-measured
    features; if they are missing or fail, the sound features are ``unknown`` as in plain frames mode. They are ignored
    for images and in ``native`` mode (the model hears the video itself).

    ``creative`` is a manifest record (``creative_id, media_type, mime_type, duration_s``, ...);
    pass its bytes as ``data`` or a ``load_bytes(creative)`` callable. ``video_mode`` is
    ``native``, ``frames`` or ``auto`` (native for Gemini, frames otherwise). ``temperature=None``
    leaves the provider default (recommended for Gemini). ``json_mode`` adds
    ``response_format={"type": "json_object"}`` for providers that support it.

    Prompt variant (default: the production prompt): ``rubric_overrides`` / ``exemplars`` change
    the prompt (see :func:`build_prompt`) and then require a ``prompt_version``, written on every
    row; ``prompt_variants.get(name).extract_kwargs()`` supplies all three.

    Returns ``(rows, run)``: 18 rows and ``status="ok"``, or no rows and ``status="failed"``
    with the error. ``latency_s`` is wall time including loading, retries and backoff.
    """
    started_at = datetime.now(timezone.utc)
    t0 = time.monotonic()
    media_type = creative.get("media_type")
    run = {"creative_id": creative.get("creative_id"), "model": model, "status": "failed",
           "error": None, "latency_s": None, "started_at": started_at, "video_mode": None,
           "prompt_tokens": None, "completion_tokens": None, "total_tokens": None,
           "prompt_version": prompt_version or tx.PROMPT_VERSION, "prompt_hash": None}
    rows: list[dict] = []
    try:
        _check_variant(rubric_overrides, exemplars, prompt_version)
        run["prompt_hash"] = prompt_hash(rubric_overrides, exemplars)
        mode = resolve_video_mode(video_mode, model) if media_type == "video" else None
        run["video_mode"] = mode
        if data is None:
            if load_bytes is None:
                raise ValueError("pass data or load_bytes")
            data = load_bytes(creative)
        duration_s = creative.get("duration_s")
        facts = None
        if mode == "frames":
            facts = audio_facts
            if facts is None and audio_facts_for is not None:
                try:
                    facts = audio_facts_for(creative)
                except Exception as e:  # noqa: BLE001 - the tools failing leaves plain frames mode, not a failed call
                    log.warning("audio facts failed for %s (%s): sound features stay unknown",
                                creative.get("creative_id"), e)
                    facts = None
        messages = build_messages(media_type, data, creative.get("mime_type"), duration_s,
                                  video_mode=mode or "native", n_frames=n_frames,
                                  rubric_overrides=rubric_overrides, exemplars=exemplars, audio_facts=facts)
        text, finish, usage = _with_retries(
            lambda: _complete(client, model, messages, max_tokens, temperature, json_mode),
            retries, backoff_s)
        run.update(usage)
        try:
            parsed = parse_response(text)
        except ValueError as e:
            if finish == "length":
                raise ValueError(f"response truncated at max_tokens={max_tokens}; raise max_tokens") from e
            raise
        rows = to_rows(creative["creative_id"], media_type, parsed, model,
                       extracted_at or datetime.now(timezone.utc), video_mode=mode or "native",
                       duration_s=duration_s, prompt_version=prompt_version, audio_facts=facts)
        run["status"] = "ok"
    except Exception as e:  # noqa: BLE001 - every failure becomes a run record
        rows = []
        run["error"] = f"{type(e).__name__}: {e}"[:2000]
        log.warning("extraction failed for %s: %s", creative.get("creative_id"), run["error"])
    run["latency_s"] = round(time.monotonic() - t0, 3)
    return rows, run


def extract_batch(client: Any, model: str, creatives: Iterable[dict],
                  load_bytes: Callable[[dict], bytes], max_workers: int = 8, retries: int = 3,
                  **kwargs: Any) -> tuple[list[dict], list[dict]]:
    """Fingerprint many creatives concurrently (thread pool).

    ``kwargs`` are passed to :func:`extract_one` (``video_mode``, ``n_frames``, ``max_tokens``,
    ``temperature``, ``json_mode``, ``backoff_s``, ``extracted_at``, ``audio_facts_for`` for hybrid frames mode,
    and the prompt variant: ``rubric_overrides``, ``exemplars``, ``prompt_version``). All rows of one batch share one
    ``extracted_at`` unless given. Returns ``(rows, runs)`` in input order; failed creatives have a
    run record but no rows. Write rows with ``taxonomy.FINGERPRINT_DDL`` and runs with ``RUN_DDL``.
    A changed prompt without its own ``prompt_version`` raises ``ValueError`` before any call.
    """
    creatives = list(creatives)
    _check_variant(kwargs.get("rubric_overrides"), kwargs.get("exemplars"), kwargs.get("prompt_version"))
    kwargs.setdefault("extracted_at", datetime.now(timezone.utc))

    def work(c: dict) -> tuple[list[dict], dict]:
        return extract_one(client, model, c, load_bytes=load_bytes, retries=retries, **kwargs)

    workers = max(1, min(max_workers, len(creatives) or 1))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        results = list(pool.map(work, creatives))
    rows = [r for rs, _ in results for r in rs]
    runs = [run for _, run in results]
    n_ok = sum(r["status"] == "ok" for r in runs)
    log.info("%s: %d/%d creatives ok, %d rows", model, n_ok, len(runs), len(rows))
    return rows, runs


__all__ = [
    "AUDIO_FEATURES", "DEFAULT_MAX_TOKENS", "FILLED_BY_MODEL", "FILLED_BY_TOOLS", "FILLED_BY_TRANSCRIPT",
    "MAX_IMAGE_BYTES", "MAX_IMAGE_SIDE", "MAX_VIDEO_BYTES", "TOOL_FILLED_FEATURES", "TRANSCRIPT_FEATURES",
    "RUN_COLUMNS", "RUN_DDL", "audio_facts", "build_messages", "build_prompt", "extract_batch", "extract_one",
    "frame_times", "is_transient", "message_text", "parse_response", "prepare_image", "probe_duration",
    "prompt_hash", "requested_features", "resolve_video_mode", "sample_frames", "to_rows",
]

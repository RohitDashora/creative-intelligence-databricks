"""Human reference labels: MLflow labeling session (Review App) -> ``source = "human"`` rows.

Pure logic only (no workspace calls), used by notebooks 06 and 07:

* ``label_schema_specs``  one categorical label schema per judgment feature, generated from the taxonomy
  (allowed values, plus ``cant_tell`` and, where it makes sense, ``not_applicable``).
* ``sample_creatives``    deterministic stratified sample (media type x collection) of ~20 creatives.
* ``strip_times`` / ``extract_frames`` / ``render_frame_strip``  a timestamped frame-strip JPEG for a video
  (the standard Review App renders images, not video).
* ``image_data_uri``      downscaled JPEG ``data:`` URI for an ``image_url`` message part.
* ``trace_request`` / ``trace_response`` / ``trace_tags``  the trace a labeler sees. It carries the media,
  the transcript and links, and never the model's predictions (avoids anchoring).
* ``normalize_assessment`` / ``assessments_to_rows``  Review App assessments -> long-format reference rows
  (``taxonomy.FINGERPRINT_COLUMNS``). ``cant_tell`` -> no row; ``not_applicable`` -> an applicability row;
  several labelers -> majority vote.

Dependencies: ``pillow``; ``imageio-ffmpeg`` (bundled ffmpeg) for ``extract_frames`` only.
"""

from __future__ import annotations

import base64
import functools
import hashlib
import io
import logging
import re
import subprocess
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Iterable, Mapping, Optional, Sequence

from . import taxonomy as tx

log = logging.getLogger(__name__)

LABEL_SCHEMA_VERSION = "labels-v1"
SOURCE = "human"
CANT_TELL = "cant_tell"
NOT_APPLICABLE = tx.NOT_APPLICABLE

# Judgment features labelled by people, in the order the Review App shows them.
LABEL_FEATURES: tuple[str, ...] = (
    "hook_style", "talent_presence", "direct_camera_engagement", "context_setting",
    "core_message_appeal", "cta_mechanism", "audio_architecture",
)
# Features where "not applicable" is a real answer for an applicable media type (and why).
NOT_APPLICABLE_WHEN: dict[str, str] = {
    "direct_camera_engagement": "no person or character appears (talent presence = none)",
}
# Extra guidance per feature for the media we can show (frame strip + transcript for videos).
VIDEO_NOTES: dict[str, str] = {
    "hook_style": "Videos: judge the first 3 seconds (frames marked HOOK in the strip, or watch the video).",
    "audio_architecture": "Use the transcript and, for music / sound effects, play the full video (link in the "
                          "request).",
    "cta_mechanism": "Videos: check the transcript for a spoken call to action (`verbal`).",
}
DEFAULT_SEED = "fp-human-labels-v1"


# ---------------------------------------------------------------------------------------------
# Label schemas
# ---------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class LabelSchemaSpec:
    name: str  # = feature name, also the assessment name the Review App writes
    title: str
    instruction: str
    options: tuple[str, ...]
    media: tuple[str, ...]
    type: str = "expectation"  # reference labels are ground truth, not feedback on an output
    enable_comment: bool = True


def label_schema_specs(features: Sequence[str] = LABEL_FEATURES) -> list[LabelSchemaSpec]:
    """One categorical label schema per judgment feature, generated from the taxonomy."""
    specs = []
    for i, name in enumerate(features, 1):
        f = tx.FEATURES_BY_NAME[name]
        if f.output_type not in ("category", "boolean"):
            raise ValueError(f"{name} is {f.output_type}; only category / boolean features are labelled here")
        values = f.values if f.output_type == "category" else ("true", "false")
        extra = ((NOT_APPLICABLE,) if name in NOT_APPLICABLE_WHEN else ()) + (CANT_TELL,)
        video_only = f.media == ("video",)
        title = f"{i}. {f.label}" + (" (videos only)" if video_only else "")
        specs.append(LabelSchemaSpec(name=name, title=title, instruction=_instruction(f, video_only),
                                     options=tuple(values) + extra, media=f.media))
    return specs


def _instruction(f: tx.Feature, video_only: bool) -> str:
    lines = [f.definition]
    if video_only:
        lines.append("Videos only: leave this blank for images.")
    if f.output_type == "category":
        preamble, described = option_descriptions(f)
        if preamble:
            lines.append(preamble)
        lines += [f"- `{v}`: {d}" if d else f"- `{v}`" for v, d in described]
    else:
        lines.append(f.rubric)
    if f.name in NOT_APPLICABLE_WHEN:
        lines.append(f"- `{NOT_APPLICABLE}`: {NOT_APPLICABLE_WHEN[f.name]}.")
    lines.append(f"- `{CANT_TELL}`: you cannot judge it from what is shown (no label is recorded).")
    if f.name in VIDEO_NOTES:
        lines.append(VIDEO_NOTES[f.name])
    return "\n".join(lines)


def option_descriptions(f: tx.Feature) -> tuple[str, list[tuple[str, str]]]:
    """Split a category rubric ``"... a: text. b: text."`` into ``(preamble, [(value, text), ...])``."""
    hits = []
    for v in f.values:
        m = re.search(rf"(?<![\w]){re.escape(v)}:", f.rubric)
        if m:
            hits.append((m.start(), m.end(), v))
    hits.sort()
    preamble = f.rubric[: hits[0][0]].strip() if hits else f.rubric.strip()
    text = {v: f.rubric[end: (hits[i + 1][0] if i + 1 < len(hits) else len(f.rubric))].strip()
            for i, (_, end, v) in enumerate(hits)}
    return preamble, [(v, text.get(v, "")) for v in f.values]


# ---------------------------------------------------------------------------------------------
# Sampling
# ---------------------------------------------------------------------------------------------
def allocate(sizes: Mapping[str, int], n: int) -> dict[str, int]:
    """Split ``n`` across strata: one per stratum first (largest strata first if ``n`` is smaller), the
    rest by square-root allocation (share ~ sqrt(size): big collections get more, small ones are not
    drowned out), never more than a stratum holds. Deterministic."""
    sizes = {k: int(v) for k, v in sizes.items() if v > 0}
    n = max(0, min(int(n), sum(sizes.values())))
    keys = sorted(sizes, key=lambda k: (-sizes[k], k))  # max() below keeps the first on ties
    alloc = {k: int(i < n) for i, k in enumerate(keys)}
    weight = {k: sizes[k] ** 0.5 for k in keys}
    total = sum(weight.values())
    while sum(alloc.values()) < n:
        room = [k for k in keys if alloc[k] < sizes[k]]
        k = max(room, key=lambda k: n * weight[k] / total - alloc[k])  # furthest below its share
        alloc[k] += 1
    return alloc


def _rank(seed: str, creative_id: str) -> str:
    return hashlib.sha256(f"{seed}:{creative_id}".encode()).hexdigest()


def sample_creatives(creatives: Iterable[Mapping[str, Any]], n_videos: int = 10, n_images: int = 10,
                     seed: str = DEFAULT_SEED, stratum: str = "collection",
                     include: Sequence[str] = ()) -> list[dict]:
    """Deterministic stratified sample: per media type, ``allocate`` across ``stratum`` (collection), and
    within a stratum take creatives in a seeded hash order. ``include`` forces creative ids in (they count
    towards their media type's quota). Returned videos first, then images, each by creative id."""
    pool = [dict(c) for c in creatives]
    by_id = {c["creative_id"]: c for c in pool}
    missing = [i for i in include if i not in by_id]
    if missing:
        raise ValueError(f"unknown creative ids: {missing}")
    picked: list[dict] = []
    for media, n in (("video", n_videos), ("image", n_images)):
        group = [c for c in pool if c.get("media_type") == media]
        forced = [by_id[i] for i in include if by_id[i].get("media_type") == media]
        rest = [c for c in group if c["creative_id"] not in set(include)]
        strata: dict[str, list[dict]] = defaultdict(list)
        for c in sorted(rest, key=lambda c: _rank(seed, c["creative_id"])):
            strata[str(c.get(stratum) or "unknown")].append(c)
        quota = allocate({k: len(v) for k, v in strata.items()}, max(0, n - len(forced)))
        chosen = forced + [c for k, q in quota.items() for c in strata[k][:q]]
        picked += sorted(chosen, key=lambda c: c["creative_id"])
    return picked


# ---------------------------------------------------------------------------------------------
# Media for the Review App
# ---------------------------------------------------------------------------------------------
def strip_times(duration_s: float, n_frames: int = 12, hook_s: float = 3.0,
                hook_frames: int = 3) -> list[tuple[float, bool]]:
    """Frame timestamps ``[(t, is_hook), ...]``: ``hook_frames`` across the first ``hook_s`` seconds (the
    hook window), the rest at evenly spaced segment midpoints over the remaining runtime."""
    if not duration_s or duration_s <= 0 or n_frames < 1:
        raise ValueError(f"need duration_s > 0 and n_frames >= 1, got {duration_s}, {n_frames}")
    last = max(0.0, duration_s - 0.05)

    def mids(a: float, b: float, k: int) -> list[float]:
        return [round(min(last, a + (b - a) * (i + 0.5) / k), 2) for i in range(k)]

    hook_frames = min(hook_frames, n_frames)
    if duration_s <= hook_s * 1.5 or hook_frames == 0 or hook_frames == n_frames:
        k = min(n_frames, max(1, int(duration_s * 2)))
        return [(t, t < hook_s) for t in mids(0.0, duration_s, k)]
    times = [(t, True) for t in mids(0.0, hook_s, hook_frames)]
    times += [(t, False) for t in mids(hook_s, duration_s, n_frames - hook_frames)]
    return times


def fmt_time(t: float) -> str:
    """``2.5`` -> ``"2.5s"``, ``75.5`` -> ``"1:15.5"``."""
    t = max(0.0, float(t))
    if t < 60:
        return f"{t:.1f}s"
    m, s = divmod(t, 60)
    return f"{int(m)}:{s:04.1f}"


def ffmpeg_exe() -> str:
    import imageio_ffmpeg

    return imageio_ffmpeg.get_ffmpeg_exe()


def extract_frames(path: str, times: Sequence[float], max_side: int = 640, ffmpeg: Optional[str] = None,
                   timeout: float = 60) -> list[tuple[float, Any]]:
    """One PIL image per timestamp (fast seek, one ffmpeg call per frame). Missing frames are skipped."""
    from PIL import Image

    ffmpeg = ffmpeg or ffmpeg_exe()
    frames = []
    for t in times:
        cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-ss", f"{t:.3f}", "-i", path,
               "-frames:v", "1", "-vf", f"scale='min({max_side},iw)':-2", "-f", "image2pipe", "-c:v", "png",
               "pipe:1"]
        out = subprocess.run(cmd, capture_output=True, timeout=timeout)
        if out.returncode != 0 or not out.stdout:
            log.warning("no frame at %.2fs in %s: %s", t, path, out.stderr.decode(errors="replace")[-200:])
            continue
        with Image.open(io.BytesIO(out.stdout)) as im:
            frames.append((t, im.convert("RGB")))
    if not frames:
        raise RuntimeError(f"ffmpeg could not extract any frame from {path}")
    return frames


def _font(size: int):
    """A scalable font: Pillow's default (>= 10.1), else DejaVu (system or matplotlib), else the bitmap one."""
    from PIL import ImageFont

    try:
        return ImageFont.load_default(size=size)
    except (TypeError, AttributeError, OSError):  # Pillow < 10.1
        pass
    candidates = ["DejaVuSans.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"]
    try:
        import matplotlib

        candidates.append(f"{matplotlib.get_data_path()}/fonts/ttf/DejaVuSans.ttf")
    except Exception:  # matplotlib not installed
        pass
    for path in candidates:
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            continue
    return ImageFont.load_default()


def _drawable(text: str, font) -> str:
    """Map typographic dashes / quotes to ASCII (Pillow's built-in fonts lack those glyphs); the bitmap
    fallback font only knows latin-1, so anything else becomes ``?`` there."""
    from PIL import ImageFont

    for a, b in {"–": "-", "—": "-", "‘": "'", "’": "'", "“": '"', "”": '"',
                 "·": "-", "…": "..."}.items():
        text = text.replace(a, b)
    if isinstance(font, ImageFont.FreeTypeFont):
        return text
    return text.encode("latin-1", "replace").decode("latin-1")


def render_frame_strip(frames: Sequence[tuple[float, Any]], header: str = "", hook_s: float = 3.0,
                       columns: int = 4, tile_width: int = 360, max_bytes: int = 750_000) -> bytes:
    """Contact sheet JPEG: ``frames`` (``[(t, PIL.Image), ...]``) in a grid, each labelled with its
    timestamp; frames inside the hook window are outlined and tagged ``HOOK``."""
    from PIL import Image, ImageDraw

    if not frames:
        raise ValueError("no frames to render")
    w0, h0 = frames[0][1].size
    tile_h = max(1, round(tile_width * h0 / w0))
    pad, head = 6, (34 if header else 0)
    rows = -(-len(frames) // columns)
    sheet = Image.new("RGB", (columns * (tile_width + pad) + pad, head + rows * (tile_h + pad) + pad), (24, 24, 24))
    draw = ImageDraw.Draw(sheet)
    if header:
        head_font = _font(18)
        draw.text((pad + 2, 8), _drawable(header, head_font), fill=(240, 240, 240), font=head_font)
    label_font = _font(16)
    for i, (t, im) in enumerate(frames):
        x = pad + (i % columns) * (tile_width + pad)
        y = head + pad + (i // columns) * (tile_h + pad)
        sheet.paste(im.convert("RGB").resize((tile_width, tile_h), Image.LANCZOS), (x, y))
        hook = t < hook_s
        label = f"{i + 1}  t={fmt_time(t)}" + ("  HOOK" if hook else "")
        box = draw.textbbox((x + 6, y + 4), label, font=label_font)
        draw.rectangle((box[0] - 4, box[1] - 3, box[2] + 4, box[3] + 3), fill=(0, 0, 0))
        draw.text((x + 6, y + 4), label, fill=(255, 210, 0) if hook else (255, 255, 255), font=label_font)
        if hook:
            draw.rectangle((x, y, x + tile_width - 1, y + tile_h - 1), outline=(255, 210, 0), width=3)
    return to_jpeg(sheet, max_side=max(sheet.size), max_bytes=max_bytes)


def to_jpeg(im, max_side: int = 1280, max_bytes: int = 750_000) -> bytes:
    """Flatten transparency onto white, downscale to ``max_side``, JPEG under ``max_bytes``."""
    from PIL import Image

    if im.mode in ("RGBA", "LA", "P"):
        rgba = im.convert("RGBA")
        img = Image.new("RGB", rgba.size, "white")
        img.paste(rgba, mask=rgba.getchannel("A"))
    else:
        img = im.convert("RGB")
    img.thumbnail((max_side, max_side), Image.LANCZOS)
    while True:
        for quality in (85, 75, 65, 55):
            buf = io.BytesIO()
            img.save(buf, format="JPEG", quality=quality, optimize=True)
            if buf.tell() <= max_bytes:
                return buf.getvalue()
        if max(img.size) < 64:
            raise ValueError("cannot encode image under the size limit")
        img = img.resize((max(1, int(img.width * 0.8)), max(1, int(img.height * 0.8))), Image.LANCZOS)


def data_uri(jpeg: bytes, mime: str = "image/jpeg") -> str:
    return f"data:{mime};base64,{base64.b64encode(jpeg).decode('ascii')}"


def image_data_uri(data: bytes, max_side: int = 1280, max_bytes: int = 750_000) -> str:
    """Image file bytes -> downscaled JPEG ``data:`` URI (renders in an ``image_url`` message part)."""
    from PIL import Image

    with Image.open(io.BytesIO(data)) as im:
        return data_uri(to_jpeg(im, max_side=max_side, max_bytes=max_bytes))


def volume_browser_url(host: str, volume_path: str, workspace_id: Optional[str] = None) -> Optional[str]:
    """Catalog Explorer page of the volume holding ``volume_path`` (where the file can be previewed or
    downloaded)."""
    m = re.match(r"^/Volumes/([^/]+)/([^/]+)/([^/]+)/", volume_path or "")
    if not (host and m):
        return None
    url = f"{host.rstrip('/')}/explore/data/volumes/{m.group(1)}/{m.group(2)}/{m.group(3)}"
    return url + (f"?o={workspace_id}" if workspace_id else "")


# ---------------------------------------------------------------------------------------------
# Trace content (what the labeler sees)
# ---------------------------------------------------------------------------------------------
REQUEST_FIELDS = ("creative_id", "media_type", "title", "brand", "format", "width", "height", "duration_s",
                  "volume_path", "source_url", "collection", "excerpt_start_s")


def trace_request(creative: Mapping[str, Any], media_uri: str, *, transcript: Optional[str] = None,
                  volume_url: Optional[str] = None, frame_times: Sequence[float] = ()) -> dict:
    """OpenAI-style chat ``messages`` for the trace's root span input: a description, the image or the
    video frame strip as an ``image_url`` part, and (videos) the transcript. No model output."""
    c = {k: creative.get(k) for k in REQUEST_FIELDS}
    video = c["media_type"] == "video"
    size = f"{c['width']}x{c['height']}" if c.get("width") and c.get("height") else ""
    head = [f"Creative {c['creative_id']} ({c['media_type']}"
            + (f", {float(c['duration_s']):.1f} s" if video and c.get("duration_s") else "")
            + (f", {c['format']}" if c.get("format") else "") + (f", {size}" if size else "") + ")",
            f"Title: {c.get('title') or '-'}",
            f"Brand: {c.get('brand') or '-'}"]
    if video:
        head.append("")
        head.append(f"The image below is a frame strip of {len(frame_times) or 'sampled'} frames with timestamps; "
                    "frames marked HOOK cover the first 3 seconds. Audio is not in the strip: read the transcript "
                    "below and play the full video for music and sound effects.")
        head.append(f"Full video (with audio): {c.get('volume_path')}")
        if volume_url:
            head.append(f"Open the volume in Catalog Explorer: {volume_url}")
        if c.get("source_url"):
            start = c.get("excerpt_start_s") or 0
            note = f" (our file is an excerpt starting at {fmt_time(start)})" if start and start > 0.5 else ""
            head.append(f"Public source page: {c['source_url']}{note}")
    content: list[dict] = [{"type": "text", "text": "\n".join(head)},
                           {"type": "image_url", "image_url": {"url": media_uri}}]
    if video:
        text = (transcript or "").strip()
        content.append({"type": "text", "text": "Transcript (automatic speech-to-text, may contain errors):\n"
                        + (f'"{text}"' if text else "(no speech detected)")})
    return {"messages": [{"role": "user", "content": content}]}


def trace_response(creative: Mapping[str, Any]) -> dict:
    """Assistant turn shown under the request: what to do (no predictions)."""
    video = creative.get("media_type") == "video"
    text = ("Label this creative with the questions in the labeling panel. Judge only what the creative "
            "shows" + (" and says" if video else "") + "; pick `cant_tell` rather than guessing. "
            + ("Play the full video for the audio question." if video
               else "Audio architecture is for videos only: leave it blank."))
    return {"messages": [{"role": "assistant", "content": text}]}


def trace_tags(creative: Mapping[str, Any], session_name: str, seed: str = DEFAULT_SEED) -> dict[str, str]:
    return {"creative_id": str(creative["creative_id"]), "media_type": str(creative.get("media_type")),
            "collection": str(creative.get("collection") or ""), "labeling_session": session_name,
            "labeling_sample": seed, "label_schema_version": LABEL_SCHEMA_VERSION,
            "purpose": "human_reference_labels"}


CREATIVE_ID_RE = re.compile(r"\b(?:CR-\d{4}|BYO-[A-Z0-9-]+-[0-9A-F]{6})\b")  # sample ids and your own (library.byo_id)


def creative_id_from_request(request: Any) -> Optional[str]:
    """Fallback: the creative id named in the request text."""
    m = CREATIVE_ID_RE.search(request if isinstance(request, str) else str(request or ""))
    return m.group(0) if m else None


# ---------------------------------------------------------------------------------------------
# Assessments -> reference rows
# ---------------------------------------------------------------------------------------------
def _get(obj: Any, *names: str) -> Any:
    for n in names:
        v = obj.get(n) if isinstance(obj, Mapping) else getattr(obj, n, None)
        if v is not None:
            return v
    return None


def _ms(v: Any) -> Optional[int]:
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return int(v)
    if isinstance(v, datetime):
        return int(v.timestamp() * 1000)
    try:  # RFC 3339 string from Assessment.to_dictionary()
        return int(datetime.fromisoformat(str(v).replace("Z", "+00:00")).timestamp() * 1000)
    except ValueError:
        return None


def normalize_assessment(a: Any) -> dict:
    """``mlflow.entities.Assessment`` (Expectation / Feedback) or its ``to_dictionary()`` form ->
    ``{name, value, source_type, source_id, rationale, time_ms, valid}``."""
    value = None
    for kind in ("expectation", "feedback"):
        inner = _get(a, kind)
        if inner is not None:
            value = _get(inner, "value")
            if value is None and _get(inner, "serialized_value") is not None:
                value = _get(_get(inner, "serialized_value"), "value")
            break
    else:
        value = _get(a, "value")
    source = _get(a, "source")
    source_type = _get(source, "source_type") if source is not None else None
    valid = _get(a, "valid")
    return {
        "name": _get(a, "name", "assessment_name"),
        "value": value,
        "source_type": str(getattr(source_type, "value", source_type) or "").upper() or None,
        "source_id": _get(source, "source_id") if source is not None else None,
        "rationale": _get(a, "rationale"),
        "time_ms": _ms(_get(a, "last_update_time_ms", "create_time_ms", "last_update_time", "create_time")),
        "valid": True if valid is None else bool(valid),
    }


def canonical_value(feature: str, value: Any) -> Optional[str]:
    """Labeler answer -> canonical label, or ``None`` if it is not an allowed option."""
    if isinstance(value, (list, tuple)):
        value = value[0] if value else None
    if value is None:
        return None
    if isinstance(value, bool):
        value = "true" if value else "false"
    label = re.sub(r"[\s\-]+", "_", str(value).strip().lower())
    return label if label in _allowed_options(feature) else None


@functools.lru_cache(maxsize=None)
def _allowed_options(feature: str) -> frozenset:
    return frozenset(label_schema_specs((feature,))[0].options)


def assessments_to_rows(items: Iterable[Mapping[str, Any]], features: Sequence[str] = LABEL_FEATURES,
                        skipped: Optional[list] = None) -> list[dict]:
    """Labeling-session items -> long-format ``source = "human"`` reference rows.

    ``items``: ``{"creative_id", "media_type", "assessments": [Assessment | dict]}`` per trace. Only valid
    (not overridden) HUMAN assessments named after a label feature count; per labeler the latest answer
    wins. ``cant_tell`` and blank answers give no row; a feature outside the creative's media type is
    ignored; ``not_applicable`` gives an applicability row with no value. Several labelers -> majority vote
    (ties: the most recently given answer), agreement noted in ``evidence``. Invalid answers are appended to
    ``skipped`` when given.
    """
    skipped = skipped if skipped is not None else []
    votes: dict[tuple[str, str], dict[str, dict]] = defaultdict(dict)  # (cid, feature) -> labeler -> answer
    media: dict[str, str] = {}
    for item in items:
        cid, mt = item.get("creative_id"), item.get("media_type")
        if not cid:
            skipped.append({"reason": "no creative_id", "item": item.get("trace_id")})
            continue
        media[cid] = mt
        for raw in item.get("assessments") or []:
            a = raw if isinstance(raw, Mapping) and "time_ms" in raw else normalize_assessment(raw)
            name = a.get("name")
            if name not in features or not a.get("valid", True):
                continue
            if a.get("source_type") not in (None, "", "HUMAN"):
                continue
            f = tx.FEATURES_BY_NAME[name]
            if mt and not f.applies_to(mt):
                continue
            value = canonical_value(name, a.get("value"))
            if value is None:
                if a.get("value") not in (None, "", []):
                    skipped.append({"creative_id": cid, "feature_name": name, "value": a.get("value"),
                                    "reason": "not an allowed option"})
                continue
            who = a.get("source_id") or "human"
            prev = votes[(cid, name)].get(who)
            if prev is None or (a.get("time_ms") or 0) >= (prev.get("time_ms") or 0):
                votes[(cid, name)][who] = {**a, "value": value}

    rows = []
    for (cid, name), by_labeler in sorted(votes.items()):
        answers = [v for v in by_labeler.values() if v["value"] != CANT_TELL]
        if not answers:
            continue
        counts = Counter(v["value"] for v in answers)
        latest = {}
        for v in answers:
            latest[v["value"]] = max(latest.get(v["value"], 0), v.get("time_ms") or 0)
        value = max(counts, key=lambda x: (counts[x], latest[x], x))
        agree = [v for v in answers if v["value"] == value]
        labelers = sorted({v.get("source_id") or "human" for v in agree})
        comments = "; ".join(str(v["rationale"]).strip() for v in agree if v.get("rationale"))
        evidence = (f"{len(agree)}/{len(answers)} labelers agree" if len(answers) > 1 else "1 labeler")
        evidence += f" ({', '.join(labelers)})" + (f"; comment: {comments}" if comments else "")
        ts = max(v.get("time_ms") or 0 for v in agree)
        f = tx.FEATURES_BY_NAME[name]
        mt = media.get(cid)
        rows.append({
            "creative_id": cid, "media_type": mt, "feature_name": name, "feature_category": f.category,
            "applicability": NOT_APPLICABLE if value == NOT_APPLICABLE else tx.APPLICABLE,
            "raw_value": None if value == NOT_APPLICABLE else value,
            "numeric_value": None, "normalized_score": None, "unit": f.unit.get(mt) if mt else None,
            "is_approximate": False, "confidence": 1.0, "evidence": evidence[:1000], "source": SOURCE,
            "model": labelers[0] if len(answers) == 1 else SOURCE,
            "prompt_version": LABEL_SCHEMA_VERSION,
            "extracted_at": datetime.fromtimestamp(ts / 1000, tz=timezone.utc) if ts else None,
        })
    return [{k: r.get(k) for k in tx.FINGERPRINT_COLUMNS} for r in rows]

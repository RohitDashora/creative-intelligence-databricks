"""Upload validation and media preparation (sniffing, probing, transcoding, thumbnails).

Duration / resolution / audio come from ``creative_intel.measure.probe`` (the same ffmpeg header parse the
pipeline uses). This module adds what the app needs on top: content sniffing of uploads, codec detection,
an H.264 / AAC MP4 transcode for the model (and for browser playback), and gallery thumbnails.
"""

from __future__ import annotations

import io
import os
import re
import subprocess
from dataclasses import dataclass
from typing import Optional

from creative_intel import measure

from .settings import IMAGE_TYPES, MB, VIDEO_TYPES, Settings

THUMB_SIDE = 480


class UploadRejected(ValueError):
    """Invalid upload; ``status`` is the HTTP status the API returns."""

    def __init__(self, message: str, status: int = 422):
        super().__init__(message)
        self.status = status


@dataclass
class Sniffed:
    media_type: str  # image | video
    mime_type: str
    ext: str


def sniff(head: bytes) -> Optional[tuple[str, str]]:
    """Real format from the first bytes: ``(media_type, mime)`` or None."""
    if head[:3] == b"\xff\xd8\xff":
        return "image", "image/jpeg"
    if head[:8] == b"\x89PNG\r\n\x1a\n":
        return "image", "image/png"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "image", "image/webp"
    if head[4:8] == b"ftyp":
        brand = head[8:12]
        return "video", ("video/quicktime" if brand == b"qt  " else "video/mp4")
    return None


def check_upload(filename: str, size: int, head: bytes, settings: Settings) -> Sniffed:
    """Validate name, size and real content type of an upload (before anything is stored)."""
    ext = os.path.splitext(filename or "")[1].lower()
    if ext not in IMAGE_TYPES and ext not in VIDEO_TYPES:
        raise UploadRejected(f"Unsupported file type '{ext or filename}'. Use JPG, PNG or WebP images, "
                             "or MP4 / MOV videos.", 415)
    if size <= 0:
        raise UploadRejected("The file is empty.", 422)
    kind = sniff(head)
    if kind is None:
        raise UploadRejected(f"'{filename}' does not look like a JPG, PNG, WebP, MP4 or MOV file "
                             "(content check failed).", 415)
    media_type, mime = kind
    expected = "image" if ext in IMAGE_TYPES else "video"
    if media_type != expected:
        raise UploadRejected(f"The file extension says {expected} but the content is {media_type}.", 415)
    limit = settings.max_image_bytes if media_type == "image" else settings.max_video_bytes
    if size > limit:
        raise UploadRejected(f"{media_type.capitalize()} is {size / MB:.1f} MB; the limit is "
                             f"{limit // MB} MB.", 413)
    return Sniffed(media_type, mime, ext)


def safe_filename(name: str) -> str:
    base = os.path.basename(name or "upload")
    stem, ext = os.path.splitext(base)
    stem = re.sub(r"[^A-Za-z0-9._-]+", "_", stem).strip("._") or "upload"
    return f"{stem[:80]}{ext.lower()}"


def image_info(path: str) -> dict:
    from PIL import Image

    try:
        with Image.open(path) as im:
            im.verify()
        with Image.open(path) as im:
            w, h = im.size
            fmt = im.format
    except Exception as e:  # truncated / corrupt
        raise UploadRejected(f"The image cannot be decoded: {e}", 422) from e
    return {"width": w, "height": h, "duration_s": None, "has_audio": False, "format": fmt}


def video_codecs(path: str) -> dict:
    """``{video, audio}`` codec names from ffmpeg's header dump (None if absent)."""
    out = subprocess.run([measure._ffmpeg(), "-hide_banner", "-nostdin", "-i", path], capture_output=True,
                         timeout=60)
    err = out.stderr.decode(errors="replace")
    v = re.search(r"Stream #\d+:\d+.*?: Video: (\w+)", err)
    a = re.search(r"Stream #\d+:\d+.*?: Audio: (\w+)", err)
    return {"video": v.group(1) if v else None, "audio": a.group(1) if a else None}


def video_info(path: str, settings: Settings) -> dict:
    try:
        info = measure.probe(path)
    except Exception as e:
        raise UploadRejected(f"ffmpeg cannot read the video: {e}", 422) from e
    if not info.get("width"):
        raise UploadRejected("No video stream found in the file.", 422)
    dur = info.get("duration_s")
    if not dur:
        raise UploadRejected("Could not read the video duration.", 422)
    if dur > settings.max_video_s + 0.5:
        raise UploadRejected(f"Video is {dur:.1f} s long; the limit is {settings.max_video_s:g} s.", 413)
    info.update(video_codecs(path))
    return info


def needs_transcode(path: str, mime: str, info: dict, settings: Settings) -> Optional[str]:
    """Reason to transcode for the model (MP4 / H.264, <= the inline limit), or None."""
    if mime != "video/mp4":
        return f"container {mime} -> MP4"
    if (info.get("video") or "").lower() != "h264":
        return f"video codec {info.get('video')} -> H.264"
    if info.get("audio") and info["audio"].lower() not in ("aac", "mp3"):
        return f"audio codec {info['audio']} -> AAC"
    if os.path.getsize(path) > settings.max_video_bytes:
        return "file above the inline size limit"
    return None


def transcode(src: str, dst: str, max_side: int = 1280, crf: int = 26) -> None:
    """H.264 / AAC MP4 (long side <= ``max_side``, faststart) with the bundled ffmpeg."""
    scale = (f"scale='if(gte(iw,ih),min({max_side},iw),-2)':'if(gte(iw,ih),-2,min({max_side},ih))'")
    cmd = [measure._ffmpeg(), "-hide_banner", "-nostdin", "-v", "error", "-y", "-i", src,
           "-map", "0:v:0", "-map", "0:a:0?", "-vf", scale, "-c:v", "libx264", "-preset", "veryfast",
           "-crf", str(crf), "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", dst]
    out = subprocess.run(cmd, capture_output=True, timeout=600)
    if out.returncode != 0 or not os.path.exists(dst):
        raise RuntimeError(f"ffmpeg transcode failed: {out.stderr.decode(errors='replace')[-400:]}")


def thumbnail(path: str, media_type: str, duration_s: Optional[float] = None, side: int = THUMB_SIDE) -> bytes:
    """JPEG thumbnail: the image itself, or a frame ~25% into a video (max 2 s in)."""
    from PIL import Image

    if media_type == "video":
        t = min(2.0, (duration_s or 4.0) * 0.25)
        cmd = [measure._ffmpeg(), "-hide_banner", "-nostdin", "-v", "error", "-ss", f"{t:.2f}", "-i", path,
               "-frames:v", "1", "-f", "image2pipe", "-c:v", "png", "pipe:1"]
        out = subprocess.run(cmd, capture_output=True, timeout=60)
        if out.returncode != 0 or not out.stdout:
            raise RuntimeError(f"no video frame: {out.stderr.decode(errors='replace')[-200:]}")
        src = io.BytesIO(out.stdout)
    else:
        src = path
    with Image.open(src) as im:
        im = im.convert("RGBA")
        bg = Image.new("RGBA", im.size, (255, 255, 255, 255))
        im = Image.alpha_composite(bg, im).convert("RGB")
        im.thumbnail((side, side), Image.LANCZOS)
        buf = io.BytesIO()
        im.save(buf, format="JPEG", quality=82, optimize=True)
        return buf.getvalue()

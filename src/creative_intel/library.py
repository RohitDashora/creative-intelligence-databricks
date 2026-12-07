"""The creative library: build ``creative_manifest`` from whatever is in the creatives volume.

Two kinds of files can sit in the volume, side by side:

* **Sample creatives**: files whose name matches a row of the project's sample manifest (``assets/manifest.json``),
  put there by the optional "download sample creatives" job (or uploaded from the bundle). They keep their sample
  manifest row: title, brand, campaign, licence, credit, source.
* **Your own creatives**: any other image or video file (anywhere in the volume, e.g. a ``byo/`` folder), optionally
  described by a ``creatives.csv`` at the volume root. Every column of the CSV is optional except ``file_name``
  (the path relative to the volume, e.g. ``byo/spring_promo.mp4``); missing values get neutral defaults.

Pure functions (no Spark, no network): the setup notebook lists the volume, probes each new file with ffmpeg and
calls :func:`build_manifest`. Everything downstream (fingerprint, evaluation, the SIMULATED campaign data, insights,
the catalog, metric views, Genie and the app) runs on every row this returns.
"""

from __future__ import annotations

import csv
import hashlib
import io
import os
import re
from typing import Callable, Iterable, Mapping, Optional

IMAGE_EXT = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp"}
VIDEO_EXT = {".mp4": "video/mp4", ".mov": "video/quicktime"}
MEDIA_EXT = {**IMAGE_EXT, **VIDEO_EXT}

CSV_NAME = "creatives.csv"
CSV_COLUMNS = ("file_name", "creative_id", "title", "brand", "product_category", "campaign", "description",
               "license", "source_url")
# folders in the volume that hold derived files, never creatives
SKIP_DIRS = {"_meta", "captions", "_thumbs", ".tmp"}

BYO_COLLECTION = "Your creatives"
BYO_LICENSE = "Provided by the customer"
BYO_RIGHTS = "Provided by the customer, who is responsible for the rights to use it."
UNKNOWN = "unknown"

# the sample manifest's columns: BYO rows carry the same ones so every downstream table has one schema
MANIFEST_COLUMNS = (
    "creative_id", "file_name", "title", "description", "brand", "product_category", "campaign_id", "campaign_name",
    "collection", "media_type", "mime_type", "format", "width", "height", "duration_s", "size_bytes", "license",
    "license_url", "license_check", "credit", "attribution", "rights_notes", "source_url", "download_url", "sha256",
    "has_captions", "captions_file", "excerpt_start_s",
)


# creative_manifest's Spark schema (explicit: a library of only your own files leaves some columns all null)
MANIFEST_TYPES = {
    "width": "BIGINT", "height": "BIGINT", "size_bytes": "BIGINT", "duration_s": "DOUBLE", "excerpt_start_s": "DOUBLE",
    "has_captions": "BOOLEAN",
}
MANIFEST_DDL = ", ".join(f"{c} {MANIFEST_TYPES.get(c, 'STRING')}" for c in MANIFEST_COLUMNS + ("volume_path",))
_CASTS = {"BIGINT": int, "DOUBLE": float, "BOOLEAN": bool}


def manifest_records(rows: Iterable[Mapping], volume_dir: str) -> list[tuple]:
    """Rows as tuples in MANIFEST_DDL order, each with its volume path, values cast to the column types."""
    out = []
    for r in rows:
        vals = []
        for c in MANIFEST_COLUMNS:
            v = r.get(c)
            t = MANIFEST_TYPES.get(c, "STRING")
            if v is None or (isinstance(v, float) and v != v):
                vals.append(None)
            elif t == "STRING":
                vals.append(str(v))
            else:
                vals.append(_CASTS[t](v))
        vals.append(f"{volume_dir.rstrip('/')}/{r['file_name']}")
        out.append(tuple(vals))
    return out


class EmptyLibrary(RuntimeError):
    """The volume holds no creative the pipeline can read."""


def is_creative(rel_path: str) -> bool:
    """An image or video file the pipeline reads (not a derived file, not hidden)."""
    parts = rel_path.replace("\\", "/").split("/")
    if any(p.startswith(".") for p in parts) or any(p in SKIP_DIRS for p in parts[:-1]):
        return False
    return os.path.splitext(parts[-1])[1].lower() in MEDIA_EXT


def slug(text: str, n: int = 24) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", str(text).lower()).strip("-")
    return (s[:n].rstrip("-")) or "creative"


def byo_id(rel_path: str) -> str:
    """A stable id for one of your files: ``BYO-<SLUG OF THE FILE STEM>-<6 HEX OF THE PATH>``, upper-case (ids are
    compared case-insensitively). The same path always gets the same id, so re-running setup is incremental; renaming
    a file makes it a new creative."""
    rel = rel_path.replace("\\", "/").strip("/")
    stem = os.path.splitext(os.path.basename(rel))[0]
    return f"BYO-{slug(stem)}-{hashlib.sha1(rel.encode('utf-8')).hexdigest()[:6]}".upper()


def clean_id(value: str) -> str:
    """A creative id from creatives.csv, made safe: upper-case, anything but letters, digits, '.', '_' and '-' becomes
    '-'. Avoid purely numeric ids: the Genie functions read a bare number as a sample id (5 means CR-0005)."""
    cid = re.sub(r"[^A-Z0-9_.-]+", "-", str(value).strip().upper()).strip("-")
    if not cid:
        raise ValueError(f"creative_id {value!r} has no usable characters")
    return cid


def title_from(rel_path: str) -> str:
    stem = os.path.splitext(os.path.basename(rel_path))[0]
    words = re.sub(r"[_\-.]+", " ", stem).strip()
    return words[:1].upper() + words[1:] if words else stem


def format_for(media_type: str, width: Optional[int], height: Optional[int]) -> str:
    """The placement format the SIMULATED delivery uses, from the media type and the aspect ratio."""
    if not width or not height:
        return "instream_landscape" if media_type == "video" else "feed_square"
    r = width / height
    if media_type == "video":
        return "story_vertical" if r < 0.8 else ("feed_square" if r < 1.25 else "instream_landscape")
    if r < 0.9:
        return "feed_portrait"
    if r <= 1.1:
        return "feed_square"
    return "banner_landscape"


def read_csv(text: str) -> dict[str, dict]:
    """``creatives.csv`` → ``{file_name: row}``. Column names are case- and space-insensitive; unknown columns are
    ignored; rows without a file name are skipped. Raises ValueError when there is no ``file_name`` column."""
    reader = csv.DictReader(io.StringIO(text.lstrip("﻿")))
    if not reader.fieldnames:
        return {}
    norm = {f: re.sub(r"\s+", "_", f.strip().lower()) for f in reader.fieldnames}
    if "file_name" not in norm.values():
        raise ValueError(f"{CSV_NAME} needs a file_name column (the path relative to the creatives volume)")
    out = {}
    for row in reader:
        r = {norm[k]: (v.strip() if isinstance(v, str) else v) for k, v in row.items() if k in norm}
        r = {k: v for k, v in r.items() if k in CSV_COLUMNS and v not in (None, "")}
        fn = (r.get("file_name") or "").replace("\\", "/").strip("/")
        if fn:
            out[fn] = {**r, "file_name": fn}
    return out


def _campaign_id(name: str) -> str:
    return f"CMP-{slug(name, 32).upper()}"


def byo_row(rel_path: str, size_bytes: Optional[int], info: Mapping, meta: Optional[Mapping] = None) -> dict:
    """The manifest row for one of your files. ``info`` is the probe result (duration_s, width, height); ``meta`` the
    file's ``creatives.csv`` row, if any."""
    meta = dict(meta or {})
    ext = os.path.splitext(rel_path)[1].lower()
    media = "video" if ext in VIDEO_EXT else "image"
    brand = meta.get("brand") or UNKNOWN
    campaign = meta.get("campaign") or (f"{brand} (your creatives)" if brand != UNKNOWN else "Your creatives")
    width, height = info.get("width"), info.get("height")
    row = {c: None for c in MANIFEST_COLUMNS}
    row.update({
        "creative_id": clean_id(meta["creative_id"]) if meta.get("creative_id") else byo_id(rel_path),
        "file_name": rel_path,
        "title": meta.get("title") or title_from(rel_path),
        "description": meta.get("description") or "",
        "brand": brand,
        "product_category": meta.get("product_category") or UNKNOWN,
        "campaign_id": _campaign_id(campaign),
        "campaign_name": campaign,
        "collection": BYO_COLLECTION,
        "media_type": media,
        "mime_type": MEDIA_EXT[ext],
        "format": format_for(media, width, height),
        "width": width,
        "height": height,
        "duration_s": info.get("duration_s") if media == "video" else None,
        "size_bytes": size_bytes,
        "license": meta.get("license") or BYO_LICENSE,
        "rights_notes": BYO_RIGHTS,
        "source_url": meta.get("source_url"),
        "has_captions": False,
    })
    return row


def build_manifest(files: Iterable[tuple[str, Optional[int]]], samples: Iterable[Mapping],
                   probe: Callable[[str], Mapping], csv_rows: Optional[Mapping[str, Mapping]] = None) -> dict:
    """The manifest for what is in the volume.

    ``files``: ``(path relative to the volume, size in bytes)`` for every file found; ``samples``: the sample manifest
    rows; ``probe(rel_path)``: ``{duration_s, width, height}`` for one of your files (called only for those);
    ``csv_rows``: :func:`read_csv` output. Returns ``{"rows", "samples", "byo", "skipped", "csv_unmatched"}``:
    sample rows keep their manifest row; a file the probe cannot read is skipped and reported, never guessed.
    Raises :class:`EmptyLibrary` when no creative is found, and ValueError on duplicate creative ids.
    """
    by_file = {str(s["file_name"]).replace("\\", "/"): dict(s) for s in samples}
    csv_rows = dict(csv_rows or {})
    rows, n_samples, n_byo, skipped = [], 0, 0, []
    seen_files = set()
    for rel, size in sorted(files):
        rel = rel.replace("\\", "/").strip("/")
        if not is_creative(rel):
            continue
        seen_files.add(rel)
        if rel in by_file:
            rows.append({**{c: None for c in MANIFEST_COLUMNS}, **by_file[rel]})
            n_samples += 1
            continue
        try:
            info = probe(rel) or {}
        except Exception as e:  # unreadable file: report, never invent its properties
            skipped.append((rel, f"{type(e).__name__}: {e}"[:200]))
            continue
        rows.append(byo_row(rel, size, info, csv_rows.get(rel)))
        n_byo += 1
    if not rows:
        raise EmptyLibrary("no image or video files found")
    ids = [r["creative_id"] for r in rows]
    dupes = sorted({i for i in ids if ids.count(i) > 1})
    if dupes:
        raise ValueError(f"duplicate creative_id in the library (check {CSV_NAME}): {', '.join(dupes)}")
    return {"rows": rows, "samples": n_samples, "byo": n_byo, "skipped": skipped,
            "csv_unmatched": sorted(set(csv_rows) - seen_files)}


def empty_message(volume_dir: str) -> str:
    return (f"No creatives in {volume_dir}: run the 'download sample creatives' job, or copy your own image and video "
            f"files there (optionally with a {CSV_NAME}), then re-run setup.")

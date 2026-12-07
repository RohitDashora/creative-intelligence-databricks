"""Checks for the real, openly licensed asset set (``assets/``) built by ``scripts/fetch_assets.py``.

Fast: reads the manifest, file headers and container metadata only (no decoding).
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from creative_intel import taxonomy as tx  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "assets"
CREATIVES = ASSETS / "creatives"
MANIFEST = ASSETS / "manifest.json"
# A copy of this project may carry no media (the optional sample job downloads the samples from source). The checks
# on the files themselves run only where the files are.
needs_media = pytest.mark.skipif(not CREATIVES.is_dir(), reason="no creative files here (the optional sample job downloads them into the volume)")
DATASET_LABELS = ASSETS / "dataset_labels.json"
ATTRIBUTION = ASSETS / "ATTRIBUTION.md"

REQUIRED = {
    "creative_id": str, "brand": str, "product_category": str, "campaign_id": str, "media_type": str,
    "format": str, "width": int, "height": int, "file_name": str, "mime_type": str, "size_bytes": int,
    "collection": str, "source_url": str, "download_url": str, "license": str, "rights_notes": str,
    "has_captions": bool,
}
NULLABLE = {"duration_s", "attribution", "captions_file"}
LICENSES = {"Public Domain", "CC0 1.0", "CC BY 3.0", "CC BY 4.0"}
STOCK_LICENSES = {"Mixkit Free License"}  # free-licence stock, modern vertical social batch only (CR-0104 onward)
VERTICAL_VIDEO = {"story_vertical", "reels_vertical", "tiktok_vertical"}
FORMATS = {"feed_square", "story_vertical", "instream_landscape", "banner_landscape", "poster_portrait",
           "print_portrait", "reels_vertical", "tiktok_vertical", "feed_portrait"}
MIME = {".mp4": "video/mp4", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png"}
MAX_VIDEO_S = 60.0
MAX_VIDEO_BYTES = 20 * 1024 * 1024


@pytest.fixture(scope="module")
def manifest() -> list[dict]:
    assert MANIFEST.exists(), "run scripts/fetch_assets.py"
    data = json.loads(MANIFEST.read_text())
    assert isinstance(data, list) and data
    return data


@pytest.fixture(scope="module")
def labels() -> list[dict]:
    assert DATASET_LABELS.exists()
    return json.loads(DATASET_LABELS.read_text())


def test_schema(manifest):
    for m in manifest:
        for k, typ in REQUIRED.items():
            assert isinstance(m.get(k), typ) and (typ is not str or m[k].strip()), (m.get("creative_id"), k)
        for k in NULLABLE:
            assert k in m, (m["creative_id"], k)
        assert re.fullmatch(r"CR-\d{4}", m["creative_id"])
        assert re.fullmatch(r"CMP-\d{2}", m["campaign_id"])
        assert m["media_type"] in ("image", "video")
        assert m["format"] in FORMATS, m["format"]
        assert m["width"] > 0 and m["height"] > 0
        assert MIME[Path(m["file_name"]).suffix.lower()] == m["mime_type"]
        assert "/" not in m["file_name"]
        if m["media_type"] == "video":
            assert m["mime_type"] == "video/mp4" and isinstance(m["duration_s"], (int, float))
            assert m["format"] in {"instream_landscape"} | VERTICAL_VIDEO
            assert (m["format"] in VERTICAL_VIDEO) == (m["height"] > 1.2 * m["width"])
        else:
            assert m["duration_s"] is None and m["mime_type"].startswith("image/")
            if m["format"] == "feed_square":
                assert abs(m["width"] / m["height"] - 1) <= 0.05


def test_unique_and_ordered(manifest):
    ids = [m["creative_id"] for m in manifest]
    assert len(ids) == len(set(ids)) and ids == sorted(ids)
    files = [m["file_name"] for m in manifest]
    assert len(files) == len(set(files))
    campaigns = {m["campaign_id"] for m in manifest}
    assert 10 <= len(campaigns) <= 25
    assert sum(m["media_type"] == "video" for m in manifest) >= 20
    assert sum(m["media_type"] == "image" for m in manifest) >= 35


@needs_media
def test_files_exist_and_match(manifest):
    from PIL import Image
    for m in manifest:
        p = CREATIVES / m["file_name"]
        assert p.is_file(), p
        assert p.stat().st_size == m["size_bytes"], m["creative_id"]
        if m["media_type"] == "image":
            with Image.open(p) as im:
                assert im.size == (m["width"], m["height"]), m["creative_id"]
                assert max(im.size) <= 1568
                assert {"PNG": "image/png", "JPEG": "image/jpeg"}[im.format] == m["mime_type"]


@needs_media
def test_no_unlisted_files(manifest):
    listed = {m["file_name"] for m in manifest}
    on_disk = {p.name for p in CREATIVES.iterdir() if p.is_file() and not p.name.startswith(".")}
    assert on_disk == listed


def test_licenses_and_sources(manifest):
    for m in manifest:
        assert m["license"] in LICENSES | STOCK_LICENSES, (m["creative_id"], m["license"])
        if m["license"] in STOCK_LICENSES:  # stock: modern batch only, licence URL + checked field + music credit
            assert int(m["creative_id"][3:]) >= 104 and m["license_url"].startswith("https://mixkit.co/license/")
            assert "Mixkit Stock Video Free License" in m["license_check"] and "Music bed" in m["rights_notes"]
        assert m["source_url"].startswith("https://") or m["source_url"].startswith("http://")
        assert m["download_url"].startswith("http")
        if m["license"].startswith("CC BY"):
            assert m["attribution"], f"{m['creative_id']}: CC BY needs an attribution line"
        if "DVIDS" in m["rights_notes"] or m["brand"].startswith("AFN"):
            assert "does not imply or constitute DoW endorsement" in m["rights_notes"]
        if m["brand"] == "NASA":
            assert "endorse" in m["rights_notes"]
    text = ATTRIBUTION.read_text()
    for m in manifest:
        assert m["creative_id"] in text and m["file_name"] in text


@needs_media
def test_videos_duration_size_audio(manifest):
    av = pytest.importorskip("av")
    for m in (x for x in manifest if x["media_type"] == "video"):
        p = CREATIVES / m["file_name"]
        assert m["duration_s"] <= MAX_VIDEO_S and p.stat().st_size <= MAX_VIDEO_BYTES, m["creative_id"]
        with av.open(str(p)) as c:
            assert c.duration / 1e6 <= MAX_VIDEO_S + 1e-3, m["creative_id"]
            v = [s for s in c.streams if s.type == "video"]
            a = [s for s in c.streams if s.type == "audio"]
            assert v and a, f"{m['creative_id']}: needs video and audio streams"
            assert v[0].codec_context.name == "h264" and a[0].codec_context.name == "aac"
            assert (v[0].codec_context.width, v[0].codec_context.height) == (m["width"], m["height"])
            assert m["width"] <= 1280


@needs_media
def test_captions(manifest):
    with_caps = [m for m in manifest if m["has_captions"]]
    for m in manifest:
        assert bool(m["captions_file"]) == m["has_captions"]
    for m in with_caps:
        assert m["media_type"] == "video"
        p = ASSETS / m["captions_file"]
        assert p.is_file()
        stamps = re.findall(r"(\d\d):(\d\d):(\d\d),(\d{3}) --> (\d\d):(\d\d):(\d\d),(\d{3})", p.read_text())
        assert stamps, p
        for g in stamps:
            g = [int(x) for x in g]
            a = g[0] * 3600 + g[1] * 60 + g[2] + g[3] / 1000
            b = g[4] * 3600 + g[5] * 60 + g[6] + g[7] / 1000
            assert 0 <= a <= b <= m["duration_s"] + 0.05, (p.name, a, b)


def test_dataset_labels_valid(manifest, labels):
    by_id = {m["creative_id"]: m for m in manifest}
    keys = set()
    for r in labels:
        # filled_by (model-fingerprint provenance, added later) is null on reference rows and may be absent from the file
        base = [c for c in tx.FINGERPRINT_COLUMNS if c != tx.FILLED_BY_COLUMN]
        assert [c for c in r if c != tx.FILLED_BY_COLUMN] == base and r.get(tx.FILLED_BY_COLUMN) is None
        assert r["source"] == "dataset" and r["model"] == "contralabs/creative-ad-design-dataset"
        assert r["confidence"] == 1.0 and r["is_approximate"] is False
        m = by_id[r["creative_id"]]
        assert m["media_type"] == r["media_type"] == "image"
        assert m["collection"].startswith("Contra Labs")
        f = tx.FEATURES_BY_NAME[r["feature_name"]]
        assert f.category == r["feature_category"] and f.applies_to(r["media_type"])
        assert r["applicability"] == tx.APPLICABLE
        if f.output_type == "category":
            assert r["raw_value"] in f.values
        assert r["evidence"]
        key = (r["creative_id"], r["feature_name"])
        assert key not in keys
        keys.add(key)

"""Bring your own creatives: the creative library built from what is in the volume (creative_intel.library), the
optional sample download that never fails, the source-host allowlist, and the rest of the pipeline on a library of
only your own creatives. No network, no Spark."""

from __future__ import annotations

import importlib.util
import json
import os
import re
import sys

import pandas as pd
import pytest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

from creative_intel import campaign_data as cd, insights as ins, library as lib, taxonomy as tx  # noqa: E402


def _fa():
    spec = importlib.util.spec_from_file_location("fetch_assets", os.path.join(ROOT, "scripts", "fetch_assets.py"))
    m = importlib.util.module_from_spec(spec)
    sys.modules["fetch_assets"] = m
    spec.loader.exec_module(m)
    return m


def probe(rel):  # a fake ffmpeg probe: videos 15 s landscape, images square
    return {"duration_s": 15.0, "width": 1920, "height": 1080} if rel.endswith((".mp4", ".mov")) \
        else {"duration_s": None, "width": 1080, "height": 1080}


SAMPLES = [{"creative_id": "CR-0001", "file_name": "sample_a.mp4", "title": "Sample A", "brand": "Acme",
            "product_category": "food", "campaign_id": "CMP-01", "media_type": "video", "collection": "Archive"}]


# ---------------------------------------------------------------------------------------------- the manifest
def test_files_only_get_stable_ids_and_defaults():
    files = [("byo/Spring Promo.mp4", 2_000_000), ("byo/hero_banner.png", 300_000), ("byo/notes.txt", 10),
             ("_meta/dataset_labels.json", 5), ("captions/x.vtt", 3), (".hidden/y.mp4", 9)]
    out = lib.build_manifest(files, [], probe)
    rows = {r["file_name"]: r for r in out["rows"]}
    assert set(rows) == {"byo/Spring Promo.mp4", "byo/hero_banner.png"} and out["byo"] == 2 and out["samples"] == 0
    v = rows["byo/Spring Promo.mp4"]
    assert re.fullmatch(r"BYO-SPRING-PROMO-[0-9A-F]{6}", v["creative_id"])
    assert v["creative_id"] == lib.byo_id("byo/Spring Promo.mp4")      # stable: re-running setup is incremental
    assert v["media_type"] == "video" and v["mime_type"] == "video/mp4" and v["duration_s"] == 15.0
    assert v["format"] == "instream_landscape" and v["brand"] == "unknown" and v["product_category"] == "unknown"
    assert v["license"] == lib.BYO_LICENSE and v["collection"] == lib.BYO_COLLECTION and v["title"] == "Spring Promo"
    i = rows["byo/hero_banner.png"]
    assert i["media_type"] == "image" and i["duration_s"] is None and i["format"] == "feed_square"
    assert set(v) == set(lib.MANIFEST_COLUMNS)                          # one schema for every row


def test_files_with_csv_metadata():
    csv_text = ("File Name,Title,Brand,Product_Category,Campaign,Creative_ID,Unknown Column\n"
                "byo/spring.mp4,Spring promo,Halcyon,beverages,Spring 2027,spring 01,ignored\n"
                "byo/missing.png,Not in the volume,,,,,\n")
    csv_rows = lib.read_csv(csv_text)
    out = lib.build_manifest([("byo/spring.mp4", 1), ("byo/other.jpg", 2)], [], probe, csv_rows)
    rows = {r["file_name"]: r for r in out["rows"]}
    s = rows["byo/spring.mp4"]
    assert (s["creative_id"], s["title"], s["brand"], s["product_category"]) == ("SPRING-01", "Spring promo", "Halcyon", "beverages")
    assert s["campaign_name"] == "Spring 2027" and s["campaign_id"] == "CMP-SPRING-2027"
    assert rows["byo/other.jpg"]["brand"] == "unknown"                   # no CSV row: defaults
    assert out["csv_unmatched"] == ["byo/missing.png"]
    with pytest.raises(ValueError, match="file_name"):
        lib.read_csv("title,brand\nx,y\n")


def test_mixed_with_samples_keeps_the_sample_rows():
    out = lib.build_manifest([("sample_a.mp4", 1), ("byo/mine.mov", 2)], SAMPLES, probe)
    rows = {r["creative_id"]: r for r in out["rows"]}
    assert out["samples"] == 1 and out["byo"] == 1
    assert rows["CR-0001"]["brand"] == "Acme" and rows["CR-0001"]["collection"] == "Archive"
    mine = next(r for r in out["rows"] if r["file_name"] == "byo/mine.mov")
    assert mine["mime_type"] == "video/quicktime" and mine["creative_id"].startswith("BYO-MINE-")


def test_empty_volume_unreadable_files_and_duplicate_ids():
    with pytest.raises(lib.EmptyLibrary):
        lib.build_manifest([("readme.txt", 1), ("_meta/x.json", 1)], SAMPLES, probe)
    msg = lib.empty_message("/Volumes/c/s/creatives")
    assert "/Volumes/c/s/creatives" in msg and "download sample creatives" in msg and "re-run setup" in msg

    def bad(rel):
        raise RuntimeError("ffmpeg cannot read it")
    out = lib.build_manifest([("ok.png", 1), ("broken.mp4", 1)], [], lambda r: bad(r) if r == "broken.mp4" else probe(r))
    assert [r["file_name"] for r in out["rows"]] == ["ok.png"] and out["skipped"][0][0] == "broken.mp4"
    dup = lib.read_csv("file_name,creative_id\na.png,X1\nb.png,x1\n")
    with pytest.raises(ValueError, match="duplicate creative_id"):
        lib.build_manifest([("a.png", 1), ("b.png", 1)], [], probe, dup)


def test_clean_id_and_format_rules():
    assert lib.clean_id("  my ad #3 ") == "MY-AD-3"
    with pytest.raises(ValueError):
        lib.clean_id("###")
    assert lib.format_for("video", 1080, 1920) == "story_vertical"
    assert lib.format_for("image", 800, 1200) == "feed_portrait" and lib.format_for("image", 1600, 400) == "banner_landscape"
    assert lib.format_for("video", None, None) == "instream_landscape"


def test_manifest_records_match_the_ddl():
    out = lib.build_manifest([("byo/a.mp4", 1234)], [], probe)
    (rec,) = lib.manifest_records(out["rows"], "/Volumes/c/s/creatives")
    cols = [c.split()[0] for c in lib.MANIFEST_DDL.split(", ")]
    assert len(rec) == len(cols) and cols[-1] == "volume_path" and rec[-1] == "/Volumes/c/s/creatives/byo/a.mp4"
    d = dict(zip(cols, rec))
    assert d["width"] == 1920 and isinstance(d["size_bytes"], int) and d["has_captions"] is False


def test_genie_profile_function_passes_your_ids_through():
    """creative_profile reads sample shorthands as CR-0005 and uses any other id as given (upper-cased)."""
    sql = open(os.path.join(ROOT, "src", "genie", "functions.sql"), encoding="utf-8").read()
    pattern = re.search(r"RLIKE '([^']+)'", sql).group(1)
    rx = re.compile(pattern)
    for shorthand in ("CR 5", "CR0005", "CR-0005", "CREATIVE 5", "5"):
        assert rx.match(shorthand), shorthand
    for own in ("BYO-SPRING-PROMO-3FA2C1", "SPRING-01"):
        assert not rx.match(own), own
    assert "ELSE upper(trim(creative_profile.creative_id))" in sql


# ---------------------------------------------------------------------------------------------- sample download
def test_sample_download_is_non_fatal_without_egress(tmp_path, monkeypatch):
    fa = _fa()

    def blocked(*_a, **_k):
        raise fa.EgressBlocked("no route to any source")
    monkeypatch.setattr(fa, "check_egress", blocked)
    s = fa.download_samples(str(tmp_path / "vol"), [{"creative_id": "CR-0001"}] * 3)
    assert s["status"].startswith("skipped") and s["failed"] == 3 and "no route" in s["detail"]


def test_sample_download_is_non_fatal_when_items_or_the_fetch_fail(tmp_path, monkeypatch):
    fa = _fa()
    monkeypatch.setattr(fa, "check_egress", lambda *a, **k: {"https://archive.org": 200})
    monkeypatch.setattr(fa, "fetch_into", lambda *a, **k: {"fetched": ["CR-0001"], "skipped": [], "dataset_labels": [],
                                                           "failed": [("CR-0002", "k", "HTTP 403")], "records": []})
    s = fa.download_samples(str(tmp_path / "vol"), [{}, {}], work_dir=str(tmp_path / "w"))
    assert s["status"] == "done" and (s["fetched"], s["failed"]) == (1, 1)
    assert json.loads((tmp_path / "vol" / "_meta" / "dataset_labels.json").read_text()) == []

    def boom(*a, **k):
        raise OSError("volume not mounted")
    monkeypatch.setattr(fa, "fetch_into", boom)
    s = fa.download_samples(str(tmp_path / "vol2"), [{}], work_dir=str(tmp_path / "w2"))
    assert s["status"] == "stopped: OSError" and s["failed"] == 1


def test_fetcher_only_contacts_allowlisted_hosts():
    fa = _fa()
    for ok in ("https://archive.org/download/x.mp4", "https://ia800300.us.archive.org/x", "https://upload.wikimedia.org/a.jpg",
               "https://cas-bridge.xethub.hf.co/y", "https://assets.mixkit.co/videos/1.mp4", "https://tile.loc.gov/a.jpg"):
        assert fa.check_host(ok) == ok
    for bad in ("https://evil.example.com/a.mp4", "https://archive.org.evil.com/x", "file:///etc/passwd",
                "ftp://archive.org/x", "http://169.254.169.254/latest/meta-data"):
        with pytest.raises(fa.UnapprovedHost):
            fa.check_host(bad)
    manifest = json.load(open(os.path.join(ROOT, "assets", "manifest.json"), encoding="utf-8"))
    rows = manifest if isinstance(manifest, list) else manifest["creatives"]
    for r in rows:                                                       # every sample's own URL is allowed
        if r.get("download_url"):
            fa.check_host(r["download_url"])


# ---------------------------------------------------------------------------------------------- downstream
def test_simulated_data_and_insights_run_on_your_own_creatives_only():
    """A library of only your files (unknown brand and category, no dataset labels): the SIMULATED generator plants its
    effects on the fingerprint features and the lifts compute; nothing needs the sample library."""
    sample_man, gt = cd.example_inputs(n_creatives=24, seed=3)
    files = [(f"byo/ad_{i:02d}.{'mp4' if m == 'video' else 'png'}", 1000 + i)
             for i, m in enumerate(sample_man.sort_values("creative_id")["media_type"])]
    man = pd.DataFrame(lib.build_manifest(files, [], probe)["rows"])
    ids = dict(zip(sorted(sample_man["creative_id"]), man.sort_values("file_name")["creative_id"]))
    gt = gt.assign(creative_id=gt["creative_id"].map(ids))              # the model fingerprint of your creatives
    assert set(man["brand"]) == {"unknown"} and set(man["product_category"]) == {"unknown"}
    tables = cd.generate(man, gt)
    perf = tables["campaign_performance"]
    assert set(perf["creative_id"]) == set(man["creative_id"]) and perf["impressions"].sum() > 0
    assert (tables["campaigns"]["brand"] == "unknown").all()
    levels = ins.feature_levels(gt)
    lift = ins.feature_lift(ins.aggregate_performance(perf), levels, "ctr")
    assert len(lift) and lift["feature_name"].isin(tx.FEATURE_NAMES).all()


def test_audience_fit_states_its_minimum():
    from creative_intel import audience_fit as af
    assert af.MIN_TRAIN_CREATIVES >= 2
    nb = open(os.path.join(ROOT, "src", "notebooks", "11_train_audience_fit.py"), encoding="utf-8").read()
    assert "af.MIN_TRAIN_CREATIVES" in nb and "add creatives to the volume" in nb


def test_setup_reads_the_volume_and_downloads_nothing():
    nb = open(os.path.join(ROOT, "src", "notebooks", "00_setup.py"), encoding="utf-8").read()
    assert "library.build_manifest" in nb and "library.empty_message" in nb
    assert "fetch_assets" not in nb and "check_egress" not in nb
    job = open(os.path.join(ROOT, "resources", "creative_intel_sample_creatives.job.yml"), encoding="utf-8").read()
    assert "00a_download_sample_creatives.py" in job
    td = open(os.path.join(ROOT, "src", "notebooks", "teardown_all.py"), encoding="utf-8").read()
    assert re.search(r"DROP SCHEMA[^\n]*CASCADE", td)                   # the volume, samples and your files go with it

"""scripts/fetch_assets.py: excluded creatives are skipped without renumbering the others. No network."""

from __future__ import annotations

import importlib.util
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


def _fa():
    spec = importlib.util.spec_from_file_location("fetch_assets", os.path.join(ROOT, "scripts", "fetch_assets.py"))
    m = importlib.util.module_from_spec(spec)
    sys.modules["fetch_assets"] = m
    spec.loader.exec_module(m)
    return m


def test_fetch_into_skips_excluded_and_keeps_numbering(tmp_path, monkeypatch):
    fa = _fa()
    a, b, c = fa.CATALOG[0], fa.CATALOG[1], fa.CATALOG[2]
    monkeypatch.setattr(fa, "CATALOG", [a, b, c])
    monkeypatch.setattr(fa, "EXCLUDED", frozenset({"CR-0002"}))
    called = []

    def fake(_f, item, _force):
        called.append(item.key)
        raise RuntimeError("no network in tests")

    monkeypatch.setattr(fa, "process_video", fake)
    monkeypatch.setattr(fa, "process_image", fake)
    expected = [{"creative_id": cid, "file_name": f"{it.key}.bin", "sha256": "x"}
                for cid, it in (("CR-0001", a), ("CR-0002", b), ("CR-0003", c))]
    res = fa.fetch_into(str(tmp_path / "vol"), str(tmp_path / "cache"), str(tmp_path / "stage"), expected)
    assert b.key not in called                      # the excluded creative is never fetched
    assert called == [a.key, c.key]                 # the others keep their positional ids CR-0001, CR-0003
    assert [f[0] for f in res["failed"]] == ["CR-0001", "CR-0003"]


def test_blender_credit_follows_the_library():
    fa = _fa()
    assert "Tears of Steel" in fa.blender_line(True)
    assert "Tears of Steel" not in fa.blender_line(False) and "Sintel" in fa.blender_line(False)

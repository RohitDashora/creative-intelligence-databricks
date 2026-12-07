import os
import sys

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from creative_intel import campaign_data as cd, insights as ins, taxonomy as tx  # noqa: E402

GRAIN = ["date", "creative_id", "channel", "placement", "segment_id"]
COUNTS = ["impressions", "clicks", "video_starts", "video_completes", "conversions"]


@pytest.fixture(scope="module")
def inputs():
    return cd.example_inputs()  # ~54 creatives sampled from the taxonomy


@pytest.fixture(scope="module")
def tables(inputs):
    manifest, ground_truth = inputs
    return cd.generate(manifest, ground_truth)


def test_fixture_follows_contracts(inputs):
    manifest, gt = inputs
    assert 45 <= len(manifest) <= 60
    assert list(gt.columns) == list(tx.FINGERPRINT_COLUMNS)
    assert (gt.groupby("creative_id").size() == 18).all()
    images = gt[gt["media_type"] == "image"]
    video_only = [f.name for f in tx.FEATURES if f.media == ("video",)]
    assert (images[images["feature_name"].isin(video_only)]["applicability"] == "not_applicable").all()


def test_tables_and_columns(tables):
    assert {"audience_segments", "campaigns", "campaign_performance", "synthetic_truth_effects"} <= set(tables)
    assert list(tables["audience_segments"].columns) == [
        "segment_id", "segment_name", "age_bracket", "income_tier", "region", "lifestyle", "first_wave"]
    assert len(tables["audience_segments"]) == 12
    assert {"campaign_id", "brand", "objective", "start_date", "end_date", "budget"} <= set(tables["campaigns"].columns)
    assert {"kpi", "feature_name", "feature_value", "segment_id", "multiplier"} <= set(tables["synthetic_truth_effects"].columns)
    perf = tables["campaign_performance"]
    assert set(GRAIN + COUNTS + ["spend", "revenue", "campaign_id"]) <= set(perf.columns)


def test_row_count_grain_and_consistency(tables):
    perf = tables["campaign_performance"]
    assert 100_000 <= len(perf) <= 400_000  # two waves
    assert not perf.duplicated(GRAIN).any()
    assert perf[COUNTS + ["spend", "revenue"]].notna().all().all()
    assert (perf[COUNTS + ["spend", "revenue"]] >= 0).all().all()
    assert (perf["impressions"] > 0).all()
    assert (perf["clicks"] <= perf["impressions"]).all()
    assert (perf["conversions"] <= perf["clicks"]).all()
    assert (perf["video_completes"] <= perf["video_starts"]).all()
    assert (perf.loc[perf["media_type"] == "image", "video_starts"] == 0).all()
    camp = tables["campaigns"].set_index("campaign_id")
    spend = perf.groupby("campaign_id")["spend"].sum()
    assert (spend <= camp.loc[spend.index, "budget"] * 1.001).all()
    assert perf["date"].min() >= pd.Timestamp("2026-07-01") and perf["date"].max() <= pd.Timestamp("2026-12-31")
    q3 = perf[perf["wave"] == "2026-Q3"]
    assert q3["date"].max() <= pd.Timestamp("2026-09-28") and perf.loc[perf["wave"] == "2026-Q4", "date"].min() >= pd.Timestamp("2026-10-01")


def test_placements_consistent_with_format(tables, inputs):
    manifest, _ = inputs
    perf = tables["campaign_performance"]
    pairs = perf[["creative_id", "media_type", "channel", "placement"]].drop_duplicates()
    videos, images = pairs[pairs["media_type"] == "video"], pairs[pairs["media_type"] == "image"]
    assert set(videos["channel"]) <= {"ctv", "olv", "social"}
    assert set(images["channel"]) <= {"social", "display"}
    banners = manifest.loc[manifest["format"] == "banner_landscape", "creative_id"]
    assert set(pairs.loc[pairs["creative_id"].isin(banners), "placement"]) <= {"banner", "feed"}
    vertical_videos = manifest.loc[(manifest["media_type"] == "video") & (manifest["format"] == "story_vertical"), "creative_id"]
    assert "ctv" not in set(pairs.loc[pairs["creative_id"].isin(vertical_videos), "channel"])


def test_base_rates_are_realistic(tables):
    perf = tables["campaign_performance"]
    g = perf.groupby(["channel", "placement"])[COUNTS + ["spend"]].sum()
    ctr = g["clicks"] / g["impressions"]
    vcr = g["video_completes"] / g["video_starts"].replace(0, np.nan)
    assert 0.008 <= ctr[("social", "feed")] <= 0.016
    assert 0.0008 <= ctr[("display", "banner")] <= 0.003
    assert ctr[("ctv", "instream")] < 0.0005
    assert vcr[("ctv", "instream")] > 0.88
    assert 0.55 <= vcr[("olv", "instream")] <= 0.78
    assert vcr[("social", "story")] < vcr[("olv", "instream")]


def test_spend_is_skewed_not_uniform(tables):
    perf = tables["campaign_performance"]
    by_creative = perf.groupby("creative_id")["spend"].sum().sort_values(ascending=False)
    top20 = by_creative.head(round(len(by_creative) * 0.2)).sum() / by_creative.sum()
    assert top20 > 0.35
    assert perf["spend"].std() / perf["spend"].mean() > 1.0


def test_deterministic_seed(inputs):
    manifest, gt = inputs
    a = cd.generate(manifest, gt, seed=7)["campaign_performance"]
    b = cd.generate(manifest, gt, seed=7)["campaign_performance"]
    c = cd.generate(manifest, gt, seed=8)["campaign_performance"]
    pd.testing.assert_frame_equal(a, b)
    assert not a["clicks"].equals(c["clicks"]) or len(a) != len(c)
    m1, g1 = cd.example_inputs(seed=11)
    m2, g2 = cd.example_inputs(seed=11)
    pd.testing.assert_frame_equal(g1, g2)


def test_effects_table_uses_the_shared_vocabulary(tables):
    eff = tables["synthetic_truth_effects"]
    assert len(eff) == len(cd.EFFECTS)
    segments = set(tables["audience_segments"]["segment_id"])
    for e in eff.itertuples():
        assert e.feature_name in tx.FEATURES_BY_NAME
        assert e.feature_value in ins.feature_values(e.feature_name), (e.feature_name, e.feature_value)
        assert pd.isna(e.segment_id) or e.segment_id in segments
        assert e.kpi in {"ctr", "vcr", "cvr"} and e.multiplier > 0
    assert eff["segment_id"].isna().any() and eff["segment_id"].notna().any()


def test_unknown_and_missing_ground_truth_do_not_crash(inputs):
    manifest, gt = inputs
    gt = gt.copy()
    gt.loc[gt.sample(frac=0.2, random_state=0).index, ["applicability", "raw_value", "numeric_value"]] = \
        ["unknown", None, np.nan]
    gt = gt[gt["creative_id"] != "CR-0001"]  # a creative with no fingerprint at all
    out = cd.generate(manifest, gt)
    perf = out["campaign_performance"]
    assert "CR-0001" in set(perf["creative_id"])
    assert perf[COUNTS + ["spend"]].notna().all().all()
    pat = out["creative_patterns"].set_index("creative_id")
    assert not pat.loc["CR-0001", "has_red_flag"]


def test_story_summary_headline(tables):
    s = cd.story_summary(tables)
    perf = tables["campaign_performance"]
    assert s["total_spend"] == pytest.approx(perf["spend"].sum(), rel=1e-6)
    assert 0.2 <= s["red_flag_spend_share"] <= 0.8
    assert s["cpa_ratio"] > 1.15  # weak creative patterns cost materially more per conversion
    assert 0 < s["excess_cost"] < s["red_flag_spend"]
    assert {p["pattern"] for p in s["patterns"]} == {f"{f}={v}" for f, v in cd.RED_FLAGS}
    assert "synthetic" in s["headline"]


def test_second_wave_brings_new_campaigns_and_segments(tables, inputs):
    perf, camp, segs = tables["campaign_performance"], tables["campaigns"], tables["audience_segments"]
    assert set(perf["wave"]) == {"2026-Q3", "2026-Q4"} and set(camp["wave"]) == {"2026-Q3", "2026-Q4"}
    assert camp["campaign_id"].is_unique
    assert camp.loc[camp["wave"] == "2026-Q4", "campaign_id"].str.endswith("-Q4").all()
    new = set(segs.loc[segs["first_wave"] == "2026-Q4", "segment_id"])
    assert len(new) == 4
    assert not set(perf.loc[perf["wave"] == "2026-Q3", "segment_id"]) & new  # no delivery before they exist
    assert new <= set(perf.loc[perf["wave"] == "2026-Q4", "segment_id"])
    manifest, _ = inputs  # every creative runs in both waves
    for w in ("2026-Q3", "2026-Q4"):
        assert set(perf.loc[perf["wave"] == w, "creative_id"]) == set(manifest["creative_id"])
    eff = tables["synthetic_truth_effects"]
    assert set(eff.loc[eff["segment_id"].isin(new), "first_wave"]) == {"2026-Q4"}


def test_first_wave_is_unchanged_by_later_waves(inputs):
    manifest, gt = inputs
    both = cd.generate(manifest, gt)["campaign_performance"]
    one = cd.generate(manifest, gt, waves=cd.WAVES[:1])["campaign_performance"]
    pd.testing.assert_frame_equal(both[both["wave"] == "2026-Q3"].reset_index(drop=True), one.reset_index(drop=True))


@pytest.mark.parametrize("fmt,w,h,expected", [
    ("story_vertical", 1080, 1920, {"story", "feed", "instream"}),
    ("reels_vertical", 1080, 1920, {"story", "feed", "instream"}),
    ("tiktok_vertical", None, None, {"story", "feed", "instream"}),
    ("feed_portrait", 1080, 1350, {"story", "feed", "instream"}),
    ("feed_square", 1080, 1080, {"feed", "instream"}),
    ("instream_landscape", 1920, 1080, {"instream", "feed"}),
])
def test_video_formats_map_to_placements(fmt, w, h, expected):
    got = cd.placements_for("video", fmt, w, h)
    assert {p for _, p in got} == expected
    assert ("ctv", "instream") not in got or fmt == "instream_landscape"


def test_second_wave_effects_do_not_reuse_first_wave_levels():
    new = {"SEG-GAMER", "SEG-STUDENT", "SEG-NEWPARENT", "SEG-PETS"}
    old_keys = {(e.kpi, e.feature_name, e.feature_value) for e in cd.EFFECTS if e.segment_id and e.segment_id not in new}
    new_keys = [(e.kpi, e.feature_name, e.feature_value) for e in cd.EFFECTS if e.segment_id in new]
    assert len(new_keys) == 8 and not set(new_keys) & old_keys and len(set(new_keys)) == len(new_keys)

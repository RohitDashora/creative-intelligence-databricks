import os
import sys

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from creative_intel import campaign_data as cd, insights as ins, taxonomy as tx  # noqa: E402


@pytest.fixture(scope="module")
def data():
    manifest, gt = cd.example_inputs()
    tables = cd.generate(manifest, gt)
    perf = tables["campaign_performance"]
    levels = ins.feature_levels(gt)
    affinity = ins.audience_feature_affinity(perf, levels, segments=tables["audience_segments"])
    return {"manifest": manifest, "gt": gt, "perf": perf, "levels": levels, "affinity": affinity}


def _model_like(gt: pd.DataFrame) -> pd.DataFrame:
    """A model-style fingerprint: some unknowns, an invalid label, omitted rows, a wrong
    applicability claim and one failed creative."""
    mf = gt.copy()
    mf["source"], mf["model"] = "model", "test-model"
    idx = mf.sample(frac=0.15, random_state=1).index
    mf.loc[idx, ["applicability", "raw_value", "numeric_value"]] = ["unknown", None, np.nan]
    mf.loc[mf.index[(mf["feature_name"] == "hook_style") & (mf["applicability"] == "applicable")][:2],
           "raw_value"] = "jump_scare"
    img_speech = (mf["media_type"] == "image") & (mf["feature_name"] == "speech_rate")
    mf.loc[img_speech, ["applicability", "raw_value", "numeric_value"]] = ["applicable", "150", 150.0]
    mf = mf.drop(mf.index[mf["feature_name"] == "cta_timing"][:3])
    return mf[mf["creative_id"] != "CR-0002"]


def _new_creative(gt: pd.DataFrame, template: str, new_id: str, **values) -> pd.DataFrame:
    """Copy a creative's fingerprint under a new id and override some feature values."""
    fp = gt[gt["creative_id"] == template].copy()
    fp["creative_id"] = new_id
    for name, value in values.items():
        row = fp["feature_name"] == name
        num = value if isinstance(value, (int, float)) and not isinstance(value, bool) else np.nan
        raw = str(value).lower() if isinstance(value, bool) else str(value)
        fp.loc[row, ["applicability", "raw_value", "numeric_value"]] = ["applicable", raw, num]
    return fp


# ---------------------------------------------------------------- levels and matrix

def test_feature_levels_complete_and_explicit(data):
    lv, manifest = data["levels"], data["manifest"]
    assert len(lv) == 18 * len(manifest)
    assert set(lv["status"]) <= {"applicable", "not_applicable", "unknown"}
    images = lv[lv["media_type"] == "image"]
    assert (images[images["feature_name"] == "speech_rate"]["feature_value"] == "not_applicable").all()
    for name in tx.FEATURE_NAMES:
        got = set(lv.loc[(lv["feature_name"] == name) & (lv["status"] == "applicable"), "feature_value"])
        assert got <= set(ins.feature_values(name)), name


def test_feature_matrix_handles_missing_explicitly(data):
    mf = _model_like(data["gt"])
    lv = ins.feature_levels(mf)
    m = ins.feature_matrix(mf)
    assert m.index.name == "creative_id" and "CR-0002" not in m.index
    for v in tx.FEATURES_BY_NAME["hook_style"].values:
        assert f"hook_style={v}" in m.columns  # stable one-hot schema
    unknown = lv[(lv["feature_name"] == "hook_style") & (lv["status"] == "unknown")]["creative_id"]
    assert len(unknown) >= 2  # includes the invalid label
    assert m.loc[unknown, "hook_style=none"].isna().all()
    assert (m.loc[unknown, "hook_style=unknown"] == 1).all()
    images = lv.loc[lv["media_type"] == "image", "creative_id"].unique()
    assert m.loc[images, "speech_rate"].isna().all()  # model claimed applicable; taxonomy wins
    assert (m.loc[images, "speech_rate=not_applicable"] == 1).all()
    assert (m.loc[images, "audio_architecture=music_only"] == 0).all()  # not applicable -> 0, not NaN
    omitted = lv[(lv["feature_name"] == "cta_timing") & (lv["status"] == "unknown")]
    assert len(omitted) >= 1


def test_mixed_sources_are_rejected(data):
    mf = _model_like(data["gt"])
    with pytest.raises(ValueError):
        ins.feature_levels(pd.concat([data["gt"], mf]))


# ---------------------------------------------------------------- KPIs

@pytest.mark.parametrize("kpi", ["ctr", "vcr", "cvr", "cpa", "roas"])
def test_kpi_frame_defined_values(data, kpi):
    kf = ins.kpi_frame(data["perf"], kpi)
    assert len(kf) > 0 and (kf["weight"] > 0).all()
    if kpi == "cpa":
        assert kf.loc[kf["conversions"] > 0, "cpa"].notna().all()
    else:
        assert kf[kpi].notna().all()
    if kpi != "vcr":
        assert "ctv" not in set(kf["channel"])
    else:
        media = data["perf"].groupby("creative_id")["media_type"].first()
        assert (media.loc[kf["creative_id"]] == "video").all()


# ---------------------------------------------------------------- recovery of planted effects

def test_late_brand_mention_and_no_hook_hurt_vcr(data):
    lift = ins.feature_lift(data["perf"], data["levels"], "vcr")
    bottom = lift.sort_values("lift").head(8)
    late = lift[(lift["feature_name"] == "first_brand_mention") & (lift["feature_value"] == "late")].iloc[0]
    assert late["effect"] == "hurts" and late["lift"] < 0.95 and late["z_score"] < -1
    assert ("first_brand_mention", "late") in set(zip(bottom["feature_name"], bottom["feature_value"]))
    hook = lift[(lift["feature_name"] == "hook_style") & (lift["feature_value"] == "none")]
    assert len(hook) == 1, "fixture should give no-hook videos enough support"
    assert hook["effect"].iloc[0] == "hurts" and hook["lift"].iloc[0] < 0.95


def test_no_cta_hurts_ctr_most(data):
    lift = ins.feature_lift(data["perf"], data["levels"], "ctr")
    worst = lift.sort_values("lift").head(5)
    assert ("cta_mechanism", "none") in set(zip(worst["feature_name"], worst["feature_value"]))
    assert {"n_creatives", "impressions", "z_score"} <= set(lift.columns)
    assert (lift["n_creatives"] >= 5).all()  # minimum-support filter


def test_value_seekers_reward_price_and_promo_codes(data):
    aff = data["affinity"]
    top = ins.top_features_for_segment(aff, "SEG-VALUE", "cvr", n=5)
    levels = set(zip(top["feature_name"], top["feature_value"]))
    assert ("core_message_appeal", "value_price") in levels
    assert ("cta_mechanism", "promo_code") in levels
    vp = top[top["feature_value"] == "value_price"].iloc[0]
    # two waves on the 54-creative fixture: category adjustment within a segment absorbs part of the effect when 1-2
    # value-price ads dominate a category (on the real 103-creative library the lift is ~1.4); direction is what counts
    assert vp["lift"] > 1.08 and vp["index_vs_all"] > 1.1
    cpa_top = ins.top_features_for_segment(aff, "SEG-VALUE", "cpa", n=3)
    assert "value_price" in set(cpa_top["feature_value"]) and (cpa_top["lift"] < 1).all()


def test_affluent_penalize_clutter_and_families_reward_emotion(data):
    aff = data["affinity"]
    avoid = ins.top_features_for_segment(aff, "SEG-AFFLUENT", "ctr", n=5, effect="hurts")
    assert ("visual_complexity", "high") in set(zip(avoid["feature_name"], avoid["feature_value"]))
    fam = ins.top_features_for_segment(aff, "SEG-FAMILY", "ctr", n=5)
    assert ("core_message_appeal", "emotional") in set(zip(fam["feature_name"], fam["feature_value"]))
    genz = ins.top_features_for_segment(aff, "SEG-GENZ", "ctr", n=5)
    planted = {("scene_cut_velocity", "fast"), ("direct_camera_engagement", "true"), ("cta_mechanism", "swipe_up")}
    assert planted & set(zip(genz["feature_name"], genz["feature_value"]))
    rows = aff[(aff["segment_id"] == "SEG-GENZ") & (aff["kpi"] == "ctr")].set_index(["feature_name", "feature_value"])
    assert all(rows.loc[p, "lift"] > 1 for p in planted if p in rows.index)


def test_planted_effects_mostly_recovered_with_right_direction(data):
    perf, lv = data["perf"], data["levels"]
    cache, checked, right = {}, 0, 0
    for e in cd.EFFECTS:
        by = [c for c, v in (("segment_id", e.segment_id), ("channel", e.channel)) if v] or None
        key = (e.kpi, str(by))
        if key not in cache:
            cache[key] = ins.feature_lift(perf, lv, e.kpi, by=by)
        t = cache[key]
        t = t[(t["feature_name"] == e.feature_name) & (t["feature_value"] == e.feature_value)]
        if e.segment_id:
            t = t[t["segment_id"] == e.segment_id]
        if e.channel:
            t = t[t["channel"] == e.channel]
        if t.empty:
            continue  # level below minimum support in this fixture
        checked += 1
        right += int((t["lift"].iloc[0] > 1) == (e.multiplier > 1))
    assert checked >= 15
    assert right / checked >= 0.85


# ---------------------------------------------------------------- model-based importance

def test_feature_importance_finds_planted_drivers(data):
    vcr = ins.feature_importance(data["perf"], data["levels"], "vcr")
    assert {"kpi", "feature", "importance", "direction", "method"} <= set(vcr.columns)
    assert vcr["method"].iloc[0].split("+")[1] in {"shap", "permutation"}
    top = vcr.head(3).set_index("feature")
    assert "first_brand_mention" in top.index and top.loc["first_brand_mention", "direction"] == "-"
    top5 = vcr.head(5).set_index("feature")
    assert "hook_style=none" in top5.index and top5.loc["hook_style=none", "effect"] == "hurts"
    ctr = ins.feature_importance(data["perf"], data["levels"], "ctr").head(3).set_index("feature")
    assert "cta_mechanism=none" in ctr.index and ctr.loc["cta_mechanism=none", "direction"] == "-"
    cpa = ins.feature_importance(data["perf"], data["levels"], "cpa").head(5).set_index("feature")
    assert "cta_mechanism=none" in cpa.index and cpa.loc["cta_mechanism=none", "effect"] == "hurts"


# ---------------------------------------------------------------- segment helpers

def test_segments_for_a_new_value_creative(data):
    gt, aff = data["gt"], data["affinity"]
    new = _new_creative(gt, "CR-0001", "NEW-VALUE", core_message_appeal="value_price", cta_mechanism="promo_code")
    best = ins.segments_for_creative(aff, new, "NEW-VALUE", "cvr", n=3)
    assert len(best) == 3 and best["segment_id"].iloc[0] == "SEG-VALUE"
    assert best["expected_index"].iloc[0] > 1.05
    assert "value_price" in best["top_drivers"].iloc[0]
    assert ins.segments_for_creative(aff, new, "NEW-VALUE", "cpa", n=1)["segment_id"].iloc[0] == "SEG-VALUE"


def test_segments_for_a_new_gen_z_creative(data):
    gt, aff, manifest = data["gt"], data["affinity"], data["manifest"]
    template = manifest[(manifest["media_type"] == "video") & (manifest["format"] == "story_vertical")]["creative_id"].iloc[0]
    new = _new_creative(gt, template, "NEW-GENZ", scene_cut_velocity=1.0, talent_presence="single_person",
                        direct_camera_engagement=True, cta_mechanism="swipe_up")
    best = ins.segments_for_creative(aff, new, "NEW-GENZ", "ctr", n=3)
    assert best["segment_id"].iloc[0] == "SEG-GENZ"


# ---------------------------------------------------------------- fast paths give the same results

def test_segment_recommendations_match_per_creative(data):
    aff = data["affinity"]
    for lv, kpis in ((data["levels"], ["ctr", "cpa"]), (ins.feature_levels(_model_like(data["gt"])), ["cvr", "vcr"])):
        batch = ins.segment_recommendations(aff, lv, kpis, n=3)
        ids = sorted(lv.loc[lv["status"] == "applicable", "creative_id"].unique())
        assert len(batch) == 3 * len(ids) * len(kpis)
        assert batch["creative_id"].tolist() == sorted(batch["creative_id"])  # creative, then kpi, then rank
        some = ids[::3]  # the per-creative reference is slow; every third creative is plenty
        expected = pd.concat([ins.segments_for_creative(aff, lv, cid, kpi, n=3)
                              .assign(rank=lambda d: np.arange(1, len(d) + 1, dtype=np.int64))
                              for cid in some for kpi in kpis], ignore_index=True)
        got = batch[batch["creative_id"].isin(some)].reset_index(drop=True)
        pd.testing.assert_frame_equal(got, expected, check_exact=False, rtol=1e-12)


def test_aggregated_performance_gives_identical_insights(data):
    perf, lv = data["perf"], data["levels"]
    cells, by_segment = ins.aggregate_performance(perf), ins.aggregate_performance(perf, by="segment_id")
    assert "date" not in cells.columns and "segment_id" not in cells.columns
    assert len(cells) < len(by_segment) < len(perf) / 10
    counts = ["impressions", "clicks", "video_starts", "video_completes", "conversions"]
    assert cells[counts].sum().equals(perf[counts].sum())
    for kpi in ("ctr", "cpa"):
        pd.testing.assert_frame_equal(ins.kpi_frame(cells, kpi), ins.kpi_frame(perf, kpi))
        pd.testing.assert_frame_equal(ins.feature_lift(cells, lv, kpi), ins.feature_lift(perf, lv, kpi))
        pd.testing.assert_frame_equal(ins.feature_lift(by_segment, lv, kpi, by="segment_id"),
                                      ins.feature_lift(perf, lv, kpi, by="segment_id"))
    pd.testing.assert_frame_equal(ins.feature_importance(cells, ins.feature_matrix(lv), "roas"),
                                  ins.feature_importance(perf, lv, "roas"))


def test_batched_predictions_match_one_call_per_copy(data):
    """Permutation importance and partial effects score all copies in batched predict calls; the
    values must equal sklearn's permutation_importance and one predict call per copy."""
    from sklearn.inspection import permutation_importance
    fm = ins.feature_matrix(data["levels"])
    cols = [c for c in fm.columns if fm[c].nunique(dropna=True) > 1][:12]
    X = fm[cols].astype(float).reset_index(drop=True)
    rng = np.random.default_rng(0)
    y = X.fillna(0).to_numpy() @ rng.normal(size=len(cols)) + rng.normal(0, 0.1, len(X))
    w = rng.uniform(0.5, 2.0, len(X))
    with ins._single_thread():  # tiny data: as in feature_importance
        model, _ = ins._fit_model(X, y, w, seed=0)
        ref = permutation_importance(model, X, y, sample_weight=w, n_repeats=4, random_state=3,
                                     scoring="neg_mean_squared_error").importances_mean
        np.testing.assert_allclose(ins._permutation_importances(model, X, y, w, 3, 4, cols), ref, rtol=1e-12)
        np.testing.assert_allclose(ins._permutation_importances(model, X, y, w, 3, 4, cols[5:8]), ref[5:8],
                                   rtol=1e-12)
        variants = [(c, 0.5) for c in cols]
        np.testing.assert_array_equal(ins._predict_variants(model, X, variants, max_cells=1),
                                      ins._predict_variants(model, X, variants))
        rows = ins._partial_effects(model, X, w, cols, np.zeros(len(cols)), ins.KPIS["ctr"], "ctr", "test")
        for r in rows:
            col, vals = r["feature"], X[r["feature"]].dropna()
            lo, hi = ((0.0, 1.0) if set(vals.unique()) <= {0.0, 1.0}
                      else (float(vals.quantile(0.25)), float(vals.quantile(0.75))))
            x_hi, x_lo = X.copy(), X.copy()
            x_hi[col], x_lo[col] = hi, lo
            one_by_one = float(np.average(model.predict(x_hi) - model.predict(x_lo), weights=w))
            assert r["partial_effect"] == pytest.approx(one_by_one, rel=1e-12, abs=1e-15)


# ---------------------------------------------------------------- model fingerprint path

def test_insights_run_on_a_model_fingerprint(data):
    mf = _model_like(data["gt"])
    lift = ins.feature_lift(data["perf"], mf, "vcr")
    late = lift[(lift["feature_name"] == "first_brand_mention") & (lift["feature_value"] == "late")]
    assert not late.empty and late["effect"].iloc[0] == "hurts"
    assert not lift["feature_value"].isin(ins.MISSING_LEVELS).any()
    aff = ins.audience_feature_affinity(data["perf"], mf, kpis=("cvr",))
    assert set(aff["segment_id"]) == set(cd.SEGMENTS["segment_id"])
    assert "CR-0002" not in set(ins.feature_levels(mf)["creative_id"])
    imp = ins.feature_importance(data["perf"], mf, "ctr")
    assert imp["importance"].notna().all()


def test_feature_lift_by_group_with_too_few_creatives():
    """Fewer than five creatives behind every level: the per-group ridge has nothing to fit. feature_lift(by=...)
    and audience_feature_affinity return no rows (or NaN conditional indices when the minimum is lowered) instead
    of raising a TypeError."""
    manifest, gt = cd.example_inputs()
    tables = cd.generate(manifest, gt)
    keep = sorted(gt["creative_id"].unique())[:4]
    gt4 = gt[gt["creative_id"].isin(keep)]
    perf4 = tables["campaign_performance"][tables["campaign_performance"]["creative_id"].isin(keep)]
    lv = ins.feature_levels(gt4)
    assert ins.feature_lift(perf4, lv, "ctr", by="segment_id").empty
    loose = ins.feature_lift(perf4, lv, "ctr", by="segment_id", min_creatives=1, min_impressions=0)
    assert len(loose) and loose["conditional_index"].dtype.kind == "f"
    assert ins.audience_feature_affinity(perf4, lv, segments=tables["audience_segments"]).empty

import importlib.util
import json
import os
import sys
import types

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from creative_intel import audience_fit as af, campaign_data as cd, insights as ins  # noqa: E402


@pytest.fixture(scope="module")
def data():
    manifest, gt = cd.example_inputs()
    tables = cd.generate(manifest, gt)
    levels = ins.feature_levels(gt).assign(fingerprint_source="model")
    rows = af.training_frame(tables["campaign_performance"], levels, tables["audience_segments"])
    return {"tables": tables, "levels": levels, "rows": rows, "manifest": manifest}


def test_training_frame_shape_and_target(data):
    rows = data["rows"]
    assert set(af.INPUT_COLUMNS) <= set(rows.columns)
    assert set(rows["kpi"]) == {"ctr", "cvr", "vcr"}
    assert not rows.loc[rows["kpi"].isin(["ctr", "cvr"]), "channel"].eq("ctv").any()  # CTV is not a click channel
    assert rows.loc[rows["kpi"] == "vcr", "media_type"].eq("video").all()
    assert (rows["den"] >= af.MIN_DENOMINATOR).all() and np.isfinite(rows["y"]).all()
    for _, g in rows.groupby("kpi"):  # every KPI weighs the same in total
        assert g["weight"].sum() == pytest.approx(1.0)
    assert set(rows["segment_id"]) == set(data["tables"]["audience_segments"]["segment_id"])  # both waves' segments
    assert rows[list(af.INPUT_COLUMNS)].isna().sum().sum() == 0


def test_planted_effect_is_in_the_target(data):
    rows = data["rows"]
    lv = data["levels"]
    vp = set(lv[(lv["feature_name"] == "core_message_appeal") & (lv["feature_value"] == "value_price")]["creative_id"])
    r = rows[(rows["kpi"] == "cvr") & (rows["segment_id"] == "SEG-VALUE")]
    a = np.average(r.loc[r["creative_id"].isin(vp), "y"], weights=r.loc[r["creative_id"].isin(vp), "den"])
    b = np.average(r.loc[~r["creative_id"].isin(vp), "y"], weights=r.loc[~r["creative_id"].isin(vp), "den"])
    assert a - b > 0.1  # planted x1.55 for Value Seekers on value-price creatives


def test_split_is_by_creative_stable_and_disjoint(data):
    ids = data["rows"]["creative_id"].unique()
    train, held = af.split(ids)
    assert set(train).isdisjoint(held) and set(train) | set(held) == set(ids)
    assert 0.1 <= len(held) / len(ids) <= 0.4
    assert af.split(list(reversed(ids))) == (train, held)            # order does not matter
    more = list(ids) + ["CR-9999"]
    assert set(held) <= set(af.split(more)[1])                       # a new creative does not move the others


def test_encode_is_stable_and_ignores_unseen_values(data):
    rows = data["rows"]
    meta = af.build_meta(rows)
    X = af.encode(rows.head(50), meta)
    assert list(X.columns) == meta["columns"]
    assert (X.sum(axis=1) == len(af.INPUT_COLUMNS)).all()            # one hot per input column
    odd = rows.head(1).copy()
    odd["segment_id"], odd["f_hook_style"] = "SEG-NEW", "brand_new_level"
    assert af.encode(odd, meta).sum(axis=1).iloc[0] == len(af.INPUT_COLUMNS) - 2
    p = af.to_prediction(rows.head(3), np.log([1.0, 2.0, 0.5]), meta)
    assert list(p.columns) == ["log_lift", "lift", "baseline_value", "predicted_value"]
    assert np.allclose(p["predicted_value"], p["baseline_value"] * np.array([1.0, 2.0, 0.5]))


def test_metrics_reward_the_true_signal(data):
    rows = data["rows"]
    perfect, none = af.metrics(rows, rows["y"].to_numpy()), af.metrics(rows, np.zeros(len(rows)))
    assert perfect["holdout_weighted_rmse"] == pytest.approx(0.0)
    assert perfect["holdout_weighted_r2"] == pytest.approx(1.0)
    assert none["holdout_weighted_r2"] == pytest.approx(0.0)
    assert perfect["holdout_segment_rank_spearman"] > 0.99 and perfect["holdout_top_segment_in_top3"] == 1.0
    assert {"holdout_weighted_rmse_ctr", "holdout_weighted_rmse_cvr", "holdout_weighted_rmse_vcr"} <= set(none)


@pytest.mark.parametrize("champ,margin,promote", [
    (None, 0.02, True),                                   # first model
    ({af.PRIMARY_METRIC: 0.200}, 0.02, True),             # 0.190 is 5% better
    ({af.PRIMARY_METRIC: 0.192}, 0.02, False),            # 1% better: below the margin
    ({af.PRIMARY_METRIC: 0.180}, 0.02, False),            # worse
    ({af.PRIMARY_METRIC: 0.192}, 0.0, True),              # any improvement with margin 0
])
def test_gate(champ, margin, promote):
    d = af.decide({af.PRIMARY_METRIC: 0.190}, champ, margin)
    assert d["promote"] is promote and d["margin"] == margin and d["reason"]
    json.dumps(d)  # logged as gate.json


def test_gate_already_champion_never_waits():
    """A deployment-job run about the version that already is @champion (setup re-deploying the first version, or a
    re-run by hand) has nothing to compare: it passes, and auto_approve is True even with auto-approval off, so the
    approval step never stalls waiting for a person over a no-op."""
    worse = {af.PRIMARY_METRIC: 0.150}  # would fail the margin if compared
    d = af.decide({af.PRIMARY_METRIC: 0.190}, worse, 0.02, challenger_version=3, champion_version=3)
    assert d["promote"] is True and d["already_champion"] is True and "already @champion" in d["reason"]
    assert af.auto_approve(d, enabled=False) is True
    json.dumps(d)
    other = af.decide({af.PRIMARY_METRIC: 0.190}, worse, 0.02, challenger_version=4, champion_version=3)
    assert other["promote"] is False and not other.get("already_champion")
    assert af.auto_approve(other, enabled=True) is False


def test_scoring_and_aggregation(data):
    t, manifest, levels = data["tables"], data["manifest"], data["levels"]
    perf = t["campaign_performance"]
    placements = perf.groupby(["creative_id", "channel", "placement"], as_index=False)["impressions"].sum() \
        .rename(columns={"impressions": "volume"})
    cr = af.creative_inputs(levels).merge(manifest[["creative_id", "media_type", "product_category"]], on="creative_id")
    rows = af.scoring_frame(placements, cr, t["audience_segments"])
    meta = af.build_meta(data["rows"])
    rng = np.random.default_rng(0)
    scored = pd.concat([rows, af.to_prediction(rows, rng.normal(0, 0.1, len(rows)), meta)], axis=1)
    out = af.aggregate(scored)
    n_seg = t["audience_segments"]["segment_id"].nunique()
    assert set(out["kpi"]) == {"ctr", "cvr", "vcr"}
    per = out.groupby(["creative_id", "kpi"]).size()
    assert (per == n_seg).all()                                       # every segment ranked once
    assert out.groupby(["creative_id", "kpi"])["rank"].apply(lambda r: sorted(r) == list(range(1, n_seg + 1))).all()
    best = out[out["rank"] == 1]
    assert (best["predicted_lift_pct"] >= 0).all()                     # the best segment beats the average of the rest
    assert out.loc[out["kpi"] == "vcr", "creative_id"].isin(manifest.loc[manifest["media_type"] == "video", "creative_id"]).all()


def test_endpoint_rows_for_an_upload(data):
    segs = data["tables"]["audience_segments"]
    req = af.endpoint_rows({"hook_style": "talent_face"}, "video", None, cd.placements_for("video", "story_vertical"), segs)
    assert list(af.INPUT_COLUMNS) <= list(req.columns) or set(af.INPUT_COLUMNS) <= set(req.columns)
    assert set(req["kpi"]) == {"ctr", "cvr", "vcr"} and req["f_hook_style"].eq("talent_face").all()
    assert req["f_speech_rate"].eq("unknown").all() and req["product_category"].eq("unknown").all()
    assert len(req) == 3 * 3 * len(segs)                               # 3 placements x 3 KPIs x segments


def test_pyfunc_matches_the_module(data, monkeypatch):
    """The served pyfunc encodes and converts exactly like the module (a stand-in booster: xgboost is not needed)."""
    rows = data["rows"].head(200)
    meta = af.build_meta(data["rows"])
    weights = np.linspace(-0.2, 0.2, len(meta["columns"]))

    class FakeBooster:
        def load_model(self, path):
            pass

        def predict(self, dm):
            return dm.X @ weights

    fake = types.SimpleNamespace(Booster=FakeBooster, DMatrix=lambda X, feature_names=None: types.SimpleNamespace(X=X))
    monkeypatch.setitem(sys.modules, "xgboost", fake)
    path = os.path.join(os.path.dirname(af.__file__), "audience_fit_model.py")
    spec = importlib.util.spec_from_file_location("audience_fit_model_under_test", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    tmp = os.path.join(os.path.dirname(__file__), "_meta_tmp.json")
    try:
        with open(tmp, "w") as fh:
            json.dump(meta, fh)
        m = mod.AudienceFitModel()
        m.load_context(types.SimpleNamespace(artifacts={"meta": tmp, "booster": "unused"}))
        got = m.predict(None, rows[list(af.INPUT_COLUMNS)])
    finally:
        os.remove(tmp)
    want = af.to_prediction(rows.reset_index(drop=True), af.encode(rows, meta).to_numpy() @ weights, meta)
    pd.testing.assert_frame_equal(got, want.reset_index(drop=True), check_dtype=False, atol=1e-5)


def test_deployment_job_helpers():
    assert af.APPROVAL_TASK.startswith("approval")            # MLflow treats tasks named approval* as approval tasks
    assert af.approved({"approval_check": "Approved"}) and af.approved({"approval_check": " approved "})
    assert not af.approved({}) and not af.approved({"approval_check": "Rejected"}) and not af.approved(None)
    assert af.auto_approve({"promote": True}, True) and not af.auto_approve({"promote": True}, False)
    assert not af.auto_approve({"promote": False}, True)
    assert af.resolve_version("3", 2) == 3 and af.resolve_version("", 2) == 2 and af.resolve_version(None, 5) == 5
    with pytest.raises(ValueError):
        af.resolve_version("", None)

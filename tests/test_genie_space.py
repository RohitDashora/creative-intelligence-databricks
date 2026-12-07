"""The Genie space definition (src/genie) and the scripts that apply it, without API calls."""

import os
import re
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import create_genie_space as cg  # noqa: E402
import grant_app_permissions as gp  # noqa: E402

CAT, SCH = "cat", "sch"


def payload():
    return cg.build_serialized_space(cg.load_definition(), CAT, SCH)


def test_payload_is_valid_and_has_the_metric_view_volume_and_functions():
    p = payload()
    cg.check_payload(p)
    ds = p["data_sources"]
    assert [m["identifier"] for m in ds["metric_views"]] == [f"cat.sch.{n}" for n in (
        "audience_fit_metrics", "campaign_kpis", "creative_library_metrics", "creative_performance_metrics",
        "feature_performance_metrics", "fingerprint_quality_metrics")]  # the governed metric-view layer
    assert ds["volumes"] == [{"path": "/Volumes/cat/sch/creatives/"}]
    assert {f["identifier"] for f in p["instructions"]["sql_functions"]} == {
        "cat.sch.creative_profile", "cat.sch.segments_for_creative", "cat.sch.top_features_for_segment"}


def test_just_enough_tables():
    names = {t["identifier"].split(".")[-1] for t in payload()["data_sources"]["tables"]}
    # KPIs come from the metric view, transcripts and recommendations from the functions
    assert not names & {"campaign_performance", "campaigns", "audience_segments", "creative_transcripts",
                        "creative_segment_recommendations", "synthetic_truth_effects", "feature_bands"}
    assert {"creative_catalog", "creative_feature_levels", "feature_lift", "fingerprint_eval_coverage"} <= names
    assert "fingerprint_eval" not in names  # fingerprint_quality_metrics replaces it (accuracy, tolerance, MAE, tempo)
    assert "creative_manifest" not in names  # creative_catalog carries its metadata, one row per creative
    assert len(names) <= 10


def test_examples_compute_kpis_only_through_the_metric_view():
    for ex in cg.load_definition()["examples"]:
        assert "campaign_performance" not in ex["sql"], ex["file"]
        assert ex["questions"] and ex["usage"], ex["file"]
        if "campaign_kpis" in ex["sql"]:
            assert "MEASURE(`" in ex["sql"] and "GROUP BY ALL" in ex["sql"], ex["file"]


def test_instructions_are_honest_about_simulated_data():
    text = cg.load_definition()["instructions"]
    assert "SIMULATED" in text and "campaign_kpis" in text and "creative_profile" in text
    assert "associated with" in text and "Never" in text


def test_space_functions_sql_parses():
    stmts = cg.function_statements(CAT, SCH)
    names = [s.split("(", 1)[0].rsplit(".", 1)[-1] for s in stmts]
    assert names == ["creative_profile", "top_features_for_segment", "segments_for_creative"]
    assert all(s.startswith("CREATE OR REPLACE FUNCTION cat.sch.") and "{catalog}" not in s for s in stmts)


def test_merge_keeps_what_the_definition_does_not_manage():
    p = payload()
    live = {"data_sources": {"tables": [], "volumes": [{"path": "/Volumes/x/y/z/"}], "future_kind": [{"a": 1}]},
            "config": {"sample_questions": [], "theme": "dark"}, "extra": True}
    kept = cg.merge_unmanaged(p, live)
    assert sorted(kept) == ["config.theme", "data_sources.future_kind", "extra"]
    assert p["data_sources"]["volumes"] == [{"path": "/Volumes/cat/sch/creatives/"}]  # managed: ours wins


def test_grants_cover_the_metric_view_and_every_space_function():
    stmts = gp.statements(CAT, SCH, "sp")
    assert any(re.search(r"GRANT SELECT ON TABLE .*`campaign_kpis` TO", s) for s in stmts)
    for fn in ("creative_profile", "segments_for_creative", "top_features_for_segment"):
        assert any(f"FUNCTION `{CAT}`.`{SCH}`.`{fn}`" in s for s in stmts), fn

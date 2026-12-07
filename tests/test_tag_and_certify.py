"""Tests for the pure logic of scripts/tag_and_certify.py: the declarative map, key rules, the plan and the diff.
No network."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("tag_and_certify", ROOT / "scripts" / "tag_and_certify.py")
tc = importlib.util.module_from_spec(spec)
sys.modules["tag_and_certify"] = tc  # dataclasses look their module up while the file executes
spec.loader.exec_module(tc)


def all_specs():
    yield from tc.TABLES.items()
    yield from tc.VOLUMES.items()
    yield from tc.FUNCTIONS.items()
    yield from tc.NOTEBOOKS.items()
    yield from tc.WORKSPACE_SPECS.items()
    yield from tc.EXPERIMENTS.items()
    yield ("schema", tc.SCHEMA_SPEC)
    yield ("prompt", tc.PROMPT_SPEC)
    yield ("endpoint", tc.ENDPOINT_SPEC)


@pytest.mark.parametrize("name,spec", list(all_specs()))
def test_every_asset_gets_valid_prefixed_tags(name, spec):
    tags = tc.tags_for(spec, "someone@example.com")
    assert set(tags) == {f"ci_{k}" for k in ("project", "owner", "environment", "layer", "data_origin")}
    assert tags["ci_project"] == "creative-intelligence-demo" and tags["ci_owner"] == "someone@example.com"
    assert spec.certify or spec.why_not, f"{name}: say why it is not certified"


def test_simulated_tables_are_marked_simulated():
    """The honesty rule: anything built on simulated performance says so in its tags."""
    simulated = {"campaigns", "campaign_performance", "audience_segments", "synthetic_truth_effects", "campaign_story",
                 "campaign_story_patterns", "campaign_kpis", "audience_feature_affinity", "feature_lift", "feature_importance",
                 "creative_segment_recommendations", "audience_fit_scores", "feature_performance_metrics",
                 "creative_performance_metrics", "audience_fit_metrics", "creative_performance_base",
                 "feature_performance_base"}
    assert {n for n, s in tc.TABLES.items() if s.origin == tc.SIMULATED} == simulated
    for name, s in tc.WORKSPACE_SPECS.items():  # the dashboard, Genie and the app show simulated numbers
        assert s.origin == "includes_simulated", name


def test_schema_is_never_certified():
    assert not tc.SCHEMA_SPEC.certify  # the certification tag is governed, so a schema's would be inherited


def test_key_and_value_rules():
    for bad in ("ci-project", "ci.project", "a=b", "a/b", "a:b", "a,b", " ci_x", ""):
        with pytest.raises(ValueError):
            tc.check_key(bad)
    assert tc.check_key("ci_project") == "ci_project"
    with pytest.raises(ValueError):
        tc.check_value(" padded")
    with pytest.raises(ValueError):
        tc.tags_for(tc.Spec("x", "made_up_origin", False, "n/a"), "o")


def test_plan_flags_unknown_and_missing():
    todo, unknown, missing = tc.plan_names(["creative_manifest", "brand_new_table"], {"creative_manifest": None,
                                                                                    "campaigns": None})
    assert (todo, unknown, missing) == (["creative_manifest"], ["brand_new_table"], ["campaigns"])


def test_diff_only_writes_what_is_missing_and_leaves_other_tags_alone():
    current = {"ci_project": "creative-intelligence-demo", "ci_layer": "old", "someone_elses": "x"}
    want = {"ci_project": "creative-intelligence-demo", "ci_layer": "insights", "ci_owner": "o"}
    assert tc.diff(current, want) == {"ci_layer": "insights", "ci_owner": "o"}
    assert tc.diff(want, want) == {}


def test_governed_conflicts():
    assert tc.governed_conflicts(["ci_project", "project"], {"project", "owner"}) == ["project"]


def test_simulated_comment():
    assert not tc.needs_simulated_comment("SIMULATED daily delivery") and not tc.needs_simulated_comment("x (synthetic)")
    assert tc.simulated_comment("Top audience segments per creative").startswith("SIMULATED data")
    assert tc.simulated_comment("Synthetic campaigns") == "Synthetic campaigns"


@pytest.mark.parametrize("key,layer", sorted(tc.JOB_LAYERS.items()))
def test_bundle_jobs_carry_the_same_tags(key, layer):
    job = yaml.safe_load((ROOT / "resources" / f"{key}.job.yml").read_text())["resources"]["jobs"][key]
    tags = job.get("tags") or {}
    assert tags.get("ci_project") == tc.PROJECT and tags.get("ci_layer") == layer
    assert tags.get("ci_environment") == "demo" and tags.get("ci_owner") == "${workspace.current_user.userName}"

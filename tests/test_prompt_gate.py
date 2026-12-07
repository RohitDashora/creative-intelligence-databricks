"""The prompt-iteration gate and the approval / promotion tags (creative_intel/prompt_gate.py)."""

import os
import sys

import pandas as pd
import pytest
import yaml

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

from creative_intel import prompt_gate as pg  # noqa: E402


def results(base, cand, n=41):
    rows = []
    for variant, v in (("fp-v1", base), ("fp-v4", cand)):
        rows.append({"variant": variant, "scope": "held_out", "reference_source": "human", "metric": "agreement",
                     "feature": "ALL", "value": v, "n": n})
    return pd.DataFrame(rows)


def flips(fixed, broken, held=("CR-1",), other_fixed=0):
    rows = [{"creative_id": held[0], "reference_source": "human", "change": "fixed"}] * fixed
    rows += [{"creative_id": held[0], "reference_source": "human", "change": "broken"}] * broken
    rows += [{"creative_id": "CR-TRAIN", "reference_source": "human", "change": "fixed"}] * other_fixed
    rows += [{"creative_id": held[0], "reference_source": "measured", "change": "fixed"}] * 5
    return pd.DataFrame(rows, columns=["creative_id", "reference_source", "change"])


def gate(fixed, broken, **kw):
    return pg.evaluate_gate(results(0.512, 0.585), flips(fixed, broken, other_fixed=9), baseline="fp-v1",
                            candidate="fp-v4", version=5, held_out_ids=["CR-1"], **kw)


def test_gate_counts_only_held_out_human_labels():
    g = gate(4, 1)
    assert (g.fixed, g.broken, g.net) == (4, 1, 3)  # the 9 train-creative and 5 measured fixes do not count
    assert g.passed and g.delta_pts == 7.3 and "A person approves" in g.reason


def test_gate_needs_the_margin_and_at_most_the_allowed_regressions():
    assert not gate(3, 1).passed and "below the margin of 3 labels" in gate(3, 1).reason
    assert not gate(6, 3).passed and "breaks more than 2" in gate(6, 3).reason
    assert gate(6, 3, max_regressions=3).passed
    assert gate(1, 0, margin_labels=-5).passed  # a lowered margin (used to test the approval path)


def test_gate_refuses_in_sample_comparisons():
    g = pg.evaluate_gate(results(0.5, 0.9), flips(9, 0), baseline="fp-v1", candidate="fp-v4", version=5,
                         held_out_ids=[])
    assert not g.passed and "in-sample" in g.reason


def test_choose_takes_the_best_passing_candidate_or_none():
    a, b, c = gate(4, 1), gate(6, 1), gate(1, 0)
    assert pg.choose([a, b, c]) is b
    assert pg.choose([c]) is None and pg.choose([]) is None


def test_gate_never_approves_and_tags_are_strings():
    tags = pg.gate_tags(gate(4, 1), "run-1", "pi-1")
    assert pg.APPROVAL_TAG not in tags and all(isinstance(v, str) for v in tags.values())
    assert tags["gate_passed"] == "true" and tags["eval_run_id"] == "run-1"


def test_approval_needs_the_tag_and_a_reason():
    ok, msg = pg.approval_state({}, 5, "c.s.fingerprint_prompt")
    assert not ok and msg.startswith("waiting for approval") and "--approve 5" in msg and "repair this run" in msg
    assert "<" not in msg and "--catalog c " in msg  # the job UI strips <...> as HTML: no angle-bracket placeholders
    with pytest.raises(ValueError):
        pg.approval_tags("me@x", "  ")
    t = pg.approval_tags("me@x", "held-out +3 labels, regressions re-checked", at="2026-11-25T00:00:00Z")
    ok, msg = pg.approval_state(t, 5, "p")
    assert ok and "me@x" in msg and t[pg.APPROVAL_TAG] == pg.APPROVED


def test_job_shape_mirrors_the_deployment_job():
    with open(os.path.join(ROOT, "resources", "creative_intel_prompt_iteration.job.yml")) as fh:
        job = yaml.safe_load(fh)["resources"]["jobs"]["creative_intel_prompt_iteration"]
    tasks = {t["task_key"]: t for t in job["tasks"]}
    assert list(tasks) == ["propose", "evaluation", "gate", "approval_check", "promote", "refresh_enabled", "refresh",
                           "document_tables"]
    assert tasks["approval_check"]["max_retries"] == 0
    assert tasks["approval_check"]["depends_on"] == [{"task_key": "gate", "outcome": "true"}]
    assert tasks["refresh"]["run_job_task"]["job_parameters"] == {"prompt_alias": "production"}
    # a repaired run must keep the run's own refresh choice: the condition reads a task value, not the job parameter
    assert tasks["refresh_enabled"]["condition_task"]["left"] == "{{tasks.evaluation.values.refresh}}"
    assert job["max_concurrent_runs"] == 1
    params = {p["name"] for p in job["parameters"]}
    assert {"promote_margin", "max_new_regressions", "refresh"} <= params


def test_no_job_loop():
    """refresh-labels starts the prompt job, whose refresh starts the pipeline; the pipeline starts neither."""
    with open(os.path.join(ROOT, "resources", "creative_intel_pipeline.job.yml")) as fh:
        text = fh.read()
    assert "run_job_task" not in text
    with open(os.path.join(ROOT, "resources", "creative_intel_refresh_labels.job.yml")) as fh:
        refresh = yaml.safe_load(fh)["resources"]["jobs"]["creative_intel_refresh_labels"]
    started = [t["run_job_task"]["job_id"] for t in refresh["tasks"] if "run_job_task" in t]
    assert started == ["${resources.jobs.creative_intel_prompt_iteration.id}"]

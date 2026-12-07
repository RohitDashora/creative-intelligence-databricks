"""Two deployments in one workspace must never share or delete each other's objects outside the schema."""

from __future__ import annotations

import glob
import os
import sys

import yaml

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

from creative_intel.naming import experiment_path  # noqa: E402


def test_experiment_path_uses_the_deployment_prefix():
    assert experiment_path("/Users/a@b.c/my-app", "a@b.c", "audience-fit") == "/Users/a@b.c/my-app-audience-fit"
    assert experiment_path("/Users/a@b.c/my-app-/", "a@b.c", "human-loop") == "/Users/a@b.c/my-app-human-loop"
    assert experiment_path("", "a@b.c", "fingerprint-eval") == "/Users/a@b.c/creative-intelligence-fingerprint-eval"


def _yaml(path):
    with open(path, encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def test_every_job_passes_the_experiment_prefix():
    for f in glob.glob(os.path.join(ROOT, "resources", "*.job.yml")):
        for key, job in _yaml(f)["resources"]["jobs"].items():
            names = {p["name"]: p.get("default") for p in job.get("parameters", [])}
            assert names.get("experiment_prefix") == "${var.experiment_prefix}", (f, key)


def test_no_fixed_workspace_names_in_setup_deploy_or_teardown():
    """The endpoint, the Genie title and the grants scope come from bundle variables, not fixed names."""
    bad = "creative-intel-audience-fit"
    for f in ("creative_intel_setup.job.yml", "creative_intel_teardown.job.yml"):
        tasks = _yaml(os.path.join(ROOT, "resources", f))["resources"]["jobs"]
        for job in tasks.values():
            for t in job["tasks"]:
                params = (t.get("notebook_task") or {}).get("base_parameters") or {}
                assert bad not in str(params), (f, t["task_key"])
    for nb in ("teardown_all.py", "setup_grants.py", "15_deploy_audience_fit.py"):
        src = open(os.path.join(ROOT, "src", "notebooks", nb), encoding="utf-8").read()
        assert f'"{bad}")' not in src, nb  # no widget default that names another deployment's endpoint
    teardown = open(os.path.join(ROOT, "src", "notebooks", "teardown_all.py"), encoding="utf-8").read()
    assert "Creative Intelligence planner" not in teardown  # never deletes a space by a legacy title
    grants = _yaml(os.path.join(ROOT, "resources", "creative_intel_setup.job.yml"))["resources"]["jobs"]["creative_intel_setup"]
    g = [t for t in grants["tasks"] if t["task_key"] == "grants"][0]["notebook_task"]["base_parameters"]
    assert g["job_ids"].count("${resources.jobs.") >= 5 and g["dashboard_id"].startswith("${resources.dashboards.")

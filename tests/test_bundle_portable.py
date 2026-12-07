"""The bundle deploys to any workspace: no workspace host or author-specific id in it, the required variables have no
default, the app declares only what exists at deploy time, and the setup job builds the rest in dependency order."""

from __future__ import annotations

import glob
import os
import re

import yaml

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


def _load(rel: str) -> dict:
    return yaml.safe_load(open(os.path.join(ROOT, rel), encoding="utf-8"))


def _resources() -> dict:
    out: dict = {}
    for p in sorted(glob.glob(os.path.join(ROOT, "resources", "*.yml"))):
        for kind, items in (yaml.safe_load(open(p, encoding="utf-8")).get("resources") or {}).items():
            out.setdefault(kind, {}).update(items)
    return out


def test_no_workspace_host_and_required_variables():
    b = _load("databricks.yml")
    for name, t in b["targets"].items():
        assert "host" not in (t.get("workspace") or {}), f"target {name} names a workspace host"
    v = b["variables"]
    for required in ("catalog", "warehouse_id"):
        assert "default" not in v[required] and "lookup" not in v[required], required
    text = open(os.path.join(ROOT, "databricks.yml"), encoding="utf-8").read()
    for f in glob.glob(os.path.join(ROOT, "resources", "*.yml")):
        text += open(f, encoding="utf-8").read()
    assert not re.search(r"cloud\.databricks\.com|azuredatabricks\.net|\b[0-9a-f]{32}\b", text)


def test_app_declares_only_deploy_time_resources():
    app = _resources()["apps"]["creative_intel_app"]
    kinds = {next(k for k in r if k not in ("name", "description")) for r in app["resources"]}
    assert kinds <= {"sql_warehouse", "uc_securable"}, kinds  # no genie_space / serving_endpoint: setup creates those
    env = yaml.safe_load(open(os.path.join(ROOT, "src", "app.yaml"), encoding="utf-8"))["env"]
    names = {r["name"] for r in app["resources"]}
    for e in env:
        if "valueFrom" in e:
            assert e["valueFrom"] in names, e


def test_volumes_and_schema_are_declared():
    r = _resources()
    assert "creative_intel_schema" in r["schemas"]
    assert {"creative_intel_creatives", "creative_uploads"} <= set(r["volumes"])
    for v in r["volumes"].values():
        assert v["schema_name"] == "${resources.schemas.creative_intel_schema.name}"


def test_setup_job_order():
    jobs = _resources()["jobs"]
    tasks = {t["task_key"]: t for t in jobs["creative_intel_setup"]["tasks"]}
    deps = {k: {d["task_key"] for d in t.get("depends_on", [])} for k, t in tasks.items()}

    def upstream(k, seen=None):
        seen = set() if seen is None else seen
        for d in deps[k]:
            if d not in seen:
                seen.add(d)
                upstream(d, seen)
        return seen

    assert not deps["creatives"]
    for later, earlier in [("extract_fingerprint", "creatives"), ("metric_views", "creative_catalog"),
                           ("metric_views", "score_audience_fit"), ("genie_space", "metric_views"),
                           ("grants", "genie_space"), ("grants", "link_deployment_job"),
                           ("document_tables", "grants")]:
        assert earlier in upstream(later), (later, earlier)
    for t in tasks.values():
        nb = (t.get("notebook_task") or {}).get("notebook_path")
        if nb:
            assert os.path.exists(os.path.normpath(os.path.join(ROOT, "resources", nb))), nb
    assert "creative_intel_teardown" in jobs


def test_notebook_pins_are_exact():
    for p in glob.glob(os.path.join(ROOT, "src", "notebooks", "*.py")):
        for line in open(p, encoding="utf-8"):
            if line.startswith("# MAGIC %pip install"):
                pkgs = [t.strip('"') for t in line.split()[4:] if not t.startswith("-")]
                assert all("==" in x for x in pkgs), (os.path.basename(p), line.strip())

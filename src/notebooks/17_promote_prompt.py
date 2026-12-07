# Databricks notebook source
# MAGIC %md
# MAGIC # 17 · Prompt iteration · promote
# MAGIC
# MAGIC Runs after `approval_check` passed: moves `@production` of `fingerprint_prompt` to the approved version and records
# MAGIC the move on it (`promoted_from`, `promoted_by`, `promoted_at`). The `@fp_vN` aliases stay as they are. The app's
# MAGIC live runs pick the new version up within their cache time (`CI_PROMPT_CACHE_S`); the stored library results change
# MAGIC when the `refresh` task re-runs the pipeline with `prompt_alias=production`. Roll back with
# MAGIC `scripts/sync_prompts.py --promote <previous>`.

# COMMAND ----------

# MAGIC %pip install -q "mlflow[databricks]==3.18.0"
# MAGIC %restart_python

# COMMAND ----------

dbutils.widgets.text("catalog", "")
dbutils.widgets.text("schema", "creative_intelligence_demo")
dbutils.widgets.text("candidate_version", "")  # the approved version (from the evaluation task)
catalog = dbutils.widgets.get("catalog").strip()
schema = dbutils.widgets.get("schema").strip()
import re as _re  # catalog and schema are interpolated into SQL as quoted identifiers: plain names only
for _n, _v in (("catalog", catalog), ("schema", schema)):
    assert _re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_-]{0,254}", _v or ""), f"{_n} must be a plain name (letters, digits, _ or -), got {_v!r}"
version = dbutils.widgets.get("candidate_version").strip()
assert catalog and schema and version, "Set catalog, schema and candidate_version"

# COMMAND ----------

import os
import sys

import mlflow

os.environ.setdefault("MLFLOW_DISABLE_AGENT_HINT", "1")
bundle_root = os.path.abspath(os.path.join(os.getcwd(), "..", ".."))
sys.path.insert(0, os.path.join(bundle_root, "src"))
from creative_intel import prompt_gate as pg  # noqa: E402
from creative_intel import prompt_registry as pr  # noqa: E402

user = spark.sql("SELECT current_user()").first()[0]
dbutils.widgets.text("experiment_prefix", "")  # the bundle passes /Users/<you>/<app name>: see creative_intel/naming.py
_prefix = dbutils.widgets.get("experiment_prefix").strip().rstrip("-/")
mlflow.set_experiment(f"{_prefix}-human-loop" if _prefix else f"/Users/{user}/creative-intelligence-human-loop")

registry = pr.Registry(cache_ttl_s=0)
prompt_name = pr.uc_name(catalog, schema)
approved, message = pg.approval_state(registry.version_tags(prompt_name, int(version)), int(version), prompt_name)
assert approved, f"not approved, refusing to promote: {message}"  # approval_check ran, but check again: never promote unapproved
moved = pr.promote(prompt_name, int(version), registry)
registry.set_version_tags(prompt_name, int(version),
                          pg.promotion_tags(moved["previous_variant"], moved["previous_version"], user))
print(f"@production: {moved['previous_variant']} (version {moved['previous_version']}) -> {moved['variant']} "
      f"(version {moved['version']}). {message}.")
dbutils.jobs.taskValues.set(key="production_version", value=str(moved["version"]))

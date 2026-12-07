# Databricks notebook source
# MAGIC %md
# MAGIC # 16 · Prompt iteration · approval_check
# MAGIC
# MAGIC The approval task of the prompt-iteration job (the same shape as the audience-fit model's deployment job). It runs
# MAGIC only when the gate in notebook 08 recommended a candidate, and passes when that prompt version carries the tag
# MAGIC `approval_check` = `Approved`. **The gate never sets it: a person does**, after reviewing the evaluation runs in the
# MAGIC human-loop experiment:
# MAGIC
# MAGIC ```
# MAGIC .venv/bin/python scripts/sync_prompts.py --profile <profile> --catalog <catalog> --approve <version> --reason "..."
# MAGIC ```
# MAGIC
# MAGIC (it also records who, when and why), then **repair** the job run. Until then this task fails on purpose and
# MAGIC `@production` does not move. Retries are off for this task.

# COMMAND ----------

# MAGIC %pip install -q "mlflow[databricks]==3.18.0"
# MAGIC %restart_python

# COMMAND ----------

dbutils.widgets.text("catalog", "")
dbutils.widgets.text("schema", "creative_intelligence_demo")
dbutils.widgets.text("candidate_version", "")  # from the evaluation task (task value)
catalog = dbutils.widgets.get("catalog").strip()
schema = dbutils.widgets.get("schema").strip()
import re as _re  # catalog and schema are interpolated into SQL as quoted identifiers: plain names only
for _n, _v in (("catalog", catalog), ("schema", schema)):
    assert _re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_-]{0,254}", _v or ""), f"{_n} must be a plain name (letters, digits, _ or -), got {_v!r}"
version = dbutils.widgets.get("candidate_version").strip()
assert catalog and schema, "Set the catalog and schema job parameters"
assert version, "no candidate version: this task runs only when the gate passed"

# COMMAND ----------

import os
import sys

import mlflow

os.environ.setdefault("MLFLOW_DISABLE_AGENT_HINT", "1")
bundle_root = os.path.abspath(os.path.join(os.getcwd(), "..", ".."))
sys.path.insert(0, os.path.join(bundle_root, "src"))
from creative_intel import prompt_gate as pg  # noqa: E402
from creative_intel import prompt_registry as pr  # noqa: E402

# the named experiment first, so no MLflow call creates a notebook-default experiment
user = spark.sql("SELECT current_user()").first()[0]
dbutils.widgets.text("experiment_prefix", "")  # the bundle passes /Users/<you>/<app name>: see creative_intel/naming.py
_prefix = dbutils.widgets.get("experiment_prefix").strip().rstrip("-/")
mlflow.set_experiment(f"{_prefix}-human-loop" if _prefix else f"/Users/{user}/creative-intelligence-human-loop")

registry = pr.Registry(cache_ttl_s=0)
prompt_name = pr.uc_name(catalog, schema)
tags = registry.version_tags(prompt_name, int(version))
print(f"{prompt_name} version {version} ({tags.get('variant', '?')}); gate: {tags.get('gate_reason', 'not evaluated')}")
approved, message = pg.approval_state(tags, int(version), prompt_name)
if not approved:
    raise Exception(message)
print(message)
dbutils.jobs.taskValues.set(key="approved_version", value=str(version))

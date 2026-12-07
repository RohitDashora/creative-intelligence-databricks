# Databricks notebook source
# MAGIC %md
# MAGIC # 14 · Deployment job · approval_check
# MAGIC
# MAGIC The approval task of the MLflow 3 deployment job (its task key starts with `approval`). It passes when the model
# MAGIC version carries the tag `approval_check` = `Approved`: set by the evaluation task when the gate passed and
# MAGIC `auto_approve` is on, or by a person clicking **Approve** on the model version page in Catalog Explorer (which also
# MAGIC repairs this run). Until then it fails on purpose, and `@champion` does not move. Retries are off for this task.

# COMMAND ----------

# MAGIC %pip install -q "mlflow[databricks]==3.18.0"
# MAGIC %restart_python

# COMMAND ----------

dbutils.widgets.text("catalog", "")
dbutils.widgets.text("schema", "creative_intelligence_demo")
dbutils.widgets.text("model_name", "")
dbutils.widgets.text("model_version", "")
catalog = dbutils.widgets.get("catalog").strip()
schema = dbutils.widgets.get("schema").strip()
import re as _re  # catalog and schema are interpolated into SQL as quoted identifiers: plain names only
for _n, _v in (("catalog", catalog), ("schema", schema)):
    assert _re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_-]{0,254}", _v or ""), f"{_n} must be a plain name (letters, digits, _ or -), got {_v!r}"

# COMMAND ----------

import os
import sys

from mlflow import MlflowClient

bundle_root = os.path.abspath(os.path.join(os.getcwd(), "..", ".."))
sys.path.insert(0, os.path.join(bundle_root, "src"))
from creative_intel import audience_fit as af  # noqa: E402

client = MlflowClient(registry_uri="databricks-uc")
model_name = dbutils.widgets.get("model_name").strip() or f"{catalog}.{schema}.{af.MODEL_NAME}"
try:
    challenger = int(client.get_model_version_by_alias(model_name, "challenger").version)
except Exception:  # noqa: BLE001
    challenger = None
version = af.resolve_version(dbutils.widgets.get("model_version"), challenger)
tags = client.get_model_version(model_name, str(version)).tags or {}
if not af.approved(tags):
    raise Exception(
        f"waiting for approval: review the metrics on the model version page and click Approve "
        f"({model_name} version {version}; gate: {tags.get('gate_reason', 'not evaluated')}). "
        f"@champion does not move until then.")
print(f"{model_name} v{version} approved ({tags.get('approved_by', 'on the model version page')}); gate: "
      f"{tags.get('gate_reason', '')}")

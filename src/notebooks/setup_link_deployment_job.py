# Databricks notebook source
# MAGIC %md
# MAGIC # Setup · link the audience-fit model to its deployment job
# MAGIC
# MAGIC MLflow 3 deployment jobs are linked on the registered model (`deployment_job_id`); DABs cannot set that link,
# MAGIC and the model itself is registered by the first training run. Setup trains its first version with no link (and
# MAGIC runs the deployment job itself), then links the model here, so every later version, from the **audience-fit
# MAGIC training** job, starts the deployment job on its own. Idempotent.

# COMMAND ----------

# MAGIC %pip install -q "mlflow[databricks]==3.18.0"
# MAGIC %restart_python

# COMMAND ----------

dbutils.widgets.text("catalog", "")
dbutils.widgets.text("schema", "creative_intelligence_demo")
dbutils.widgets.text("deployment_job_id", "")
catalog = dbutils.widgets.get("catalog").strip()
schema = dbutils.widgets.get("schema").strip()
import re as _re  # catalog and schema are interpolated into SQL as quoted identifiers: plain names only
for _n, _v in (("catalog", catalog), ("schema", schema)):
    assert _re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_-]{0,254}", _v or ""), f"{_n} must be a plain name (letters, digits, _ or -), got {_v!r}"
job_id = dbutils.widgets.get("deployment_job_id").strip()
assert catalog and schema and job_id, "Set the catalog, schema and deployment_job_id job parameters"
model_name = f"{catalog}.{schema}.audience_fit_model"

# COMMAND ----------

import mlflow
from mlflow import MlflowClient

mlflow.set_registry_uri("databricks-uc")
client = MlflowClient()
try:
    rm = client.get_registered_model(model_name)
except Exception as e:  # noqa: BLE001 - no model yet (training skipped or failed): nothing to link
    dbutils.notebook.exit(f"no registered model {model_name} ({type(e).__name__}); nothing linked")
linked = str(getattr(rm, "deployment_job_id", None) or "")
if linked != job_id:
    client.update_registered_model(model_name, description=rm.description, deployment_job_id=job_id)
    print(f"linked {model_name} to deployment job {job_id} (was {linked or 'none'})")
else:
    print(f"{model_name} already linked to deployment job {job_id}")

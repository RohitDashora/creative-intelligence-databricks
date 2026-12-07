# Databricks notebook source
# MAGIC %md
# MAGIC # 15 · Deployment job · deploy: @champion and the `creative-intel-audience-fit` endpoint
# MAGIC
# MAGIC Runs after `approval_check` passed. Moves `@champion` to the approved version, then points the Model Serving
# MAGIC endpoint at it (an endpoint serves a *version*, not an alias): it creates the endpoint on the first run (small,
# MAGIC scale to zero) and updates it only when the version changed, waits until it is ready and sends a test request.
# MAGIC The app calls the endpoint to score audience fit for uploaded creatives; the next task re-scores the library
# MAGIC (`audience_fit_scores`).
# MAGIC
# MAGIC Scale to zero keeps the demo cheap: the first request after an idle period waits for the endpoint to wake up
# MAGIC (the app falls back to the statistics-based fit meanwhile and says so).

# COMMAND ----------

# MAGIC %pip install -q databricks-sdk==0.166.0 "mlflow[databricks]==3.18.0"
# MAGIC %restart_python

# COMMAND ----------

dbutils.widgets.text("catalog", "")
dbutils.widgets.text("schema", "creative_intelligence_demo")
dbutils.widgets.text("model_name", "")
dbutils.widgets.text("model_version", "")
dbutils.widgets.text("endpoint_name", "")  # this deployment's endpoint: the bundle passes var.audience_fit_endpoint
dbutils.widgets.text("wait_minutes", "45")
catalog = dbutils.widgets.get("catalog").strip()
schema = dbutils.widgets.get("schema").strip()
import re as _re  # catalog and schema are interpolated into SQL as quoted identifiers: plain names only
for _n, _v in (("catalog", catalog), ("schema", schema)):
    assert _re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_-]{0,254}", _v or ""), f"{_n} must be a plain name (letters, digits, _ or -), got {_v!r}"
endpoint_name = dbutils.widgets.get("endpoint_name").strip()
assert endpoint_name, "Set the endpoint_name job parameter (the bundle passes var.audience_fit_endpoint)"
wait_minutes = int(dbutils.widgets.get("wait_minutes"))

# COMMAND ----------

import json
import os
import sys
from datetime import timedelta

from databricks.sdk import WorkspaceClient
from databricks.sdk.errors import NotFound, ResourceDoesNotExist
from databricks.sdk.service.serving import DataframeSplitInput, EndpointCoreConfigInput, EndpointTag, ServedEntityInput

bundle_root = os.path.abspath(os.path.join(os.getcwd(), "..", ".."))
sys.path.insert(0, os.path.join(bundle_root, "src"))
from creative_intel import audience_fit as af, campaign_data as cd  # noqa: E402

w = WorkspaceClient()
import mlflow  # noqa: E402
from mlflow import MlflowClient  # noqa: E402

client = MlflowClient(registry_uri="databricks-uc")
model_name = dbutils.widgets.get("model_name").strip() or f"{catalog}.{schema}.{af.MODEL_NAME}"
try:
    challenger = int(client.get_model_version_by_alias(model_name, "challenger").version)
except Exception:  # noqa: BLE001
    challenger = None
version = str(af.resolve_version(dbutils.widgets.get("model_version"), challenger))
if not af.approved(client.get_model_version(model_name, version).tags):  # belt and braces: approval_check ran first
    raise Exception(f"{model_name} v{version} is not approved: @champion stays where it is")
before = None
try:
    before = client.get_model_version_by_alias(model_name, "champion").version
except Exception:  # noqa: BLE001 - first version
    pass
client.set_registered_model_alias(model_name, "champion", int(version))
client.set_model_version_tag(model_name, version, "deployed", f"@champion (was v{before or 'none'}); endpoint {endpoint_name}")
print(f"@champion: v{before or 'none'} -> v{version}")
entity = ServedEntityInput(name="champion", entity_name=model_name, entity_version=version,
                           workload_size="Small", scale_to_zero_enabled=True)
tags = [EndpointTag(key="ci_project", value="creative-intelligence-demo"), EndpointTag(key="ci_layer", value="audience_fit"),
        EndpointTag(key="ci_data_origin", value="simulated"), EndpointTag(key="ci_environment", value="demo")]

try:
    ep = w.serving_endpoints.get(endpoint_name)
except (NotFound, ResourceDoesNotExist):
    ep = None

if ep is None:
    print(f"creating {endpoint_name} with {model_name} v{version}")
    w.serving_endpoints.create(name=endpoint_name, config=EndpointCoreConfigInput(name=endpoint_name, served_entities=[entity]),
                               tags=tags)
    action = "created"
else:
    served = [(e.entity_name, str(e.entity_version)) for e in ((ep.config.served_entities if ep.config else None) or [])]
    pending = [(e.entity_name, str(e.entity_version)) for e in
               ((ep.pending_config.served_entities if ep.pending_config else None) or [])]
    if (model_name, version) in served + pending:
        print(f"{endpoint_name} already serves {model_name} v{version}")
        action = "unchanged"
    else:
        print(f"updating {endpoint_name}: {served} -> v{version}")
        w.serving_endpoints.wait_get_serving_endpoint_not_updating(endpoint_name, timeout=timedelta(minutes=wait_minutes))
        w.serving_endpoints.update_config(endpoint_name, served_entities=[entity])
        action = "updated"

ep = w.serving_endpoints.wait_get_serving_endpoint_not_updating(endpoint_name, timeout=timedelta(minutes=wait_minutes))
print(endpoint_name, ep.state.ready, ep.state.config_update, [(e.entity_name, e.entity_version) for e in ep.config.served_entities])

# COMMAND ----------

# MAGIC %md Smoke test: one vertical-video creative, every segment, the three KPIs.

# COMMAND ----------

import pandas as pd  # noqa: E402

segments = spark.table(f"`{catalog}`.`{schema}`.audience_segments").toPandas()
req = af.endpoint_rows({"hook_style": "talent_face", "direct_camera_engagement": "true", "scene_cut_velocity": "fast"},
                       "video", None, cd.placements_for("video", "story_vertical"), segments)
body = req[list(af.INPUT_COLUMNS)].to_dict(orient="split", index=False)
res = w.serving_endpoints.query(endpoint_name, dataframe_split=DataframeSplitInput(columns=body["columns"], data=body["data"]))
pred = pd.DataFrame(res.predictions)
best = af.aggregate(pd.concat([req.reset_index(drop=True), pred], axis=1))
print(best[best["rank"] <= 3][["kpi", "segment_name", "predicted_lift_pct", "rank"]].to_string(index=False))
dbutils.jobs.taskValues.set("endpoint_version", version)
dbutils.jobs.taskValues.set("endpoint_action", action)
print(json.dumps({"endpoint": endpoint_name, "model": model_name, "version": version, "action": action}))

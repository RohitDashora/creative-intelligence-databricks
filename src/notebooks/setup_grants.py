# Databricks notebook source
# MAGIC %md
# MAGIC # Setup · grants for the app's service principal
# MAGIC
# MAGIC The app declares what exists at deploy time as app resources (the SQL warehouse, the model service, the
# MAGIC two volumes). Everything setup creates later is granted here, idempotently, with `scripts/grant_app_permissions.py`:
# MAGIC
# MAGIC * `USE SCHEMA` + `SELECT` on the demo schema (tables and metric views: one grant, an app may declare at most
# MAGIC   20 resources), `SELECT`/`MODIFY` on `app_fingerprints` (live runs append to it; created here if missing),
# MAGIC   `EXECUTE` on the Genie space's UC functions;
# MAGIC * `EXECUTE`, `CREATE FUNCTION`, `MANAGE` on the schema so live runs can read the prompt version `@production`
# MAGIC   from the MLflow Prompt Registry (Beta: prompts have no read-only privilege yet; documented trade-off);
# MAGIC * `CAN_RUN` on the Genie space (every Ask in the app), `CAN_QUERY` on the audience-fit endpoint, `CAN_READ`
# MAGIC   on the dashboard and the experiments, `CAN_VIEW` on the jobs (for the app's "Open in Databricks" links).
# MAGIC
# MAGIC End users of the app need nothing here (the app runs as its service principal). To let people browse the
# MAGIC tables, metric views and Genie space themselves, grant them read access on the demo schema separately.

# COMMAND ----------

# MAGIC %pip install -q databricks-sdk==0.166.0
# MAGIC %restart_python

# COMMAND ----------

dbutils.widgets.text("catalog", "")
dbutils.widgets.text("schema", "creative_intelligence_demo")
dbutils.widgets.text("warehouse_id", "")
dbutils.widgets.text("app_name", "")
dbutils.widgets.text("audience_fit_endpoint", "")  # this deployment's endpoint (the bundle passes it)
dbutils.widgets.text("job_ids", "")               # comma-separated: this bundle's jobs (CAN_VIEW for the app's links)
dbutils.widgets.text("dashboard_id", "")          # this bundle's dashboard
dbutils.widgets.text("experiment_prefix", "")     # this deployment's MLflow experiment prefix
catalog = dbutils.widgets.get("catalog").strip()
schema = dbutils.widgets.get("schema").strip()
import re as _re  # catalog and schema are interpolated into SQL as quoted identifiers: plain names only
for _n, _v in (("catalog", catalog), ("schema", schema)):
    assert _re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_-]{0,254}", _v or ""), f"{_n} must be a plain name (letters, digits, _ or -), got {_v!r}"
warehouse_id = dbutils.widgets.get("warehouse_id").strip()
app_name = dbutils.widgets.get("app_name").strip()
assert catalog and schema and warehouse_id and app_name, "Set catalog, schema, warehouse_id and app_name"
fq = f"`{catalog}`.`{schema}`"

# COMMAND ----------

import os
import sys

bundle_root = os.path.abspath(os.path.join(os.getcwd(), "..", ".."))
sys.path.insert(0, os.path.join(bundle_root, "src"))
sys.path.insert(0, os.path.join(bundle_root, "scripts"))
import grant_app_permissions as grants  # noqa: E402
from creative_intel import runtime_config  # noqa: E402

cfg = {}
try:
    cfg = {r["key"]: r["value"] for r in spark.table(f"{fq}.{runtime_config.TABLE}").collect()}
except Exception as e:  # noqa: BLE001
    print(f"no {runtime_config.TABLE} yet ({type(e).__name__})")
endpoints = [dbutils.widgets.get("audience_fit_endpoint").strip()]
argv = ["grant_app_permissions.py", "--catalog", catalog, "--schema", schema, "--app-name", app_name,
        "--warehouse-id", warehouse_id]
if cfg.get("genie_space_id"):
    argv += ["--genie-run", "--genie-space-id", cfg["genie_space_id"]]
for ep in endpoints:
    if ep:
        argv += ["--endpoint", ep]
for j in [x.strip() for x in dbutils.widgets.get("job_ids").split(",") if x.strip()]:
    argv += ["--job-id", j]
if dbutils.widgets.get("dashboard_id").strip():
    argv += ["--dashboard-id", dbutils.widgets.get("dashboard_id").strip()]
experiment_prefix = dbutils.widgets.get("experiment_prefix").strip()
if experiment_prefix:
    argv += ["--experiment-prefix", experiment_prefix]
sys.argv = argv
grants.main()

# COMMAND ----------

# The app reads the endpoint name at start (app_runtime_config): the endpoint is created by the deployment job,
# after the app was deployed, so it cannot be an app resource.
values = {}
if endpoints[0]:
    values["audience_fit_endpoint"] = endpoints[0]
if experiment_prefix:
    values["experiment_prefix"] = experiment_prefix  # the app's "Open in Databricks" links to the experiments
if values:
    runtime_config.put(spark, fq, **values)
    print(f"app_runtime_config: {values}")

# Databricks notebook source
# MAGIC %md
# MAGIC # Setup · UC functions and the Genie space
# MAGIC
# MAGIC 1. The governed SQL functions the Genie space calls (`src/genie/functions.sql`: `creative_profile`,
# MAGIC    `top_features_for_segment`, `segments_for_creative`), `CREATE OR REPLACE FUNCTION`, by the same script.
# MAGIC 2. The Genie space **Creative Intelligence** (`scripts/create_genie_space.py`): tables, the metric views,
# MAGIC    the functions, the creatives volume, instructions and example SQL. Matched by title, so a re-run updates it.
# MAGIC 3. Its id goes into `app_runtime_config` (the app is deployed before this space exists, so the id cannot be an
# MAGIC    app resource; the app reads it at start).
# MAGIC
# MAGIC Genie spaces stay imperative in this repo (they reference tables created by setup); the teardown job deletes it.

# COMMAND ----------

# MAGIC %pip install -q databricks-sdk==0.166.0
# MAGIC %restart_python

# COMMAND ----------

dbutils.widgets.text("catalog", "")
dbutils.widgets.text("schema", "creative_intelligence_demo")
dbutils.widgets.text("warehouse_id", "")
dbutils.widgets.text("parent_path", "")  # workspace folder for the space (the bundle passes its root path)
dbutils.widgets.text("genie_title", "")  # this deployment's space title (the bundle passes it; default: space.json)
dbutils.widgets.text("space_id", "")     # update this space (default: the id this deployment recorded earlier)
catalog = dbutils.widgets.get("catalog").strip()
schema = dbutils.widgets.get("schema").strip()
import re as _re  # catalog and schema are interpolated into SQL as quoted identifiers: plain names only
for _n, _v in (("catalog", catalog), ("schema", schema)):
    assert _re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_-]{0,254}", _v or ""), f"{_n} must be a plain name (letters, digits, _ or -), got {_v!r}"
warehouse_id = dbutils.widgets.get("warehouse_id").strip()
parent_path = dbutils.widgets.get("parent_path").strip()
genie_title = dbutils.widgets.get("genie_title").strip()
space_id_param = dbutils.widgets.get("space_id").strip()
assert catalog and schema and warehouse_id, "Set the catalog, schema and warehouse_id job parameters"
fq = f"`{catalog}`.`{schema}`"

# COMMAND ----------

import os
import sys
import tempfile

bundle_root = os.path.abspath(os.path.join(os.getcwd(), "..", ".."))
sys.path.insert(0, os.path.join(bundle_root, "src"))
sys.path.insert(0, os.path.join(bundle_root, "scripts"))
import create_genie_space as genie  # noqa: E402
from creative_intel import runtime_config  # noqa: E402

title = genie_title or genie.load_definition()["space"]["title"]
# Only this deployment's space: the id it recorded before (re-runs), else exactly its title. Never a legacy title,
# so a space of another deployment in the same workspace is never matched, renamed or repointed.
recorded = None
try:
    recorded = {r["key"]: r["value"] for r in spark.table(f"{fq}.{runtime_config.TABLE}").collect()}.get("genie_space_id")
except Exception:  # noqa: BLE001 - first run: no table yet
    pass
argv = ["create_genie_space.py", "--catalog", catalog, "--schema", schema, "--warehouse-id", warehouse_id,
        "--title", title, "--backup-dir", tempfile.mkdtemp(prefix="genie-backup-")]
if space_id_param or recorded:
    argv += ["--space-id", space_id_param or recorded]
if parent_path:
    argv += ["--parent-path", parent_path]
sys.argv = argv
genie.main()

# COMMAND ----------

from databricks.sdk import WorkspaceClient

space_id = space_id_param or recorded or genie.find_space(WorkspaceClient(), title)
assert space_id, f"no Genie space titled {title!r} after the create / update"
runtime_config.put(spark, fq, genie_space_id=space_id)
print(f"app_runtime_config: genie_space_id = {space_id}")
dbutils.jobs.taskValues.set("genie_space_id", space_id)

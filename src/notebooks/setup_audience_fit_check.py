# Databricks notebook source
# MAGIC %md
# MAGIC # Setup · does the audience-fit model need a first version?
# MAGIC
# MAGIC Setup re-runs after every deploy. Training, the gate and a serving-endpoint update take a while, so setup trains
# MAGIC only when `<catalog>.<schema>.audience_fit_model` has no `@champion` yet (a fresh workspace). After that, new
# MAGIC versions come from the separate **audience-fit training** job and go live through the **audience-fit deployment**
# MAGIC job (MLflow 3 deployment job: evaluation, approval, deploy). Sets the task value `needed` to `true` / `false`.

# COMMAND ----------

dbutils.widgets.text("catalog", "")
dbutils.widgets.text("schema", "creative_intelligence_demo")
dbutils.widgets.dropdown("force", "false", ["true", "false"])  # train even when a champion exists
catalog = dbutils.widgets.get("catalog").strip()
schema = dbutils.widgets.get("schema").strip()
import re as _re  # catalog and schema are interpolated into SQL as quoted identifiers: plain names only
for _n, _v in (("catalog", catalog), ("schema", schema)):
    assert _re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_-]{0,254}", _v or ""), f"{_n} must be a plain name (letters, digits, _ or -), got {_v!r}"
assert catalog and schema, "Set the catalog and schema job parameters"
model_name = f"{catalog}.{schema}.audience_fit_model"

# COMMAND ----------

from databricks.sdk import WorkspaceClient

w = WorkspaceClient()
champion = None
try:
    champion = w.model_versions.get_by_alias(model_name, "champion")
except Exception as e:  # NotFound: no model or no alias yet
    print(f"no @champion for {model_name} ({type(e).__name__})")
needed = dbutils.widgets.get("force") == "true" or champion is None
print(f"{model_name}@champion = {getattr(champion, 'version', None)} -> train a first version: {needed}")
dbutils.jobs.taskValues.set("needed", "true" if needed else "false")

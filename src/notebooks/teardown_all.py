# Databricks notebook source
# MAGIC %md
# MAGIC # Teardown · the inverse of setup
# MAGIC
# MAGIC Drops the imperative-only state, in reverse dependency order, so `bundle destroy` can remove the declarative
# MAGIC remainder (schema, volumes, experiments, app, jobs, dashboard):
# MAGIC
# MAGIC 1. the Genie space: the id setup recorded in `app_runtime_config`, else the space with exactly this deployment's
# MAGIC    title (`genie_title`); never a space matched loosely;
# MAGIC 2. the audience-fit serving endpoint (created by the deployment job's deploy task);
# MAGIC 3. the registered model `audience_fit_model` and all its versions (registered by training; imperative because
# MAGIC    its MLflow 3 deployment-job link cannot be declared);
# MAGIC 4. the Prompt Registry prompt `fingerprint_prompt` and its versions;
# MAGIC 5. defensive `DROP SCHEMA … CASCADE`: tables, metric views, UC functions, volume contents, also after a
# MAGIC    partially failed deploy.
# MAGIC
# MAGIC 6. the MLflow experiments the notebooks created (`<experiment_prefix>-*`, see creative_intel/naming.py), with the labeling
# MAGIC    sessions in the human-loop experiment. Idempotent: every step is a
# MAGIC no-op when its object is already gone.

# COMMAND ----------

# MAGIC %pip install -q databricks-sdk==0.166.0 "mlflow[databricks]==3.18.0"
# MAGIC %restart_python

# COMMAND ----------

dbutils.widgets.text("catalog", "")
dbutils.widgets.text("schema", "creative_intelligence_demo")
dbutils.widgets.text("audience_fit_endpoint", "")  # the bundle passes this deployment's endpoint name
dbutils.widgets.text("experiment_prefix", "")      # the bundle passes /Users/<you>/<app name>
dbutils.widgets.text("genie_title", "")            # the bundle passes this deployment's Genie space title
catalog = dbutils.widgets.get("catalog").strip()
schema = dbutils.widgets.get("schema").strip()
import re as _re  # catalog and schema are interpolated into SQL as quoted identifiers: plain names only
for _n, _v in (("catalog", catalog), ("schema", schema)):
    assert _re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_-]{0,254}", _v or ""), f"{_n} must be a plain name (letters, digits, _ or -), got {_v!r}"
endpoint = dbutils.widgets.get("audience_fit_endpoint").strip()
experiment_prefix = dbutils.widgets.get("experiment_prefix").strip()
genie_title = dbutils.widgets.get("genie_title").strip()
assert catalog and schema, "Set the catalog and schema job parameters"

# COMMAND ----------

import json
import os

from databricks.sdk import WorkspaceClient

w = WorkspaceClient()
bundle_root = os.path.abspath(os.path.join(os.getcwd(), "..", ".."))


def step(label, fn):
    try:
        print(f"{label}: {fn() or 'done'}")
    except Exception as e:  # noqa: BLE001 - idempotent teardown: report and go on
        print(f"{label}: skipped ({type(e).__name__}: {str(e)[:200]})")


def recorded_genie_id():
    try:
        rows = spark.sql(f"SELECT value FROM `{catalog}`.`{schema}`.app_runtime_config WHERE key = 'genie_space_id'").collect()
        return rows[0][0] if rows and rows[0][0] else None
    except Exception:  # noqa: BLE001 - no table yet (setup never ran)
        return None


def drop_genie():
    # Only this deployment's space: the id setup recorded, else exactly this deployment's title. Never other spaces.
    space_id = recorded_genie_id()
    if space_id:
        w.genie.trash_space(space_id)
        return f"deleted Genie space {space_id} (recorded by setup)"
    if not genie_title:
        return "no recorded space id and no genie_title: nothing deleted"
    found, token = [], None
    while True:
        resp = w.genie.list_spaces(page_size=100, page_token=token)
        found += [s.space_id for s in resp.spaces or [] if s.title == genie_title]
        token = resp.next_page_token
        if not token:
            break
    if len(found) != 1:
        return f"{len(found)} spaces titled {genie_title!r}: not deleting by title (delete it by hand if it is this demo's)"
    w.genie.trash_space(found[0])
    return f"deleted Genie space {found[0]} titled {genie_title!r}"


def drop_endpoint():
    if not endpoint:
        return "no audience_fit_endpoint parameter: nothing deleted"
    w.serving_endpoints.delete(endpoint)
    return f"deleted serving endpoint {endpoint}"


def drop_model():
    name = f"{catalog}.{schema}.audience_fit_model"
    w.registered_models.delete(name)  # also deletes its versions and aliases
    return f"deleted registered model {name}"


def drop_prompt():
    import mlflow
    from mlflow import MlflowClient

    mlflow.set_registry_uri("databricks-uc")
    c, name = MlflowClient(), f"{catalog}.{schema}.fingerprint_prompt"
    versions = c.search_prompt_versions(name).prompt_versions
    for v in versions:
        for alias in list(getattr(v, "aliases", None) or []):
            c.delete_prompt_alias(name, alias)
        c.delete_prompt_version(name, str(v.version))
    c.delete_prompt(name)
    return f"deleted prompt {name} ({len(versions)} versions)"


def drop_experiments():
    # the notebooks create these by path (mlflow.set_experiment), so bundle destroy does not know them
    me = w.current_user.me().user_name
    p = experiment_prefix.rstrip("-/")
    gone = []
    for suffix in ("fingerprint-eval", "human-loop", "audience-fit", "prompt-iteration"):
        path = f"{p}-{suffix}" if p else f"/Users/{me}/creative-intelligence-{suffix}"
        try:
            exp = w.experiments.get_by_name(path).experiment
        except Exception:  # noqa: BLE001 - not there
            continue
        w.experiments.delete_experiment(exp.experiment_id)
        gone.append(path)
    return f"deleted {len(gone)} experiment(s): {', '.join(gone) or 'none'}"


step("Genie space", drop_genie)
step("audience-fit endpoint", drop_endpoint)
step("registered model", drop_model)
step("prompt", drop_prompt)
step("MLflow experiments", drop_experiments)

# COMMAND ----------

spark.sql(f"DROP SCHEMA IF EXISTS `{catalog}`.`{schema}` CASCADE")
print(f"dropped schema {catalog}.{schema} (if it existed)")

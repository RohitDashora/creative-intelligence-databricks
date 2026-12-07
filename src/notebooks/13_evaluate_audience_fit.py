# Databricks notebook source
# MAGIC %md
# MAGIC # 13 · Deployment job · evaluation: the new version vs @champion
# MAGIC
# MAGIC The first task of the MLflow 3 **deployment job** *Creative Intelligence - audience-fit deployment*. Unity Catalog
# MAGIC starts the job for every new version of `audience_fit_model` with the job parameters `model_name` and
# MAGIC `model_version`.
# MAGIC
# MAGIC 1. Rebuild the held-out creatives (the same hash split and share the version was trained with).
# MAGIC 2. `mlflow.models.evaluate` the new version **and** the current `@champion` on them (regressor metrics), and log
# MAGIC    the volume-weighted metrics the gate uses to each model version (they show on its page in Catalog Explorer).
# MAGIC 3. The gate (`creative_intel/audience_fit.py: decide`): pass if there is no champion yet, or if the new version's
# MAGIC    held-out weighted RMSE is better by at least `promote_margin`. `gate.json` is logged to this run.
# MAGIC 4. If it passes and `auto_approve` is on, approve the version on the model's behalf (tag `approval_check` =
# MAGIC    `Approved`). Otherwise the next task, `approval_check`, waits for a person to click **Approve** on the model
# MAGIC    version page; until then `@champion` does not move.
# MAGIC
# MAGIC SIMULATED performance data: the comparison shows the method.

# COMMAND ----------

# MAGIC %pip install -q xgboost==3.2.0 "mlflow[databricks]==3.18.0"
# MAGIC %restart_python

# COMMAND ----------

dbutils.widgets.text("catalog", "")
dbutils.widgets.text("schema", "creative_intelligence_demo")
dbutils.widgets.text("model_name", "")
dbutils.widgets.text("model_version", "")
dbutils.widgets.text("kpis", "ctr,cvr,vcr")
dbutils.widgets.text("holdout_share", "0.25")
dbutils.widgets.text("promote_margin", "0.02")
dbutils.widgets.text("auto_approve", "true")
catalog = dbutils.widgets.get("catalog").strip()
schema = dbutils.widgets.get("schema").strip()
import re as _re  # catalog and schema are interpolated into SQL as quoted identifiers: plain names only
for _n, _v in (("catalog", catalog), ("schema", schema)):
    assert _re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_-]{0,254}", _v or ""), f"{_n} must be a plain name (letters, digits, _ or -), got {_v!r}"
kpis = [k.strip() for k in dbutils.widgets.get("kpis").split(",") if k.strip()]
promote_margin = float(dbutils.widgets.get("promote_margin"))
auto = dbutils.widgets.get("auto_approve").strip().lower() in ("1", "true", "yes", "on")
fq = f"`{catalog}`.`{schema}`"

# The named experiment first: any MLflow call before set_experiment would create a notebook-default experiment.
import mlflow  # noqa: E402

user = spark.sql("SELECT current_user()").first()[0]
dbutils.widgets.text("experiment_prefix", "")  # the bundle passes /Users/<you>/<app name>: see creative_intel/naming.py
_prefix = dbutils.widgets.get("experiment_prefix").strip().rstrip("-/")
mlflow.set_experiment(f"{_prefix}-audience-fit" if _prefix else f"/Users/{user}/creative-intelligence-audience-fit")
mlflow.set_registry_uri("databricks-uc")

# COMMAND ----------

import json
import os
import sys
from datetime import datetime, timezone

import numpy as np
from mlflow import MlflowClient

bundle_root = os.path.abspath(os.path.join(os.getcwd(), "..", ".."))
sys.path.insert(0, os.path.join(bundle_root, "src"))
from creative_intel import audience_fit as af  # noqa: E402

client = MlflowClient(registry_uri="databricks-uc")
model_name = dbutils.widgets.get("model_name").strip() or f"{catalog}.{schema}.{af.MODEL_NAME}"


def alias_version(alias: str):
    try:
        return int(client.get_model_version_by_alias(model_name, alias).version)
    except Exception:  # noqa: BLE001 - alias not set yet
        return None


version = af.resolve_version(dbutils.widgets.get("model_version"), alias_version("challenger"))
mv = client.get_model_version(model_name, str(version))
champion = alias_version("champion")
holdout_share = float((mv.tags or {}).get("holdout_share") or dbutils.widgets.get("holdout_share"))
print(f"evaluating {model_name} v{version} against @champion = {f'v{champion}' if champion else 'none'} "
      f"(holdout_share {holdout_share})")

has_wave = "wave" in spark.table(f"{fq}.campaign_performance").columns
perf = spark.sql(f"""
  SELECT creative_id, segment_id, channel, placement, media_type, product_category,
         SUM(impressions) AS impressions, SUM(clicks) AS clicks, SUM(video_starts) AS video_starts,
         SUM(video_completes) AS video_completes, SUM(conversions) AS conversions
  FROM {fq}.campaign_performance GROUP BY ALL""").toPandas()
levels = spark.table(f"{fq}.creative_feature_levels").where("fingerprint_source = 'model'").toPandas()
segments = spark.table(f"{fq}.audience_segments").toPandas()
rows = af.training_frame(perf, levels, segments, kpis)
_, held_ids = af.split(rows["creative_id"].unique(), holdout_share)
ho = rows[rows["creative_id"].isin(held_ids)].reset_index(drop=True)
eval_data = ho[list(af.INPUT_COLUMNS) + ["y"]]
print(f"{len(ho):,} held-out rows on {len(held_ids)} creatives")

# COMMAND ----------


def evaluate(v: int, role: str) -> dict:
    """mlflow.models.evaluate (regressor metrics, linked to the version) + the gate's weighted metrics."""
    uri = f"models:/{model_name}/{v}"
    ver = client.get_model_version(model_name, str(v))
    with mlflow.start_run(run_name=f"{role}-v{v}", nested=True,
                          tags={"ci_project": "creative-intelligence-demo", "ci_layer": "audience_fit",
                                "ci_data_origin": "simulated", "step": "deployment_evaluation", "role": role,
                                "model_version": str(v)}):
        res = mlflow.models.evaluate(model=uri, data=eval_data, targets="y", predictions="log_lift",
                                     model_type="regressor", evaluator_config={"log_model_explainability": False})
        pred = mlflow.pyfunc.load_model(uri).predict(ho[list(af.INPUT_COLUMNS)])["log_lift"].to_numpy()
        m = {k: v_ for k, v_ in af.metrics(ho, pred, prefix="holdout_").items() if np.isfinite(v_)}
        model_id = getattr(ver, "model_id", None)
        mlflow.log_metrics(m, model_id=model_id) if model_id else mlflow.log_metrics(m)
    return {**m, **{f"evaluate_{k}": float(x) for k, x in (res.metrics or {}).items() if isinstance(x, (int, float))}}


with mlflow.start_run(run_name=f"deploy-eval-v{version}-{datetime.now(timezone.utc):%Y%m%d-%H%M%S}",
                      tags={"ci_project": "creative-intelligence-demo", "ci_layer": "audience_fit",
                            "ci_data_origin": "simulated", "step": "deployment_evaluation",
                            "model_version": str(version), "champion_version": str(champion or "")}) as run:
    mlflow.log_params({"model_name": model_name, "model_version": version, "champion_version": champion or "none",
                       "holdout_share": holdout_share, "promote_margin": promote_margin, "auto_approve": auto,
                       "n_creatives_holdout": len(held_ids), "has_wave": has_wave})
    challenger_m = evaluate(version, "challenger")
    champion_m = evaluate(champion, "champion") if champion is not None and champion != version else None
    # a run about the current champion has nothing to compare: af.decide passes it as already_champion (no wait)
    decision = af.decide(challenger_m, champion_m, promote_margin, challenger_version=version,
                         champion_version=champion)
    decision.update({"model_name": model_name, "model_version": version, "champion_version": champion,
                     "holdout_creatives": len(held_ids), "auto_approve": auto,
                     "decided_at": datetime.now(timezone.utc).isoformat()})
    mlflow.log_dict(decision, "gate.json")
    mlflow.log_metrics({"gate_passed": 1.0 if decision["promote"] else 0.0,
                        **{f"challenger_{k}": v for k, v in challenger_m.items() if k.startswith("holdout_")},
                        **({f"champion_{k}": v for k, v in champion_m.items() if k.startswith("holdout_")} if champion_m else {})})
    eval_run_id = run.info.run_id

tags = {"gate_decision": "passed" if decision["promote"] else "below margin: needs a person's approval",
        "gate_reason": decision["reason"][:250], "gate_champion_version": str(champion or "none"),
        "gate_eval_run_id": eval_run_id, "holdout_weighted_rmse": f"{challenger_m[af.PRIMARY_METRIC]:.5f}"}
if af.auto_approve(decision, auto):
    tags[af.APPROVAL_TASK] = af.APPROVED
    tags["approved_by"] = "deployment job gate (auto_approve)"
for k, v in tags.items():
    client.set_model_version_tag(model_name, str(version), k, v)
dbutils.jobs.taskValues.set("gate_passed", bool(decision["promote"]))
print(json.dumps(decision, indent=2))
print("auto-approved" if af.APPROVAL_TASK in tags else
      "NOT approved automatically: approval_check waits until a person clicks Approve on the model version page")

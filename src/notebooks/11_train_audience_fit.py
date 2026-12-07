# Databricks notebook source
# MAGIC %md
# MAGIC # 11 · Train the audience-fit model (XGBoost, MLflow, Unity Catalog)
# MAGIC
# MAGIC Which audience segments does a creative fit? One XGBoost regressor learns it from the (SIMULATED) delivery:
# MAGIC creative fingerprint levels × audience segment × channel × placement → the KPI's lift over the channel ×
# MAGIC placement baseline, for CTR, CVR and VCR in one model (`kpi` is an input). New creatives, new campaigns and new
# MAGIC audience data (the second wave, the new segments) are what call for re-training: the job
# MAGIC *Creative Intelligence - audience-fit training* runs this notebook when `campaign_performance` or
# MAGIC `creative_fingerprint` change.
# MAGIC
# MAGIC 1. Build the training rows (`creative_intel/audience_fit.py`): ratios of sums, smoothed, weighted by volume.
# MAGIC 2. Hold out creatives by a fixed hash (`holdout_share`): the score is on creatives the model never saw, and the
# MAGIC    same creatives are held out in every run, so the current champion never saw them either.
# MAGIC 3. Train, log everything to the MLflow experiment `creative-intelligence-audience-fit`: parameters, metrics,
# MAGIC    the Delta versions of the input tables (`mlflow.log_input`), SHAP importance, the feature layout, a signature
# MAGIC    and an input example.
# MAGIC 4. Register a new version of `<catalog>.<schema>.audience_fit_model` in Unity Catalog and give it `@challenger`.
# MAGIC    The registered model is linked to the **deployment job** *Creative Intelligence - audience-fit deployment*
# MAGIC    (MLflow 3 deployment jobs): every new version starts it with `model_name` / `model_version`. That job evaluates
# MAGIC    the version against `@champion` on the same held-out creatives, approves it automatically when it is better by
# MAGIC    `promote_margin` (otherwise it waits for a person to click **Approve** on the model version page), then moves
# MAGIC    `@champion`, updates the serving endpoint and re-scores the library. This notebook never moves `@champion`.
# MAGIC
# MAGIC Performance data is SIMULATED from planted effects: the model learns them, which shows the method; it is not a
# MAGIC real-world result.

# COMMAND ----------

# MAGIC %pip install -q xgboost==3.2.0 shap==0.51.0 matplotlib==3.11.2 "mlflow[databricks]==3.18.0"
# MAGIC %restart_python

# COMMAND ----------

dbutils.widgets.text("catalog", "")
dbutils.widgets.text("schema", "creative_intelligence_demo")
dbutils.widgets.text("kpis", "ctr,cvr,vcr")
dbutils.widgets.text("holdout_share", "0.25")
dbutils.widgets.text("deployment_job_id", "")  # the deployment job linked to the registered model
dbutils.widgets.text("num_boost_round", "400")
dbutils.widgets.text("max_depth", "4")
catalog = dbutils.widgets.get("catalog").strip()
schema = dbutils.widgets.get("schema").strip()
import re as _re  # catalog and schema are interpolated into SQL as quoted identifiers: plain names only
for _n, _v in (("catalog", catalog), ("schema", schema)):
    assert _re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_-]{0,254}", _v or ""), f"{_n} must be a plain name (letters, digits, _ or -), got {_v!r}"
kpis = [k.strip() for k in dbutils.widgets.get("kpis").split(",") if k.strip()]
holdout_share = float(dbutils.widgets.get("holdout_share"))
deployment_job_id = dbutils.widgets.get("deployment_job_id").strip()
num_boost_round = int(dbutils.widgets.get("num_boost_round"))
max_depth = int(dbutils.widgets.get("max_depth"))
fq = f"`{catalog}`.`{schema}`"

# The named experiment first: any MLflow call before set_experiment would create a notebook-default experiment.
import mlflow  # noqa: E402

user = spark.sql("SELECT current_user()").first()[0]
dbutils.widgets.text("experiment_prefix", "")  # the bundle passes /Users/<you>/<app name>: see creative_intel/naming.py
_prefix = dbutils.widgets.get("experiment_prefix").strip().rstrip("-/")
experiment_path = f"{_prefix}-audience-fit" if _prefix else f"/Users/{user}/creative-intelligence-audience-fit"
experiment = mlflow.set_experiment(experiment_path)
mlflow.set_registry_uri("databricks-uc")

# COMMAND ----------

import json
import os
import sys
import tempfile
from datetime import datetime, timezone

import numpy as np
import pandas as pd
import xgboost as xgb
from mlflow import MlflowClient
from mlflow.models import infer_signature

bundle_root = os.path.abspath(os.path.join(os.getcwd(), "..", ".."))
sys.path.insert(0, os.path.join(bundle_root, "src"))
from creative_intel import audience_fit as af  # noqa: E402

model_name = f"{catalog}.{schema}.{af.MODEL_NAME}"
client = MlflowClient(registry_uri="databricks-uc")


def table_version(name: str) -> int:
    return int(spark.sql(f"DESCRIBE HISTORY {fq}.{name} LIMIT 1").first()["version"])


inputs = {t: table_version(t) for t in ("campaign_performance", "creative_feature_levels", "audience_segments")}
has_wave = "wave" in spark.table(f"{fq}.campaign_performance").columns  # added with the second wave (notebook 04)
perf = spark.sql(f"""
  SELECT creative_id, segment_id, channel, placement, media_type, product_category,
         {"wave" if has_wave else "'2026-Q3' AS wave"},
         SUM(impressions) AS impressions, SUM(clicks) AS clicks, SUM(video_starts) AS video_starts,
         SUM(video_completes) AS video_completes, SUM(conversions) AS conversions
  FROM {fq}.campaign_performance GROUP BY ALL""").toPandas()
levels = spark.table(f"{fq}.creative_feature_levels").where("fingerprint_source = 'model'").toPandas()
segments = spark.table(f"{fq}.audience_segments").toPandas()
waves = sorted(perf["wave"].dropna().unique().tolist()) if "wave" in perf.columns else ["2026-Q3"]

rows = af.training_frame(perf, levels, segments, kpis)
train_ids, held_ids = af.split(rows["creative_id"].unique(), holdout_share)
assert len(train_ids) >= af.MIN_TRAIN_CREATIVES, (
    f"audience fit needs at least {af.MIN_TRAIN_CREATIVES} creatives to train on ({len(train_ids)} after holding "
    f"{len(held_ids)} out, of {rows['creative_id'].nunique()} with SIMULATED delivery): add creatives to the volume "
    "and re-run setup")
tr, ho = rows[rows["creative_id"].isin(train_ids)], rows[rows["creative_id"].isin(held_ids)]
meta = af.build_meta(tr, {"kpis": kpis, "holdout_share": holdout_share, "waves": waves, "target": "log lift vs channel x placement baseline"})
print(f"{len(rows):,} rows · {rows['creative_id'].nunique()} creatives ({len(train_ids)} train, {len(held_ids)} held out) · "
      f"{rows['segment_id'].nunique()} segments · waves {waves} · {len(meta['columns'])} one-hot columns")


def dmatrix(df: pd.DataFrame, with_label: bool = True) -> xgb.DMatrix:
    X = af.encode(df, meta).to_numpy()
    names = [f"x{i}" for i in range(X.shape[1])]
    if not with_label:
        return xgb.DMatrix(X, feature_names=names)
    w = df["weight"].to_numpy()
    return xgb.DMatrix(X, label=df["y"].to_numpy(), weight=w * len(w) / w.sum(), feature_names=names)

# COMMAND ----------

# MAGIC %md ## Train and log the run

# COMMAND ----------

params = {"objective": "reg:squarederror", "max_depth": max_depth, "eta": 0.05, "subsample": 0.8,
          "colsample_bytree": 0.8, "min_child_weight": 5.0, "lambda": 1.0, "seed": 42, "nthread": 4}
run_name = f"audience-fit-{datetime.now(timezone.utc):%Y%m%d-%H%M%S}"
tags = {"ci_project": "creative-intelligence-demo", "ci_layer": "audience_fit", "ci_data_origin": "simulated",
        "model_family": "xgboost", "target": "log_lift", "kpis": ",".join(kpis), "waves": ",".join(waves)}

with mlflow.start_run(run_name=run_name, tags=tags) as run:
    dtrain = dmatrix(tr)
    booster = xgb.train(params, dtrain, num_boost_round=num_boost_round)
    p_tr, p_ho = booster.predict(dmatrix(tr, False)), booster.predict(dmatrix(ho, False))
    m = {**af.metrics(tr, p_tr, prefix="train_"), **af.metrics(ho, p_ho, prefix="holdout_")}
    mlflow.log_params({**{f"xgb_{k}": v for k, v in params.items()}, "num_boost_round": num_boost_round,
                       "holdout_share": holdout_share, "kpis": ",".join(kpis),
                       "n_rows_train": len(tr), "n_rows_holdout": len(ho), "n_creatives_train": len(train_ids),
                       "n_creatives_holdout": len(held_ids), "n_segments": rows["segment_id"].nunique(),
                       "n_features_one_hot": len(meta["columns"]), "waves": ",".join(waves),
                       "smooth_events": af.SMOOTH_EVENTS, "min_denominator": af.MIN_DENOMINATOR,
                       **{f"delta_version_{t}": v for t, v in inputs.items()}})
    mlflow.log_metrics({k: v for k, v in m.items() if np.isfinite(v)})
    for t, v in inputs.items():  # training data lineage: the exact Delta versions
        mlflow.log_input(mlflow.data.load_delta(table_name=f"{catalog}.{schema}.{t}", version=v, name=t), context="training")

    tmp = tempfile.mkdtemp()
    booster_path, meta_path = os.path.join(tmp, "booster.json"), os.path.join(tmp, "meta.json")
    booster.save_model(booster_path)
    with open(meta_path, "w") as fh:
        json.dump(meta, fh)
    mlflow.log_dict({"train": train_ids, "holdout": held_ids}, "holdout_creatives.json")
    mlflow.log_dict({"input_columns": meta["input_columns"], "one_hot_columns": meta["columns"]}, "features.json")

    # SHAP: mean |SHAP| per one-hot column, summed per input (fingerprint feature, segment, channel, ...)
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    sample = tr.sample(min(3000, len(tr)), random_state=0)
    Xs = af.encode(sample, meta)
    # tree SHAP from XGBoost itself (pred_contribs; the last column is the bias), so no shap/xgboost version coupling
    sv = booster.predict(xgb.DMatrix(Xs.to_numpy(), feature_names=[f"x{i}" for i in range(Xs.shape[1])]),
                         pred_contribs=True)[:, :-1]
    imp = pd.DataFrame({"column": meta["columns"], "mean_abs_shap": np.abs(sv).mean(axis=0)})
    imp["input"] = imp["column"].str.split("=").str[0]
    by_input = imp.groupby("input", as_index=False)["mean_abs_shap"].sum().sort_values("mean_abs_shap", ascending=False)
    mlflow.log_table(by_input, "shap_importance_by_input.json")
    mlflow.log_table(imp.sort_values("mean_abs_shap", ascending=False).head(60), "shap_importance_top_levels.json")
    try:
        import shap
        plt.figure()
        shap.summary_plot(sv, Xs, feature_names=meta["columns"], max_display=20, show=False)
    except Exception as e:  # noqa: BLE001 - the plot is a nicety; fall back to a bar chart of the same numbers
        print(f"shap plot unavailable ({type(e).__name__}); bar chart instead")
        top = by_input.head(20).iloc[::-1]
        plt.figure(figsize=(7, 6))
        plt.barh(top["input"], top["mean_abs_shap"])
        plt.xlabel("mean |SHAP| (log lift)")
    plt.title("Audience-fit model: SHAP (SIMULATED data)")
    plt.tight_layout()
    mlflow.log_figure(plt.gcf(), "shap_summary.png")
    plt.close("all")

    # the pyfunc ("models from code"): the same encoding as the module, checked below before registering
    example = ho[list(af.INPUT_COLUMNS)].head(5) if len(ho) else tr[list(af.INPUT_COLUMNS)].head(5)
    out_example = af.to_prediction(example.reset_index(drop=True), booster.predict(dmatrix(example, False)), meta)
    model_code = os.path.join(bundle_root, "src", "creative_intel", "audience_fit_model.py")
    info = mlflow.pyfunc.log_model(
        name="model", python_model=model_code, artifacts={"booster": booster_path, "meta": meta_path},
        signature=infer_signature(example, out_example), input_example=example,
        pip_requirements=[f"xgboost=={xgb.__version__}", f"pandas=={pd.__version__}", f"numpy=={np.__version__}",
                          f"mlflow=={mlflow.__version__}"])
    loaded = mlflow.pyfunc.load_model(info.model_uri)
    got = loaded.predict(ho[list(af.INPUT_COLUMNS)].head(500))
    want = af.to_prediction(ho.head(500).reset_index(drop=True), booster.predict(dmatrix(ho.head(500), False)), meta)
    assert np.allclose(got["log_lift"].to_numpy(), want["log_lift"].to_numpy(), atol=1e-5), "pyfunc and module disagree"
    run_id = run.info.run_id
print({k: round(v, 4) for k, v in m.items() if k.startswith("holdout_")})

# COMMAND ----------

# MAGIC %md ## Link the deployment job, register the version, set @challenger
# MAGIC
# MAGIC The link comes first: the deployment job starts for versions created *after* the registered model points at it.

# COMMAND ----------

description = (
    "Audience-fit model (XGBoost, one model for ctr / cvr / vcr): predicts a KPI's lift over the channel x placement "
    "baseline from a creative's fingerprint levels, the audience segment and the placement. Trained by notebook "
    "11_train_audience_fit on SIMULATED campaign data (planted effects): it shows the method, not real results. "
    "Every new version starts the deployment job (evaluation vs @champion on held-out creatives, approval, deploy): "
    "@challenger is the latest version, @champion is served by the endpoint creative-intel-audience-fit and scored "
    "into audience_fit_scores.")
try:
    rm = client.get_registered_model(model_name)
    linked = getattr(rm, "deployment_job_id", None)
    if deployment_job_id and str(linked or "") != deployment_job_id:
        client.update_registered_model(model_name, description=description, deployment_job_id=deployment_job_id)
        print(f"linked {model_name} to deployment job {deployment_job_id} (was {linked or 'none'})")
    else:
        client.update_registered_model(model_name, description=description)
except Exception as e:  # noqa: BLE001 - first run: create the registered model with the link
    if "RESOURCE_DOES_NOT_EXIST" not in str(e) and "does not exist" not in str(e).lower() and "not found" not in str(e).lower():
        raise
    client.create_registered_model(model_name, description=description, deployment_job_id=deployment_job_id or None)
    print(f"created {model_name}" + (f", linked to deployment job {deployment_job_id}" if deployment_job_id else ""))

mv = mlflow.register_model(info.model_uri, model_name, tags={"ci_data_origin": "simulated", "train_run_id": run_id})
version = int(mv.version)
for k, v in {"holdout_weighted_rmse": f"{m['holdout_weighted_rmse']:.5f}", "holdout_share": str(holdout_share),
             "waves": ",".join(waves), "n_creatives_holdout": str(len(held_ids))}.items():
    client.set_model_version_tag(model_name, str(version), k, v)
client.set_registered_model_alias(model_name, "challenger", version)
with mlflow.start_run(run_id=run_id):
    mlflow.set_tags({"model_version": str(version), "registered_model": model_name})

dbutils.jobs.taskValues.set("model_version", version)
print(f"MLflow run {run_id} in {experiment_path}; {model_name} v{version} @challenger. "
      + ("The deployment job starts for it now." if deployment_job_id else "No deployment job linked (deployment_job_id empty)."))

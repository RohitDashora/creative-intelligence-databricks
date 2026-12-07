# Databricks notebook source
# MAGIC %md
# MAGIC # 12 · Score the library with the audience-fit model (@champion)
# MAGIC
# MAGIC Loads `<catalog>.<schema>.audience_fit_model@champion` from Unity Catalog and scores every library creative ×
# MAGIC audience segment × KPI (CTR, CVR, and VCR for videos), across the channels and placements the creative runs in
# MAGIC (weighted by its own delivery). Writes `audience_fit_scores`: the predicted KPI, the channel × placement
# MAGIC baseline, the lift against the creative's other audiences and the segment rank, with the model version that
# MAGIC produced them. Genie, the dashboard and the app read this table; uploads are scored live by the serving endpoint
# MAGIC `creative-intel-audience-fit` (the same @champion).
# MAGIC
# MAGIC SIMULATED: the model is trained on simulated delivery with planted effects. Scores are recommendations to discuss,
# MAGIC not forecasts.

# COMMAND ----------

# MAGIC %pip install -q xgboost==3.2.0 "mlflow[databricks]==3.18.0"
# MAGIC %restart_python

# COMMAND ----------

dbutils.widgets.text("catalog", "")
dbutils.widgets.text("schema", "creative_intelligence_demo")
dbutils.widgets.text("kpis", "ctr,cvr,vcr")
catalog = dbutils.widgets.get("catalog").strip()
schema = dbutils.widgets.get("schema").strip()
import re as _re  # catalog and schema are interpolated into SQL as quoted identifiers: plain names only
for _n, _v in (("catalog", catalog), ("schema", schema)):
    assert _re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_-]{0,254}", _v or ""), f"{_n} must be a plain name (letters, digits, _ or -), got {_v!r}"
kpis = [k.strip() for k in dbutils.widgets.get("kpis").split(",") if k.strip()]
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

import pandas as pd
from mlflow import MlflowClient

bundle_root = os.path.abspath(os.path.join(os.getcwd(), "..", ".."))
sys.path.insert(0, os.path.join(bundle_root, "src"))
from creative_intel import audience_fit as af, table_docs  # noqa: E402

model_name = f"{catalog}.{schema}.{af.MODEL_NAME}"
client = MlflowClient(registry_uri="databricks-uc")
champ = client.get_model_version_by_alias(model_name, "champion")
model = mlflow.pyfunc.load_model(f"models:/{model_name}@champion")
print(f"{model_name} @champion = v{champ.version} (run {champ.run_id})")

placements = spark.sql(f"""
  SELECT creative_id, channel, placement, SUM(impressions) AS volume, first(product_category) AS product_category
  FROM {fq}.campaign_performance GROUP BY creative_id, channel, placement""").toPandas()
manifest = spark.table(f"{fq}.creative_manifest").select("creative_id", "media_type").toPandas()
levels = spark.table(f"{fq}.creative_feature_levels").where("fingerprint_source = 'model'").toPandas()
segments = spark.table(f"{fq}.audience_segments").toPandas()
category = placements.groupby("creative_id")["product_category"].first().rename("product_category").reset_index()
creatives = af.creative_inputs(levels).merge(manifest, on="creative_id").merge(category, on="creative_id", how="left")
rows = af.scoring_frame(placements.drop(columns=["product_category"]), creatives, segments, kpis)
pred = model.predict(rows[list(af.INPUT_COLUMNS)])
scored = pd.concat([rows.reset_index(drop=True), pred.reset_index(drop=True)], axis=1)
scores = af.aggregate(scored)
scores["model_name"], scores["model_version"], scores["model_alias"] = model_name, int(champ.version), "champion"
scores["scored_at"], scores["simulated"] = datetime.now(timezone.utc), True
scores = scores[list(af.SCORES_COLUMNS)]
print(f"{len(scores):,} scores: {scores['creative_id'].nunique()} creatives x {scores['segment_id'].nunique()} segments x "
      f"{scores['kpi'].nunique()} KPIs")

# COMMAND ----------

sdf = spark.createDataFrame(scores)
sdf.write.mode("overwrite").option("overwriteSchema", "true").saveAsTable(f"{fq}.audience_fit_scores")
comment = table_docs.table_comment("audience_fit_scores")
if comment:
    spark.sql(f"COMMENT ON TABLE {fq}.audience_fit_scores IS {json.dumps(comment)}")
with mlflow.start_run(run_name=f"score-v{champ.version}-{datetime.now(timezone.utc):%Y%m%d-%H%M%S}",
                      tags={"ci_project": "creative-intelligence-demo", "ci_layer": "audience_fit",
                            "ci_data_origin": "simulated", "step": "batch_scoring", "model_version": str(champ.version)}):
    mlflow.log_params({"model": model_name, "model_version": champ.version, "alias": "champion", "kpis": ",".join(kpis)})
    mlflow.log_metrics({"n_scores": len(scores), "n_creatives": scores["creative_id"].nunique(),
                        "n_segments": scores["segment_id"].nunique()})
    mlflow.log_table(scores[scores["rank"] <= 3].head(300).assign(scored_at=lambda d: d["scored_at"].astype(str)),
                     "top3_per_creative.json")
dbutils.jobs.taskValues.set("champion_version", int(champ.version))
display(spark.sql(f"""SELECT creative_id, kpi, segment_name, round(predicted_lift_pct, 1) AS lift_pct, rank
                      FROM {fq}.audience_fit_scores WHERE rank <= 3 ORDER BY creative_id, kpi, rank LIMIT 30"""))

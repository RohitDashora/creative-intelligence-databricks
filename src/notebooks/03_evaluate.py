# Databricks notebook source
# MAGIC %md
# MAGIC # 03 · Evaluate — how good is the Creative Fingerprint?
# MAGIC
# MAGIC Real creatives have no answer key, so the fingerprint is compared with **reference labels** that record
# MAGIC their source:
# MAGIC
# MAGIC | source | features |
# MAGIC |---|---|
# MAGIC | `measured` | scene cut velocity (ffmpeg scene detection), dominant color tone (pixel statistics), acoustic energy + tempo (audio analysis), speech rate (speech-to-text) |
# MAGIC | `human` | judgment features labelled by the team in an MLflow labeling session (notebooks 06 → 07) |
# MAGIC | `dataset` | annotations shipped with an open dataset, where available |
# MAGIC
# MAGIC Metrics, per feature and reference source: **accuracy** (categories, yes/no), **MAE** and **within tolerance**
# MAGIC (timestamps ±1.5 s, shares ±15 pts, scores ±0.2, speech rate ±25 wpm, tempo ±10 BPM), and **applicability
# MAGIC agreement** (did the model say "not applicable" where the reference does, e.g. no speech?). Features without a
# MAGIC reference label are reported as **not yet evaluated** — never scored. Everything is logged to **MLflow**.

# COMMAND ----------

dbutils.widgets.text("catalog", "")
dbutils.widgets.text("schema", "creative_intelligence_demo")
dbutils.widgets.text("model", "system.ai.gemini-4-carbon")
catalog = dbutils.widgets.get("catalog").strip()
schema = dbutils.widgets.get("schema").strip()
import re as _re  # catalog and schema are interpolated into SQL as quoted identifiers: plain names only
for _n, _v in (("catalog", catalog), ("schema", schema)):
    assert _re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_-]{0,254}", _v or ""), f"{_n} must be a plain name (letters, digits, _ or -), got {_v!r}"
model = dbutils.widgets.get("model").strip()
fq = f"`{catalog}`.`{schema}`"

# COMMAND ----------

import os
import sys

from pyspark.sql import functions as F

bundle_root = os.path.abspath(os.path.join(os.getcwd(), "..", ".."))
sys.path.insert(0, os.path.join(bundle_root, "src"))
from creative_intel import evaluate, reference  # noqa: E402

labels = spark.table(f"{fq}.creative_reference_labels").toPandas()
pred = spark.table(f"{fq}.creative_fingerprint").where(F.col("model") == model).toPandas()
creatives = spark.table(f"{fq}.creative_manifest").select("creative_id").toPandas()["creative_id"]
print(f"reference rows: {len(labels)} ({labels['source'].value_counts().to_dict()}), model rows: {len(pred)} for {model}")

comparison = evaluate.compare(labels, pred)
summary = evaluate.summarize(comparison)
headline = evaluate.headline(summary)
coverage = reference.coverage(labels, creatives)
headline

# COMMAND ----------

import mlflow
from pyspark.sql import functions as F

user = spark.sql("SELECT current_user()").first()[0]
dbutils.widgets.text("experiment_prefix", "")  # the bundle passes /Users/<you>/<app name>: see creative_intel/naming.py
_prefix = dbutils.widgets.get("experiment_prefix").strip().rstrip("-/")
mlflow.set_experiment(f"{_prefix}-fingerprint-eval" if _prefix else f"/Users/{user}/creative-intelligence-fingerprint-eval")
with mlflow.start_run(run_name=f"fingerprint-eval {model}") as run:
    mlflow.log_params({"model": model, "creatives": int(len(creatives)),
                       "reference_sources": ",".join(sorted(labels["source"].unique()))})
    mlflow.log_metrics({k: v for k, v in headline.items() if v is not None})
    for r in summary.itertuples():
        if r.value is not None:
            mlflow.log_metric(f"{r.reference_source}.{r.media_type}.{r.feature_name}.{r.metric}", r.value)
    mlflow.log_table(summary, "fingerprint_eval.json")
    mlflow.log_table(coverage, "reference_coverage.json")
    mlflow.log_table(comparison.astype(str), "fingerprint_comparison.json")
    run_id = run.info.run_id


def write(pdf, name, comment):
    sdf = (spark.createDataFrame(pdf.astype(object).where(pdf.notna(), None))
           .withColumn("model", F.lit(model)).withColumn("mlflow_run_id", F.lit(run_id))
           .withColumn("evaluated_at", F.current_timestamp()))
    table = f"{fq}.{name}"
    if spark.catalog.tableExists(table):
        spark.sql(f"DELETE FROM {table} WHERE model = :model", args={"model": model})
        sdf.write.mode("append").option("mergeSchema", "true").saveAsTable(table)
    else:
        sdf.write.saveAsTable(table)
        spark.sql(f"COMMENT ON TABLE {table} IS '{comment}'")


write(summary, "fingerprint_eval", "Fingerprint accuracy per feature, media type and reference source")
write(coverage, "fingerprint_eval_coverage", "Which features have reference labels (measured / human / dataset)")

display(spark.table(f"{fq}.fingerprint_eval_coverage").where(F.col("model") == model))
display(
    spark.table(f"{fq}.fingerprint_eval")
    .where((F.col("model") == model) & F.col("metric").isin("accuracy", "within_tolerance", "mae", "applicability_agreement"))
    .orderBy("feature_category", "feature_name", "media_type", "metric")
)

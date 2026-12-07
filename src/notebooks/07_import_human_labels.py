# Databricks notebook source
# MAGIC %md
# MAGIC # 07 · Human reference labels — import from the labeling session
# MAGIC
# MAGIC Reads the answers labelers gave in the MLflow labeling session (stored as assessments on each trace) and turns
# MAGIC them into long-format reference labels with **`source = 'human'`** in `creative_reference_labels`:
# MAGIC
# MAGIC * one row per creative × feature, `model` = the labeler (or `human` when several labelers voted), `confidence = 1.0`
# MAGIC * `cant_tell` or a blank answer → no row (the feature stays *not yet evaluated* for that creative)
# MAGIC * `not_applicable` → an applicability row (e.g. camera engagement when nobody appears)
# MAGIC * several labelers → majority vote, agreement and comments kept in `evidence`
# MAGIC
# MAGIC Previous human rows are replaced; measured and dataset rows are untouched. Re-run `03_evaluate` (model vs human
# MAGIC is reported as its own reference source) and `04_campaign_data` (human labels take precedence in the simulation).

# COMMAND ----------

# MAGIC %pip install -q "mlflow[databricks]==3.18.0"
# MAGIC %restart_python

# COMMAND ----------

dbutils.widgets.text("catalog", "")
dbutils.widgets.text("schema", "creative_intelligence_demo")
dbutils.widgets.text("session_name", "creative_fingerprint_human_labels_v1")
dbutils.widgets.text("session_run_id", "")  # optional: overrides the lookup by session name
dbutils.widgets.text("model", "system.ai.gemini-4-carbon")  # for the model-vs-human preview
dbutils.widgets.dropdown("dry_run", "false", ["false", "true"])
catalog = dbutils.widgets.get("catalog").strip()
schema = dbutils.widgets.get("schema").strip()
import re as _re  # catalog and schema are interpolated into SQL as quoted identifiers: plain names only
for _n, _v in (("catalog", catalog), ("schema", schema)):
    assert _re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_-]{0,254}", _v or ""), f"{_n} must be a plain name (letters, digits, _ or -), got {_v!r}"
assert catalog and schema, "Set the catalog and schema widgets / job parameters"
fq = f"`{catalog}`.`{schema}`"
session_name = dbutils.widgets.get("session_name").strip()
session_run_id = dbutils.widgets.get("session_run_id").strip()
model = dbutils.widgets.get("model").strip()
dry_run = dbutils.widgets.get("dry_run") == "true"

# COMMAND ----------

import os
import sys

import mlflow
import pandas as pd

bundle_root = os.path.abspath(os.path.join(os.getcwd(), "..", ".."))
sys.path.insert(0, os.path.join(bundle_root, "src"))
from creative_intel import evaluate, labeling, reference, taxonomy  # noqa: E402

items_tbl = spark.table(f"{fq}.labeling_session_items").toPandas()
sel = items_tbl[items_tbl["session_run_id"] == session_run_id] if session_run_id else \
    items_tbl[items_tbl["session_name"] == session_name]
if len(sel):
    session_run_id, experiment_id = sel.iloc[0]["session_run_id"], sel.iloc[0]["experiment_id"]
    print(f"session '{sel.iloc[0]['session_name']}' run {session_run_id}: {len(sel)} creatives\n"
          f"{sel.iloc[0]['session_url']}")
else:  # a session not created by 06: find its experiment from the MLflow run
    assert session_run_id, f"no labeling session '{session_name}' in labeling_session_items (run 06 first)"
    experiment_id = mlflow.get_run(session_run_id).info.experiment_id
    print(f"session run {session_run_id} (experiment {experiment_id}) is not in labeling_session_items")

mlflow.set_experiment(experiment_id=experiment_id)
traces = mlflow.search_traces(locations=[experiment_id], run_id=session_run_id, return_type="list",
                              include_spans=False)
by_trace = sel.set_index("trace_id")
media = dict(zip(items_tbl["creative_id"], items_tbl["media_type"]))
session_items = []
for t in traces:
    tid = t.info.trace_id
    cid = (t.info.tags.get("creative_id") or (t.info.trace_metadata or {}).get("creative_id")
           or (by_trace.loc[tid, "creative_id"] if tid in by_trace.index else None)
           or labeling.creative_id_from_request(t.info.request_preview))
    session_items.append({"trace_id": tid, "creative_id": cid,
                          "media_type": t.info.tags.get("media_type") or media.get(cid),
                          "assessments": t.info.assessments or []})

skipped = []
rows = labeling.assessments_to_rows(session_items, skipped=skipped)
human = pd.DataFrame(rows, columns=list(taxonomy.FINGERPRINT_COLUMNS))
labelers = sorted({a.source.source_id for i in session_items for a in i["assessments"]
                   if getattr(a, "source", None) and a.name in labeling.LABEL_FEATURES})
print(f"{len(traces)} traces, labelers: {labelers or 'none yet'}; {len(human)} human label rows "
      f"for {human['creative_id'].nunique()} creatives")
if skipped:
    print(f"{len(skipped)} answers skipped:")
    display(pd.DataFrame(skipped))
if len(human):
    display(human.pivot_table(index="creative_id", columns="feature_name", values="raw_value",
                              aggfunc="first").fillna(""))

# COMMAND ----------

# MAGIC %md
# MAGIC ## Merge into `creative_reference_labels` (replace previous human rows)

# COMMAND ----------

table = f"{fq}.creative_reference_labels"
if not len(human):
    print("No human labels in the session yet: creative_reference_labels left unchanged. "
          "Label in the Review App, then re-run this notebook.")
elif dry_run:
    print(f"dry run: would replace human rows in {table} with {len(human)} rows")
else:
    human["extracted_at"] = pd.to_datetime(human["extracted_at"], utc=True, errors="coerce")
    pdf = human.astype(object).where(human.notna(), None)
    (spark.createDataFrame(pdf, schema=taxonomy.FINGERPRINT_DDL)
     .write.mode("overwrite").option("replaceWhere", "source = 'human'").option("mergeSchema", "true")
     .saveAsTable(table))
    print(f"replaced human rows in {table}: {len(human)} rows")

labels = spark.table(table).toPandas()
if dry_run and len(human):
    labels = pd.concat([labels[labels["source"] != "human"], human], ignore_index=True)
creatives = spark.table(f"{fq}.creative_manifest").select("creative_id").toPandas()["creative_id"]
print(labels.groupby(["feature_name", "source"]).size().unstack(fill_value=0))

# COMMAND ----------

# MAGIC %md
# MAGIC ## Coverage: which features now have a reference label (all creatives, and within the labeled sample)

# COMMAND ----------

display(reference.coverage(labels, creatives))
sample_ids = sorted({i["creative_id"] for i in session_items if i["creative_id"]})
in_sample = reference.coverage(labels[labels["creative_id"].isin(sample_ids)], sample_ids)
display(in_sample[in_sample["feature_name"].isin(labeling.LABEL_FEATURES)])

# COMMAND ----------

# MAGIC %md
# MAGIC ## Preview: model vs human (full evaluation and MLflow logging: re-run `03_evaluate`)

# COMMAND ----------

from pyspark.sql import functions as F  # noqa: E402
pred = spark.table(f"{fq}.creative_fingerprint").where(F.col("model") == model).toPandas()
if len(human) and len(pred):
    summary = evaluate.summarize(evaluate.compare(human, pred))
    display(summary[summary["metric"].isin(["accuracy", "applicability_agreement"])]
            .pivot_table(index=["feature_name", "media_type"], columns="metric", values=["value", "n"]))
else:
    print("nothing to compare yet")

# Databricks notebook source
# MAGIC %md
# MAGIC # 01 · Reference labels — measured, not modelled
# MAGIC
# MAGIC Real creatives have no answer key. For objective features we **measure** reference values with
# MAGIC deterministic tools, so the model's estimates can be checked:
# MAGIC
# MAGIC | feature | how it is measured |
# MAGIC |---|---|
# MAGIC | scene cut velocity | shot detector on ffmpeg-decoded frames (measure-v2): hard cuts **and** dissolves, fades, wipes, title changes → runtime ÷ shots |
# MAGIC | dominant color tone | HSV pixel statistics over the image / sampled frames |
# MAGIC | acoustic energy + tempo | RMS loudness → energy 0–1 (signal level, not perceived intensity); beat tracking → BPM, with confidence from pulse clarity |
# MAGIC | speech rate | speech-to-text (faster-whisper) → words ÷ speaking minutes |
# MAGIC
# MAGIC Annotations shipped with an open dataset (Contra Labs' ad archetypes → message appeal) are added as
# MAGIC `source = 'dataset'`. Human labels (`source = 'human'`) come from the MLflow labeling session via notebook 07. Everything lands in
# MAGIC `creative_reference_labels`; transcripts in `creative_transcripts`.

# COMMAND ----------

# MAGIC %pip install -q imageio-ffmpeg==0.8.1 librosa==0.11.0 faster-whisper==1.2.1
# MAGIC %restart_python

# COMMAND ----------

dbutils.widgets.text("catalog", "")
dbutils.widgets.text("schema", "creative_intelligence_demo")
dbutils.widgets.text("max_workers", "4")
catalog = dbutils.widgets.get("catalog").strip()
schema = dbutils.widgets.get("schema").strip()
import re as _re  # catalog and schema are interpolated into SQL as quoted identifiers: plain names only
for _n, _v in (("catalog", catalog), ("schema", schema)):
    assert _re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_-]{0,254}", _v or ""), f"{_n} must be a plain name (letters, digits, _ or -), got {_v!r}"
max_workers = int(dbutils.widgets.get("max_workers"))
fq = f"`{catalog}`.`{schema}`"

# COMMAND ----------

import json
import logging
import os
import sys

import pandas as pd

bundle_root = os.path.abspath(os.path.join(os.getcwd(), "..", ".."))
sys.path.insert(0, os.path.join(bundle_root, "src"))
from creative_intel import measure, reference, taxonomy  # noqa: E402

logging.basicConfig(level=logging.INFO)
creatives = [r.asDict() for r in spark.table(f"{fq}.creative_manifest").orderBy("creative_id").collect()]
details = {}
rows, errors = measure.measure_batch(creatives, lambda c: c["volume_path"], max_workers=max_workers, details=details)
print(f"{len(rows)} measured rows for {len({r['creative_id'] for r in rows})} creatives; {len(errors)} errors")
if errors:
    display(pd.DataFrame(errors))

# COMMAND ----------

measured = pd.DataFrame(rows)
# The open dataset's own annotations: written next to the creatives when notebook 00 fetched them from source;
# a checkout that bundles the media keeps them in assets/.
dataset_path = f"/Volumes/{catalog}/{schema}/creatives/_meta/dataset_labels.json"
if not os.path.exists(dataset_path):
    dataset_path = os.path.join(bundle_root, "assets", "dataset_labels.json")
dataset = pd.DataFrame(json.load(open(dataset_path))) if os.path.exists(dataset_path) else None
if dataset is not None and len(dataset):
    # Only creatives in this library: a library of your own files (or a partial sample download) must not carry
    # the open dataset's labels for creatives it does not have.
    in_library = {c["creative_id"] for c in creatives}
    dataset = dataset[dataset["creative_id"].isin(in_library)]
    print(f"dataset labels for {dataset['creative_id'].nunique()} of the library's {len(in_library)} creatives")
    dataset = dataset if len(dataset) else None
labels = reference.reference_labels(measured, dataset)
labels["extracted_at"] = pd.to_datetime(labels["extracted_at"], utc=True, errors="coerce")
print(labels.groupby(["feature_name", "source"]).size().unstack(fill_value=0))

pdf = labels.astype(object).where(labels.notna(), None)
(spark.createDataFrame(pdf, schema=taxonomy.FINGERPRINT_DDL)
 .write.mode("overwrite").option("overwriteSchema", "true").saveAsTable(f"{fq}.creative_reference_labels"))
spark.sql(f"COMMENT ON TABLE {fq}.creative_reference_labels IS "
          "'Reference labels for evaluating the fingerprint; source = measured / dataset / human'")

# COMMAND ----------

transcripts = [
    {"creative_id": cid, "text": d["transcript"].get("text"), "language": d["transcript"].get("language"),
     "word_count": d["transcript"].get("word_count"), "speech_s": d["transcript"].get("speech_s"),
     "model": d["transcript"].get("model")}
    for cid, d in details.items() if d.get("transcript")
]
if transcripts:
    t = pd.DataFrame(transcripts)
    spark.createDataFrame(t.astype(object).where(t.notna(), None)).write.mode("overwrite") \
        .option("overwriteSchema", "true").saveAsTable(f"{fq}.creative_transcripts")
    spark.sql(f"COMMENT ON TABLE {fq}.creative_transcripts IS 'Speech-to-text transcripts (faster-whisper) of the video creatives'")

display(spark.sql(f"""
  SELECT feature_name, source, count(*) AS creatives,
         round(avg(numeric_value), 2) AS avg_value,
         sum(CASE WHEN applicability = 'not_applicable' THEN 1 ELSE 0 END) AS not_applicable
  FROM {fq}.creative_reference_labels GROUP BY ALL ORDER BY ALL
"""))

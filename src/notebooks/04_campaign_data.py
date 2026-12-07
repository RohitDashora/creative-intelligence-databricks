# Databricks notebook source
# MAGIC %md
# MAGIC # 04 · Campaign data — simulated performance driven by the reference labels
# MAGIC
# MAGIC The creatives are real; their **campaign performance is simulated**. Delivery is generated in two waves
# MAGIC (`wave`): 2026-Q3 (Jul–Sep, eight audience segments) and 2026-Q4 (Oct–Dec, new campaigns for every creative and
# MAGIC four more segments: Mobile Gamers, College Students, New Parents, Pet Owners). The second wave is the "new
# MAGIC campaigns and new audience data" that call for re-training the audience-fit model (job
# MAGIC *Creative Intelligence - audience-fit training*). KPIs (CTR, VCR, CVR) are
# MAGIC driven by each creative's features through a small, documented effects table
# MAGIC (`synthetic_truth_effects`) plus realistic noise, skewed spend and channel base rates.
# MAGIC
# MAGIC **Which feature values drive the simulation?** The *simulation reference*, assembled per creative × feature
# MAGIC by precedence: human label → dataset annotation → measured value → reference model run. The origin of
# MAGIC every value is kept in `reference_source`, so it is always clear how much of the simulation rests on
# MAGIC measured or human labels versus a model's reading.

# COMMAND ----------

dbutils.widgets.text("catalog", "")
dbutils.widgets.text("schema", "creative_intelligence_demo")
dbutils.widgets.text("reference_model", "system.ai.gemini-4-carbon")
catalog = dbutils.widgets.get("catalog").strip()
schema = dbutils.widgets.get("schema").strip()
import re as _re  # catalog and schema are interpolated into SQL as quoted identifiers: plain names only
for _n, _v in (("catalog", catalog), ("schema", schema)):
    assert _re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_-]{0,254}", _v or ""), f"{_n} must be a plain name (letters, digits, _ or -), got {_v!r}"
reference_model = dbutils.widgets.get("reference_model").strip()
fq = f"`{catalog}`.`{schema}`"

# COMMAND ----------

import os
import sys

import pandas as pd

bundle_root = os.path.abspath(os.path.join(os.getcwd(), "..", ".."))
sys.path.insert(0, os.path.join(bundle_root, "src"))
from creative_intel import campaign_data, reference, taxonomy  # noqa: E402

manifest = spark.table(f"{fq}.creative_manifest").toPandas()
from pyspark.sql import functions as F  # noqa: E402
model_fp = spark.table(f"{fq}.creative_fingerprint").where(F.col("model") == reference_model).toPandas()
labels = spark.table(f"{fq}.creative_reference_labels").toPandas()
sim_ref = reference.simulation_reference(model_fp, labels)
display(sim_ref.groupby(["feature_name", "reference_source"]).size().unstack(fill_value=0))

# COMMAND ----------

import json  # noqa: E402
from creative_intel import table_docs  # noqa: E402  (table and column comments: one source, re-applied by 09)


def save(pdf: pd.DataFrame, name: str, comment: str):
    comment = table_docs.table_comment(name) or comment
    sdf = spark.createDataFrame(pdf.astype(object).where(pdf.notna(), None) if name != "campaign_performance" else pdf)
    if "date" in sdf.columns:
        sdf = sdf.withColumn("date", sdf["date"].cast("date"))
    sdf.write.mode("overwrite").option("overwriteSchema", "true").saveAsTable(f"{fq}.{name}")
    spark.sql(f"COMMENT ON TABLE {fq}.{name} IS {json.dumps(comment)}")
    print(f"{name}: {len(pdf):,} rows")


save(sim_ref.drop(columns=["extracted_at"]), "creative_simulation_reference",
     "Feature values that drive the simulated performance; reference_source = human / dataset / measured / model")

tables = campaign_data.generate(manifest, sim_ref)
comments = {
    "audience_segments": "Synthetic audience segments (age, income, region, lifestyle)",
    "campaigns": "Synthetic campaigns",
    "campaign_performance": "SIMULATED daily delivery: date x creative x channel x placement x segment",
    "synthetic_truth_effects": "Planted creative-feature effects that drive the simulated KPIs",
    "creative_patterns": "Weak creative patterns per creative (no hook, late brand mention, no CTA, clutter)",
}
for name, pdf in tables.items():
    save(pdf, name, comments.get(name, "Synthetic campaign data"))

story = campaign_data.story_summary(tables)
print(story["headline"])

import json  # noqa: E402

story_row = {k: (json.dumps(v) if isinstance(v, (dict, list)) else v) for k, v in story.items() if k != "patterns"}
save(pd.DataFrame([story_row]), "campaign_story", "Headline numbers of the simulated spend story (synthetic)")
if story.get("patterns") is not None:
    save(pd.DataFrame(story["patterns"]), "campaign_story_patterns", "Spend and CPA per weak creative pattern (synthetic)")

# COMMAND ----------

if story.get("patterns") is not None:
    display(pd.DataFrame(story["patterns"]))
display(spark.sql(f"""
  SELECT channel, placement, sum(impressions) AS impressions, round(sum(spend), 0) AS spend,
         round(sum(clicks) / sum(impressions), 4) AS ctr,
         round(sum(video_completes) / nullif(sum(video_starts), 0), 3) AS vcr
  FROM {fq}.campaign_performance GROUP BY ALL ORDER BY spend DESC
"""))

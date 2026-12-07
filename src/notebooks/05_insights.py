# Databricks notebook source
# MAGIC %md
# MAGIC # 05 · Insights — which creative features work, for whom
# MAGIC
# MAGIC Joins the Creative Fingerprint to campaign performance and computes, per KPI (CTR, VCR, CVR, CPA, ROAS):
# MAGIC
# MAGIC * **feature lift** — KPI of creatives with a feature level vs. the channel × placement baseline
# MAGIC * **feature importance** — gradient boosting (XGBoost) with SHAP, controlling for channel and placement
# MAGIC * **audience × feature affinity** — the same lift within each audience segment
# MAGIC * **segment recommendations** — which segments each creative fits best
# MAGIC
# MAGIC Everything is computed twice with the same (simulated) performance data: from the **model's** fingerprint
# MAGIC and from the **simulation reference** that drove the simulation (`fingerprint_source` column). Where the
# MAGIC model's reading matches the reference, both tell the same story and recover the planted effects in
# MAGIC `synthetic_truth_effects`. Where the reference itself comes from the same model run (judgment features
# MAGIC until human labels exist), agreement is expected and is **not** evidence of accuracy — see
# MAGIC `creative_simulation_reference.reference_source`. Results are associations in simulated data, not causal findings.

# COMMAND ----------

# MAGIC %pip install -q scikit-learn==1.9.1 xgboost==3.2.0 shap==0.51.0
# MAGIC %restart_python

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
import time
from contextlib import contextmanager

import pandas as pd

bundle_root = os.path.abspath(os.path.join(os.getcwd(), "..", ".."))
sys.path.insert(0, os.path.join(bundle_root, "src"))
from creative_intel import insights, table_docs  # noqa: E402
import json  # noqa: E402

timings: dict[str, float] = {}


@contextmanager
def stage(name: str):
    """Accumulate wall-clock seconds per stage (summary printed at the end of the notebook)."""
    t0 = time.perf_counter()
    try:
        yield
    finally:
        timings[name] = timings.get(name, 0.0) + time.perf_counter() - t0


with stage("import ML libraries"):  # once, so the first KPI is not charged for it
    import sklearn.linear_model  # noqa: E402,F401
    for lib in ("xgboost", "shap"):
        try:
            __import__(lib)
        except Exception as e:  # insights falls back to sklearn boosting / permutation importance
            print(f"{lib} unavailable ({type(e).__name__}: {e}); using the fallback")

from pyspark.sql import functions as F  # noqa: E402

KPIS = ["ctr", "vcr", "cvr", "cpa", "roas"]
with stage("load tables"):
    perf = spark.table(f"{fq}.campaign_performance").toPandas()
    segments = spark.table(f"{fq}.audience_segments").toPandas()
    sources = {
        "model": spark.table(f"{fq}.creative_fingerprint").where(F.col("model") == model).toPandas(),
        "reference": spark.table(f"{fq}.creative_simulation_reference").toPandas().drop(columns=["reference_source"]),
    }
print({k: v["creative_id"].nunique() for k, v in sources.items()}, "creatives;", f"{len(perf):,} performance rows")

# COMMAND ----------

# MAGIC %md
# MAGIC Fast path: every KPI is a ratio of summed counts, so the daily table is aggregated **once** (to creative ×
# MAGIC channel × placement, and × segment for the affinity) and each fingerprint is turned into levels / a model
# MAGIC matrix **once**; all KPIs and both sources reuse them. Results are identical to calling the functions on the
# MAGIC raw tables, just without recomputing the same aggregates dozens of times.

# COMMAND ----------

with stage("aggregate performance"):
    perf_cells = insights.aggregate_performance(perf)                      # creative x channel x placement
    perf_segments = insights.aggregate_performance(perf, by="segment_id")  # ... x audience segment
print(f"{len(perf):,} daily rows -> {len(perf_cells):,} creative x placement rows, "
      f"{len(perf_segments):,} creative x placement x segment rows")

out = {"feature_lift": [], "feature_importance": [], "audience_feature_affinity": [],
       "creative_feature_levels": [], "creative_segment_recommendations": []}
for source, fp in sources.items():
    tag = {"fingerprint_source": source, "model": model if source == "model" else None}
    with stage("feature levels + matrix"):
        levels = insights.feature_levels(fp)
        matrix = insights.feature_matrix(levels)
    out["creative_feature_levels"].append(levels.assign(**tag))
    with stage("audience x feature affinity"):
        aff = insights.audience_feature_affinity(perf_segments, levels, KPIS, segments)
    out["audience_feature_affinity"].append(aff.assign(**tag))
    for kpi in KPIS:
        with stage("feature lift"):
            out["feature_lift"].append(insights.feature_lift(perf_cells, levels, kpi).assign(**tag))
        with stage("feature importance"):
            out["feature_importance"].append(insights.feature_importance(perf_cells, matrix, kpi).assign(**tag))
    if source == "model":
        with stage("segment recommendations"):  # every creative x KPI in one pass
            rec = insights.segment_recommendations(aff, levels, ["ctr", "cvr", "vcr"], n=3)
        if not len(rec):  # a small library can have no recommendation yet: still write the (empty) table, typed,
            # because the Genie function segments_for_creative reads it
            rec = pd.DataFrame({"creative_id": pd.Series(dtype=str), "kpi": pd.Series(dtype=str),
                                "segment_id": pd.Series(dtype=str), "score": pd.Series(dtype=float),
                                "expected_index": pd.Series(dtype=float), "n_levels": pd.Series(dtype="int64"),
                                "top_drivers": pd.Series(dtype=str), "rank": pd.Series(dtype="int64")})
        out["creative_segment_recommendations"].append(rec.assign(**tag))
print("importance method:", pd.concat(out["feature_importance"])["method"].value_counts().to_dict())

SIM = "SIMULATED data (not real campaign results). "  # every table built on the simulated performance says so
comments = {
    "feature_lift": SIM + "KPI lift per creative feature level vs channel x placement baseline",
    "feature_importance": SIM + "Gradient-boosting feature importance per KPI (SHAP or permutation)",
    "audience_feature_affinity": SIM + "Audience segment x creative feature level KPI lift",
    "creative_feature_levels": "One creative feature level per creative x feature (numeric features banded)",
    "creative_segment_recommendations": SIM + "Top audience segments per creative and KPI, from the model fingerprint",
}
def _ddl(frame: pd.DataFrame) -> str:
    """A Spark DDL from pandas dtypes, for an EMPTY result (a small library can have no feature level with enough
    creatives for a lift): Spark cannot infer a schema from zero rows, and the downstream SQL needs typed columns."""
    def typ(dt) -> str:
        k = getattr(dt, "kind", "O")
        return {"f": "DOUBLE", "i": "BIGINT", "u": "BIGINT", "b": "BOOLEAN", "M": "TIMESTAMP"}.get(k, "STRING")
    return ", ".join(f"`{c}` {typ(t)}" for c, t in frame.dtypes.items())


for name, parts in out.items():
    if not parts:
        continue
    with stage("write tables"):
        typed = pd.concat(parts, ignore_index=True)
        pdf = typed.astype(object).where(typed.notna(), None)
        sdf = spark.createDataFrame(pdf) if len(pdf) else spark.createDataFrame([], schema=_ddl(typed))
        if not len(pdf):
            print(f"{name}: no rows (too few creatives share a feature level for this table); writing it empty")
        sdf.write.mode("overwrite").option("overwriteSchema", "true").saveAsTable(f"{fq}.{name}")
        spark.sql(f"COMMENT ON TABLE {fq}.{name} IS {json.dumps(table_docs.table_comment(name) or comments[name])}")
    print(f"{name}: {len(pdf):,} rows")

with stage("write tables"):
    bands = insights.band_definitions()
    spark.createDataFrame(bands.astype(object).where(bands.notna(), None)).write.mode("overwrite") \
        .option("overwriteSchema", "true").saveAsTable(f"{fq}.feature_bands")

stage_seconds = pd.Series(timings, name="seconds")
stage_seconds["total"] = stage_seconds.sum()
print("Stage timings (s):\n" + stage_seconds.round(1).to_string())

# COMMAND ----------

# MAGIC %md ### Does the model's fingerprint tell the same story as the simulation reference?

# COMMAND ----------

display(spark.sql(f"""
  WITH l AS (SELECT * FROM {fq}.feature_lift WHERE kpi = 'vcr')
  SELECT g.feature_name, g.feature_value,
         round(g.lift, 2) AS lift_reference, round(m.lift, 2) AS lift_model,
         g.effect AS effect_reference, m.effect AS effect_model, g.n_creatives, m.n_creatives AS n_creatives_model
  FROM l g LEFT JOIN l m
    ON m.fingerprint_source = 'model' AND g.feature_name = m.feature_name AND g.feature_value = m.feature_value
  WHERE g.fingerprint_source = 'reference'
  ORDER BY abs(g.lift - 1) DESC LIMIT 20
"""))

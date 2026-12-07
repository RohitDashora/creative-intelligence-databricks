# Databricks notebook source
# MAGIC %md
# MAGIC # 02 · Extract — the Creative Fingerprint
# MAGIC
# MAGIC Every creative in the Unity Catalog volume is sent to a multimodal model through **Unity Gateway**
# MAGIC (governed, usage-tracked model services in `system.ai`). One prompt, generated from the feature
# MAGIC taxonomy, asks for all applicable features of the 18 with a confidence and short evidence.
# MAGIC
# MAGIC * **Video** is sent natively (pictures **and** audio) to Gemini. Image-only models (e.g. Claude) get sampled
# MAGIC   frames instead (`video_mode=frames`) and, in **hybrid frames mode** (`audio_facts=true`, the default), the
# MAGIC   soundtrack is measured with the same deterministic tools as notebook 01 (ffmpeg, RMS loudness + beat detection,
# MAGIC   faster-whisper): energy, tempo and speech rate are copied in (`filled_by = tools`, never scored as model
# MAGIC   accuracy) and the transcript goes to the model as text, so it judges the sound design and a spoken call to action
# MAGIC   (`filled_by = transcript`). With `audio_facts=false` the audio features are `unknown`, never guessed.
# MAGIC * Features that do not exist for a creative (no speech, no talent, static image) are recorded as
# MAGIC   `not_applicable`; timestamps, shares of runtime, words per minute and tempo are flagged as
# MAGIC   **approximate** model estimates.
# MAGIC
# MAGIC * The prompt's decision rules come from the **MLflow Prompt Registry** in Unity Catalog: the version the
# MAGIC   `production` alias points to (`<catalog>.<schema>.fingerprint_prompt@production`, `fp-v1` until someone
# MAGIC   promotes another version in notebook 08). Rows carry its name in `prompt_version`.
# MAGIC
# MAGIC Output: `creative_fingerprint` (long format, one row per creative × feature) and `fingerprint_runs`.

# COMMAND ----------

# MAGIC %pip install -q openai==3.49.0 httpx==0.28.1 imageio-ffmpeg==0.8.1 librosa==0.11.0 faster-whisper==1.2.1 "mlflow[databricks]==3.18.0"
# MAGIC %restart_python

# COMMAND ----------

dbutils.widgets.text("catalog", "")
dbutils.widgets.text("schema", "creative_intelligence_demo")
dbutils.widgets.text("model", "system.ai.gemini-4-carbon")
dbutils.widgets.dropdown("video_mode", "native", ["native", "frames", "auto"])
dbutils.widgets.text("max_workers", "8")
dbutils.widgets.text("limit", "0")
dbutils.widgets.dropdown("audio_facts", "true", ["true", "false"])  # frames mode: measure the soundtrack with tools
dbutils.widgets.dropdown("only_missing", "false", ["true", "false"])  # setup: skip creatives already read with this prompt version and model
dbutils.widgets.text("prompt_alias", "production")  # registry alias to extract with (08 promotes; or fp_v3, ...)
prompt_alias = dbutils.widgets.get("prompt_alias").strip() or "production"
catalog = dbutils.widgets.get("catalog").strip()
schema = dbutils.widgets.get("schema").strip()
import re as _re  # catalog and schema are interpolated into SQL as quoted identifiers: plain names only
for _n, _v in (("catalog", catalog), ("schema", schema)):
    assert _re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_-]{0,254}", _v or ""), f"{_n} must be a plain name (letters, digits, _ or -), got {_v!r}"
model = dbutils.widgets.get("model").strip()
video_mode = dbutils.widgets.get("video_mode")
use_audio_facts = dbutils.widgets.get("audio_facts") == "true"
max_workers = int(dbutils.widgets.get("max_workers"))
limit = int(dbutils.widgets.get("limit"))
fq = f"`{catalog}`.`{schema}`"

# COMMAND ----------

import logging
import os
import sys

bundle_root = os.path.abspath(os.path.join(os.getcwd(), "..", ".."))
sys.path.insert(0, os.path.join(bundle_root, "src"))
from creative_intel import fingerprint, gateway, measure, prompt_registry, prompt_variants, taxonomy  # noqa: E402
import mlflow  # noqa: E402

# The Prompt Registry calls below are MLflow calls: without a named experiment MLflow would create a notebook-default
# experiment next to this notebook. The fingerprint pipeline's MLflow home is the fingerprint-eval experiment (notebook 03).
_user = spark.sql("SELECT current_user()").first()[0]
dbutils.widgets.text("experiment_prefix", "")  # the bundle passes /Users/<you>/<app name>: see creative_intel/naming.py
_prefix = dbutils.widgets.get("experiment_prefix").strip().rstrip("-/")
mlflow.set_experiment(f"{_prefix}-fingerprint-eval" if _prefix else f"/Users/{_user}/creative-intelligence-fingerprint-eval")

# Register any code version that is not in the registry yet (idempotent; @production is created on fp-v1 only if it
# does not exist), then load the version the alias points to.
registry = prompt_registry.Registry()
prompt_name = prompt_registry.uc_name(catalog, schema)
for r in prompt_registry.sync(prompt_name, prompt_variants.VARIANTS.values(), registry):
    if r["action"] != "unchanged":
        print(f"prompt registry: {r['action']} {r['variant']} (version {r['version']}, @{r['alias']})")
prompt = prompt_registry.resolve(prompt_name, prompt_alias, registry)
assert not prompt.drift, f"{prompt.uri} renders differently from the registered text: the taxonomy changed"
print("prompt:", prompt.describe())
variant_kwargs = prompt.extract_kwargs()
prompt_version = prompt.variant

logging.basicConfig(level=logging.INFO)
client = gateway.openai_client()  # runtime identity of the notebook / job; no tokens handled here

creatives = [r.asDict() for r in spark.table(f"{fq}.creative_manifest").orderBy("creative_id").collect()]
if limit > 0:
    creatives = creatives[:limit]
# Incremental (the setup job re-runs after every deploy): a creative that already has its full fingerprint
# for this model and prompt version is not sent to the model again.
if dbutils.widgets.get("only_missing") == "true" and spark.catalog.tableExists(f"{catalog}.{schema}.creative_fingerprint"):
    done = {r["creative_id"] for r in spark.sql(f"""
        SELECT creative_id FROM {fq}.creative_fingerprint
        WHERE model = :model AND prompt_version = :prompt_version
        GROUP BY creative_id HAVING count(DISTINCT feature_name) >= {len(taxonomy.FEATURES)}""",
        args={"model": model, "prompt_version": prompt_version}).collect()}
    before = len(creatives)
    creatives = [c for c in creatives if c["creative_id"] not in done]
    print(f"only_missing: {before - len(creatives)} creatives already fingerprinted with {prompt_version}; {len(creatives)} to read")
print(f"{len(creatives)} creatives → {model} (video_mode={video_mode}, prompt {prompt_version})")


def load_bytes(creative: dict) -> bytes:
    with open(creative["volume_path"], "rb") as fh:
        return fh.read()


# Hybrid frames mode: the tools measure each video's soundtrack (only when frames are sent: a native video has its sound)
hybrid = use_audio_facts and fingerprint.resolve_video_mode(video_mode, model) == "frames"
if hybrid and measure.speech_available():
    measure._whisper(measure.WHISPER_MODEL)  # load the speech model once, before the threads


def audio_facts_for(creative: dict):
    if creative.get("media_type") != "video":
        return None
    details, errors = {}, []
    measured = measure.measure_creative(creative["volume_path"], creative["creative_id"], "video",
                                        fingerprint.TOOL_FILLED_FEATURES, details=details, errors=errors)
    for e in errors:
        print(f"audio tools: {e['creative_id']} {e['tool']}: {e['error']}")
    return fingerprint.audio_facts(measured, details)


print("hybrid frames mode: audio measured by tools, transcript sent as text" if hybrid else
      "audio: heard by the model (native video)" if video_mode != "frames" else "frames mode without audio facts")
rows, runs = (fingerprint.extract_batch(
    client, model, creatives, load_bytes, max_workers=max_workers, retries=3, video_mode=video_mode,
    audio_facts_for=audio_facts_for if hybrid else None, **variant_kwargs,
) if creatives else ([], []))
ok = sum(r["status"] == "ok" for r in runs)
print(f"{ok}/{len(runs)} creatives fingerprinted, {len(rows)} feature rows")

# COMMAND ----------

import pandas as pd
from pyspark.sql import functions as F


def to_spark(records, ddl):
    pdf = pd.DataFrame(records)
    pdf = pdf.astype(object).where(pdf.notna(), None)
    return spark.createDataFrame(pdf, schema=ddl) if len(pdf) else spark.createDataFrame([], ddl)


fp_table = f"{fq}.creative_fingerprint"
runs_table = f"{fq}.fingerprint_runs"
spark.sql(f"CREATE TABLE IF NOT EXISTS {fp_table} ({taxonomy.FINGERPRINT_DDL}) "
          "COMMENT 'Model Creative Fingerprint: one row per creative x feature (long format)'")
spark.sql(f"CREATE TABLE IF NOT EXISTS {runs_table} ({fingerprint.RUN_DDL}) "
          "COMMENT 'One row per fingerprint extraction attempt'")
if taxonomy.FILLED_BY_COLUMN not in spark.table(fp_table).columns:  # tables made before hybrid frames mode
    spark.sql(f"ALTER TABLE {fp_table} ADD COLUMNS ({taxonomy.FILLED_BY_COLUMN} STRING)")

import re  # noqa: E402

done_ids = [r["creative_id"] for r in runs if r["status"] == "ok"]
if done_ids:
    assert all(re.fullmatch(r"[A-Za-z0-9_.-]+", str(i)) for i in done_ids), "unexpected creative id"
    ids = ", ".join(f"'{i}'" for i in done_ids)  # validated ids; the model name is a bound parameter
    spark.sql(f"DELETE FROM {fp_table} WHERE model = :model AND creative_id IN ({ids})", args={"model": model})
    to_spark(rows, taxonomy.FINGERPRINT_DDL).write.mode("append").option("mergeSchema", "true").saveAsTable(fp_table)
to_spark(runs, fingerprint.RUN_DDL).write.mode("append").option("mergeSchema", "true").saveAsTable(runs_table)

failed = [r for r in runs if r["status"] != "ok"]
if failed:
    display(pd.DataFrame(failed)[["creative_id", "error", "latency_s"]])
assert ok >= 0.8 * len(runs), f"Only {ok}/{len(runs)} creatives succeeded — see fingerprint_runs"

# COMMAND ----------

display(spark.sql(f"""
  SELECT m.creative_id, m.brand, m.media_type, m.format, f.feature_category, f.feature_name,
         f.applicability, f.raw_value, f.is_approximate, f.confidence, f.evidence
  FROM {fp_table} f JOIN {fq}.creative_manifest m USING (creative_id)
  WHERE f.model = :model
  ORDER BY m.creative_id, f.feature_category, f.feature_name
  LIMIT 200
""", args={"model": model}))

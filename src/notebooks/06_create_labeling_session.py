# Databricks notebook source
# MAGIC %md
# MAGIC # 06 · Human reference labels — create the labeling session
# MAGIC
# MAGIC Judgment features (hook style, talent, camera engagement, setting, message appeal, CTA mechanism, and for
# MAGIC videos the audio architecture) cannot be measured with tools, so people label them. This notebook sets up an
# MAGIC **MLflow labeling session** in the Review App:
# MAGIC
# MAGIC 1. **Label schemas**, one per feature, generated from `taxonomy.py`: the allowed values, plus `cant_tell`
# MAGIC    (and `not_applicable` for camera engagement when nobody appears), with the rubric as instructions.
# MAGIC 2. A **deterministic, stratified sample** of ~20 creatives (10 videos, 10 images, every collection represented).
# MAGIC 3. **One trace per creative** whose input is an OpenAI-style chat message the Review App renders: the image, or
# MAGIC    for a video a timestamped **frame strip** (first 3 s marked HOOK) plus the transcript and a link to the full
# MAGIC    video with audio. The model's predictions are **not** shown — labelers are not anchored.
# MAGIC 4. The **labeling session** (assigned to you, plus anyone in `assigned_users`) and the mapping table
# MAGIC    `labeling_session_items` (creative ↔ trace).
# MAGIC
# MAGIC When labeling is done, `07_import_human_labels` turns the answers into `source = 'human'` reference labels.

# COMMAND ----------

# MAGIC %pip install -q "mlflow[databricks]==3.18.0" imageio-ffmpeg==0.8.1 pillow==13.0.0
# MAGIC %restart_python

# COMMAND ----------

dbutils.widgets.text("catalog", "")
dbutils.widgets.text("schema", "creative_intelligence_demo")
dbutils.widgets.text("experiment_path", "")  # default: /Users/<you>/creative-intelligence-human-loop
dbutils.widgets.text("session_name", "creative_fingerprint_human_labels_v1")
dbutils.widgets.text("assigned_users", "")  # extra labelers, comma separated (you are always assigned)
dbutils.widgets.text("n_videos", "10")
dbutils.widgets.text("n_images", "10")
dbutils.widgets.text("seed", "fp-human-labels-v1")
dbutils.widgets.text("include_creative_ids", "")  # optional, comma separated: always in the sample
dbutils.widgets.dropdown("recreate_session", "false", ["false", "true"])

catalog = dbutils.widgets.get("catalog").strip()
schema = dbutils.widgets.get("schema").strip()
import re as _re  # catalog and schema are interpolated into SQL as quoted identifiers: plain names only
for _n, _v in (("catalog", catalog), ("schema", schema)):
    assert _re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_-]{0,254}", _v or ""), f"{_n} must be a plain name (letters, digits, _ or -), got {_v!r}"
assert catalog and schema, "Set the catalog and schema widgets / job parameters"
fq = f"`{catalog}`.`{schema}`"
session_name = dbutils.widgets.get("session_name").strip()
import re  # noqa: E402
assert re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", session_name), "session_name: letters, digits, _ . - only"  # used in a SQL predicate
seed = dbutils.widgets.get("seed").strip()
n_videos, n_images = int(dbutils.widgets.get("n_videos")), int(dbutils.widgets.get("n_images"))
include = [s.strip() for s in dbutils.widgets.get("include_creative_ids").split(",") if s.strip()]
recreate = dbutils.widgets.get("recreate_session") == "true"
user = spark.sql("SELECT current_user()").first()[0]
assigned_users = list(dict.fromkeys([user] + [u.strip() for u in dbutils.widgets.get("assigned_users").split(",")
                                              if u.strip()]))
dbutils.widgets.text("experiment_prefix", "")  # the bundle passes /Users/<you>/<app name>: see creative_intel/naming.py
_prefix = dbutils.widgets.get("experiment_prefix").strip().rstrip("-/")
experiment_path = dbutils.widgets.get("experiment_path").strip() or (f"{_prefix}-human-loop" if _prefix else f"/Users/{user}/creative-intelligence-human-loop")

# COMMAND ----------

import os
import sys

# Keep base64 images inline in the trace JSON (the form the Review App renders as an image_url part).
os.environ["MLFLOW_TRACE_EXTRACT_ATTACHMENTS"] = "false"

import mlflow  # noqa: E402
import pandas as pd  # noqa: E402
from databricks.sdk import WorkspaceClient  # noqa: E402

bundle_root = os.path.abspath(os.path.join(os.getcwd(), "..", ".."))
sys.path.insert(0, os.path.join(bundle_root, "src"))
from creative_intel import labeling  # noqa: E402

w = WorkspaceClient()
host = w.config.host.rstrip("/")
workspace_id = w.get_workspace_id()
print("mlflow", mlflow.__version__, "| host", host, "| labelers", assigned_users)

manifest = [r.asDict() for r in spark.table(f"{fq}.creative_manifest").orderBy("creative_id").collect()]
transcripts = {}
if spark.catalog.tableExists(f"{catalog}.{schema}.creative_transcripts"):
    transcripts = {r.creative_id: r.text for r in spark.table(f"{fq}.creative_transcripts").collect()}

sample = labeling.sample_creatives(manifest, n_videos=n_videos, n_images=n_images, seed=seed, include=include)
display(pd.DataFrame(sample)[["creative_id", "media_type", "collection", "format", "duration_s", "title"]])

# COMMAND ----------

# MAGIC %md
# MAGIC ## Label schemas and session

# COMMAND ----------

from mlflow.genai import label_schemas  # noqa: E402
from mlflow.genai.labeling import create_labeling_session, delete_labeling_session, get_labeling_sessions  # noqa: E402

experiment = mlflow.set_experiment(experiment_path)
experiment_id = experiment.experiment_id

existing = [s for s in get_labeling_sessions() if s.name == session_name]
if existing and recreate:
    for s in existing:
        delete_labeling_session(s)
    existing = []

# Create the schemas; update one only if it changed (the service refuses to change a schema that an existing
# session uses: set recreate_session=true to apply taxonomy changes).
specs = labeling.label_schema_specs()
for s in specs:
    try:
        current = label_schemas.get_label_schema(s.name)
    except Exception:  # not created yet
        current = None
    same = current is not None and (getattr(current, "title", s.title), current.instruction,
                                    list(getattr(current.input, "options", None) or [])) == \
        (s.title, s.instruction, list(s.options))
    if same:
        continue
    try:
        label_schemas.create_label_schema(
            name=s.name, type=s.type, title=s.title, instruction=s.instruction, enable_comment=s.enable_comment,
            input=label_schemas.InputCategorical(options=list(s.options)), overwrite=current is not None)
        print(("updated" if current else "created"), "label schema", s.name)
    except Exception as e:  # in use by a session
        print(f"label schema {s.name} kept as is ({str(e)[:160]})")
print("label schemas:", [s.name for s in specs])

if existing:
    session = existing[0]
    if set(assigned_users) - set(session.assigned_users or []):
        session = session.set_assigned_users(sorted(set(session.assigned_users or []) | set(assigned_users)))
    print(f"reusing labeling session '{session_name}' (run {session.mlflow_run_id})")
else:
    session = create_labeling_session(name=session_name, assigned_users=assigned_users,
                                      label_schemas=[s.name for s in specs])
    print(f"created labeling session '{session_name}' (run {session.mlflow_run_id})")


def session_traces(run_id):
    return mlflow.search_traces(locations=[experiment_id], run_id=run_id, return_type="list", include_spans=False)


already = {t.info.tags.get("creative_id") for t in session_traces(session.mlflow_run_id)}
todo = [c for c in sample if c["creative_id"] not in already]
print(f"{len(already & {c['creative_id'] for c in sample})} creatives already in the session, {len(todo)} to add")

# COMMAND ----------

# MAGIC %md
# MAGIC ## One trace per creative (media the Review App can render, no model predictions)

# COMMAND ----------

from mlflow.entities import SpanType  # noqa: E402

volume_url = labeling.volume_browser_url(host, sample[0]["volume_path"], workspace_id) if sample else None
logged, media_info = [], {}
for c in todo:
    cid, video = c["creative_id"], c["media_type"] == "video"
    if video:
        times = labeling.strip_times(c["duration_s"], n_frames=12)
        frames = labeling.extract_frames(c["volume_path"], [t for t, _ in times])
        header = f"{cid} - {c.get('title') or ''} - {c['duration_s']:.1f} s - {len(frames)} frames"
        jpeg = labeling.render_frame_strip(frames, header=header[:110])
        uri, frame_times = labeling.data_uri(jpeg), [t for t, _ in frames]
    else:
        with open(c["volume_path"], "rb") as fh:
            uri, frame_times = labeling.image_data_uri(fh.read()), []
    request = labeling.trace_request(c, uri, transcript=transcripts.get(cid) if video else None,
                                     volume_url=volume_url, frame_times=frame_times)
    with mlflow.start_span(name=f"label {cid}", span_type=SpanType.CHAT_MODEL) as span:
        span.set_inputs(request)
        span.set_outputs(labeling.trace_response(c))
        mlflow.update_current_trace(
            tags=labeling.trace_tags(c, session_name, seed),
            metadata={"creative_id": cid, "volume_path": c["volume_path"]},
            request_preview=f"{cid} · {c.get('title') or ''} ({c['media_type']}"
                            + (f", {c['duration_s']:.0f} s)" if video else ")"),
            response_preview="Label this creative in the panel")
    logged.append(span.trace_id)
    media_info[cid] = {"media_bytes": len(uri) * 3 // 4, "n_frames": len(frame_times)}
    print(f"{cid} {c['media_type']:5} trace {span.trace_id}  image {len(uri) * 3 // 4 / 1e3:.0f} KB")

mlflow.flush_trace_async_logging()
if logged:
    session = session.add_traces([mlflow.get_trace(t) for t in logged])
print(f"added {len(logged)} traces to '{session_name}'")

# COMMAND ----------

# MAGIC %md
# MAGIC ## Mapping table `labeling_session_items` and checks

# COMMAND ----------

from pyspark.sql import functions as F  # noqa: E402

by_id = {c["creative_id"]: c for c in manifest}
in_session = session_traces(session.mlflow_run_id)
items = pd.DataFrame([{
    "creative_id": t.info.tags.get("creative_id"),
    "media_type": t.info.tags.get("media_type"),
    "collection": by_id.get(t.info.tags.get("creative_id"), {}).get("collection"),
    "title": by_id.get(t.info.tags.get("creative_id"), {}).get("title"),
    "trace_id": t.info.trace_id,
    "session_name": session_name,
    "session_run_id": session.mlflow_run_id,
    "labeling_session_id": session.labeling_session_id,
    "experiment_id": experiment_id,
    "session_url": session.url,
    "sample_seed": t.info.tags.get("labeling_sample"),
    "label_schemas": ",".join(s.name for s in specs),
    "assigned_users": ",".join(session.assigned_users or []),
} for t in in_session if t.info.tags.get("creative_id")]).sort_values("creative_id")

table = f"{fq}.labeling_session_items"
sdf = spark.createDataFrame(items).withColumn("created_at", F.current_timestamp())
if spark.catalog.tableExists(f"{catalog}.{schema}.labeling_session_items"):
    sdf.write.mode("overwrite").option("replaceWhere", f"session_name = '{session_name}'").saveAsTable(table)
else:
    sdf.write.saveAsTable(table)
    spark.sql(f"COMMENT ON TABLE {table} IS 'Creatives in each MLflow labeling session: creative_id <-> trace_id'")
print(f"{len(items)} creatives in session -> {table}")

# The image must survive the round trip inline (base64 data URI in an image_url part).
import json  # noqa: E402

for media in ("image", "video"):
    row = items[items["media_type"] == media].head(1)
    if len(row):
        t = mlflow.get_trace(row.iloc[0]["trace_id"])
        req = t.data.request if isinstance(t.data.request, dict) else json.loads(t.data.request)
        parts = req["messages"][0]["content"]
        url = next(p["image_url"]["url"] for p in parts if p["type"] == "image_url")
        assert url.startswith("data:image/jpeg;base64,"), url[:60]
        print(f"{media} {row.iloc[0]['creative_id']}: image_url data URI intact ({len(url) / 1e3:.0f} K chars), "
              f"parts {[p['type'] for p in parts]}")
        if media == "video":
            displayHTML(f'<img src="{url}" style="max-width:100%"/>')

# COMMAND ----------

print(f"Experiment:        {host}/ml/experiments/{experiment_id}")
print(f"Labeling session:  {session.url}")
print(f"Labelers:          {', '.join(session.assigned_users or [])}")
print("Share the session URL with the labelers. When they are done, run 07_import_human_labels.")
dbutils.notebook.exit(json.dumps({"session_url": session.url, "session_run_id": session.mlflow_run_id,
                                  "experiment_id": experiment_id, "items": int(len(items))}))

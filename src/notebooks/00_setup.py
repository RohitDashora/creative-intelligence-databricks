# Databricks notebook source
# MAGIC %md
# MAGIC # 00 · Setup — the creative library
# MAGIC Registers `creative_manifest`: one row per creative in the **creatives volume**
# MAGIC (`/Volumes/<catalog>/<schema>/creatives/`, declared by the bundle), with its path, format, source and licence.
# MAGIC Everything downstream runs on every row. This notebook never downloads anything. What can be in the volume:
# MAGIC
# MAGIC * **Sample creatives**: the openly licensed demo library, put there by the optional *download sample creatives*
# MAGIC   job (or copied from the bundle when it carries the media in `assets/creatives/`). They keep their row of
# MAGIC   `assets/manifest.json`: title, brand, campaign, licence and credit (see `assets/ATTRIBUTION.md`).
# MAGIC * **Your own creatives**: any other JPG / PNG / WebP image or MP4 / MOV video anywhere in the volume (for example a
# MAGIC   `byo/` folder), optionally described by a `creatives.csv` at the volume root (`file_name` plus any of
# MAGIC   `creative_id, title, brand, product_category, campaign, description, license, source_url`). Each gets a stable
# MAGIC   id (`BYO-<name>-<hash>`), its size and duration from the file, and neutral defaults for what the CSV does not say.
# MAGIC * **Both**, side by side.
# MAGIC
# MAGIC With no creative in the volume the task stops at once and says what to do. Re-running setup after adding files is
# MAGIC incremental: only creatives without a fingerprint are sent to the model.

# COMMAND ----------

# MAGIC %pip install -q imageio-ffmpeg==0.8.1 pyarrow==26.0.1
# MAGIC %restart_python

# COMMAND ----------

dbutils.widgets.text("catalog", "")
dbutils.widgets.text("schema", "creative_intelligence_demo")
catalog = dbutils.widgets.get("catalog").strip()
schema = dbutils.widgets.get("schema").strip()
import re as _re  # catalog and schema are interpolated into SQL as quoted identifiers: plain names only
for _n, _v in (("catalog", catalog), ("schema", schema)):
    assert _re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_-]{0,254}", _v or ""), f"{_n} must be a plain name (letters, digits, _ or -), got {_v!r}"
fq = f"`{catalog}`.`{schema}`"
volume_dir = f"/Volumes/{catalog}/{schema}/creatives"

# COMMAND ----------

import json
import os
import shutil
import sys

bundle_root = os.path.abspath(os.path.join(os.getcwd(), "..", ".."))
sys.path.insert(0, os.path.join(bundle_root, "src"))
from creative_intel import library, measure  # noqa: E402

assets_dir = os.path.join(bundle_root, "assets")
with open(os.path.join(assets_dir, "manifest.json")) as fh:
    samples = json.load(fh)
if isinstance(samples, dict):
    samples = samples.get("creatives", [])

# The bundle may carry the sample media itself (this project's own repository does): copy it in, unchanged files skipped.
local_media = os.path.join(assets_dir, "creatives")
copied = 0
if os.path.isdir(local_media):
    for m in samples:
        src = os.path.join(local_media, m["file_name"])
        if not os.path.exists(src):
            continue
        dst = os.path.join(volume_dir, m["file_name"])
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        if not os.path.exists(dst) or os.path.getsize(dst) != os.path.getsize(src):
            shutil.copyfile(src, dst)
            copied += 1
print(f"bundle media: {copied} sample files copied to {volume_dir}")

# COMMAND ----------

files = []
for d, dirs, names in os.walk(volume_dir):
    dirs[:] = [x for x in dirs if not x.startswith(".") and x not in library.SKIP_DIRS]
    for n in names:
        p = os.path.join(d, n)
        files.append((os.path.relpath(p, volume_dir).replace(os.sep, "/"), os.path.getsize(p)))

csv_rows = {}
csv_path = os.path.join(volume_dir, library.CSV_NAME)
if os.path.exists(csv_path):
    with open(csv_path, encoding="utf-8") as fh:
        csv_rows = library.read_csv(fh.read())
    print(f"{library.CSV_NAME}: {len(csv_rows)} rows")

try:
    lib = library.build_manifest(files, samples, probe=lambda rel: measure.probe(os.path.join(volume_dir, rel)),
                                 csv_rows=csv_rows)
except library.EmptyLibrary:
    raise SystemExit(library.empty_message(volume_dir))
print(f"library: {len(lib['rows'])} creatives ({lib['samples']} sample, {lib['byo']} your own)")
for rel, why in lib["skipped"]:
    print(f"  ✗ skipped {rel}: {why}")
for rel in lib["csv_unmatched"]:
    print(f"  ! {library.CSV_NAME} names {rel}, which is not in the volume")
records = library.manifest_records(lib["rows"], volume_dir)

# COMMAND ----------

from pyspark.sql import functions as F

(
    spark.createDataFrame(records, schema=library.MANIFEST_DDL)
    .withColumn("registered_at", F.current_timestamp())
    .write.mode("overwrite").option("overwriteSchema", "true")
    .saveAsTable(f"{fq}.creative_manifest")
)
spark.sql(f"COMMENT ON TABLE {fq}.creative_manifest IS "
          "'One row per creative in the creatives volume (samples and your own): path, format, source and licence'")

display(spark.sql(f"SELECT collection = '{library.BYO_COLLECTION}' AS your_own, media_type, format, count(*) AS creatives "
                  f"FROM {fq}.creative_manifest GROUP BY ALL ORDER BY ALL"))

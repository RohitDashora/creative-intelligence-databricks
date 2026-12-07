# Databricks notebook source
# MAGIC %md
# MAGIC # 00a · Download the sample creatives (optional)
# MAGIC Fills the creatives volume with the project's openly licensed **sample library**, downloaded from each
# MAGIC creative's original source (Internet Archive, Wikimedia Commons, NASA, Blender, Library of Congress, Art Institute
# MAGIC of Chicago, Contra Labs on Hugging Face, WordPress Photo Directory, Mixkit) by `scripts/fetch_assets.py`, which
# MAGIC rebuilds the same excerpts and cuts with ffmpeg. Licence, credit and source per creative: `assets/manifest.json`
# MAGIC and `assets/ATTRIBUTION.md`. Nothing is committed with the code.
# MAGIC
# MAGIC **Optional and best-effort.** Skip it to work only on your own creatives. If the workspace has no internet egress,
# MAGIC or some sources fail, the job warns with counts and still succeeds: setup then works on whatever is in the volume.
# MAGIC Idempotent: files already in the volume are not downloaded again (`_fetch_state.json` in the volume). Only hosts
# MAGIC on the fetcher's allowlist are contacted. Then run setup.

# COMMAND ----------

# MAGIC %pip install -q httpx==0.28.1 pillow==13.0.0 av==18.1.1 imageio-ffmpeg==0.8.1 pyarrow==26.0.1
# MAGIC %restart_python

# COMMAND ----------

dbutils.widgets.text("catalog", "")
dbutils.widgets.text("schema", "creative_intelligence_demo")
catalog = dbutils.widgets.get("catalog").strip()
schema = dbutils.widgets.get("schema").strip()
import re as _re
for _n, _v in (("catalog", catalog), ("schema", schema)):
    assert _re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_-]{0,254}", _v or ""), f"{_n} must be a plain name (letters, digits, _ or -), got {_v!r}"
volume_dir = f"/Volumes/{catalog}/{schema}/creatives"

# COMMAND ----------

import json
import logging
import os
import sys

bundle_root = os.path.abspath(os.path.join(os.getcwd(), "..", ".."))
sys.path.insert(0, os.path.join(bundle_root, "scripts"))
import fetch_assets as fa  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)

with open(os.path.join(bundle_root, "assets", "manifest.json")) as fh:
    manifest = json.load(fh)
if isinstance(manifest, dict):
    manifest = manifest.get("creatives", [])


summary = fa.download_samples(volume_dir, manifest)
print(f"sample creatives: {summary['status']} | fetched {summary['fetched']}, already present {summary['present']}, "
      f"failed {summary['failed']} of {summary['total']}")
for cid, key, err in summary.get("failures", []):
    print(f"  ! {cid} {key}: {err}")
if summary.get("detail"):
    print("WARNING:", summary["detail"])
if summary["failed"]:
    print("WARNING: some sample creatives are missing; setup will work on what is in the volume.")
dbutils.notebook.exit(json.dumps({k: v for k, v in summary.items() if k != "failures"}, default=str))

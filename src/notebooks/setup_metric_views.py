# Databricks notebook source
# MAGIC %md
# MAGIC # Setup · metric views
# MAGIC
# MAGIC Creates the Unity Catalog metric views in `src/metric_views/` (base views first, then the metric views:
# MAGIC `campaign_kpis`, `creative_library_metrics`, `creative_performance_metrics`, `feature_performance_metrics`,
# MAGIC `fingerprint_quality_metrics`, `audience_fit_metrics`) with `scripts/create_metric_views.py`, and checks each
# MAGIC against the same numbers computed in plain SQL (parity). `CREATE OR REPLACE VIEW`: idempotent. A definition whose
# MAGIC source table does not exist yet is skipped and reported.

# COMMAND ----------

dbutils.widgets.text("catalog", "")
dbutils.widgets.text("schema", "creative_intelligence_demo")
dbutils.widgets.text("warehouse_id", "")
dbutils.widgets.text("model", "system.ai.gemini-4-carbon")
catalog = dbutils.widgets.get("catalog").strip()
schema = dbutils.widgets.get("schema").strip()
import re as _re  # catalog and schema are interpolated into SQL as quoted identifiers: plain names only
for _n, _v in (("catalog", catalog), ("schema", schema)):
    assert _re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_-]{0,254}", _v or ""), f"{_n} must be a plain name (letters, digits, _ or -), got {_v!r}"
warehouse_id = dbutils.widgets.get("warehouse_id").strip()
assert catalog and schema and warehouse_id, "Set the catalog, schema and warehouse_id job parameters"

# COMMAND ----------

import os
import sys

bundle_root = os.path.abspath(os.path.join(os.getcwd(), "..", ".."))
sys.path.insert(0, os.path.join(bundle_root, "src"))
sys.path.insert(0, os.path.join(bundle_root, "scripts"))
import create_metric_views as cmv  # noqa: E402

sys.argv = ["create_metric_views.py", "--catalog", catalog, "--schema", schema, "--warehouse", warehouse_id,
            "--model", dbutils.widgets.get("model").strip()]
rc = cmv.main()
assert rc == 0, "a metric view failed to build or its parity check failed: see the ✗ lines above"

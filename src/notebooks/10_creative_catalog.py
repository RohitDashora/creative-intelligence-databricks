# Databricks notebook source
# MAGIC %md
# MAGIC # 10 · Creative catalog — one row per creative
# MAGIC
# MAGIC Builds `creative_catalog`: everything people and Genie ask about a creative, in one row. Metadata from
# MAGIC `creative_manifest`; derived layout (orientation, nearest aspect ratio such as 9:16, where that shape runs:
# MAGIC TikTok / Reels / Shorts / Stories, feed, in-stream, display; duration bucket); the 18-feature Creative
# MAGIC Fingerprint wide (one column per feature, with confidence and evidence for the judgement features); the
# MAGIC transcript; and which reference labels exist. `creative_fingerprint` (long) stays the taxonomy's source of
# MAGIC truth; both join on `creative_id`.
# MAGIC
# MAGIC Then it (re)applies informational keys: a primary key on `creative_manifest` and `creative_catalog`, and a
# MAGIC foreign key to `creative_manifest` from every creative table. Notebooks that overwrite a table drop its keys,
# MAGIC so this runs after them in the pipeline and refresh jobs. Catalog Explorer shows the relationships and Genie
# MAGIC uses them as join paths. No campaign performance here: it is SIMULATED and lives in `campaign_kpis`.
# MAGIC
# MAGIC The SQL is `creative_intel/catalog.py` (the same statement runs on a SQL warehouse).

# COMMAND ----------

dbutils.widgets.text("catalog", "")
dbutils.widgets.text("schema", "creative_intelligence_demo")
catalog_name = dbutils.widgets.get("catalog").strip()
schema = dbutils.widgets.get("schema").strip()
assert catalog_name and schema, "Set the catalog and schema widgets / job parameters"
import re as _re  # catalog and schema are interpolated into SQL as quoted identifiers: plain names only
for _n, _v in (("catalog", catalog_name), ("schema", schema)):
    assert _re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_-]{0,254}", _v or ""), f"{_n} must be a plain name (letters, digits, _ or -), got {_v!r}"

# COMMAND ----------

import os
import sys

bundle_root = os.path.abspath(os.path.join(os.getcwd(), "..", ".."))
sys.path.insert(0, os.path.join(bundle_root, "src"))
from creative_intel import catalog, table_docs  # noqa: E402

spark.sql(catalog.build_sql(catalog_name, schema))
fq = f"`{catalog_name}`.`{schema}`.{catalog.TABLE}"
summary = spark.sql(f"""SELECT count(*) AS creatives, count(DISTINCT creative_id) AS ids,
                               count_if(hook_style IS NULL) AS without_fingerprint,
                               count_if(orientation = 'vertical') AS vertical, count_if(orientation = 'square') AS square,
                               count_if(orientation = 'landscape') AS landscape, count_if(has_human_labels) AS human_labelled
                        FROM {fq}""").first()
print(summary.asDict())
assert summary.creatives == summary.ids, "creative_catalog must have one row per creative"
missing = set(catalog.columns()) ^ {c.name for c in spark.table(fq).schema}
assert not missing, f"creative_catalog columns differ from catalog.columns(): {sorted(missing)}"

# COMMAND ----------

# table comment now (notebook 09 re-applies every comment at the end of the job)
spark.sql(f"COMMENT ON TABLE {fq} IS '{table_docs.TABLES[catalog.TABLE]['comment'].replace(chr(39), chr(92) + chr(39))}'")

existing = {r.tableName for r in spark.sql(f"SHOW TABLES IN `{catalog_name}`.`{schema}`").collect()}
failed = []
for s in catalog.constraint_sql(catalog_name, schema, existing):
    try:
        spark.sql(s)
    except Exception as e:  # keys are informational: report, do not fail the pipeline
        failed.append(f"{s[:100]}… -> {type(e).__name__}: {str(e)[:160]}")
print(f"keys applied; {len(failed)} failed")
for f in failed:
    print("  ", f)

# Databricks notebook source
# MAGIC %md
# MAGIC # 09 · Document the tables
# MAGIC
# MAGIC Applies a table comment and a comment on every column of every table in the demo schema, from one source:
# MAGIC `creative_intel/table_docs.py`. It runs as the last task of the pipeline, refresh and prompt-iteration jobs,
# MAGIC because notebooks that overwrite a table drop its column comments. Catalog Explorer, Genie and anyone reading
# MAGIC the tables then see what each table holds, who writes it, where the data comes from (real, model, tool, human,
# MAGIC dataset or SIMULATED) and what each column means.
# MAGIC
# MAGIC A column that exists in Unity Catalog but has no comment in `table_docs.py` fails this task: document it there.

# COMMAND ----------

dbutils.widgets.text("catalog", "")
dbutils.widgets.text("schema", "creative_intelligence_demo")
catalog = dbutils.widgets.get("catalog").strip()
schema = dbutils.widgets.get("schema").strip()
import re as _re  # catalog and schema are interpolated into SQL as quoted identifiers: plain names only
for _n, _v in (("catalog", catalog), ("schema", schema)):
    assert _re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_-]{0,254}", _v or ""), f"{_n} must be a plain name (letters, digits, _ or -), got {_v!r}"
assert catalog and schema, "Set the catalog and schema widgets / job parameters"

# COMMAND ----------

import os
import sys

bundle_root = os.path.abspath(os.path.join(os.getcwd(), "..", ".."))
sys.path.insert(0, os.path.join(bundle_root, "src"))
from creative_intel import table_docs  # noqa: E402

# Metric views (src/metric_views) carry their comments in their YAML definition, so they are skipped here.
cols = spark.sql(f"""SELECT c.table_name, c.column_name FROM `{catalog}`.information_schema.columns c
                     JOIN `{catalog}`.information_schema.tables t
                       ON t.table_schema = c.table_schema AND t.table_name = c.table_name
                     WHERE c.table_schema = '{schema}' AND t.table_type <> 'METRIC_VIEW'
                     ORDER BY c.table_name, c.ordinal_position""").collect()
existing = {}
for r in cols:
    existing.setdefault(r.table_name, []).append(r.column_name)
stmts, undocumented = table_docs.statements(catalog, schema, existing)
failed = []
for s in stmts:
    try:
        spark.sql(s)
    except Exception as e:  # e.g. a table managed by another service that refuses ALTER
        failed.append(f"{s[:90]}… -> {type(e).__name__}: {str(e)[:160]}")
n_cols = sum(len(c) for c in existing.values())
print(f"{len(existing)} tables, {n_cols} columns; {len(stmts)} comment statements, {len(failed)} failed")
for f in failed:
    print("  not applied:", f)
assert not undocumented, f"columns without a comment in creative_intel/table_docs.py: {undocumented}"

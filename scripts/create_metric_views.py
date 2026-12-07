"""Create the demo's metric views (``src/metric_views/*.sql``) and check each against the same numbers computed another way.

    .venv/bin/python scripts/create_metric_views.py --profile <profile> --catalog <catalog>
    ... --dry-run      # print the statements only
    ... --verify       # only run the parity checks

Base views (``*_base.sql``) are created first, then the metric views. A definition whose ``-- requires:`` table does
not exist yet (built by another pipeline step) is skipped and reported. The views read the tables live, so they
survive the pipeline rewriting them; re-run this when a definition changes. Parity: ``creative_intel.metric_views``
(campaign_kpis vs campaign_performance, feature_performance_metrics vs feature_lift, fingerprint_quality_metrics vs
fingerprint_eval, creative_library_metrics vs creative_catalog, audience_fit_metrics vs audience_fit_scores).
Runs SQL on the warehouse with your CLI profile (Config auth); no tokens are handled.
"""

from __future__ import annotations

import argparse
import os
import sys
import time

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

from creative_intel import metric_views as mvs  # noqa: E402
from creative_intel import table_docs  # noqa: E402

DEFAULT_MODEL = "system.ai.gemini-4-carbon"


def run(w, warehouse: str, sql: str):
    st = w.statement_execution.execute_statement(warehouse_id=warehouse, statement=sql, wait_timeout="50s")
    while st.status.state.value in ("PENDING", "RUNNING"):
        time.sleep(2)
        st = w.statement_execution.get_statement(st.statement_id)
    if st.status.error:
        raise RuntimeError(st.status.error.message)
    return (st.result.data_array or []) if st.result else []


def existing(w, warehouse: str, catalog: str, schema: str) -> set[str]:
    return {r[0] for r in run(w, warehouse, f"SELECT table_name FROM `{catalog}`.information_schema.tables "
                                            f"WHERE table_schema = '{schema}'")}



def _uc_name(value: str) -> str:
    """argparse type: a plain catalog / schema name (it is interpolated into SQL as a quoted identifier)."""
    import argparse as _ap
    import re as _re
    if not _re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_-]{0,254}", (value or "").strip()):
        raise _ap.ArgumentTypeError(f"not a plain Unity Catalog name (letters, digits, _ or -): {value!r}")
    return value.strip()

def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--profile", help="Databricks CLI profile (default: the runtime identity, e.g. a job)")
    ap.add_argument("--catalog", required=True, type=_uc_name)
    ap.add_argument("--schema", default="creative_intelligence_demo", type=_uc_name)
    ap.add_argument("--warehouse", required=True, help="SQL warehouse id")
    ap.add_argument("--model", default=DEFAULT_MODEL, help="fingerprint model compared with fingerprint_eval")
    ap.add_argument("--only", help="comma-separated view names to create / check (default: all)")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--verify", action="store_true")
    a = ap.parse_args()
    only = {x.strip() for x in a.only.split(",")} if a.only else None
    defs = [d for d in mvs.definitions(a.catalog, a.schema) if not only or d.name in only]
    if a.dry_run:
        for d in defs:
            print(f"-- {d.file} ({d.kind}{', requires ' + ', '.join(d.requires) if d.requires else ''})\n{d.sql}")
        return 0
    from databricks.sdk import WorkspaceClient

    w = WorkspaceClient(profile=a.profile) if a.profile else WorkspaceClient()
    have = existing(w, a.warehouse, a.catalog, a.schema)
    built, failed = set(), 0
    for d in defs:
        missing = [t for t in d.requires if t not in have]
        if missing:
            print(f"… {d.name}: skipped, waiting for {', '.join(missing)}")
            continue
        if not a.verify:
            try:
                run(w, a.warehouse, d.sql)
                have.add(d.name)
                if d.kind == "base view":  # CREATE OR REPLACE drops comments: re-apply table_docs (one source)
                    cols = [r[0] for r in run(w, a.warehouse, f"SELECT column_name FROM `{a.catalog}`.information_schema"
                                                              f".columns WHERE table_schema = '{a.schema}' AND table_name"
                                                              f" = '{d.name}' ORDER BY ordinal_position")]
                    stmts, undocumented = table_docs.statements(a.catalog, a.schema, {d.name: cols})
                    for s in stmts:
                        run(w, a.warehouse, s)
                    if undocumented:
                        print(f"  ! {d.name}: columns without a comment in table_docs.py: {undocumented}")
                print(f"✓ {d.kind:<11} {d.name}")
            except RuntimeError as e:
                failed += 1
                print(f"✗ {d.kind:<11} {d.name}: {str(e)[:400]}")
                continue
        built.add(d.name)
    for p in mvs.parity_checks(a.catalog, a.schema, a.model):
        if p.view not in built or p.view not in have:
            continue
        try:
            ref_rows = run(w, a.warehouse, p.ref_sql)
            if mvs.parity_skippable(p, ref_rows):
                print(f"– parity {p.view} vs {p.what}: skipped, the reference table has no rows "
                      "(a small library has no feature level with enough creatives for it)")
                continue
            ok, problems, n = mvs.compare(run(w, a.warehouse, p.mv_sql), ref_rows, p.n_keys, p.names, p.subset)
        except RuntimeError as e:
            ok, problems, n = False, [str(e)[:300]], 0
        print(f"{'✓' if ok else '✗'} parity {p.view} vs {p.what}: {n} values compared")
        for x in problems[:8]:
            print(f"    ✗ {x}")
        failed += 0 if ok else 1
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())

"""Apply the table and column comments of ``src/creative_intel/table_docs.py`` to the demo schema now.

    .venv/bin/python scripts/document_tables.py --profile <profile> --catalog <catalog>
    ... --dry-run      # print the statements only
    ... --verify       # report tables / columns whose comment is missing or differs from table_docs

The jobs re-apply the same comments in their last task (notebook 09), because overwriting a table drops its column
comments. Runs SQL on the warehouse with your CLI profile (Config auth); no tokens are handled here.
"""

from __future__ import annotations

import argparse
import os
import sys
import time

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

from creative_intel import table_docs  # noqa: E402


def run(w, warehouse: str, sql: str):
    st = w.statement_execution.execute_statement(warehouse_id=warehouse, statement=sql, wait_timeout="50s")
    while st.status.state.value in ("PENDING", "RUNNING"):
        time.sleep(2)
        st = w.statement_execution.get_statement(st.statement_id)
    if st.status.error:
        raise RuntimeError(st.status.error.message)
    return (st.result.data_array or []) if st.result else []



def _uc_name(value: str) -> str:
    """argparse type: a plain catalog / schema name (it is interpolated into SQL as a quoted identifier)."""
    import argparse as _ap
    import re as _re
    if not _re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_-]{0,254}", (value or "").strip()):
        raise _ap.ArgumentTypeError(f"not a plain Unity Catalog name (letters, digits, _ or -): {value!r}")
    return value.strip()

def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--profile", required=True)
    ap.add_argument("--catalog", required=True, type=_uc_name)
    ap.add_argument("--schema", default="creative_intelligence_demo", type=_uc_name)
    ap.add_argument("--warehouse", required=True, help="SQL warehouse id")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--verify", action="store_true")
    a = ap.parse_args()
    from databricks.sdk import WorkspaceClient

    w = WorkspaceClient(profile=a.profile)
    info = f"`{a.catalog}`.information_schema"
    # metric views (src/metric_views) carry their comments in their YAML definition: skipped here
    cols = run(w, a.warehouse, f"SELECT c.table_name, c.column_name, c.comment FROM {info}.columns c "
                               f"JOIN {info}.tables t ON t.table_schema = c.table_schema AND t.table_name = c.table_name "
                               f"WHERE c.table_schema = '{a.schema}' AND t.table_type <> 'METRIC_VIEW' "
                               f"ORDER BY c.table_name, c.ordinal_position")
    tabs = dict(run(w, a.warehouse, f"SELECT table_name, comment FROM {info}.tables WHERE table_schema = '{a.schema}' "
                                    f"AND table_type <> 'METRIC_VIEW'"))
    existing: dict[str, list[str]] = {}
    current: dict[tuple, str] = {}
    for t, c, cm in cols:
        existing.setdefault(t, []).append(c)
        current[(t, c)] = cm or ""
    if a.verify:
        bad = []
        for t, names in existing.items():
            if table_docs.managed_elsewhere(t):
                continue  # platform-managed (app telemetry): documented by the platform
            doc = table_docs.TABLES.get(t)
            if doc is None:
                bad.append(f"{t}: not in table_docs")
                continue
            if (tabs.get(t) or "") != doc["comment"]:
                bad.append(f"{t}: table comment missing or different")
            bad += [f"{t}.{c}: column comment missing or different" for c in names
                    if current[(t, c)] != doc["columns"].get(c, "")]
        n = sum(map(len, existing.values()))
        print(f"{len(existing)} tables, {n} columns: {len(bad)} problems")
        for b in bad[:60]:
            print("  ✗", b)
        return 1 if bad else 0
    stmts, undocumented = table_docs.statements(a.catalog, a.schema, existing)
    if undocumented:
        print("undocumented in table_docs.py:", undocumented)
    failed = 0
    for s in stmts:
        if a.dry_run:
            print(s[:160] + ("…" if len(s) > 160 else ""))
            continue
        try:
            run(w, a.warehouse, s)
        except Exception as e:  # noqa: BLE001 - report and continue
            failed += 1
            print(f"  not applied: {s[:90]}… -> {str(e)[:200]}")
    print(f"{len(stmts)} statements{' (dry run)' if a.dry_run else ''}, {failed} failed")
    return 1 if failed or undocumented else 0


if __name__ == "__main__":
    sys.exit(main())

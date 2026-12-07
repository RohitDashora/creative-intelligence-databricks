"""Create or update the "Creative Intelligence" Genie space (idempotent): the one place every Ask in the app goes.

    .venv/bin/python scripts/create_genie_space.py --profile <profile> --catalog <catalog>
    .venv/bin/python scripts/create_genie_space.py ... --check-sql   # run the curated SQL on the warehouse first
    .venv/bin/python scripts/create_genie_space.py ... --dry-run     # print the serialized space, no API calls

The definition lives in ``src/genie/``: ``space.json`` (tables, the metric view ``campaign_kpis``, the ``creatives``
volume, SQL functions, column configs, joins, SQL snippets, sample questions), ``instructions.md`` (the general
instruction), ``functions.sql`` (the space's UC functions creative_profile, top_features_for_segment and segments_for_creative,
created here) and ``example_sql/*.sql`` (curated example SQL, ``-- question:`` / ``-- usage:``
headers, ``{catalog}.{schema}`` placeholders). Before an update the live space is saved to ``--backup-dir`` and any
part of it this definition does not manage is carried over. The script qualifies table
names, assigns stable ids and sorts every array as the Genie API requires, drops column configs for columns
that do not exist in the live tables, then updates the space matched by ``--space-id`` (or by its exact title) or
creates it. Databricks SDK auth (CLI profile); no tokens are handled here.

After creating the space, link it to the dashboard with
``python src/dashboards/build_dashboard.py --genie-space-id <space_id>`` and redeploy the bundle.
"""

from __future__ import annotations

import argparse
import glob
import hashlib
import json
import os
import re
import sys
import time

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
GENIE_DIR = os.path.join(ROOT, "src", "genie")
DEFAULT_SCHEMA = "creative_intelligence_demo"
DEFAULT_WAREHOUSE = "Serverless Starter Warehouse"
RELATIONSHIPS = {"ONE_TO_MANY", "MANY_TO_ONE", "ONE_TO_ONE", "MANY_TO_MANY"}


# ---------------------------------------------------------------------------------------------
# Definition -> serialized_space (pure; no API calls)
# ---------------------------------------------------------------------------------------------
def sid(kind: str, key: str) -> str:
    """Stable 32-hex id, so re-running the script does not churn ids."""
    return hashlib.md5(f"{kind}|{key}".encode("utf-8")).hexdigest()


def _ident(part: str) -> str:
    return part if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", part) else f"`{part.replace('`', '``')}`"


def qualify(catalog: str, schema: str, table: str = "") -> str:
    fq = f"{_ident(catalog)}.{_ident(schema)}"
    return f"{fq}.{_ident(table)}" if table else fq


def _lines(text: str) -> list[str]:
    """Multi-line text as the API's array-of-strings (each line keeps its newline)."""
    lines = text.strip("\n").split("\n")
    return [ln + "\n" for ln in lines[:-1]] + [lines[-1]]


def parse_example(path: str) -> dict:
    """``-- question:`` (one or more) and ``-- usage:`` header comments, then the SQL. ``-- allow-empty: <why>`` marks
    an example whose answer may be no rows on today's data (``--check-sql`` then accepts 0 rows)."""
    questions, usage, body, allow_empty = [], [], [], None
    header = True
    with open(path, encoding="utf-8") as fh:
        for line in fh.read().splitlines():
            m = re.match(r"--\s*(question|usage|allow-empty):\s*(.*)$", line.strip()) if header else None
            if m:
                if m.group(1) == "allow-empty":
                    allow_empty = m.group(2).strip() or "yes"
                else:
                    (questions if m.group(1) == "question" else usage).append(m.group(2).strip())
                continue
            header = False
            body.append(line)
    sql = "\n".join(body).strip()
    if not questions or not sql:
        raise ValueError(f"{path}: needs at least one '-- question:' header and a SQL body")
    return {"file": os.path.basename(path), "questions": questions, "usage": " ".join(usage), "sql": sql,
            "allow_empty": allow_empty}


def load_definition(genie_dir: str = GENIE_DIR) -> dict:
    with open(os.path.join(genie_dir, "space.json"), encoding="utf-8") as fh:
        space = json.load(fh)
    with open(os.path.join(genie_dir, "instructions.md"), encoding="utf-8") as fh:
        instructions = fh.read().strip()
    examples = [parse_example(p) for p in sorted(glob.glob(os.path.join(genie_dir, "example_sql", "*.sql")))]
    return {"space": space, "instructions": instructions, "examples": examples}


def example_sql(example: dict, catalog: str, schema: str) -> str:
    return example["sql"].replace("{catalog}.{schema}", qualify(catalog, schema))


def _column_configs(columns: dict) -> list[dict]:
    out = []
    for name, cfg in columns.items():
        c = {"column_name": name}
        if cfg.get("exclude"):
            c["exclude"] = True
        if cfg.get("description"):
            c["description"] = [cfg["description"]]
        if cfg.get("synonyms"):
            c["synonyms"] = list(cfg["synonyms"])
        if cfg.get("match"):
            c["enable_format_assistance"] = True
            c["enable_entity_matching"] = True
        out.append(c)
    return sorted(out, key=lambda c: c["column_name"])


def build_serialized_space(defn: dict, catalog: str, schema: str) -> dict:
    """The ``serialized_space`` payload (version 2) as a dict."""
    space = defn["space"]
    tables = [{"identifier": qualify(catalog, schema, t["name"]).replace("`", ""),
               "column_configs": _column_configs(t.get("columns", {}))} for t in space["tables"]]
    tables = sorted(tables, key=lambda t: t["identifier"])

    joins = []
    for j in space.get("joins", []):
        rel = j["relationship"].upper()
        assert rel in RELATIONSHIPS, rel
        left, right, col = j["left"], j["right"], j["on"]
        joins.append({
            "id": sid("join", f"{left}.{col}={right}.{col}"),
            "left": {"identifier": qualify(catalog, schema, left).replace("`", ""), "alias": left},
            "right": {"identifier": qualify(catalog, schema, right).replace("`", ""), "alias": right},
            "sql": [f"`{left}`.`{col}` = `{right}`.`{col}`", f"--rt=FROM_RELATIONSHIP_TYPE_{rel}--"],
        })

    snippets = {}
    for kind, items in space.get("sql_snippets", {}).items():
        out = []
        for s in items:
            item = {"id": sid(f"snippet.{kind}", s.get("alias") or s["display_name"]),
                    "display_name": s["display_name"], "sql": [s["sql"]]}
            if kind in ("measures", "expressions"):
                item["alias"] = s["alias"]
            if s.get("synonyms") and kind in ("measures", "filters"):
                item["synonyms"] = list(s["synonyms"])
            out.append(item)
        snippets[kind] = sorted(out, key=lambda x: x["id"])

    examples = []
    for ex in defn["examples"]:
        item = {"id": sid("example", ex["file"]), "question": ex["questions"][:1],
                "sql": _lines(example_sql(ex, catalog, schema))}
        guidance = " ".join(filter(None, [ex["usage"]] + [f'Also answers: "{q}"' for q in ex["questions"][1:]]))
        if guidance:
            item["usage_guidance"] = [guidance]
        examples.append(item)

    instructions = {
        "text_instructions": [{"id": sid("text", "general"), "content": _lines(defn["instructions"])}],
        "example_question_sqls": sorted(examples, key=lambda x: x["id"]),
        "join_specs": sorted(joins, key=lambda x: x["id"]),
    }
    if snippets:
        instructions["sql_snippets"] = snippets
    functions = [{"id": sid("function", f), "identifier": qualify(catalog, schema, f).replace("`", "")}
                 for f in space.get("functions", [])]
    if functions:
        instructions["sql_functions"] = sorted(functions, key=lambda x: x["id"])
    questions = [{"id": sid("sample", q), "question": [q]} for q in space["sample_questions"]]
    data_sources = {"tables": tables}
    metric_views = [{"identifier": qualify(catalog, schema, m["name"]).replace("`", "")}
                    for m in space.get("metric_views", [])]
    if metric_views:
        data_sources["metric_views"] = sorted(metric_views, key=lambda m: m["identifier"])
    volumes = [{"path": f"/Volumes/{catalog}/{schema}/{v['name']}/"} for v in space.get("volumes", [])]
    if volumes:  # the live GET returns them as data_sources.volumes [{path}] (a volume added in the Genie UI)
        data_sources["volumes"] = sorted(volumes, key=lambda v: v["path"])
    return {
        "version": 2,
        "config": {"sample_questions": sorted(questions, key=lambda x: x["id"])},
        "data_sources": data_sources,
        "instructions": instructions,
    }


MANAGED = {("data_sources", "tables"), ("data_sources", "metric_views"), ("data_sources", "volumes"),
           ("config", "sample_questions")}


def merge_unmanaged(payload: dict, live: dict) -> list[str]:
    """Carry over what the live space has that this definition does not manage (for example a data source type
    added in the Genie UI that the script does not know yet), so one update never silently drops it."""
    kept = []
    for section in ("data_sources", "config"):
        for key, value in (live.get(section) or {}).items():
            if (section, key) not in MANAGED and key not in payload.setdefault(section, {}):
                payload[section][key] = value
                kept.append(f"{section}.{key}")
    for key, value in live.items():
        if key not in payload:
            payload[key] = value
            kept.append(key)
    return kept


def check_payload(payload: dict) -> None:
    """Static checks mirroring the API's validation rules."""
    ids = []
    for key in ("example_question_sqls", "text_instructions", "join_specs", "sql_functions"):
        arr = payload["instructions"].get(key, [])
        assert [x["id"] for x in arr] == sorted(x["id"] for x in arr), f"{key} not sorted by id"
        ids += [x["id"] for x in arr]
    for kind, arr in payload["instructions"].get("sql_snippets", {}).items():
        assert [x["id"] for x in arr] == sorted(x["id"] for x in arr), f"sql_snippets.{kind} not sorted"
        assert all(x["sql"] and x["sql"][0].strip() for x in arr), f"empty sql in sql_snippets.{kind}"
        ids += [x["id"] for x in arr]
    assert len(ids) == len(set(ids)), "instruction ids are not unique"
    assert len(payload["instructions"]["text_instructions"]) <= 1, "at most one text instruction"
    sq = payload["config"]["sample_questions"]
    assert [x["id"] for x in sq] == sorted(x["id"] for x in sq), "sample_questions not sorted"
    tables = payload["data_sources"]["tables"]
    assert [t["identifier"] for t in tables] == sorted(t["identifier"] for t in tables), "tables not sorted"
    mvs = payload["data_sources"].get("metric_views", [])
    assert [m["identifier"] for m in mvs] == sorted(m["identifier"] for m in mvs), "metric_views not sorted"
    assert len(tables) + len(mvs) <= 30, "a Genie space takes at most 30 tables and metric views"
    for t in tables:
        cols = [c["column_name"] for c in t.get("column_configs", [])]
        assert cols == sorted(cols), f"{t['identifier']}: column_configs not sorted"
    assert all(re.fullmatch(r"[0-9a-f]{32}", i) for i in ids + [x["id"] for x in sq])
    assert len(json.dumps(payload)) < 3_500_000, "serialized_space too large"


# ---------------------------------------------------------------------------------------------
# Workspace
# ---------------------------------------------------------------------------------------------
def resolve_warehouse(w, warehouse_id: str | None, name: str) -> str:
    if warehouse_id:
        return warehouse_id
    for wh in w.warehouses.list():
        if wh.name == name:
            return wh.id
    sys.exit(f"SQL warehouse {name!r} not found; pass --warehouse-id")


def function_statements(catalog: str, schema: str, path: str = os.path.join(GENIE_DIR, "functions.sql")) -> list[str]:
    """CREATE OR REPLACE FUNCTION statements of the space's own functions (statements end with ';' at a line end)."""
    if not os.path.exists(path):
        return []
    text = open(path, encoding="utf-8").read().replace("{catalog}.{schema}", qualify(catalog, schema))
    body = "\n".join(ln for ln in text.splitlines() if not ln.lstrip().startswith("--"))
    return [s.strip() for s in re.split(r";\s*$", body, flags=re.M) if s.strip()]


def ensure_functions(w, warehouse_id: str, payload: dict, catalog: str, schema: str) -> None:
    """Create the space's functions (functions.sql), then check every function the space lists exists."""
    for stmt in function_statements(catalog, schema):
        name = re.search(r"FUNCTION\s+(\S+?)\s*\(", stmt).group(1)
        state, _, err = run_sql(w, warehouse_id, stmt)
        if state != "SUCCEEDED":
            sys.exit(f"could not create {name}: {err[:400]}")
        print(f"  function {name}: created or replaced")
    missing = []
    for f in payload["instructions"].get("sql_functions", []):
        try:
            w.functions.get(f["identifier"])
        except Exception as e:  # NotFound / PermissionDenied
            missing.append(f"{f['identifier']} ({type(e).__name__})")
    if missing:
        sys.exit("functions not found - check src/genie/functions.sql:\n  " + "\n  ".join(missing))


def live_columns(w, payload: dict) -> dict[str, set[str]]:
    """identifier -> column names; exits if a table or metric view is missing (create them first)."""
    out, missing = {}, []
    for t in payload["data_sources"]["tables"] + payload["data_sources"].get("metric_views", []):
        try:
            info = w.tables.get(t["identifier"])
            out[t["identifier"]] = {c.name for c in (info.columns or [])}
        except Exception as e:  # NotFound / PermissionDenied
            missing.append(f"{t['identifier']} ({type(e).__name__})")
    if missing:
        sys.exit("Tables not found or not readable - run the pipeline first:\n  " + "\n  ".join(missing))
    return out


def prune_column_configs(payload: dict, columns: dict[str, set[str]]) -> list[str]:
    dropped = []
    for t in payload["data_sources"]["tables"]:
        have = columns.get(t["identifier"], set())
        keep = [c for c in t.get("column_configs", []) if c["column_name"] in have]
        dropped += [f"{t['identifier']}.{c['column_name']}" for c in t.get("column_configs", []) if c not in keep]
        t["column_configs"] = keep
        if not keep:
            t.pop("column_configs")
    return dropped


def run_sql(w, warehouse_id: str, statement: str) -> tuple[str, int, str]:
    """-> (state, rows, error). Read-only checks; small row limit."""
    from databricks.sdk.service.sql import StatementState

    r = w.statement_execution.execute_statement(warehouse_id=warehouse_id, statement=statement,
                                                wait_timeout="50s", row_limit=10)
    while r.status.state in (StatementState.PENDING, StatementState.RUNNING):
        time.sleep(2)
        r = w.statement_execution.get_statement(r.statement_id)
    state = r.status.state.value
    err = r.status.error.message if r.status.error else ""
    rows = (r.manifest.total_row_count or 0) if r.manifest else 0
    return state, rows, err


def check_sql(w, warehouse_id: str, defn: dict, payload: dict, catalog: str, schema: str) -> bool:
    """Run every example SQL, SQL snippet and join spec against the live tables."""
    fq = qualify(catalog, schema)
    checks = [(f"example {ex['file']}", example_sql(ex, catalog, schema)) for ex in defn["examples"]]
    may_be_empty = {f"example {ex['file']}" for ex in defn["examples"] if ex.get("allow_empty")}
    for kind, items in payload["instructions"].get("sql_snippets", {}).items():
        for s in items:
            table = re.search(r"\b([a-z_]+)\.[a-z_]+", s["sql"][0]).group(1)  # snippets are table-qualified
            stmt = (f"SELECT {s['sql'][0]} AS v FROM {fq}.{table}" if kind != "filters"
                    else f"SELECT count(*) AS n FROM {fq}.{table} WHERE {s['sql'][0]}")
            checks.append((f"snippet {kind}:{s['display_name']}", stmt))
    for j in payload["instructions"]["join_specs"]:
        stmt = (f"SELECT count(*) AS n FROM {fq}.{j['left']['alias']} JOIN {fq}.{j['right']['alias']} "
                f"ON {j['sql'][0]}")
        checks.append((f"join {j['left']['alias']} -> {j['right']['alias']}", stmt))
    ok = True
    for label, stmt in checks:
        state, rows, err = run_sql(w, warehouse_id, stmt)
        good = state == "SUCCEEDED" and (rows > 0 or label.startswith("snippet") or label in may_be_empty)
        ok &= good
        print(f"  {'OK ' if good else 'BAD'} {label}: {state}, {rows} rows {err[:300]}")
    return ok


def find_space(w, title: str) -> str | None:
    """The space titled exactly ``title`` (the bundle's setup job passes a deployment-specific title, so no other
    space is ever matched)."""
    matches, token = [], None
    while True:
        resp = w.genie.list_spaces(page_size=100, page_token=token)
        matches += [s.space_id for s in (resp.spaces or []) if s.title == title]
        token = resp.next_page_token
        if not token:
            break
    if len(matches) > 1:
        sys.exit(f"{len(matches)} spaces are titled {title!r} ({', '.join(matches)}); pass --space-id")
    return matches[0] if matches else None



def _uc_name(value: str) -> str:
    """argparse type: a plain catalog / schema name (it is interpolated into SQL as a quoted identifier)."""
    import argparse as _ap
    import re as _re
    if not _re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_-]{0,254}", (value or "").strip()):
        raise _ap.ArgumentTypeError(f"not a plain Unity Catalog name (letters, digits, _ or -): {value!r}")
    return value.strip()

def main() -> None:
    ap = argparse.ArgumentParser(description="Create or update the Creative Intelligence Genie space")
    ap.add_argument("--profile", help="Databricks CLI profile")
    ap.add_argument("--catalog", required=True, type=_uc_name)
    ap.add_argument("--schema", default=DEFAULT_SCHEMA, type=_uc_name)
    ap.add_argument("--warehouse-id", help="SQL warehouse id (default: look up --warehouse by name)")
    ap.add_argument("--warehouse", default=DEFAULT_WAREHOUSE, help="SQL warehouse name")
    ap.add_argument("--title", help="space title (default: space.json title); used to find an existing space")
    ap.add_argument("--space-id", help="update this space instead of matching by title")
    ap.add_argument("--parent-path", help="workspace folder (default: /Workspace/Users/<me>/creative-intelligence-demo)")
    ap.add_argument("--check-sql", action="store_true", help="run example SQL, snippets and joins first; stop on failure")
    ap.add_argument("--dry-run", action="store_true", help="print the serialized space and exit (no API calls)")
    ap.add_argument("--backup-dir", default=os.path.join(os.path.expanduser("~"), ".cache", "creative-intel-genie"),
                    help="where the live space is saved before an update")
    args = ap.parse_args()

    defn = load_definition()
    title = args.title or defn["space"]["title"]
    description = defn["space"]["description"]
    payload = build_serialized_space(defn, args.catalog, args.schema)
    check_payload(payload)
    if args.dry_run:
        print(json.dumps({"title": title, "description": description, "serialized_space": payload}, indent=2))
        return

    from databricks.sdk import WorkspaceClient

    w = WorkspaceClient(profile=args.profile) if args.profile else WorkspaceClient()
    warehouse_id = resolve_warehouse(w, args.warehouse_id, args.warehouse)
    dropped = prune_column_configs(payload, live_columns(w, payload))
    if dropped:
        print(f"column configs skipped (column not in table): {', '.join(dropped)}")
    ensure_functions(w, warehouse_id, payload, args.catalog, args.schema)
    if args.check_sql:
        print("checking curated SQL against the live tables ...")
        if not check_sql(w, warehouse_id, defn, payload, args.catalog, args.schema):
            sys.exit("SQL checks failed; space not created / updated")

    space_id = args.space_id or find_space(w, title)
    if space_id:
        # back up the live space, and keep anything it has that this definition does not manage
        live = w.api_client.do("GET", f"/api/2.0/genie/spaces/{space_id}", query={"include_serialized_space": "true"})
        backup = os.path.join(args.backup_dir, f"genie_space_{space_id}_{time.strftime('%Y%m%d-%H%M%S')}.json")
        os.makedirs(args.backup_dir, exist_ok=True)
        with open(backup, "w", encoding="utf-8") as fh:
            json.dump(live, fh, indent=1)
        print(f"live space backed up to {backup}")
        kept = merge_unmanaged(payload, json.loads(live.get("serialized_space") or "{}"))
        if kept:
            print(f"kept from the live space (not managed here): {', '.join(kept)}")
    serialized = json.dumps(payload)
    if space_id:
        w.genie.update_space(space_id, serialized_space=serialized, title=title, description=description,
                             warehouse_id=warehouse_id)
        action = "updated"
    else:
        parent = args.parent_path or f"/Workspace/Users/{w.current_user.me().user_name}/creative-intelligence-demo"
        w.workspace.mkdirs(parent)
        space_id = w.genie.create_space(warehouse_id, serialized, title=title, description=description,
                                        parent_path=parent).space_id
        action = "created"
    host = w.config.host.rstrip("/")
    n = payload["instructions"]
    print(json.dumps({
        "action": action, "space_id": space_id, "title": title, "url": f"{host}/genie/rooms/{space_id}",
        "warehouse_id": warehouse_id, "tables": len(payload["data_sources"]["tables"]),
        "metric_views": len(payload["data_sources"].get("metric_views", [])),
        "volumes": [v["path"] for v in payload["data_sources"].get("volumes", [])],
        "sql_functions": len(n.get("sql_functions", [])),
        "sample_questions": len(payload["config"]["sample_questions"]),
        "example_sqls": len(n["example_question_sqls"]), "join_specs": len(n["join_specs"]),
        "sql_snippets": {k: len(v) for k, v in n.get("sql_snippets", {}).items()},
    }, indent=2))
    print(f"Link it to the dashboard: python src/dashboards/build_dashboard.py --genie-space-id {space_id}")


if __name__ == "__main__":
    main()

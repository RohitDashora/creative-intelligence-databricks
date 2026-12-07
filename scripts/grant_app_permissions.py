"""Unity Catalog setup for the Creative Intelligence app's service principal (idempotent; demo schema only).

    .venv/bin/python scripts/grant_app_permissions.py --profile <profile> --catalog <catalog> \\
        --app-name creative-intel-<you>             # after `databricks bundle deploy` created the app
    ... --dry-run                                    # print the SQL only
    ... --genie-run                                  # also CAN_RUN on the Genie space (if the app resource did not)
    ... --verify                                     # only check every permission the app needs (✓ / ✗)

What the bundle already grants through app resources (resources/creative_intel.app.yml): CAN_USE on the
SQL warehouse, EXECUTE on the model service, CAN_QUERY on the audience-fit endpoint, CAN_RUN on the Genie space,
EXECUTE on two of the Genie space's UC functions, READ VOLUME on `creatives`, READ + WRITE VOLUME on `uploads`.

What this script adds (it cannot be an app resource on the first deploy because the table may not exist yet):

* creates ``app_fingerprints`` (``taxonomy.FINGERPRINT_DDL`` + ``run_id``, ``uploaded_by``) if missing, owned
  by you, and grants the app's service principal SELECT + MODIFY on it so live runs can append rows;
* explicit CAN_USE on the SQL warehouse (the app resource only adds it when the deployer manages the warehouse);
* EXECUTE, CREATE FUNCTION and MANAGE on the demo schema, so live runs can read the prompt version ``@production``
  from the MLflow Prompt Registry (prompts have no read-only privilege yet; MANAGE is broad, see the comment in
  ``statements``); without them the app falls back to the code's fp-v1 and says so;
* the Genie space's data, because every Ask panel goes to Genie and Genie runs its SQL as the *calling* identity
  (the app): EXECUTE on the space's UC functions, SELECT on its tables and metric views (``src/genie/space.json``)
  and on the tables the functions read;
* with ``--genie-run``: also CAN_RUN on the Genie space (looked up by its ``space.json`` title), in case the app
  resource did not grant it.

Runs SQL on the warehouse with your CLI profile; no tokens are handled here.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

from creative_intel import taxonomy  # noqa: E402

APP_TABLE = "app_fingerprints"
GENIE_SPACE_JSON = os.path.join(ROOT, "src", "genie", "space.json")
GENIE_FUNCTIONS_SQL = os.path.join(ROOT, "src", "genie", "functions.sql")


def _space() -> dict:
    with open(GENIE_SPACE_JSON, encoding="utf-8") as fh:
        return json.load(fh)


def space_functions() -> list[str]:
    """UC functions the Genie space calls (``functions`` in src/genie/space.json)."""
    return sorted(set(_space().get("functions", [])))


def space_tables() -> list[str]:
    """Tables and metric views of the Genie space plus the tables its UC functions read (from the repo
    definitions). SELECT on a metric view is a table grant in Unity Catalog."""
    space = _space()
    tables = {t if isinstance(t, str) else t.get("name") for t in space["tables"]}
    tables |= {m["name"] for m in space.get("metric_views", [])}
    if os.path.exists(GENIE_FUNCTIONS_SQL):
        with open(GENIE_FUNCTIONS_SQL, encoding="utf-8") as fh:
            tables |= set(re.findall(r"\{catalog\}\.\{schema\}\.([a-z_]+)", fh.read()))
    return sorted(t for t in tables if t and t not in space_functions())


def ident(part: str) -> str:
    return f"`{part.replace('`', '``')}`"


def statements(catalog: str, schema: str, principal: str) -> list[str]:
    fq = f"{ident(catalog)}.{ident(schema)}"
    sp = ident(principal)
    out = [
        f"CREATE TABLE IF NOT EXISTS {fq}.{APP_TABLE} ({taxonomy.FINGERPRINT_DDL}, run_id STRING, uploaded_by STRING) "
        "COMMENT 'Creative Fingerprint rows of live runs in the Creative Intelligence app (one row per run x feature)'",
        f"GRANT USE CATALOG ON CATALOG {ident(catalog)} TO {sp}",
        f"GRANT USE SCHEMA ON SCHEMA {fq} TO {sp}",
        f"GRANT SELECT, MODIFY ON TABLE {fq}.{APP_TABLE} TO {sp}",
        # read access to every table and metric view in the demo schema (the User pages, the library, the Genie space
        # and its functions' tables). One schema-level grant instead of one app resource per table: an app
        # may declare at most 20 resources, and MANAGE below already lets the app identity grant itself access.
        f"GRANT SELECT ON SCHEMA {fq} TO {sp}",
        # read-only, for the "Open in Databricks" link to the labeling session (notebook 06 writes this table)
        f"GRANT SELECT ON TABLE {fq}.`labeling_session_items` TO {sp}",
        # live runs load the prompt version @production from the MLflow Prompt Registry. Prompts are schema-level objects
        # with no read-only privilege yet (Beta): reading as a service principal needs EXECUTE, CREATE FUNCTION and
        # MANAGE on the schema (tested: EXECUTE alone -> "denied to create prompt", + CREATE FUNCTION -> "denied to
        # update prompt"). MANAGE also lets the app identity manage grants in the demo schema: a deliberate, documented
        # trade-off for the demo. A production setup would put prompts in a schema of their own.
        f"GRANT EXECUTE, CREATE FUNCTION, MANAGE ON SCHEMA {fq} TO {sp}",
    ]
    # every Ask panel (Overview, Analyze) goes to the Genie space, which runs as the app identity, so the app needs the
    # space's data: SELECT on its tables and metric views, EXECUTE on its functions
    out += [f"GRANT EXECUTE ON FUNCTION {fq}.{ident(fn)} TO {sp}" for fn in space_functions()]
    out += [f"GRANT SELECT ON TABLE {fq}.{ident(t)} TO {sp}" for t in space_tables()]
    return out


def run_sql(w, warehouse_id: str, sql: str) -> None:
    r = w.statement_execution.execute_statement(statement=sql, warehouse_id=warehouse_id, wait_timeout="50s")
    state = r.status.state.value if r.status and r.status.state else "?"
    while state in ("PENDING", "RUNNING"):
        r = w.statement_execution.get_statement(r.statement_id)
        state = r.status.state.value
    if state != "SUCCEEDED":
        msg = r.status.error.message if r.status and r.status.error else state
        raise RuntimeError(f"{msg}\n  in: {sql}")


def add_filled_by(w, warehouse_id: str, catalog: str, schema: str) -> None:
    """``app_fingerprints`` tables created before hybrid frames mode get the ``filled_by`` column (Delta has no
    ADD COLUMN IF NOT EXISTS, so check first)."""
    t = w.tables.get(f"{catalog}.{schema}.{APP_TABLE}")
    if taxonomy.FILLED_BY_COLUMN not in {c.name for c in (t.columns or [])}:
        sql = (f"ALTER TABLE {ident(catalog)}.{ident(schema)}.{APP_TABLE} "
               f"ADD COLUMNS ({taxonomy.FILLED_BY_COLUMN} STRING)")
        print("  " + sql)
        run_sql(w, warehouse_id, sql)


def resolve_warehouse(w, warehouse_id: str | None, name: str) -> str:
    if warehouse_id:
        return warehouse_id
    for wh in w.warehouses.list():
        if wh.name == name:
            return wh.id
    raise SystemExit(f"no SQL warehouse named {name!r}; pass --warehouse-id")



def _uc_name(value: str) -> str:
    """argparse type: a plain catalog / schema name (it is interpolated into SQL as a quoted identifier)."""
    import argparse as _ap
    import re as _re
    if not _re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_-]{0,254}", (value or "").strip()):
        raise _ap.ArgumentTypeError(f"not a plain Unity Catalog name (letters, digits, _ or -): {value!r}")
    return value.strip()

def main() -> None:
    ap = argparse.ArgumentParser(description="UC grants for the Creative Intelligence app's service principal")
    ap.add_argument("--profile", help="Databricks CLI profile")
    ap.add_argument("--catalog", required=True, type=_uc_name)
    ap.add_argument("--schema", default="creative_intelligence_demo", type=_uc_name)
    ap.add_argument("--app-name", help="Databricks App name (its service principal receives the grants)")
    ap.add_argument("--principal", help="service principal application id (instead of --app-name)")
    ap.add_argument("--warehouse-id")
    ap.add_argument("--warehouse", default="Serverless Starter Warehouse")
    ap.add_argument("--genie-run", action="store_true", help="also CAN_RUN on the Genie space for the app identity")
    ap.add_argument("--genie-space-id", help="the Genie space (default: look up the title in src/genie/space.json)")
    ap.add_argument("--endpoint", action="append", help="serving endpoint to grant CAN_QUERY on (repeatable)")
    ap.add_argument("--job-id", action="append", help="grant CAN_VIEW on exactly these jobs (repeatable; the setup job\n"
                    "passes the bundle's own job ids). Without it, jobs are matched by title.")
    ap.add_argument("--experiment-prefix", help="grant CAN_READ on exactly <prefix>-fingerprint-eval / -human-loop / "
                    "-audience-fit (the bundle's experiments). Without it, experiments are matched by name suffix.")
    ap.add_argument("--dashboard-id", help="grant CAN_READ on exactly this dashboard (default: match by title)")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--verify", action="store_true", help="check the app identity's effective permissions and exit")
    args = ap.parse_args()
    if not (args.app_name or args.principal):
        ap.error("pass --app-name or --principal")
    for part in (args.catalog, args.schema):
        if not re.fullmatch(r"[\w-]+", part):
            ap.error(f"unexpected identifier {part!r}")

    from databricks.sdk import WorkspaceClient

    w = WorkspaceClient(profile=args.profile) if args.profile else WorkspaceClient()
    principal = args.principal
    if not principal:
        app = w.apps.get(args.app_name)
        principal = app.service_principal_client_id
        print(f"app {app.name}: service principal {app.service_principal_name} ({principal})")
    if args.verify:
        ok = verify(w, args.app_name, principal, args.catalog, args.schema)
        raise SystemExit(0 if ok else 1)
    stmts = statements(args.catalog, args.schema, principal)
    if args.dry_run:
        print(";\n".join(stmts) + ";")
        return
    warehouse_id = resolve_warehouse(w, args.warehouse_id, args.warehouse)
    for sql in stmts:
        print("  " + sql.split(" COMMENT ")[0][:160])
        try:
            run_sql(w, warehouse_id, sql)
        except RuntimeError as e:
            # a per-table grant on a table another job creates later (labeling_session_items before a labeling
            # session exists): the schema-level SELECT above already covers it once it exists
            if " ON TABLE " in sql and ("TABLE_OR_VIEW_NOT_FOUND" in str(e) or "does not exist" in str(e)):
                print(f"    (skipped: {str(e).splitlines()[0][:120]})")
                continue
            raise
    add_filled_by(w, warehouse_id, args.catalog, args.schema)
    print(f"done: {len(stmts)} statements for {principal}")
    grant_warehouse(w, principal, warehouse_id)
    grant_dashboard(w, principal, args.dashboard_id)
    grant_links(w, principal, [j for j in (args.job_id or []) if j], args.experiment_prefix)
    grant_endpoints(w, principal, [e for e in (args.endpoint or []) if e])
    if args.genie_run:
        grant_genie(w, principal, args.genie_space_id)


def grant_endpoints(w, principal: str, names: list[str]) -> None:
    """CAN_QUERY on serving endpoints created at runtime (the audience-fit endpoint):
    they cannot be app resources, because the app is deployed before the setup job creates them."""
    from databricks.sdk.service.serving import ServingEndpointAccessControlRequest, ServingEndpointPermissionLevel

    for name in names:
        try:
            ep = w.serving_endpoints.get(name)
            w.serving_endpoints.update_permissions(ep.id, access_control_list=[ServingEndpointAccessControlRequest(
                service_principal_name=principal, permission_level=ServingEndpointPermissionLevel.CAN_QUERY)])
            print(f"  CAN_QUERY on serving endpoint {name} -> {principal}")
        except Exception as e:  # noqa: BLE001 - an endpoint that does not exist yet: the app says it is unavailable
            print(f"  (skipped CAN_QUERY on {name}: {str(e)[:160]})")


def grant_warehouse(w, principal: str, warehouse_id: str) -> None:
    """Explicit CAN_USE on the warehouse (the app resource grants it on deploy only when the deployer can manage
    the warehouse; otherwise the service principal relies on the workspace ``users`` group)."""
    from databricks.sdk.service.iam import AccessControlRequest, PermissionLevel

    try:
        w.permissions.update("warehouses", warehouse_id, access_control_list=[
            AccessControlRequest(service_principal_name=principal, permission_level=PermissionLevel.CAN_USE)])
        print(f"  CAN_USE on SQL warehouse {warehouse_id} -> {principal}")
    except Exception as e:  # noqa: BLE001 - not a warehouse manager: the users-group grant still applies
        print(f"  (skipped explicit CAN_USE on warehouse {warehouse_id}: {e})")


DASHBOARD_TITLE = "Creative Intelligence - fingerprint, evaluation and audience insights"  # creative_intel.dashboard.yml


def grant_dashboard(w, principal: str, dashboard_id: str | None = None) -> None:
    """CAN_READ on the bundle's AI/BI dashboard, so the app can find it by name for its "Open in Databricks" link
    (the person who clicks the link still needs their own access). With ``dashboard_id`` only that dashboard."""
    from databricks.sdk.service.iam import AccessControlRequest, PermissionLevel

    try:
        if dashboard_id:
            match = [w.lakeview.get(dashboard_id)]
        else:
            match = [d for d in w.lakeview.list(page_size=100) if (d.display_name or "").endswith(DASHBOARD_TITLE)]
        if not match:
            print(f"  (no dashboard titled {DASHBOARD_TITLE!r}: deploy the bundle first; link stays hidden)")
            return
        for d in match:
            w.permissions.update("dashboards", d.dashboard_id, access_control_list=[
                AccessControlRequest(service_principal_name=principal, permission_level=PermissionLevel.CAN_READ)])
            print(f"  CAN_READ on dashboard {d.dashboard_id} -> {principal}")
    except Exception as e:  # noqa: BLE001 - optional: only the link depends on it
        print(f"  (skipped dashboard CAN_READ: {e})")


JOB_TITLES = ("Creative Intelligence - multimodal fingerprint pipeline", "Creative Intelligence - refresh with human labels",
              "Creative Intelligence - prompt iteration vs human labels", "Creative Intelligence - audience-fit training",
              "Creative Intelligence - audience-fit deployment")
# the evaluation experiment, the human-loop experiment (its Prompts tab is where @production is moved), audience fit
EXPERIMENT_SUFFIXES = ("/creative-intelligence-fingerprint-eval", "/creative-intelligence-human-loop",
                       "/creative-intelligence-audience-fit")


def grant_links(w, principal: str, job_ids: list[str] | None = None, experiment_prefix: str | None = None) -> None:
    """Read-only access so the app can find the jobs and the evaluation experiment for its "Open in Databricks"
    links: CAN_VIEW on the bundle's jobs (dev mode prefixes their names), CAN_READ on the MLflow experiments.
    With ``job_ids`` / ``experiment_prefix`` (the setup job passes both) only this deployment's objects are touched,
    never another deployment's jobs or experiments with the same names."""
    import itertools

    from databricks.sdk.service.iam import AccessControlRequest, PermissionLevel

    try:
        jobs = ([w.jobs.get(int(j)) for j in job_ids] if job_ids
                else [j for j in itertools.islice(w.jobs.list(limit=100), 500)
                      if ((j.settings.name if j.settings else "") or "").endswith(JOB_TITLES)])
        for job in jobs:
            name = (job.settings.name if job.settings else "") or ""
            w.permissions.update("jobs", str(job.job_id), access_control_list=[
                AccessControlRequest(service_principal_name=principal, permission_level=PermissionLevel.CAN_VIEW)])
            print(f"  CAN_VIEW on job {job.job_id} ({name}) -> {principal}")
    except Exception as e:  # noqa: BLE001 - optional: only the links depend on it
        print(f"  (skipped job CAN_VIEW: {e})")
    try:
        if experiment_prefix:
            p = experiment_prefix.rstrip("-/")
            wanted = {f"{p}-{s}" for s in ("fingerprint-eval", "human-loop", "audience-fit")}
            exps = []
            for path in sorted(wanted):
                try:
                    exps.append(w.experiments.get_by_name(path).experiment)
                except Exception:  # noqa: BLE001 - not created yet
                    pass
        else:
            exps = [e for e in itertools.islice(w.experiments.list_experiments(max_results=100), 500)
                    if (e.name or "").endswith(EXPERIMENT_SUFFIXES)]
        for exp in (e for e in exps if e is not None):
            w.permissions.update("experiments", exp.experiment_id, access_control_list=[
                AccessControlRequest(service_principal_name=principal, permission_level=PermissionLevel.CAN_READ)])
            print(f"  CAN_READ on experiment {exp.experiment_id} ({exp.name}) -> {principal}")
    except Exception as e:  # noqa: BLE001
        print(f"  (skipped experiment CAN_READ: {e})")


def grant_genie(w, principal: str, space_id: str | None) -> None:
    """CAN_RUN on the Genie space for the service principal (workspace permission, not UC)."""
    from databricks.sdk.service.iam import AccessControlRequest, PermissionLevel

    if not space_id:
        title = _space()["title"]
        spaces = w.genie.list_spaces().spaces or []
        match = [s for s in spaces if s.title == title]
        if not match:
            raise SystemExit(f"no Genie space titled {title!r}; pass --genie-space-id")
        space_id = match[0].space_id
    w.permissions.update("genie", space_id, access_control_list=[
        AccessControlRequest(service_principal_name=principal, permission_level=PermissionLevel.CAN_RUN)])
    print(f"  CAN_RUN on Genie space {space_id} -> {principal}")


# ---------------------------------------------------------------------------------------------
# Verification: every permission the app needs, from its declared resources plus this script's grants
# ---------------------------------------------------------------------------------------------
def _uc_effective(w, kind: str, full_name: str, principal: str) -> set[str]:
    res = w.api_client.do("GET", f"/api/2.1/unity-catalog/effective-permissions/{kind}/{full_name}",
                          query={"principal": principal})
    return {p["privilege"] for a in res.get("privilege_assignments", []) for p in a.get("privileges", [])}


_GROUPS: dict[str, set[str]] = {}


def _sp_groups(w, principal: str) -> set[str]:
    """Workspace groups of the service principal (``users`` always: every identity is a member)."""
    if principal not in _GROUPS:
        groups = {"users"}
        for sp in w.service_principals.list(filter=f'applicationId eq "{principal}"', attributes="groups"):
            groups |= {g.display for g in sp.groups or [] if g.display}
        _GROUPS[principal] = groups
    return _GROUPS[principal]


def _acl_levels(w, object_type: str, object_id: str, principal: str) -> set[str]:
    """Permission levels on a workspace object, direct or through one of the principal's groups."""
    res = w.permissions.get(object_type, object_id)
    out, groups = set(), _sp_groups(w, principal)
    for e in res.access_control_list or []:
        if e.service_principal_name == principal:
            out |= {p.permission_level.value for p in e.all_permissions or []}
        elif e.group_name and e.group_name in groups:
            out |= {f"{p.permission_level.value} (via group {e.group_name})" for p in e.all_permissions or []}
    return out


def requirements(w, app_name: str | None, catalog: str, schema: str) -> list[tuple]:
    """(label, kind, target, required privileges) for everything the app touches."""
    fq = f"{catalog}.{schema}"
    reqs = [("catalog", "uc:catalog", catalog, {"USE_CATALOG"}), ("schema", "uc:schema", fq, {"USE_SCHEMA"}),
            ("schema EXECUTE + CREATE FUNCTION + MANAGE (read the prompt versions, fingerprint_prompt@production)",
             "uc:schema", fq, {"EXECUTE", "CREATE_FUNCTION", "MANAGE"}),
            (f"table {APP_TABLE} (insert live runs)", "uc:table", f"{fq}.{APP_TABLE}", {"MODIFY"})]
    if app_name:
        for r in w.apps.get(app_name).resources or []:
            if r.sql_warehouse:
                reqs.append((f"SQL warehouse ({r.name})", "acl:warehouses", r.sql_warehouse.id, {"CAN_USE"}))
            elif r.serving_endpoint:
                ep = w.serving_endpoints.get(r.serving_endpoint.name)
                reqs.append((f"serving endpoint {ep.name} ({r.name})", "acl:serving-endpoints", ep.id, {"CAN_QUERY"}))
            elif r.genie_space:
                reqs.append((f"Genie space ({r.name})", "acl:genie", r.genie_space.space_id, {"CAN_RUN"}))
            elif r.uc_securable:
                u = r.uc_securable
                kind = {"VOLUME": "volume", "TABLE": "table", "FUNCTION": "function",
                        "MODEL_SERVICE": "model_service"}[u.securable_type.value]
                need = {"WRITE_VOLUME": {"READ_VOLUME", "WRITE_VOLUME"}}.get(u.permission.value, {u.permission.value})
                reqs.append((f"{kind} {u.securable_full_name} ({r.name})", f"uc:{kind}", u.securable_full_name, need))
    declared = {t for _, _, t, _ in reqs}
    for t in space_tables():
        if f"{fq}.{t}" not in declared:
            reqs.append((f"table {t} (Genie space)", "uc:table", f"{fq}.{t}", {"SELECT"}))
    for fn in space_functions():
        if f"{fq}.{fn}" not in declared:
            reqs.append((f"function {fn} (Genie space)", "uc:function", f"{fq}.{fn}", {"EXECUTE"}))
    return reqs


def verify(w, app_name: str | None, principal: str, catalog: str, schema: str) -> bool:
    print(f"effective permissions of {principal}:")
    all_ok = True
    for label, kind, target, need in requirements(w, app_name, catalog, schema):
        try:
            source, what = kind.split(":", 1)
            have = _uc_effective(w, what, target, principal) if source == "uc" else _acl_levels(w, what, target, principal)
            levels = {h.split(" (via")[0] for h in have}
            if source == "acl" and levels & {"CAN_MANAGE", "IS_OWNER"}:
                levels |= {"CAN_USE", "CAN_QUERY", "CAN_RUN", "CAN_VIEW"}
            if "CAN_EDIT" in levels:
                levels |= {"CAN_RUN"}
            ok = need <= levels
            via = sorted(h for h in have if "(via" in h and h.split(" (via")[0] in need)
            direct = need <= {h for h in have if "(via" not in h} or source == "uc"
            detail = ", ".join(sorted(need)) + ("" if direct or not via else f" — {'; '.join(via)}") + (
                "" if ok else f" (has: {', '.join(sorted(have)) or 'nothing'})")
        except Exception as e:  # noqa: BLE001 - report and continue
            ok, detail = False, f"check failed: {type(e).__name__}: {e}"[:200]
        all_ok &= ok
        print(f"  {'✓' if ok else '✗'} {label}: {detail}")
    print("all required permissions present" if all_ok else "MISSING permissions: see ✗ above")
    return all_ok


if __name__ == "__main__":
    main()

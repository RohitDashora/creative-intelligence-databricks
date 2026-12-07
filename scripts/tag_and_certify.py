"""Tag every Creative Intelligence demo asset and certify the curated ones (idempotent; your CLI profile).

    .venv/bin/python scripts/tag_and_certify.py --profile <profile> --catalog <catalog> --dry-run
    .venv/bin/python scripts/tag_and_certify.py --profile <profile> --catalog <catalog>
    .venv/bin/python scripts/tag_and_certify.py --profile <profile> --catalog <catalog> --verify

Run it again after a pipeline run or a bundle deploy: notebooks 04 / 05 rewrite table comments. Notebook 08 rebuilds
``fingerprint_eval_dataset`` and re-applies its tags from ``TABLES`` itself. ``--verify`` shows what drifted.

What gets what (one declarative map below, ``TABLES`` ... ``NOTEBOOKS``):

=====================  ============================  ===============================  ================================
Asset                  Tags                          Certification                    How
=====================  ============================  ===============================  ================================
tables, volumes,       ci_project, ci_owner,         ``system.certification_status``  Unity Catalog tag assignments
functions, schema      ci_environment, ci_layer,     = ``certified`` (curated only;   (``entity_tag_assignments``)
                       ci_data_origin                never the schema: governed
                                                     tags are inherited)
notebooks, dashboard,  same                          ``certified``                    workspace tag assignments
Genie space, app                                                                      (``workspace_entity_tag_
                                                                                      assignments``)
jobs                   same, in resources/*.job.yml  not available for jobs           the bundle (``tags:``)
MLflow experiments     same                          not available                    ``set_experiment_tag``
UC prompt              same                          not available                    ``MlflowClient.set_prompt_tag``
serving endpoint       same                          not available                    serving endpoint tags
=====================  ============================  ===============================  ================================

Keys carry the ``ci_`` prefix because generic keys (``project``, ``owner``, ``environment``, ``layer``) are governed
tags with other teams' allowed values in shared workspaces; the script refuses to write a key that is governed.
``ci_owner`` is the identity running the script (never written in the repo). Every table built on simulated
performance carries ``ci_data_origin=simulated``, and its comment must say so (fixed here if it does not).
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from dataclasses import dataclass
from typing import Iterable, Mapping, Optional

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))

PREFIX = "ci_"
PROJECT = "creative-intelligence-demo"
CERT_KEY = "system.certification_status"
CERTIFIED = "certified"
SIMULATED = "simulated"
ORIGINS = {"real_open_licensed", "model_generated", "tool_measured", "human_labeled", "dataset_reference", SIMULATED,
           "derived", "user_uploaded", "includes_simulated", "code"}
_BAD_KEY = re.compile(r"[.,\-=/:]")


@dataclass(frozen=True)
class Spec:
    layer: str
    origin: str               # one of ORIGINS, or several joined with "+"
    certify: bool
    why_not: str = ""         # when certify is False: why (printed)


# ---- Unity Catalog: tables -------------------------------------------------------------------------
REFS = "tool_measured+human_labeled+dataset_reference"
TABLES: dict[str, Spec] = {
    # ingest and the model's reading
    "creative_manifest": Spec("ingest", "real_open_licensed", True),
    "creative_catalog": Spec("ingest", "real_open_licensed+model_generated", True),  # one row per creative
    "creative_fingerprint": Spec("fingerprint", "model_generated", True),
    "fingerprint_runs": Spec("fingerprint", "model_generated", True),
    # reference labels and evaluation
    "creative_transcripts": Spec("reference", "tool_measured", True),
    "creative_reference_labels": Spec("reference", REFS, True),
    "fingerprint_eval": Spec("evaluation", "derived", True),
    "fingerprint_eval_coverage": Spec("evaluation", "derived", True),
    # features for the analysis
    "creative_feature_levels": Spec("insights", "derived", True),
    "creative_patterns": Spec("insights", "derived", True),
    "feature_bands": Spec("insights", "derived", True),
    # simulated campaign performance and everything computed from it (certified as what they are: simulated)
    "campaigns": Spec("simulation", SIMULATED, True),
    "campaign_performance": Spec("simulation", SIMULATED, True),
    "audience_segments": Spec("simulation", SIMULATED, True),
    "synthetic_truth_effects": Spec("simulation", SIMULATED, True),
    "creative_simulation_reference": Spec("simulation", "derived", True),
    "campaign_story": Spec("simulation", SIMULATED, True),
    "campaign_story_patterns": Spec("simulation", SIMULATED, True),
    "campaign_kpis": Spec("simulation", SIMULATED, True),  # metric view (src/metric_views), a UC table entity
    # the metric-view layer (src/metric_views; creative_intel/metric_views.py): metric views certified, their
    # companion base views tagged only (query the metric views instead)
    "feature_performance_metrics": Spec("insights", SIMULATED, True),
    "creative_performance_metrics": Spec("insights", SIMULATED, True),
    "audience_fit_metrics": Spec("audience_fit", SIMULATED, True),
    "fingerprint_quality_metrics": Spec("evaluation", "derived", True),
    "creative_library_metrics": Spec("ingest", "real_open_licensed+model_generated", True),
    "creative_performance_base": Spec("insights", SIMULATED, False, "companion view of a metric view: query creative_performance_metrics"),
    "feature_performance_base": Spec("insights", SIMULATED, False, "companion view of a metric view: query feature_performance_metrics"),
    "fingerprint_quality_base": Spec("evaluation", "derived", False, "companion view of a metric view: query fingerprint_quality_metrics"),
    "audience_feature_affinity": Spec("insights", SIMULATED, True),
    "feature_lift": Spec("insights", SIMULATED, True),
    "feature_importance": Spec("insights", SIMULATED, True),
    "creative_segment_recommendations": Spec("insights", SIMULATED, True),
    "audience_fit_scores": Spec("audience_fit", SIMULATED, True),  # notebook 12: model scores (@champion)
    # human loop, experiments, live app rows: tagged, not certified
    "labeling_session_items": Spec("human_loop", "derived", False, "operational mapping of labeling sessions to traces"),
    "fingerprint_experiments": Spec("prompt_iteration", "model_generated", False, "candidate prompt versions, not production"),
    "fingerprint_experiment_runs": Spec("prompt_iteration", "model_generated", False, "candidate prompt versions, not production"),
    "prompt_iteration_results": Spec("prompt_iteration", "derived", False, "experiment results; small-sample, in-sample"),
    "fingerprint_eval_dataset": Spec("prompt_iteration", REFS, False, "rebuilt by notebook 08 on every run"),
    "app_fingerprints": Spec("app", "model_generated", False, "live runs on files people upload: not reviewed"),
    "app_telemetery_otel_logs": Spec("app", "derived", False, "Databricks Apps telemetry (OpenTelemetry), platform-managed"),
    "app_telemetery_otel_spans": Spec("app", "derived", False, "Databricks Apps telemetry (OpenTelemetry), platform-managed"),
    "app_telemetery_otel_metrics": Spec("app", "derived", False, "Databricks Apps telemetry (OpenTelemetry), platform-managed"),
    "app_telemetery_otel_annotations": Spec("app", "derived", False, "Databricks Apps telemetry (OpenTelemetry), platform-managed"),
}
VOLUMES: dict[str, Spec] = {
    "creatives": Spec("ingest", "real_open_licensed", True),
    "uploads": Spec("app", "user_uploaded", False, "files people upload in the app: not reviewed"),
}
FUNCTIONS: dict[str, Spec] = {
    "top_features_for_segment": Spec("genie", "includes_simulated", True),
    "segments_for_creative": Spec("genie", "includes_simulated", True),
    "creative_profile": Spec("genie", "includes_simulated", True),  # Genie: "what is CR-0005 about"
}
SCHEMA_SPEC = Spec("schema", "includes_simulated", False, "certifying a schema would pass the badge to every table in it")

# ---- workspace objects, ML assets -------------------------------------------------------------------
NOTEBOOKS: dict[str, Spec] = {
    "00_setup": Spec("ingest", "code", True),
    "00a_download_sample_creatives": Spec("ingest", "code", True),
    "01_measure_reference": Spec("reference", "code", True),
    "02_extract_fingerprint": Spec("fingerprint", "code", True),
    "03_evaluate": Spec("evaluation", "code", True),
    "04_campaign_data": Spec("simulation", "code", True),
    "05_insights": Spec("insights", "code", True),
    "06_create_labeling_session": Spec("human_loop", "code", True),
    "07_import_human_labels": Spec("human_loop", "code", True),
    "08_prompt_iteration": Spec("prompt_iteration", "code", True),
    "09_document_tables": Spec("governance", "code", True),
    "10_creative_catalog": Spec("ingest", "code", True),
    "11_train_audience_fit": Spec("audience_fit", "code", True),
    "12_score_audience_fit": Spec("audience_fit", "code", True),
    "13_evaluate_audience_fit": Spec("audience_fit", "code", True),
    "14_approval_check": Spec("audience_fit", "code", True),
    "15_deploy_audience_fit": Spec("audience_fit", "code", True),
    "16_prompt_approval_check": Spec("prompt_iteration", "code", True),
    "17_promote_prompt": Spec("prompt_iteration", "code", True),
}
DASHBOARD_TITLE = "Creative Intelligence - fingerprint, evaluation and audience insights"  # bundle dev mode prefixes it
GENIE_TITLE = "Creative Intelligence"                                                       # src/genie/space.json
WORKSPACE_SPECS: dict[str, Spec] = {
    "dashboard": Spec("insights", "includes_simulated", True),
    "genie": Spec("genie", "includes_simulated", True),
    "app": Spec("app", "includes_simulated", True),
}
EXPERIMENTS: dict[str, Spec] = {
    "creative-intelligence-fingerprint-eval": Spec("evaluation", "derived", False, "certification is not available"),
    "creative-intelligence-human-loop": Spec("human_loop", "human_labeled+model_generated", False,
                                             "certification is not available"),
    # archived: notebook 08's runs before the merge into the human-loop experiment (runs cannot be moved)
    "creative-intelligence-prompt-iteration": Spec("prompt_iteration", "model_generated", False,
                                                   "archived; certification is not available"),
    "creative-intelligence-audience-fit": Spec("audience_fit", SIMULATED, False, "certification is not available"),
}
# What each experiment is for (shown as its description in the MLflow UI: the mlflow.note.content tag), and the job
# and notebooks that write to it (ci_job / ci_notebooks tags), so a reader can go from an experiment to its code.
EXPERIMENT_INFO: dict[str, tuple[str, str, str]] = {
    "creative-intelligence-fingerprint-eval": (
        "Creative Intelligence: the multimodal fingerprint scored per feature against measured, human and dataset "
        "reference labels (notebook 03, one run per pipeline run). Notebook 02 also points here for its Prompt "
        "Registry loads.", "creative_intel_pipeline", "02_extract_fingerprint,03_evaluate"),
    "creative-intelligence-human-loop": (
        "Creative Intelligence: the human loop in one experiment. The MLflow labeling session (Review App) where people "
        "label the judgement features of a sample of creatives (notebook 06; notebook 07 imports the labels as "
        "source=human references), and the prompt versions evaluated against those labels with mlflow.genai.evaluate "
        "(notebook 08: one run per version, traces linked to the prompt version). The Prompts tab holds "
        "fingerprint_prompt; a person moves @production there.",
        "creative_intel_refresh_labels,creative_intel_prompt_iteration",
        "06_create_labeling_session,07_import_human_labels,08_prompt_iteration,16_prompt_approval_check,17_promote_prompt"),
    "creative-intelligence-prompt-iteration": (
        "ARCHIVED. Notebook 08's prompt-version runs before the experiments were merged. New runs, the labeling "
        "session and the Prompts tab are in creative-intelligence-human-loop.",
        "creative_intel_prompt_iteration", "08_prompt_iteration"),
    "creative-intelligence-audience-fit": (
        "Creative Intelligence: the audience-fit XGBoost model trained on SIMULATED campaign data (creative features x "
        "audience x channel), held out by creative; the gate promotes @challenger to @champion in Unity Catalog "
        "(audience_fit_model). Each new version starts the model's deployment job (evaluation, approval_check, "
        "deploy, score); the serving endpoint creative-intel-audience-fit serves @champion.",
        "creative_intel_audience_fit,creative_intel_audience_fit_deployment",
        "11_train_audience_fit,12_score_audience_fit,13_evaluate_audience_fit,14_approval_check,15_deploy_audience_fit"),
}
AUDIENCE_FIT_MODEL = "audience_fit_model"            # Unity Catalog registered model (notebook 11)
AUDIENCE_FIT_ENDPOINT = "creative-intel-audience-fit"  # Model Serving endpoint for @champion
MODEL_SPEC = Spec("audience_fit", SIMULATED, False, "certification is not available for registered models")
PROMPT_NAME = "fingerprint_prompt"
PROMPT_SPEC = Spec("prompt_iteration", "derived", False, "certification is not available for prompts")
ENDPOINT_SPEC = Spec("audience_fit", SIMULATED, False, "certification is not available for serving endpoints")
JOB_LAYERS = {"creative_intel_pipeline": "pipeline", "creative_intel_refresh_labels": "human_loop",
              "creative_intel_prompt_iteration": "prompt_iteration", "creative_intel_audience_fit": "audience_fit",
              "creative_intel_audience_fit_deployment": "audience_fit"}


# ---------------------------------------------------------------------------------------------
# Pure logic (tests/test_tag_and_certify.py)
# ---------------------------------------------------------------------------------------------
def check_key(key: str) -> str:
    if not key or key != key.strip() or len(key) > 255 or _BAD_KEY.search(key):
        raise ValueError(f"invalid tag key {key!r}: no . , - = / : or surrounding spaces, at most 255 characters")
    return key


def check_value(value: str) -> str:
    if value != value.strip() or len(value) > 255:
        raise ValueError(f"invalid tag value {value!r}: no surrounding spaces, at most 255 characters")
    return value


def tags_for(spec: Spec, owner: str, environment: str = "demo", prefix: str = PREFIX) -> dict[str, str]:
    """The tags of one asset (certification is separate: ``spec.certify``)."""
    for part in spec.origin.split("+"):
        if part not in ORIGINS:
            raise ValueError(f"unknown data origin {part!r}")
    tags = {"project": PROJECT, "owner": owner, "environment": environment, "layer": spec.layer,
            "data_origin": spec.origin}
    return {check_key(prefix + k): check_value(v) for k, v in tags.items()}


def plan_names(existing: Iterable[str], declared: Mapping[str, Spec]) -> tuple[list[str], list[str], list[str]]:
    """(to tag, unknown = in the workspace but not declared, missing = declared but not in the workspace)."""
    have = set(existing)
    return sorted(have & set(declared)), sorted(have - set(declared)), sorted(set(declared) - have)


def diff(current: Mapping[str, Optional[str]], desired: Mapping[str, str]) -> dict[str, str]:
    """The tags to write: missing or with another value. Tags this script does not own are never touched."""
    return {k: v for k, v in desired.items() if current.get(k) != v}


def governed_conflicts(keys: Iterable[str], governed: Iterable[str]) -> list[str]:
    g = set(governed)
    return sorted(k for k in keys if k in g)


def needs_simulated_comment(comment: Optional[str]) -> bool:
    return not re.search(r"simulat|synthetic", comment or "", re.I)


def simulated_comment(comment: Optional[str]) -> str:
    c = (comment or "").strip()
    return c if not needs_simulated_comment(c) else f"SIMULATED data (not real campaign results). {c}".strip()


# ---------------------------------------------------------------------------------------------
# Workspace I/O
# ---------------------------------------------------------------------------------------------
class Out:
    def __init__(self):
        self.counts: dict[str, int] = {}
        self.problems: list[str] = []

    def line(self, ok: Optional[bool], kind: str, name: str, detail: str) -> None:
        mark = {True: "✓", False: "✗", None: "·"}[ok]
        print(f"  {mark} {kind:<10} {name:<38} {detail}")
        if ok is False:
            self.problems.append(f"{kind} {name}: {detail}")
        self.counts[kind] = self.counts.get(kind, 0) + (1 if ok else 0)


def _uc_current(w, entity_type: str, name: str) -> dict[str, Optional[str]]:
    return {t.tag_key: t.tag_value for t in w.entity_tag_assignments.list(entity_type, name)}


def _uc_set(w, entity_type: str, name: str, current: Mapping, key: str, value: str) -> None:
    from databricks.sdk.service.catalog import EntityTagAssignment

    a = EntityTagAssignment(entity_name=name, tag_key=key, entity_type=entity_type, tag_value=value)
    if key in current:
        w.entity_tag_assignments.update(entity_type, name, key, a, update_mask="tag_value")
    else:
        w.entity_tag_assignments.create(a)


def _ws_current(w, entity_type: str, entity_id: str) -> dict[str, Optional[str]]:
    return {t.tag_key: t.tag_value for t in w.workspace_entity_tag_assignments.list_tag_assignments(entity_type, entity_id)}


def _ws_set(w, entity_type: str, entity_id: str, current: Mapping, key: str, value: str) -> None:
    from databricks.sdk.service.tags import TagAssignment

    a = TagAssignment(entity_type=entity_type, entity_id=entity_id, tag_key=key, tag_value=value)
    if key in current:
        w.workspace_entity_tag_assignments.update_tag_assignment(entity_type, entity_id, key, a, update_mask="tag_value")
    else:
        w.workspace_entity_tag_assignments.create_tag_assignment(a)


def apply_tagged(out: Out, kind: str, label: str, spec: Spec, desired: dict, read, write, *, can_certify: bool,
                 dry_run: bool, verify: bool) -> None:
    """Read the asset's tags, write what is missing (and the certification), report one line."""
    try:
        current = read()
    except Exception as e:  # noqa: BLE001 - report and continue
        out.line(False, kind, label, f"cannot read tags: {type(e).__name__}: {str(e)[:120]}")
        return
    want = dict(desired)
    if spec.certify and can_certify:
        want[CERT_KEY] = CERTIFIED
    todo = diff(current, want)
    cert_note = ("certified" if spec.certify and can_certify else f"not certified ({spec.why_not})" if spec.why_not
                 else "not certified")
    if current.get(CERT_KEY) == CERTIFIED and not spec.certify:
        cert_note += "; WARNING: certified outside this script"
    if verify or dry_run:
        state = "ok" if not todo else ("would set " if dry_run else "missing ") + ", ".join(sorted(todo))
        out.line(None if dry_run and todo else not todo, kind, label, f"{state} · {cert_note}")
        return
    errors = []
    for k, v in todo.items():
        try:
            write(current, k, v)
        except Exception as e:  # noqa: BLE001 - e.g. no ASSIGN on the certification tag
            errors.append(f"{k}: {type(e).__name__}: {str(e)[:120]}")
    out.line(not errors, kind, label, ("; ".join(errors) if errors else
                                       (f"set {len(todo)}" if todo else "already tagged")) + f" · {cert_note}")



def _uc_name(value: str) -> str:
    """argparse type: a plain catalog / schema name (it is interpolated into SQL as a quoted identifier)."""
    import argparse as _ap
    import re as _re
    if not _re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_-]{0,254}", (value or "").strip()):
        raise _ap.ArgumentTypeError(f"not a plain Unity Catalog name (letters, digits, _ or -): {value!r}")
    return value.strip()

def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--profile", required=True, help="Databricks CLI profile (never chosen automatically)")
    ap.add_argument("--catalog", required=True, type=_uc_name)
    ap.add_argument("--schema", default="creative_intelligence_demo", type=_uc_name)
    ap.add_argument("--target", default="dev", help="bundle target whose notebooks to tag (dev or prod)")
    ap.add_argument("--app-name", help="default: the app named creative-intel-* that you created")
    ap.add_argument("--warehouse-id", help="for the simulated-table comment check; default: Serverless Starter Warehouse")
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="print what would change, change nothing")
    mode.add_argument("--verify", action="store_true", help="check every asset (✓ / ✗), change nothing")
    a = ap.parse_args()

    os.environ["DATABRICKS_CONFIG_PROFILE"] = a.profile
    os.environ.setdefault("MLFLOW_DISABLE_AGENT_HINT", "1")
    from databricks.sdk import WorkspaceClient

    w = WorkspaceClient(profile=a.profile)
    me = w.current_user.me().user_name
    fq = f"{a.catalog}.{a.schema}"
    env = "demo"  # every target of this bundle is a demo deployment
    out = Out()
    flags = {"dry_run": a.dry_run, "verify": a.verify}
    mode_name = "dry run" if a.dry_run else "verify" if a.verify else "apply"
    print(f"{mode_name} as {me} on {fq} (environment={env})")

    # never write a governed key by accident (shared workspaces govern project / owner / environment / layer)
    sample = tags_for(Spec("x", "derived", False), me, env)
    governed = {p.tag_key for p in w.tag_policies.list_tag_policies()}
    clash = governed_conflicts(sample, governed)
    if clash:
        print(f"these keys are governed tags in this workspace: {clash}. Change PREFIX in {__file__}.")
        return 2

    # ---- Unity Catalog ----
    print("Unity Catalog")
    tables = {t.name: t for t in w.tables.list(a.catalog, a.schema)}
    todo, unknown, missing = plan_names(tables, TABLES)
    for name in todo:
        spec, full = TABLES[name], f"{fq}.{name}"
        apply_tagged(out, "table", name, spec, tags_for(spec, me, env), lambda f=full: _uc_current(w, "tables", f),
                     lambda cur, k, v, f=full: _uc_set(w, "tables", f, cur, k, v), can_certify=True, **flags)
    for name in unknown:
        out.line(False, "table", name, "not in TABLES: decide its tags in scripts/tag_and_certify.py")
    for name in missing:
        out.line(None, "table", name, "declared but not in the schema (not created yet)")
    vols = {v.name for v in w.volumes.list(a.catalog, a.schema)}
    vtodo, vunknown, _ = plan_names(vols, VOLUMES)
    for name in vtodo:
        spec, full = VOLUMES[name], f"{fq}.{name}"
        apply_tagged(out, "volume", name, spec, tags_for(spec, me, env), lambda f=full: _uc_current(w, "volumes", f),
                     lambda cur, k, v, f=full: _uc_set(w, "volumes", f, cur, k, v), can_certify=True, **flags)
    for name in vunknown:
        out.line(False, "volume", name, "not in VOLUMES")
    funcs = {f.name for f in w.functions.list(a.catalog, a.schema)}
    ftodo, funknown, _ = plan_names(funcs, FUNCTIONS)
    for name in ftodo:
        spec, full = FUNCTIONS[name], f"{fq}.{name}"
        apply_tagged(out, "function", name, spec, tags_for(spec, me, env), lambda f=full: _uc_current(w, "functions", f),
                     lambda cur, k, v, f=full: _uc_set(w, "functions", f, cur, k, v), can_certify=True, **flags)
    for name in funknown:
        out.line(False, "function", name, "not in FUNCTIONS")
    apply_tagged(out, "schema", a.schema, SCHEMA_SPEC, tags_for(SCHEMA_SPEC, me, env),
                 lambda: _uc_current(w, "schemas", fq), lambda cur, k, v: _uc_set(w, "schemas", fq, cur, k, v),
                 can_certify=False, **flags)

    # simulated tables: the comment must say so (notebooks 04 / 05 rewrite comments on every run)
    sim = [n for n in todo if TABLES[n].origin == SIMULATED]
    bad = {n: tables[n].comment for n in sim if needs_simulated_comment(tables[n].comment)}
    for n in sim:
        if n not in bad:
            out.line(True, "comment", n, "says simulated / synthetic")
    if bad:
        wh = a.warehouse_id or next((x.id for x in w.warehouses.list() if x.name == "Serverless Starter Warehouse"), None)
        for n, c in bad.items():
            new = simulated_comment(c).replace("'", "\\'")
            if a.dry_run or a.verify or not wh:
                out.line(None if a.dry_run else False, "comment", n,
                         ("would prefix " if a.dry_run else "does not say simulated; ") + "'SIMULATED data ...'")
                continue
            r = w.statement_execution.execute_statement(warehouse_id=wh, wait_timeout="30s",
                                                        statement=f"COMMENT ON TABLE `{a.catalog}`.`{a.schema}`.`{n}` IS '{new}'")
            ok = r.status.error is None
            out.line(ok, "comment", n, "prefixed 'SIMULATED data (not real campaign results).'" if ok
                     else r.status.error.message[:150])

    # ---- workspace objects ----
    print("Workspace objects")
    nb_dir = f"/Workspace/Users/{me}/.bundle/creative-intelligence-demo/{a.target}/files/src/notebooks"
    try:
        notebooks = {o.path.rsplit("/", 1)[-1]: str(o.object_id) for o in w.workspace.list(nb_dir)
                     if o.object_type and o.object_type.value == "NOTEBOOK"}
    except Exception as e:  # noqa: BLE001
        notebooks = {}
        out.line(False, "notebook", nb_dir, f"cannot list: {type(e).__name__}")
    ntodo, nunknown, nmissing = plan_names(notebooks, NOTEBOOKS)
    for name in ntodo:
        spec, oid = NOTEBOOKS[name], notebooks[name]
        apply_tagged(out, "notebook", name, spec, tags_for(spec, me, env),
                     lambda i=oid: _ws_current(w, "notebooks", i),
                     lambda cur, k, v, i=oid: _ws_set(w, "notebooks", i, cur, k, v), can_certify=True, **flags)
    for name in nunknown:
        out.line(False, "notebook", name, "not in NOTEBOOKS")
    targets = []
    dash = [d for d in w.lakeview.list() if (d.display_name or "").endswith(DASHBOARD_TITLE)]
    targets += [("dashboard", "dashboards", d.dashboard_id, d.display_name) for d in dash]
    spaces = [s for s in (w.genie.list_spaces().spaces or []) if s.title == GENIE_TITLE]
    targets += [("genie", "geniespaces", s.space_id, s.title) for s in spaces]
    apps = [x.name for x in w.apps.list() if (a.app_name and x.name == a.app_name)
            or (not a.app_name and x.name.startswith("creative-intel") and x.creator == me)]
    targets += [("app", "apps", n, n) for n in apps]
    for kind in ("dashboard", "genie", "app"):
        if not any(t[0] == kind for t in targets):
            out.line(False, kind, "-", "not found")
    for kind, etype, eid, label in targets:
        spec = WORKSPACE_SPECS[kind]
        apply_tagged(out, kind, label[:38], spec, tags_for(spec, me, env),
                     lambda t=etype, i=eid: _ws_current(w, t, i),
                     lambda cur, k, v, t=etype, i=eid: _ws_set(w, t, i, cur, k, v), can_certify=True, **flags)

    # ---- serving endpoint ----
    from databricks.sdk.service.serving import EndpointTag

    fit_spec = ENDPOINT_SPEC
    try:
        w.serving_endpoints.get(AUDIENCE_FIT_ENDPOINT)
        apply_tagged(out, "endpoint", AUDIENCE_FIT_ENDPOINT, fit_spec, tags_for(fit_spec, me, env),
                     lambda: {t.key: t.value for t in (w.serving_endpoints.get(AUDIENCE_FIT_ENDPOINT).tags or [])},
                     lambda cur, k, v: w.serving_endpoints.patch(AUDIENCE_FIT_ENDPOINT, add_tags=[EndpointTag(key=k, value=v)]),
                     can_certify=False, **flags)
    except Exception:  # noqa: BLE001 - the audience-fit job creates it on its first run
        out.line(None, "endpoint", AUDIENCE_FIT_ENDPOINT, "not created yet (run the audience-fit job)")

    # ---- MLflow: experiments and the prompt ----
    print("MLflow")
    import mlflow
    from mlflow import MlflowClient

    mlflow.set_tracking_uri("databricks")
    mlc = MlflowClient(tracking_uri="databricks", registry_uri="databricks-uc")
    for name, spec in EXPERIMENTS.items():
        exp = mlc.get_experiment_by_name(f"/Users/{me}/{name}")
        if exp is None:
            out.line(None, "experiment", name, "not created yet (its notebook has not run)")
            continue
        desc, job_key, notebooks = EXPERIMENT_INFO[name]
        want = {**tags_for(spec, me, env), f"{PREFIX}job": job_key, f"{PREFIX}notebooks": notebooks,
                "mlflow.note.content": desc}  # the description shown in the MLflow UI (not a governed ci_ key)
        apply_tagged(out, "experiment", name, spec, want,
                     lambda e=exp.experiment_id: dict(mlc.get_experiment(e).tags or {}),
                     lambda cur, k, v, e=exp.experiment_id: mlc.set_experiment_tag(e, k, v), can_certify=False, **flags)
    model = f"{fq}.{AUDIENCE_FIT_MODEL}"
    try:
        mlc.get_registered_model(model)
        apply_tagged(out, "model", AUDIENCE_FIT_MODEL, MODEL_SPEC, tags_for(MODEL_SPEC, me, env),
                     lambda: dict(mlc.get_registered_model(model).tags or {}),
                     lambda cur, k, v: mlc.set_registered_model_tag(model, k, v), can_certify=False, **flags)
    except Exception:  # noqa: BLE001 - registered by the audience-fit job's first run
        out.line(None, "model", AUDIENCE_FIT_MODEL, "not registered yet (run the audience-fit job)")
    prompt = f"{fq}.{PROMPT_NAME}"

    def prompt_read():
        p = mlc.get_prompt(prompt)
        if p is None:
            raise LookupError("not registered yet (run scripts/sync_prompts.py)")
        return dict(p.tags or {})

    apply_tagged(out, "prompt", PROMPT_NAME, PROMPT_SPEC, tags_for(PROMPT_SPEC, me, env), prompt_read,
                 lambda cur, k, v: mlc.set_prompt_tag(prompt, k, v), can_certify=False, **flags)

    # ---- jobs: owned by the bundle (resources/*.job.yml tags); checked here ----
    print("Jobs (tags live in resources/*.job.yml; deploy the bundle to apply)")
    import yaml

    for key, layer in JOB_LAYERS.items():
        with open(os.path.join(ROOT, "resources", f"{key}.job.yml")) as fh:
            job = yaml.safe_load(fh)["resources"]["jobs"][key]
        short = me.split("@")[0].replace(".", "_")  # bundle development mode prefixes "[dev <short name>] "
        live = [j for n in (f"[dev {short}] {job['name']}", job["name"]) for j in w.jobs.list(name=n)
                if j.creator_user_name == me]
        if not live:
            out.line(None, "job", key, "not deployed")
            continue
        have = dict(w.jobs.get(live[0].job_id).settings.tags or {})
        want = {k: v for k, v in tags_for(Spec(layer, "code", False), me, env).items() if k != f"{PREFIX}data_origin"}
        missing_tags = diff(have, want)
        out.line(not missing_tags, "job", key, "ok" if not missing_tags else
                 "deployed job lacks " + ", ".join(sorted(missing_tags)) + " (run databricks bundle deploy)")

    print("\n" + ", ".join(f"{k}: {v}" for k, v in out.counts.items()) + " ✓")
    if out.problems:
        print(f"{len(out.problems)} problem(s):")
        for p in out.problems:
            print("  - " + p)
    return 1 if out.problems and not a.dry_run else 0


if __name__ == "__main__":
    sys.exit(main())

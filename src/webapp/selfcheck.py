"""Read-only self-check: does each resource the app declares work as the app's own identity?

``GET /api/selfcheck`` runs the checks in a small thread pool under one time budget (``budget_s``). Nothing is
written and no model completion is requested. Every check reports ``ok``, ``failed`` or ``skipped`` with a detail and
its timing. Workspace checks (warehouse, tables, volumes, Genie space) are skipped on the mock backend, which has no
workspace to probe. The model service is never probed with a completion: EXECUTE on it is verified by
``scripts/grant_app_permissions.py --verify``.
"""

from __future__ import annotations

import concurrent.futures as cf
import time
from datetime import datetime, timezone
from typing import Any, Callable, Optional

from . import errors
from .settings import READ_TABLES, WRITE_TABLES, Settings

BUDGET_S = 20.0  # the whole run; a check still running at the deadline is reported as failed
WORKERS = 8
OK, FAILED, SKIPPED = "ok", "failed", "skipped"
NO_WORKSPACE = "mock backend: no workspace access, nothing to probe"
MODEL_NOTE = ("Not probed. A completion would cost a model call, and a metadata call cannot prove EXECUTE on the model "
              "service. grant_app_permissions.py --verify checks that grant.")


def _iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _specs(backend: Any, settings: Settings, warmup: Any) -> list[dict]:
    live = hasattr(backend, "query")  # RealBackend only: the mock has no SQL warehouse
    specs: list[dict] = []

    def add(cid: str, group: str, label: str, resource: Optional[str], run: Optional[Callable] = None,
            skip: Optional[str] = None) -> None:
        specs.append({"id": cid, "group": group, "label": label, "resource": resource, "run": run,
                      "skip": skip})

    # warehouse and tables: the SQL warehouse answers, and each table the app reads is readable
    add("warehouse", "warehouse", "SQL warehouse answers SELECT 1", "sql-warehouse",
        run=(lambda: _warehouse(backend)) if live else None, skip=None if live else NO_WORKSPACE)
    for t in READ_TABLES + WRITE_TABLES:
        role = "read" if t in READ_TABLES else "write target (live runs insert rows)"
        resource = "grant script (schema SELECT)" if t in READ_TABLES else "grant script (app_fingerprints)"
        add(f"table:{t}", "tables", f"{t}: SELECT 1 ({role})", resource,
            run=(lambda t=t: _table(backend, settings, t)) if live else None,
            skip=None if live else NO_WORKSPACE)

    # volumes: listing proves READ_VOLUME (creatives) and READ + WRITE VOLUME (uploads)
    for name, path in (("creatives", settings.creatives_dir), ("uploads", settings.uploads_dir)):
        resource = "creatives-volume" if name == "creatives" else "uploads-volume"
        if not path:
            add(f"volume:{name}", "volumes", f"{name} volume: list", resource, skip="not configured in this environment")
        elif not hasattr(backend, "list_volume"):
            add(f"volume:{name}", "volumes", f"{name} volume: list", resource, skip=NO_WORKSPACE)
        else:
            add(f"volume:{name}", "volumes", f"{name} volume: list", resource,
                run=lambda p=path: (OK, backend.list_volume(p)))

    # Genie space (every Ask panel): the space's metadata as the app identity (no question is sent)
    if not settings.genie_space_id:
        add("genie", "genie", "Genie space metadata", "genie-space", skip="CI_GENIE_SPACE_ID is not set, so Ask is off")
    elif not hasattr(backend, "genie_metadata"):
        add("genie", "genie", "Genie space metadata", "genie-space", skip=NO_WORKSPACE)
    else:
        add("genie", "genie", "Genie space metadata", "genie-space",
            run=lambda: (OK, _genie_detail(backend.genie_metadata())))

    add("model", "model", "model service (Unity Gateway)", "model-service", skip=MODEL_NOTE)

    # prompt version: the alias live runs use resolves in the MLflow Prompt Registry (read on the prompt)
    label = f"prompt registry: {settings.prompt_name or '<catalog>.<schema>.fingerprint_prompt'}@{settings.prompt_alias}"
    add("prompt", "prompt", label, "grant script (prompt)",
        run=backend.prompt_check if hasattr(backend, "prompt_check") else None,
        skip=None if hasattr(backend, "prompt_check") else NO_WORKSPACE)

    # warm-up: whisper (speech rate) and librosa (tempo). Still loading is not a failure.
    for key, label in (("speech", "faster-whisper warm-up (speech rate)"), ("tempo", "librosa warm-up (tempo)")):
        add(f"warmup:{key}", "warmup", label, None,
            run=(lambda key=key: _warmup(warmup, key)) if warmup is not None else None,
            skip=None if warmup is not None else "warm-up state not available")
    return specs


def _warehouse(backend: Any) -> tuple[str, str]:
    backend.query("SELECT 1 AS ok")
    return OK, "SQL warehouse answered SELECT 1"


def _table(backend: Any, settings: Settings, name: str) -> tuple[str, str]:
    df = backend.query(f"SELECT 1 FROM {settings.table(name)} LIMIT 1")
    return OK, "readable, has rows" if len(df) else "readable, the table is empty"


def _genie_detail(meta: dict) -> str:
    return f"{meta.get('title') or meta.get('space_id')}: readable" + (f", warehouse {meta['warehouse_id']}" if meta.get("warehouse_id") else "")


def _warmup(warmup: Any, key: str) -> tuple[str, str]:
    st = warmup.state.get(key) or {}
    status, detail = st.get("status"), st.get("detail") or ""
    if status == "ready":
        return OK, detail or "ready"
    if status in ("pending", "loading"):
        return SKIPPED, f"still loading: {detail}".rstrip(": ")
    if status == "unavailable" and detail.startswith("disabled"):
        return SKIPPED, detail
    return FAILED, detail or f"warm-up state is {status}"


def _timed(run: Callable[[], tuple[str, str]]) -> tuple[str, str, int]:
    start = time.monotonic()
    try:
        status, detail = run()
    except Exception as e:  # the check's own failure is the result, not an API error
        status, detail = FAILED, errors.safe_error(e, 300)
    return status, detail, round((time.monotonic() - start) * 1000)


def _row(sp: dict, status: str, detail: str, ms: int) -> dict:
    return {"id": sp["id"], "group": sp["group"], "label": sp["label"], "resource": sp["resource"],
            "status": status, "detail": detail, "ms": ms}


def run_selfcheck(backend: Any, settings: Settings, warmup: Any = None, budget_s: float = BUDGET_S) -> dict:
    t0 = time.monotonic()
    specs = _specs(backend, settings, warmup)
    done: dict[str, dict] = {}
    pool = cf.ThreadPoolExecutor(max_workers=WORKERS, thread_name_prefix="selfcheck")
    futures: dict[str, tuple[dict, cf.Future]] = {}
    try:
        for sp in specs:
            if sp["skip"] or sp["run"] is None:
                done[sp["id"]] = _row(sp, SKIPPED, sp["skip"] or "not available", 0)
            else:
                futures[sp["id"]] = (sp, pool.submit(_timed, sp["run"]))
        deadline = t0 + budget_s
        for cid, (sp, fut) in futures.items():
            try:
                status, detail, ms = fut.result(timeout=max(0.0, deadline - time.monotonic()))
            except cf.TimeoutError:
                status, detail = FAILED, f"did not finish within the {budget_s:g} s budget"
                ms = round((time.monotonic() - t0) * 1000)
            done[cid] = _row(sp, status, detail, ms)
    finally:
        pool.shutdown(wait=False, cancel_futures=True)

    rows = [done[sp["id"]] for sp in specs]
    counts = {k: sum(1 for r in rows if r["status"] == k) for k in (OK, FAILED, SKIPPED)}
    return {"status": FAILED if counts[FAILED] else OK, "ran_at": _iso(),
            "elapsed_ms": round((time.monotonic() - t0) * 1000), "budget_s": budget_s,
            "counts": counts, "checks": rows}

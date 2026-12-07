"""FastAPI entry point: ``uvicorn webapp.main:app`` (run from the ``src/`` directory, the app source root).

Routes
------
GET  /                                  single-page app (static, no CDN)
GET  /api/health                        liveness + warm-up state
GET  /api/meta                          identity (app service principal + forwarded user), versions, freshness, links
GET  /api/selfcheck                     read-only: each declared resource as the app's identity (ok / failed / skipped)
GET  /api/library                       the library creatives (manifest)
GET  /api/library/{id}                  precomputed fingerprint, references, evaluation, insights (tables)
GET  /api/library/{id}/thumbnail|media  JPEG thumbnail / original file (HTTP Range for video)
POST /api/library/{id}/runs             re-run the live pipeline on a library creative
POST /api/runs                          upload an image / video and start a live run (multipart ``file``)
GET  /api/runs[/{id}]                   run list / run state (poll every second)
POST /api/runs/{id}/rerun               re-analyze the same creative (default prompt; a new run, the earlier one is kept)
GET  /api/runs/{id}/media               the uploaded (or transcoded) file for preview
GET  /api/runs/{id}/stages              per-stage visual data (request, response, frames, shots, audio, colour)
GET  /api/library/{id}/stages           the same for a library creative (computed on demand, cached; poll)
GET  /api/{runs|library}/{id}/assets/{name}  stage images: sampled frames, filmstrip, colour class maps
GET  /api/filters, /api/kpis, /api/dashboard/{performance|features|affinity}
                                        User persona: SIMULATED KPIs from the campaign_kpis metric view (user_api.py)
POST /api/ask, GET /api/ask/{id}        a question to the Genie space (Conversation API, background job); with
                                        creative_id or run_id the ad's profile goes in the message (Analyze)
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import tempfile
from contextlib import asynccontextmanager
from typing import Any, Optional

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from creative_intel import measure
from creative_intel import taxonomy as tx

from . import errors, insight_views, media, results, user_api
from .selfcheck import run_selfcheck
from .runs import Registry
from .service import LibraryStages, Pipeline, Thumbnails, Warmup, library_card, library_view
from .settings import IMAGE_TYPES, RUNTIME_KEYS, VIDEO_TYPES, Settings, with_runtime_config

log = logging.getLogger("webapp")
STATIC_DIR = os.path.join(os.path.dirname(__file__), "static")
CHUNK = 1 << 20


def make_backend(settings: Settings):
    if settings.use_mock:
        from .mock_backend import MockBackend

        return MockBackend(settings)
    from .backend import RealBackend

    return RealBackend(settings)


class AskRequest(BaseModel):
    question: str = Field(min_length=3, max_length=1000)
    conversation_id: Optional[str] = Field(default=None, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
    # "Ask about this ad" (Analyze): the app puts this creative's profile in front of the question
    creative_id: Optional[str] = Field(default=None, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
    run_id: Optional[str] = Field(default=None, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")


def _user(request: Request) -> dict:
    h = request.headers
    return {"email": h.get("x-forwarded-email"), "user_name": h.get("x-forwarded-preferred-username"),
            "user_id": h.get("x-forwarded-user")}


def create_app(settings: Optional[Settings] = None, backend: Any = None, warm: bool = True) -> FastAPI:
    settings = settings or Settings.from_env()
    backend = backend or make_backend(settings)
    if not settings.use_mock and hasattr(backend, "runtime_config") and settings.warehouse_id:
        resolved = with_runtime_config(settings, backend.runtime_config())
        if resolved is not settings:
            log.info("runtime config: %s", {k: getattr(resolved, k) for k in RUNTIME_KEYS.values()
                                            if getattr(resolved, k) != getattr(settings, k)})
            settings = resolved
            backend.s = settings
    warmup = Warmup(backend, settings)
    pipeline = Pipeline(backend, settings, warmup)
    thumbs = Thumbnails(backend, settings)
    lib_stages = LibraryStages(backend, settings, warmup)
    ask_jobs = Registry(settings.max_runs_kept)
    asks = user_api.AskService(backend, ask_jobs)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
        for noisy in ("databricks.sql", "databricks.sdk", "httpx", "urllib3", "py4j", "numba", "faster_whisper"):
            logging.getLogger(noisy).setLevel(logging.WARNING)
        log.info("starting: backend=%s config=%s", backend.name, settings.public())
        if warm:
            warmup.start()
            # the guided tour opens these first: compute their stage visuals (shots, audio, colour) now, in the
            # background (LibraryStages runs at most two at a time), so a viewer never waits on the first view
            for cid in settings.prewarm_ids:
                lib_stages.get(cid)
        yield

    app = FastAPI(title="Creative Intelligence", version="2.0", lifespan=lifespan)
    app.state.settings, app.state.backend, app.state.pipeline, app.state.warmup = settings, backend, pipeline, warmup

    @app.exception_handler(Exception)
    async def unhandled(_request: Request, exc: Exception):  # never a blank panel, never internals: an id to look up
        return JSONResponse(errors.unexpected(log, exc), status_code=500)

    # ---- pages --------------------------------------------------------------------------------
    def _build_id() -> str:  # cache-busting query: newest mtime of the static JS and CSS
        mt = [os.path.getmtime(os.path.join(d, f)) for d, _, files in os.walk(STATIC_DIR) for f in files
              if f.endswith((".js", ".css"))]
        return str(int(max(mt))) if mt else "0"

    def _page(path: str) -> Response:
        with open(path, encoding="utf-8") as fh:
            html = fh.read()
        v = _build_id()
        html = re.sub(r'((?:src|href)="static/[^"?]+\.(?:js|css))"', lambda m: f'{m.group(1)}?v={v}"', html)
        return Response(html, media_type="text/html", headers={"Cache-Control": "no-cache"})

    @app.get("/", include_in_schema=False)
    async def index():
        return _page(os.path.join(STATIC_DIR, "index.html"))

    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

    # ---- meta ---------------------------------------------------------------------------------
    @app.get("/api/health")
    async def health():
        return {"status": "ok", "backend": backend.name, "warmup": warmup.state, "config": settings.public()}

    @app.get("/api/meta")
    async def meta(request: Request):
        notes: list[str] = []

        async def safe(fn, what):
            try:
                return await asyncio.to_thread(fn)
            except Exception as e:
                notes.append(f"{what}: {errors.safe_error(e, 1000)}"[:300])
                return None

        async def links_safe():  # time-boxed: a slow lookup must not hold up the footer (it fills the cache later)
            try:
                return await asyncio.wait_for(asyncio.to_thread(backend.links), timeout=8)
            except Exception as e:
                notes.append(f"links: {errors.safe_error(e, 1000)}"[:300])
                return None

        async def prompt_safe():  # time-boxed like links: the first registry read can take a few seconds
            try:
                return (await asyncio.wait_for(asyncio.to_thread(backend.prompt), timeout=8)).to_dict()
            except Exception as e:
                notes.append(f"prompt: {errors.safe_error(e, 1000)}"[:300])
                return None

        identity, fresh, coverage, story, links, prompt = await asyncio.gather(
            safe(backend.identity, "identity"), safe(backend.freshness, "freshness"),
            safe(backend.eval_coverage, "coverage"), safe(backend.campaign_story, "campaign_story"), links_safe(),
            prompt_safe())
        return {
            "app_identity": identity, "user": _user(request), "links": links,
            "auth_note": "Warehouse queries, volume reads/writes, model and Genie calls run as the app's service "
                         "principal (app authorization). The signed-in user comes from the x-forwarded-email header.",
            "model": settings.model, "prompt_version": (prompt or {}).get("variant") or tx.PROMPT_VERSION,
            "prompt": prompt, "measure_version": measure.METHOD_VERSION,
            "n_features": len(tx.FEATURES), "freshness": fresh, "coverage": results.library_coverage(coverage),
            "campaign_story": story, "warmup": warmup.state, "config": settings.public(), "notes": notes,
            "accept": {"image": sorted(IMAGE_TYPES), "video": sorted(VIDEO_TYPES)},
        }

    @app.get("/api/selfcheck")
    async def selfcheck():
        """Read-only checks of every declared resource as the app's identity (see selfcheck.py)."""
        return await asyncio.to_thread(run_selfcheck, backend, settings, warmup)

    # ---- library ------------------------------------------------------------------------------
    def _item(creative_id: str) -> dict:
        c = backend.library_item(creative_id)
        if c is None:
            raise HTTPException(404, f"No library creative {creative_id}")
        return c

    @app.get("/api/library")
    async def library():
        items = await asyncio.to_thread(backend.library)
        return {"items": [library_card(c) for c in items], "count": len(items)}

    @app.get("/api/library/{creative_id}")
    async def library_detail(creative_id: str):
        view = await asyncio.to_thread(library_view, backend, settings, creative_id)
        if view is None:
            raise HTTPException(404, f"No library creative {creative_id}")
        return view

    @app.get("/api/library/{creative_id}/thumbnail")
    async def library_thumbnail(creative_id: str):
        c = await asyncio.to_thread(_item, creative_id)
        data = await asyncio.to_thread(thumbs.get, c)
        return Response(data, media_type="image/jpeg", headers={"Cache-Control": "public, max-age=86400"})

    @app.get("/api/library/{creative_id}/media")
    async def library_media(creative_id: str):
        c = await asyncio.to_thread(_item, creative_id)
        path = await asyncio.to_thread(backend.library_file, c)
        return FileResponse(path, media_type=c.get("mime_type"), headers={"Cache-Control": "public, max-age=3600"})

    def _prompt_ref(value: Any) -> Optional[str]:
        """A requested prompt version (alias, version name or number); empty means the default (@production)."""
        v = str(value or "").strip()
        if len(v) > 64 or (v and not all(ch.isalnum() or ch in "-_." for ch in v)):
            raise HTTPException(400, "prompt must be an alias, a version name or a version number")
        return v or None

    @app.get("/api/prompts")
    async def prompts():
        """The prompt versions a live run can use: the default (@production) and every registered version."""
        default = await asyncio.to_thread(backend.prompt)
        try:
            versions, error = await asyncio.to_thread(backend.prompts), None
        except Exception as e:  # e.g. no read access to the registry: the picker shows the default only
            versions, error = [], errors.safe_error(e, 300)
        links = await asyncio.to_thread(backend.links) if hasattr(backend, "links") else {}
        return {"default_alias": settings.prompt_alias, "default": default.to_dict(), "versions": versions,
                "error": error, "link": (links or {}).get("prompt")}

    @app.post("/api/library/{creative_id}/runs", status_code=202)
    async def library_rerun(creative_id: str, request: Request):
        c = await asyncio.to_thread(_item, creative_id)
        try:
            body = await request.json()
        except Exception:  # no body: the default prompt
            body = {}
        ref = _prompt_ref((body or {}).get("prompt") if isinstance(body, dict) else None)
        run = pipeline.new_library_run(c, _user(request)["email"], prompt_ref=ref)
        return {"run_id": run.id, "url": f"#/run/{run.id}"}

    # ---- live runs ----------------------------------------------------------------------------
    @app.post("/api/runs", status_code=202)
    async def create_run(request: Request, file: UploadFile = File(...), prompt: Optional[str] = Form(None)):
        ref = _prompt_ref(prompt)
        limit = max(settings.max_image_bytes, settings.max_video_bytes)
        fd, tmp = tempfile.mkstemp(prefix="upload-", dir=settings.work_dir)
        size, head = 0, b""
        try:
            with os.fdopen(fd, "wb") as out:
                while True:
                    chunk = await file.read(CHUNK)
                    if not chunk:
                        break
                    if not head:
                        head = chunk[:64]
                    size += len(chunk)
                    if size > limit:
                        raise media.UploadRejected(f"File is larger than {limit // 2**20} MB.", 413)
                    out.write(chunk)
            sniffed = media.check_upload(file.filename or "", size, head, settings)
            info = await asyncio.to_thread(
                media.image_info if sniffed.media_type == "image" else media.video_info,
                *((tmp,) if sniffed.media_type == "image" else (tmp, settings)))
        except media.UploadRejected as e:
            os.path.exists(tmp) and os.remove(tmp)
            return JSONResponse({"error": str(e)}, status_code=e.status)
        except Exception:
            os.path.exists(tmp) and os.remove(tmp)
            raise
        run = pipeline.new_upload_run(tmp, file.filename or "upload", sniffed, info, _user(request)["email"],
                                      prompt_ref=ref)
        return {"run_id": run.id, "url": f"#/run/{run.id}"}

    @app.get("/api/runs")
    async def list_runs():
        return {"runs": [r.summary() for r in reversed(pipeline.runs.values())]}

    @app.get("/api/runs/{run_id}")
    async def get_run(run_id: str):
        run = pipeline.runs.get(run_id)
        if run is None:
            raise HTTPException(404, f"Run {run_id} not found (runs are kept in memory; the app may have restarted)")
        return run.to_dict()

    @app.post("/api/runs/{run_id}/rerun", status_code=202)
    async def rerun(run_id: str, request: Request):
        """Re-analyze: the same creative again with the default prompt. A library run starts a new library run; an
        upload run copies its file into a new upload run. The earlier run (and the saved library profile) is kept."""
        old = pipeline.runs.get(run_id)
        if old is None:
            raise HTTPException(404, f"Run {run_id} not found (runs are kept in memory; the app may have restarted)")
        user = _user(request)["email"]
        if old.kind == "library":
            c = await asyncio.to_thread(_item, old.creative["creative_id"])
            run = pipeline.new_library_run(c, user)
        else:
            try:
                run = pipeline.rerun_upload(old, user)
            except FileNotFoundError:
                raise HTTPException(410, "The uploaded file is no longer kept on the app: upload it again.") from None
        return {"run_id": run.id, "url": f"#/run/{run.id}", "vs": run_id}

    @app.get("/api/runs/{run_id}/media")
    async def run_media(run_id: str):
        run = pipeline.runs.get(run_id)
        if run is None or not run.preview_path or not os.path.exists(run.preview_path):
            raise HTTPException(404, "No preview for this run")
        mime = "video/mp4" if run.preview_path.endswith("model_input.mp4") else run.creative.get("mime_type")
        return FileResponse(run.preview_path, media_type=mime)

    @app.get("/api/runs/{run_id}/stages")
    async def run_stages(run_id: str):
        run = pipeline.runs.get(run_id)
        if run is None:
            raise HTTPException(404, f"Run {run_id} not found")
        return {"status": "ready" if run.status in ("done", "failed") else "computing", "stages": run.stages,
                "stage_status": run.stage_status, "stages_rev": run.stages_rev}

    @app.get("/api/runs/{run_id}/assets/{name}")
    async def run_asset(run_id: str, name: str):
        run = pipeline.runs.get(run_id)
        if run is None or name not in run.assets:
            raise HTTPException(404, f"No asset {name} for run {run_id}")
        data, mime = run.assets[name]
        return Response(data, media_type=mime, headers={"Cache-Control": "private, max-age=3600"})

    @app.get("/api/library/{creative_id}/stages")
    async def library_stages(creative_id: str):
        await asyncio.to_thread(_item, creative_id)
        return LibraryStages.public(lib_stages.get(creative_id))

    @app.get("/api/library/{creative_id}/assets/{name}")
    async def library_asset(creative_id: str, name: str):
        entry = lib_stages.get(creative_id, start=False)
        if entry is None or name not in entry["assets"]:
            raise HTTPException(404, f"No asset {name} for {creative_id}")
        data, mime = entry["assets"][name]
        return Response(data, media_type=mime, headers={"Cache-Control": "private, max-age=3600"})

    # ---- User persona: KPIs, insights, dashboard, ask (user_api.py) -----------------------------
    def _filters(request: Request) -> dict:
        try:
            return user_api.clean_filters(request.query_params)
        except ValueError as e:
            raise HTTPException(400, str(e))

    @app.get("/api/filters")
    async def user_filters():
        combos, dates = await asyncio.to_thread(backend.filter_options)
        return user_api.filters_payload(combos, dates)

    async def _period(request: Request) -> dict:
        """The delivery period and the chosen view of it (``?period=compare|all|2026-Q3|...``)."""
        combos, dates = await asyncio.to_thread(backend.filter_options)
        whole = user_api.filters_payload(combos, dates)["period"]
        return {**insight_views.resolve_period(request.query_params.get("period"), whole), "whole": whole}

    def _kpi_param(request: Request, allowed=insight_views.KPIS) -> str:
        try:
            return insight_views.kpi_key(request.query_params.get("kpi"), allowed)
        except ValueError as e:
            raise HTTPException(400, str(e))

    @app.get("/api/kpis")
    async def user_kpis(request: Request):
        f, per = _filters(request), await _period(request)
        cur = tuple(per["dates"]) if per["dates"] else None
        prev = (per["previous"]["start"], per["previous"]["end"]) if per.get("previous") else None
        jobs = [asyncio.to_thread(backend.kpi_frame, (), f, cur), asyncio.to_thread(backend.kpi_frame, ("week",), f, cur),
                asyncio.to_thread(backend.kpi_frame, ("creative_id", "creative_title", "brand", "media_type"), f, cur)]
        if prev:
            jobs.append(asyncio.to_thread(backend.kpi_frame, (), f, prev))
        total, weekly, creatives, *rest = await asyncio.gather(*jobs)
        shown = {"start": per["dates"][0], "end": per["dates"][1]} if per["dates"] else per["whole"]
        out = user_api.kpis_payload(total, weekly, creatives, shown, f)
        previous = rest[0].iloc[0].to_dict() if rest and len(rest[0]) else None
        out["tiles"] = insight_views.compare_tiles(out["tiles"], previous)
        out.update(period_key=per["key"], periods=per["options"], whole_period=per["whole"],
                   comparison={"current": per["current"], "previous": per["previous"]} if prev else None)
        return out

    @app.get("/api/library-stats")
    async def user_library_stats(request: Request):
        stats, quality = await asyncio.to_thread(backend.library_stats, _filters(request))
        return insight_views.library_payload(stats, quality)

    async def _choices(request: Request, kpi: str) -> tuple[list[dict], dict, bool]:
        f, per = _filters(request), await _period(request)
        filtered = bool(f) or per["quarter"] is not None
        frame, lift, sel = await asyncio.gather(
            asyncio.to_thread(backend.feature_metrics, kpi, f, per["quarter"]),
            asyncio.to_thread(backend.feature_lift),
            asyncio.to_thread(backend.selection_lift, kpi, f, per["quarter"]) if filtered else asyncio.sleep(0))
        rows = insight_views.choice_rows(kpi, frame, lift, sel if filtered else None, filtered,
                                         getattr(backend, "EVIDENCE_FLOORS", None))
        return rows, per, filtered

    @app.get("/api/overview/choices")
    async def user_choices(request: Request):
        kpi = _kpi_param(request)
        rows, per, filtered = await _choices(request, kpi)
        return insight_views.choices_payload(kpi, rows, filtered, per)

    @app.get("/api/overview/attention")
    async def user_attention(request: Request):
        kpi = _kpi_param(request)
        f = _filters(request)
        (rows, per, _), levels = await asyncio.gather(_choices(request, kpi), asyncio.to_thread(backend.feature_levels_model))
        try:
            only = (insight_views.clean_levels(request.query_params.get("level")) or [None])[0]
        except ValueError as e:
            raise HTTPException(400, str(e))
        creatives = await asyncio.to_thread(backend.creative_metrics, kpi, f, per["quarter"])
        return insight_views.attention_payload(kpi, creatives, levels, rows, per, only_level=only)

    @app.get("/api/overview/audiences")
    async def user_audiences(request: Request):
        kpi = _kpi_param(request, ("ctr", "cvr", "vcr", "cpa", "roas"))

        async def fit():
            try:
                return await asyncio.to_thread(backend.audience_fit_scores)
            except Exception:  # the training job has not run yet: the column is hidden
                return None
        affinity, best, segs = await asyncio.gather(asyncio.to_thread(backend.affinity), fit(),
                                                    asyncio.to_thread(backend.segments))
        titles = {c["creative_id"]: c.get("title") for c in (await asyncio.to_thread(backend.library)) or []}
        return insight_views.audiences_payload(kpi, affinity, best, titles, segs)

    @app.get("/api/dashboard/{tab}")
    async def user_dashboard(tab: str, request: Request):
        if tab not in user_api.DASHBOARD_TABS:
            raise HTTPException(404, f"Unknown dashboard tab {tab}; one of {', '.join(user_api.DASHBOARD_TABS)}")
        if tab == "features":  # feature_performance_metrics: filter- and period-aware
            kpi = _kpi_param(request)
            (rows, per, filtered), cov = await asyncio.gather(_choices(request, kpi),
                                                              asyncio.to_thread(backend.eval_coverage))
            return insight_views.features_tab_payload(kpi, rows, cov, filtered, per)
        if tab == "affinity":  # features x audiences, three lenses
            kpi = _kpi_param(request)
            lens = request.query_params.get("lens") or "lift_audience"
            if lens not in dict(insight_views.LENSES):
                raise HTTPException(400, f"lens must be one of {', '.join(dict(insight_views.LENSES))}")
            try:
                levels = insight_views.clean_levels(request.query_params.get("levels"))
            except ValueError as e:
                raise HTTPException(400, str(e))
            f, per = _filters(request), await _period(request)
            frame, affinity, segs = await asyncio.gather(
                asyncio.to_thread(backend.feature_metrics, kpi, f, per["quarter"], True, levels or None)
                if lens != "index" else asyncio.sleep(0),
                asyncio.to_thread(backend.affinity) if lens == "index" else asyncio.sleep(0),
                asyncio.to_thread(backend.segments))
            order = [r["segment_name"] for r in segs.to_dict("records")] if segs is not None and len(segs) else None
            out = insight_views.matrix_payload(kpi, lens, frame if lens != "index" else None,
                                               affinity if lens == "index" else None,
                                               bool(f) or per["quarter"] is not None, order, levels or None)
            out.update(period_key=per["key"], periods=per["options"])
            return out
        f, per = _filters(request), await _period(request)
        cur = tuple(per["dates"]) if per["dates"] else None
        dims = ("channel", "segment", "week", "media_type")
        frames = await asyncio.gather(*[asyncio.to_thread(
            backend.kpi_frame, ("segment", "segment_id") if d == "segment" else (d,), f, cur) for d in dims])
        shown = {"start": per["dates"][0], "end": per["dates"][1]} if per["dates"] else per["whole"]
        out = user_api.performance_payload(dict(zip(dims, frames)), f, shown)
        out.update(period_key=per["key"], periods=per["options"])
        return out

    @app.post("/api/ask", status_code=202)
    async def user_ask(req: AskRequest):
        message, about = None, None
        if req.run_id:
            run = pipeline.runs.get(req.run_id)
            if run is None:
                raise HTTPException(404, f"Run {req.run_id} not found")
            if not (run.view.get("insights") or {}).get("levels"):
                raise HTTPException(409, "This run has no fingerprint yet")
            creative, view = run.creative, run.view
        elif req.creative_id:
            view = await asyncio.to_thread(library_view, backend, settings, req.creative_id)
            if view is None:
                raise HTTPException(404, f"No library creative {req.creative_id}")
            creative = view["creative"]
        else:
            creative = view = None
        if creative is not None:
            message = results.ask_context(req.question, creative, view)
            about = {"creative_id": creative.get("creative_id"), "title": creative.get("title") or creative.get("file_name"),
                     "run_id": req.run_id}
        job = asks.start(req.question.strip(), req.conversation_id, message=message, about=about)
        return {"job_id": job.id}

    @app.get("/api/ask/{job_id}")
    async def user_ask_job(job_id: str):
        job = ask_jobs.get(job_id)
        if job is None:
            raise HTTPException(404, f"Ask job {job_id} not found")
        return job.to_dict()

    return app


app = create_app()

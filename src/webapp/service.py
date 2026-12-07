"""Application services: warm-up, the live run pipeline, library views and thumbnails.

Blocking work (SDK calls, warehouse queries, model calls, ffmpeg, numpy, whisper) always runs in
``asyncio.to_thread`` so the event loop keeps serving status polls while a run is in flight.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import shutil
import threading
import time
from typing import Any, Optional

import numpy as np

from creative_intel import fingerprint as fpm
from creative_intel import measure, prompt_registry
from creative_intel import prompt_variants as pv
from creative_intel import taxonomy as tx

from . import errors, media, results, stages
from .backend import to_json
from .runs import STEP_KEYS, Registry, Run, new_id, now_iso
from .settings import Settings

log = logging.getLogger(__name__)


class NotInLibrary(KeyError):
    """A library creative id that this library does not have (an expected case, not an error worth a traceback)."""


class StepFailed(Exception):
    pass


# ---------------------------------------------------------------------------------------------
# Warm-up: whisper model download, librosa / numba JIT, table prefetch (background thread at start)
# ---------------------------------------------------------------------------------------------
class Warmup:
    def __init__(self, backend: Any, settings: Settings):
        self.backend, self.s = backend, settings
        self.state: dict[str, dict] = {
            "speech": {"status": "pending", "detail": None},
            "tempo": {"status": "pending", "detail": None},
            "data": {"status": "pending", "detail": None},
        }
        self._done = threading.Event()

    def start(self) -> None:
        threading.Thread(target=self._run, name="warmup", daemon=True).start()

    def _set(self, key: str, status: str, detail: Optional[str] = None, t0: Optional[float] = None) -> None:
        self.state[key] = {"status": status, "detail": detail,
                           "seconds": round(time.monotonic() - t0, 1) if t0 else None}

    def _run(self) -> None:
        t0 = time.monotonic()
        try:
            self.backend.prefetch()
            self._set("data", "ready", "manifest, fingerprints, references, affinity cached", t0)
        except Exception as e:  # shown in /api/health; pages retry their own queries
            self._set("data", "failed", errors.safe_error(e, 400), t0)
            log.warning("prefetch failed: %s", e)
        self._warm_speech()  # the whisper download is the long pole for the first video run
        self._warm_tempo()
        self._done.set()

    def _warm_tempo(self) -> None:
        t0 = time.monotonic()
        if self.backend.name == "mock":
            self._set("tempo", "ready", "mock backend: canned measurements")
            return
        self._set("tempo", "loading")
        try:
            lib = measure._librosa()
            sr = measure.AUDIO_SR
            y = np.zeros(sr * 3, np.float32)
            y[:: sr // 2] = 1.0  # 120 BPM click track: JIT-compiles the beat tracker once
            measure.acoustic_profile(y, sr)
            self._set("tempo", "ready", f"librosa {lib.__version__} beat_track" if lib else
                      "numpy onset autocorrelation (librosa not installed)", t0)
        except Exception as e:
            self._set("tempo", "ready", f"numpy fallback ({errors.safe_error(e, 1000)})"[:300], t0)

    def _warm_speech(self) -> None:
        t0 = time.monotonic()
        if self.backend.name == "mock":
            self._set("speech", "ready", "mock backend: canned measurements")
            return
        if not self.s.enable_speech:
            self._set("speech", "unavailable", "disabled (CI_ENABLE_SPEECH=false)")
            return
        if not measure.speech_available():
            self._set("speech", "unavailable", "faster-whisper is not installed in the app environment")
            return
        self._set("speech", "loading", f"downloading faster-whisper '{self.s.whisper_model}'")
        try:
            measure._whisper(self.s.whisper_model)  # shared, cached model used by measure.transcribe
            self._set("speech", "ready", f"faster-whisper {measure._whisper_version()} "
                                         f"{self.s.whisper_model} int8 (CPU)", t0)
        except Exception as e:
            self._set("speech", "unavailable", f"whisper model could not be loaded: {errors.safe_error(e, 1000)}"[:400], t0)
            log.warning("whisper unavailable: %s", e)

    def speech_ready(self, wait_s: float = 45.0) -> tuple[bool, Optional[str]]:
        deadline = time.monotonic() + wait_s
        while self.state["speech"]["status"] in ("pending", "loading") and time.monotonic() < deadline:
            time.sleep(0.5)
        st = self.state["speech"]
        return st["status"] == "ready", st.get("detail")


# ---------------------------------------------------------------------------------------------
# Library views (precomputed tables, no model call)
# ---------------------------------------------------------------------------------------------
def library_card(c: dict) -> dict:
    keep = ("creative_id", "brand", "product_category", "media_type", "format", "width", "height", "duration_s",
            "file_name", "mime_type", "size_bytes", "title", "collection", "license", "license_url", "credit",
            "attribution", "source_url", "volume_path", "description", "campaign_name", "rights_notes")
    d = {k: results._clean(c.get(k)) for k in keep}
    d["thumbnail_url"] = f"api/library/{c['creative_id']}/thumbnail"
    d["media_url"] = f"api/library/{c['creative_id']}/media"
    d["library_id"] = c["creative_id"]
    return d


def _rows_for(df, creative_id: str) -> list[dict]:
    if df is None or not len(df):
        return []
    sub = df[df["creative_id"] == creative_id]
    return sub.astype(object).where(sub.notna(), None).to_dict("records")


def _safe(fn, default=None, notes: Optional[list] = None, what: str = ""):
    try:
        return fn()
    except Exception as e:
        if notes is not None:
            notes.append(f"{what} unavailable: {errors.safe_error(e, 1000)}"[:300])
        log.warning("%s unavailable: %s", what, e)
        return default


def library_fit(backend: Any, creative_id: str, notes: Optional[list] = None) -> tuple[Optional[Any], Optional[str]]:
    """This creative's batch scores from the trained audience-fit model (audience_fit_scores, notebook 12), and a
    label such as "model @champion v3"; (None, None) when the table is missing or has no row for it."""
    fn = getattr(backend, "audience_fit_scores", None)
    scores = _safe(fn, None, notes, "audience_fit_scores") if fn else None
    if scores is None or not len(scores):
        return None, None
    mine = scores[scores["creative_id"] == creative_id]
    if not len(mine):
        return None, None
    v = mine["model_version"].iloc[0]
    return mine, f"model @{mine['model_alias'].iloc[0] or 'champion'} v{int(float(v))}"


def upload_fit(backend: Any, model_rows: list, creative: dict, segments: Any, kpis, notes: list) -> tuple:
    """Score an uploaded creative on the audience-fit endpoint (@champion): its fingerprint levels x the placements
    its format runs in x every segment x KPI. Falls back (None, None) when the endpoint is not configured, cold or
    failing; the reason goes into ``notes`` and the caller uses the statistics-based fit."""
    if not getattr(getattr(backend, "s", None), "audience_fit_endpoint", None) and getattr(backend, "name", "") != "mock":
        return None, None
    try:
        from creative_intel import audience_fit as af, campaign_data as cd, insights as ins

        fp = results.frame(model_rows)
        fp["creative_id"], fp["source"] = "upload", "model"
        lv = ins.feature_levels(fp)
        lv = lv[lv["creative_id"] == "upload"]
        levels = {r.feature_name: (r.feature_value if r.status == tx.APPLICABLE else r.status) for r in lv.itertuples()}
        placements = cd.placements_for(creative.get("media_type"), creative.get("format"), creative.get("width"),
                                       creative.get("height"))
        segs = segments if segments is not None and len(segments) else backend.segments()
        rows = af.endpoint_rows(levels, creative.get("media_type"), creative.get("product_category"), placements, segs,
                                [k for k in af.KPIS if k in set(kpis)])
        pred = backend.audience_fit(rows)
        agg = af.aggregate(pd_concat(rows, pred)).assign(creative_id=creative.get("creative_id"))
        version = _safe(backend.audience_fit_version, None, None, "audience-fit endpoint version")
        return agg, f"model @champion{f' v{version}' if version else ''} (live endpoint)"
    except Exception as e:  # noqa: BLE001 - cold scale-to-zero endpoint, permissions, timeouts: use statistics
        notes.append(f"audience-fit model unavailable ({errors.safe_error(e, 160)}); statistics-based fit shown")
        return None, None


def pd_concat(rows, pred):
    import pandas as pd
    return pd.concat([rows.reset_index(drop=True), pred.reset_index(drop=True)], axis=1)


def library_view(backend: Any, settings: Settings, creative_id: str) -> Optional[dict]:
    c = backend.library_item(creative_id)
    if c is None:
        return None
    notes: list[str] = []
    media_type = c["media_type"]
    fp_rows = _rows_for(backend.library_rows("fingerprint"), creative_id)
    ref_rows = _rows_for(backend.library_rows("reference"), creative_id)
    recs = backend.library_rows("recs")
    recs = recs[recs["creative_id"] == creative_id] if recs is not None and len(recs) else None
    lib_eval = _safe(backend.library_eval, None, notes, "fingerprint_eval")
    coverage = _safe(backend.eval_coverage, None, notes, "fingerprint_eval_coverage")
    view: dict[str, Any] = {"creative": library_card(c), "source": "tables", "notes": notes}
    if fp_rows:
        view["fingerprint"] = results.fingerprint_view(fp_rows, media_type)
    else:
        view["fingerprint"] = None
        notes.append(f"No stored fingerprint for {creative_id} with model {settings.model}: use Re-run live.")
    view["evaluation"] = results.evaluation_view(fp_rows, ref_rows, media_type, lib_eval, coverage, live=False)
    affinity = _safe(backend.affinity, None, notes, "audience_feature_affinity")
    if fp_rows and affinity is not None and len(affinity):
        segs = _safe(backend.segments, None, notes, "audience_segments")
        fit, fit_source = library_fit(backend, creative_id, notes)
        view["insights"] = results.insights_view(fp_rows, media_type, creative_id, affinity, segs, settings.kpis,
                                                 recs=recs if recs is not None and len(recs) else None,
                                                 model_fit=fit, fit_source=fit_source)
    else:
        view["insights"] = None
    if media_type == "video":
        tr = _safe(lambda: _rows_for(backend.library_rows("transcripts"), creative_id), [], None, "transcripts")
        view["transcript"] = tr[0] if tr else None
    return view


# ---------------------------------------------------------------------------------------------
# Thumbnails (memory -> uploads volume cache -> generate)
# ---------------------------------------------------------------------------------------------
class Thumbnails:
    def __init__(self, backend: Any, settings: Settings):
        self.backend, self.s = backend, settings
        self._mem: dict[str, bytes] = {}
        self._sem = threading.BoundedSemaphore(3)

    def get(self, creative: dict) -> bytes:
        cid = creative["creative_id"]
        if cid in self._mem:
            return self._mem[cid]
        cached = f"{self.s.uploads_dir}/_cache/thumbnails/{cid}.jpg" if self.s.uploads_dir else None
        data = self.backend.get_bytes(cached) if cached else None
        if not data:
            with self._sem:
                path = self.backend.library_file(creative)
                data = media.thumbnail(path, creative["media_type"], creative.get("duration_s"))
            if cached:
                with contextlib.suppress(Exception):
                    self.backend.put_bytes(cached, data)
        self._mem[cid] = data
        return data


# ---------------------------------------------------------------------------------------------
# Library stages: the same stage visuals for a precomputed creative, computed on demand and cached
# ---------------------------------------------------------------------------------------------
class LibraryStages:
    """Stage data for a library creative: input / model input / request from the file, the stored fingerprint
    as the (reconstructed) response, and the measured visuals from ``measure.measure_creative`` run on demand
    with the same tools as the pipeline. One background computation per creative (two at a time), cached."""

    def __init__(self, backend: Any, settings: Settings, warmup: Warmup):
        self.backend, self.s, self.warmup = backend, settings, warmup
        self._cache: dict[str, dict] = {}
        self._lock = threading.Lock()
        self._sem = threading.BoundedSemaphore(2)

    def get(self, creative_id: str, start: bool = True) -> Optional[dict]:
        with self._lock:
            entry = self._cache.get(creative_id)
            if entry is None and start:
                entry = self._cache[creative_id] = {"status": "computing", "stages": {}, "stage_status": {},
                                                    "assets": {}, "error": None, "started": time.monotonic()}
                threading.Thread(target=self._compute, args=(creative_id, entry), daemon=True,
                                 name=f"stages-{creative_id}").start()
            return entry

    def _put(self, entry: dict, key: str, fn, *args) -> None:
        entry["stage_status"][key] = "running"
        t0 = time.monotonic()
        try:
            out = fn(*args)
            stage, assets = out if isinstance(out, tuple) else (out, {})
            stage["seconds"] = round(time.monotonic() - t0, 2)
            entry["assets"].update(assets)
            entry["stages"][key] = stage
            entry["stage_status"][key] = "ready"
        except Exception as e:
            log.warning("library stage %s failed: %s", key, e)
            entry["stages"][key] = {"error": errors.safe_error(e, 1500)}
            entry["stage_status"][key] = "failed"

    def _compute(self, creative_id: str, entry: dict) -> None:
        with self._sem:
            try:
                c = self.backend.library_item(creative_id)
                if c is None:
                    raise NotInLibrary(f"no library creative {creative_id}")
                path = self.backend.library_file(c)
                card = {**library_card(c), "creative_id": creative_id}
                info = _info(path, c["media_type"], self.s)
                card.update({"has_audio": info.get("has_audio"), "video_codec": info.get("video"),
                             "audio_codec": info.get("audio")})
                run = Run(f"lib-{creative_id}", "library", card, local_path=path, model_input_path=path)
                self._put(entry, "input", stages.input_stage, path, card)
                if c["media_type"] == "image":
                    self._put(entry, "model_input", _image_model_input, path, c.get("mime_type"))
                else:
                    self._put(entry, "model_input", stages.video_model_input, path, card)
                rows = _rows_for(self.backend.library_rows("fingerprint"), creative_id)
                run.model_rows = rows
                # the request as it was sent for the stored result: the prompt version named on its rows
                stored = next((r.get("prompt_version") for r in rows if r.get("prompt_version")), None) or pv.BASELINE
                prompt = self.backend.prompt(prompt_registry.alias_for(stored),
                                             fallback=stored if stored in pv.VARIANTS else pv.BASELINE)
                self._put(entry, "request", _request_data, path, card, self.s, prompt)
                if rows:
                    self._put(entry, "response", stages.response_stage, rows)
                tools = tuple(t for t in measure.MEASURABLE_FEATURES if tx.FEATURES_BY_NAME[t].applies_to(c["media_type"]))
                notes = entry.setdefault("notes", [])
                if "speech_rate" in tools:
                    ok, detail = self.warmup.speech_ready()
                    if not ok:
                        tools = tuple(t for t in tools if t != "speech_rate")
                        notes.append(f"speech rate not measured: {detail}")
                errors: list = []
                t0 = time.monotonic()
                run.measured_rows = self.backend.measure(path, creative_id, c["media_type"], tools, run.details, errors)
                entry["measure_seconds"] = round(time.monotonic() - t0, 2)
                notes += [f"{e.get('tool')} failed: {e.get('error')}" for e in errors]
                if c["media_type"] == "video" and c.get("duration_s"):
                    self._put(entry, "filmstrip", _filmstrip_data, path, c["duration_s"])
                    run.stages["filmstrip"] = entry["stages"].get("filmstrip") or {}
                self._put(entry, "colour", _colour_data, run)
                if c["media_type"] == "video":
                    self._put(entry, "shots", _shots_data, run)
                    self._put(entry, "audio", _audio_data, run)
                    if rows:
                        self._put(entry, "timeline", Pipeline._timeline_data, run)
                entry["status"] = "ready"
            except NotInLibrary as e:  # e.g. a prewarm id from the sample library in a library of your own files
                log.info("library stages for %s skipped: not in this library", creative_id)
                entry["status"], entry["error"] = "failed", str(e)
            except Exception as e:
                log.exception("library stages for %s failed", creative_id)
                entry["status"], entry["error"] = "failed", errors.safe_error(e, 1500)
            entry["elapsed_s"] = round(time.monotonic() - entry["started"], 2)

    @staticmethod
    def public(entry: dict) -> dict:
        return {k: entry.get(k) for k in ("status", "stages", "stage_status", "error", "elapsed_s", "measure_seconds", "notes")}


# ---------------------------------------------------------------------------------------------
# Live pipeline
# ---------------------------------------------------------------------------------------------
class Pipeline:
    def __init__(self, backend: Any, settings: Settings, warmup: Warmup):
        self.backend, self.s, self.warmup = backend, settings, warmup
        self.runs = Registry(settings.max_runs_kept)
        self._sem: Optional[asyncio.Semaphore] = None
        self._tasks: set = set()
        os.makedirs(os.path.join(settings.work_dir, "runs"), exist_ok=True)

    # -- helpers ------------------------------------------------------------------------------------
    def run_dir(self, run_id: str) -> str:
        d = os.path.join(self.s.work_dir, "runs", run_id)
        os.makedirs(d, exist_ok=True)
        return d

    def _evict_dirs(self) -> None:
        keep = {r.id for r in self.runs.values()}
        root = os.path.join(self.s.work_dir, "runs")
        for name in os.listdir(root):
            if name not in keep:
                shutil.rmtree(os.path.join(root, name), ignore_errors=True)

    def spawn(self, coro) -> None:
        task = asyncio.get_running_loop().create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    @contextlib.asynccontextmanager
    async def step(self, run: Run, key: str):
        s = run.steps[key]
        s.status, s.started_at = "running", now_iso()
        run.touch()
        t0 = time.monotonic()
        try:
            yield s
            if s.status == "running":
                s.status = "done"
        except Exception as e:
            s.status, s.error = "failed", errors.safe_error(e, 2000)
            log.warning("run %s step %s failed: %s", run.id, key, s.error)
            raise StepFailed(key) from e
        finally:
            s.elapsed_s, s.ended_at = round(time.monotonic() - t0, 2), now_iso()
            run.touch()

    def _skip(self, run: Run, key: str, why: str) -> None:
        s = run.steps[key]
        if s.status in ("pending", "queued"):
            s.status, s.summary = "skipped", why
            run.touch()

    # -- entry points -------------------------------------------------------------------------------
    def new_upload_run(self, local_path: str, filename: str, sniffed: media.Sniffed, info: dict,
                       user: Optional[str], prompt_ref: Optional[str] = None) -> Run:
        run_id = new_id("UP-")
        d = self.run_dir(run_id)
        name = media.safe_filename(filename)
        dst = os.path.join(d, name)
        shutil.move(local_path, dst)
        creative = {"creative_id": run_id, "media_type": sniffed.media_type, "mime_type": sniffed.mime_type,
                    "file_name": name, "title": filename, "size_bytes": os.path.getsize(dst),
                    "duration_s": info.get("duration_s"), "width": info.get("width"), "height": info.get("height"),
                    "has_audio": info.get("has_audio"), "video_codec": info.get("video"),
                    "audio_codec": info.get("audio"), "library_id": None,
                    "volume_path": f"{self.s.uploads_dir}/{run_id}/{name}" if self.s.uploads_dir else None}
        run = Run(run_id, "upload", creative, uploaded_by=user, local_path=dst, preview_path=dst, prompt_ref=prompt_ref)
        self.runs.add(run_id, run)
        self._evict_dirs()
        self.spawn(self._execute(run))
        return run

    def rerun_upload(self, old: Run, user: Optional[str], prompt_ref: Optional[str] = None) -> Run:
        """Re-analyze an uploaded creative: a new upload run on a copy of the same file (the earlier run is kept).
        Raises FileNotFoundError when the earlier run's file is gone (its folder was evicted)."""
        if not old.local_path or not os.path.isfile(old.local_path):
            raise FileNotFoundError(f"run {old.id} no longer has its uploaded file")
        run_id = new_id("UP-")
        name = os.path.basename(old.local_path)
        dst = os.path.join(self.run_dir(run_id), name)
        shutil.copy2(old.local_path, dst)
        creative = {**old.creative, "creative_id": run_id,
                    "volume_path": f"{self.s.uploads_dir}/{run_id}/{name}" if self.s.uploads_dir else None}
        run = Run(run_id, "upload", creative, uploaded_by=user, local_path=dst, preview_path=dst, prompt_ref=prompt_ref)
        self.runs.add(run_id, run)
        self._evict_dirs()
        self.spawn(self._execute(run))
        return run

    def new_library_run(self, c: dict, user: Optional[str], prompt_ref: Optional[str] = None) -> Run:
        run_id = new_id("LR-")
        self.run_dir(run_id)
        creative = {**library_card(c), "creative_id": c["creative_id"]}
        run = Run(run_id, "library", creative, uploaded_by=user, prompt_ref=prompt_ref)
        self.runs.add(run_id, run)
        self._evict_dirs()
        self.spawn(self._execute(run))
        return run

    # -- the run ------------------------------------------------------------------------------------
    async def _execute(self, run: Run) -> None:
        if self._sem is None:
            self._sem = asyncio.Semaphore(self.s.max_concurrent_runs)
        if self._sem.locked():
            for k in STEP_KEYS:
                run.steps[k].status = "queued"
            run.steps["store"].summary = "waiting for a free worker (max %d concurrent runs)" % self.s.max_concurrent_runs
            run.touch()
        async with self._sem:
            run.status = "running"
            for k in STEP_KEYS:
                if run.steps[k].status == "queued":
                    run.steps[k].status, run.steps[k].summary = "pending", None
            run.touch()
            try:
                await self._run_steps(run)
                run.status = "done" if run.steps["fingerprint"].status == "done" else "failed"
            except Exception as e:  # unexpected: never leave a run spinning
                log.exception("run %s crashed", run.id)
                run.status = "failed"
                run.view.setdefault("errors", []).append(f"{errors.safe_error(e, 1000)}")
            finally:
                run.finished_at, run.elapsed_s = now_iso(), round(time.monotonic() - run._t0, 2)
                run.touch()

    async def _run_steps(self, run: Run) -> None:
        # one prompt version for the whole run (the request view and the model call), even if the alias moves meanwhile:
        # the one asked for (a non-production version, to show how a candidate does), else the default (@production)
        production = await asyncio.to_thread(self.backend.prompt)
        run.prompt = await asyncio.to_thread(self.backend.prompt, run.prompt_ref) if run.prompt_ref else production
        same = (run.prompt.version == production.version) if run.prompt.version is not None and production.version \
            is not None else run.prompt.variant == production.variant
        run.view["prompt"] = {**run.prompt.to_dict(), "requested": run.prompt_ref, "is_production": same,
                              "production_variant": production.variant, "production_version": production.version}
        try:
            await self._store(run)
        except StepFailed:
            for k in STEP_KEYS[1:]:
                self._skip(run, k, "needs the stored creative")
            return
        if self._hybrid(run):  # frames mode: the tools measure the soundtrack first, the model gets it as text
            await _swallow(self._measure(run))
            if run.steps["measure"].status == "done":
                run.audio_facts = fpm.audio_facts(run.measured_rows, run.details,
                                                  has_audio=run.creative.get("has_audio"))
        base = asyncio.get_running_loop().create_task(self._viz_base(run))  # input / model input / request
        await asyncio.gather(_swallow(self._fingerprint(run)), self._measure_branch(run, base))
        await base
        fp_ok = run.steps["fingerprint"].status == "done"
        if fp_ok:
            if run.creative["media_type"] == "video":
                if run.stage_status.get("shots") == "ready":  # overlay the model's estimate on the shot strip
                    await self._stage(run, "shots", _shots_data, run)
                await self._stage(run, "timeline", self._timeline_data, run)
            await _swallow(self._evaluate(run))
            await _swallow(self._insights(run))
        else:
            self._skip(run, "evaluate", "needs the fingerprint")
            self._skip(run, "insights", "needs the fingerprint")
        await _swallow(self._persist(run))

    # -- stage visuals (never fail a run: a broken visual shows its error in its own panel) --------
    async def _stage(self, run: Run, key: str, fn, *args) -> None:
        run.stage_status[key] = "running"
        run.stages_rev += 1
        run.touch()
        t0 = time.monotonic()
        try:
            out = await asyncio.to_thread(fn, *args)
            stage, assets = out if isinstance(out, tuple) else (out, {})
            stage["seconds"] = round(time.monotonic() - t0, 2)
            run.assets.update(assets)
            run.stages[key] = stage
            run.stage_status[key] = "ready"
        except Exception as e:
            log.warning("run %s stage %s failed: %s", run.id, key, e)
            run.stages[key] = {"error": errors.safe_error(e, 1500)}
            run.stage_status[key] = "failed"
        run.stages_rev += 1
        run.touch()

    async def _viz_base(self, run: Run) -> None:
        c = run.creative
        await self._stage(run, "input", stages.input_stage, run.local_path, c)
        if c["media_type"] == "image":
            await self._stage(run, "model_input", _image_model_input, run.local_path, c.get("mime_type"))
        else:
            await self._stage(run, "model_input", stages.video_model_input, run.model_input_path, c)
        await self._stage(run, "request", _request_data, run.model_input_path, c, self.s, run.prompt, run.audio_facts)
        if c["media_type"] == "video" and c.get("duration_s"):
            await self._stage(run, "filmstrip", _filmstrip_data, run.local_path, c["duration_s"])

    def _hybrid(self, run: Run) -> bool:
        """Hybrid frames mode for this run: a video sent as frames (an image-only model) with the tools' audio facts."""
        return (run.creative.get("media_type") == "video" and self.s.audio_facts
                and fpm.resolve_video_mode(self.s.video_mode, self.s.model) == "frames")

    async def _measure_branch(self, run: Run, base: asyncio.Task) -> None:
        if run.steps["measure"].status not in ("done", "failed"):  # hybrid frames mode measured before the model
            await _swallow(self._measure(run))
        await base
        if run.steps["measure"].status != "done":
            return
        await self._stage(run, "colour", _colour_data, run)
        if run.creative["media_type"] == "video":
            await self._stage(run, "shots", _shots_data, run)
            await self._stage(run, "audio", _audio_data, run)

    @staticmethod
    def _timeline_data(run: Run) -> dict:
        by = {r["feature_name"]: r for r in run.model_rows}
        return stages.timeline_stage(run.creative["duration_s"], by, run.details.get("transitions") or [],
                                     run.details.get("transcript"))

    async def _store(self, run: Run) -> None:
        c = run.creative
        async with self.step(run, "store") as s:
            if run.kind == "library":
                path = await asyncio.to_thread(self.backend.library_file, c)
                d = self.run_dir(run.id)
                run.local_path = path
                info = await asyncio.to_thread(_info, path, c["media_type"], self.s)
                c.update({"has_audio": info.get("has_audio"), "video_codec": info.get("video"),
                          "audio_codec": info.get("audio")})
                s.notes.append(f"source already governed in Unity Catalog: {c.get('volume_path')}")
            else:
                d = self.run_dir(run.id)
                if c.get("volume_path"):
                    await asyncio.to_thread(self.backend.put_file, c["volume_path"], run.local_path)
                    s.notes.append(f"uploaded to {c['volume_path']} (Files API, app identity)")
                else:
                    s.notes.append("no uploads volume configured: kept locally only")
            run.model_input_path = run.local_path
            if c["media_type"] == "video":
                reason = await asyncio.to_thread(media.needs_transcode, run.local_path, c["mime_type"],
                                                 {"video": c.get("video_codec"), "audio": c.get("audio_codec")}, self.s)
                if reason:
                    dst = os.path.join(d, "model_input.mp4")
                    t0 = time.monotonic()
                    await asyncio.to_thread(media.transcode, run.local_path, dst)
                    run.model_input_path = run.preview_path = dst
                    c["model_input"] = {"reason": reason, "size_bytes": os.path.getsize(dst),
                                        "seconds": round(time.monotonic() - t0, 1)}
                    s.notes.append(f"transcoded for the model ({reason}): {os.path.getsize(dst) / 1e6:.1f} MB "
                                   f"in {time.monotonic() - t0:.1f} s")
                    if self.s.uploads_dir:
                        vp = f"{self.s.uploads_dir}/{run.id}/model_input.mp4"
                        await asyncio.to_thread(self.backend.put_file, vp, dst)
                        c["model_input"]["volume_path"] = vp
                    if os.path.getsize(dst) > self.s.max_video_bytes:
                        raise RuntimeError(f"transcoded video is {os.path.getsize(dst) / 1e6:.1f} MB, above the "
                                           f"{self.s.max_video_bytes // 2**20} MB inline limit for the model")
                else:
                    s.notes.append("MP4 / H.264 already: sent to the model as is")
            if run.preview_path is None:
                run.preview_path = run.local_path
            dims = f"{c.get('width')}x{c.get('height')}" if c.get("width") else ""
            dur = f", {c['duration_s']:.1f} s" if c.get("duration_s") else ""
            audio = (", audio" if c.get("has_audio") else ", no audio") if c["media_type"] == "video" else ""
            s.summary = f"{c['media_type']} {dims}{dur}{audio}, {c.get('size_bytes', 0) / 1e6:.1f} MB"

    async def _fingerprint(self, run: Run) -> None:
        c = run.creative
        async with self.step(run, "fingerprint") as s:
            with open(run.model_input_path, "rb") as fh:
                data = fh.read()
            creative = {"creative_id": c["creative_id"], "media_type": c["media_type"],
                        "mime_type": "video/mp4" if c["media_type"] == "video" else c.get("mime_type"),
                        "duration_s": c.get("duration_s")}
            rows, frun, capture = await asyncio.to_thread(self.backend.fingerprint, creative, data, run.prompt,
                                                          run.audio_facts)
            run.view["fingerprint_run"] = {k: results._clean(v) for k, v in frun.items()}
            if (capture or {}).get("raw_text") is not None:  # shown even when parsing failed
                run.stages["response"] = stages.response_stage(rows, capture["raw_text"], capture.get("finish_reason"),
                                                               run.view["fingerprint_run"])
                run.stage_status["response"] = "ready" if rows else "failed"
                run.stages_rev += 1
            if frun.get("status") != "ok":
                raise RuntimeError(frun.get("error") or "extraction failed")
            run.model_rows = rows
            run.view["fingerprint"] = results.fingerprint_view(rows, c["media_type"])
            n = run.view["fingerprint"]["counts"]
            tokens = ""
            if frun.get("total_tokens") is not None:
                tokens = (f"; {frun['total_tokens']:,} tokens ({frun.get('prompt_tokens') or 0:,} in / "
                          f"{frun.get('completion_tokens') or 0:,} out)")
            s.summary = (f"{n['applicable']} applicable · {n['not_applicable']} not applicable · {n['unknown']} unknown"
                         f" · {n['approximate']} approximate; model latency {frun.get('latency_s', 0):.1f} s{tokens}")
            rp = run.prompt
            where = f"registry version {rp.version} (@{rp.alias})" if rp and rp.uri else "from code"
            if run.audio_facts is not None:
                s.notes.append("hybrid frames mode: the model saw still frames plus the tools' transcript and audio "
                               "measurements, not the video's sound; energy, tempo and speech rate are the tools' values")
            s.notes.append(f"{self.s.model}, video_mode={frun.get('video_mode') or 'image'}, prompt "
                           f"{frun.get('prompt_version') or tx.PROMPT_VERSION} ({where}, hash {frun.get('prompt_hash')})"
                           + (f"; {rp.note}" if rp and rp.note else ""))

    async def _measure(self, run: Run) -> None:
        c = run.creative
        async with self.step(run, "measure") as s:
            tools = tuple(t for t in measure.MEASURABLE_FEATURES if tx.FEATURES_BY_NAME[t].applies_to(c["media_type"]))
            if "speech_rate" in tools:
                ok, detail = await asyncio.to_thread(self.warmup.speech_ready)
                if not ok:
                    tools = tuple(t for t in tools if t != "speech_rate")
                    s.notes.append(f"speech rate not measured: {detail or 'speech-to-text unavailable'}")
            details: dict = {}
            errors: list = []
            rows = await asyncio.to_thread(self.backend.measure, run.local_path, c["creative_id"], c["media_type"],
                                           tools, details, errors)
            for e in errors:
                s.notes.append(f"{e.get('tool')} failed: {e.get('error')}")
            run.measured_rows = rows
            run.details = details
            run.view["measured"] = {"rows": [_measured_card(r, c["media_type"]) for r in rows],
                                    "details": _measure_details(details), "method_version": measure.METHOD_VERSION,
                                    "tools": list(tools)}
            if not rows and errors:
                raise RuntimeError("; ".join(f"{e.get('tool')}: {e.get('error')}" for e in errors)[:1500])
            s.summary = (f"{len(rows)} measured reference{'s' if len(rows) != 1 else ''}: "
                         + ", ".join(tx.FEATURES_BY_NAME[r['feature_name']].label.lower() for r in rows)
                         if rows else "no measurable feature for this media type")

    async def _evaluate(self, run: Run) -> None:
        c = run.creative
        async with self.step(run, "evaluate") as s:
            lib_eval = await asyncio.to_thread(_safe, self.backend.library_eval, None, s.notes, "fingerprint_eval")
            coverage = await asyncio.to_thread(_safe, self.backend.eval_coverage, None, s.notes, "coverage")
            refs = list(run.measured_rows)
            people = []
            if run.kind == "library":  # people's and the dataset's labels for this creative: what a prompt is judged on
                people = await asyncio.to_thread(
                    _safe, lambda: [r for r in _rows_for(self.backend.library_rows("reference"), c["creative_id"])
                                    if r.get("source") in ("human", "dataset")], [], s.notes, "human / dataset labels")
                refs += people
            ev = results.evaluation_view(run.model_rows, refs, c["media_type"], lib_eval, coverage, live=True)
            if people:
                n_live = sum(r["reference_source"] == "measured" for r in ev["rows"])
                by = {src: sum(r["reference_source"] == src for r in ev["rows"]) for src in ("human", "dataset")}
                stored = " and ".join(f"{n} {src}" for src, n in by.items() if n)
                ev["coverage_note"] = (f"{n_live} reference{'s' if n_live != 1 else ''} measured live with tools, plus "
                                       f"the {stored} label{'s' if sum(by.values()) != 1 else ''} stored for this "
                                       "creative (what a prompt version is judged on); the other features are model "
                                       "estimates only.")
            if run.kind == "library":
                stored = await asyncio.to_thread(_safe, lambda: _rows_for(self.backend.library_rows("fingerprint"),
                                                                        c["creative_id"]), [], s.notes, "stored fingerprint")
                ev["stability"] = _stability(stored, run.model_rows)
            run.view["evaluation"] = ev
            if run.steps["measure"].status == "failed":
                s.notes.append("measurement failed: nothing to compare against")
            s.summary = ev["headline"] if ev["n_reference"] else "no measured reference to compare against"

    async def _insights(self, run: Run) -> None:
        c = run.creative
        async with self.step(run, "insights") as s:
            affinity = await asyncio.to_thread(self.backend.affinity)
            segs = await asyncio.to_thread(_safe, self.backend.segments, None, s.notes, "audience_segments")
            fit, fit_source = (None, None)
            if c.get("library_id"):  # a re-run of a library creative: its batch scores
                fit, fit_source = await asyncio.to_thread(library_fit, self.backend, c["library_id"], s.notes)
            else:                    # an upload: the serving endpoint (@champion), statistics if it is cold
                fit, fit_source = await asyncio.to_thread(upload_fit, self.backend, run.model_rows, c, segs,
                                                          self.s.kpis, s.notes)
            view = await asyncio.to_thread(results.insights_view, run.model_rows, c["media_type"], c["creative_id"],
                                           affinity, segs, self.s.kpis, model_fit=fit, fit_source=fit_source)
            run.view["insights"] = view
            top = [f"{b['label']}: {b['segments'][0]['segment_name']}" for b in view["kpis"] if b["segments"]]
            s.summary = ("top segment " + "; ".join(top)) if top else "no segment could be scored"

    async def _persist(self, run: Run) -> None:
        async with self.step(run, "persist") as s:
            if not self.s.uploads_dir:
                s.status, s.summary = "skipped", "no uploads volume configured"
                return
            path = f"{self.s.uploads_dir}/{run.id}/result.json"
            doc = {**run.to_dict(), "model_rows": run.model_rows, "measured_rows": run.measured_rows,
                   "stages": run.stages, "saved_at": now_iso()}
            await asyncio.to_thread(self.backend.put_bytes, path, to_json(doc))
            run.view["persisted"] = {"result_json": path}
            s.notes.append(f"result.json -> {path}")
            try:
                res = await asyncio.to_thread(self.backend.insert_fingerprints, run.model_rows, run.id, run.uploaded_by)
            except Exception as e:  # grants or table missing: volume JSON is enough
                res = {"status": "skipped", "reason": errors.safe_error(e, 400)}
            run.view["persisted"]["table"] = res
            if res.get("status") == "inserted":
                s.notes.append(f"{res['rows']} rows -> {res['table']}")
                s.summary = f"result.json + {res['rows']} rows in app_fingerprints"
            else:
                s.notes.append(f"app_fingerprints insert skipped: {res.get('reason')}")
                s.summary = "result.json written (table insert skipped)"


# ---- stage data (pure functions of the run's files and details; run in threads) ---------------------
def _image_model_input(path: str, mime: Optional[str]):
    with open(path, "rb") as fh:
        return stages.image_model_input(fh.read(), mime)


def _request_data(path: str, c: dict, settings: Settings, prompt: Any = None, audio_facts: Optional[dict] = None) -> dict:
    with open(path, "rb") as fh:
        data = fh.read()
    mime = "video/mp4" if c["media_type"] == "video" else c.get("mime_type")
    return stages.request_stage(c["media_type"], data, mime, c.get("duration_s"), settings.model, settings.video_mode,
                                prompt=prompt, audio_facts=audio_facts)


def _filmstrip_data(path: str, duration_s: float):
    frames, assets = stages.filmstrip(path, duration_s)
    return {"frames": frames, "n": len(frames)}, assets


def _measured_by_name(run: Run) -> dict:
    return {r["feature_name"]: r for r in run.measured_rows}


def _colour_data(run: Run):
    m = _measured_by_name(run).get("dominant_color_tone") or {}
    # the probed duration, exactly as measure sampled its colour frames (manifest durations can differ in the 3rd decimal)
    duration = (run.details.get("probe") or {}).get("duration_s") or run.creative.get("duration_s")
    return stages.colour_stage(run.local_path, run.creative["media_type"], duration, run.details.get("color"),
                               m.get("raw_value"))


def _shots_data(run: Run) -> dict:
    strip = (run.stages.get("filmstrip") or {}).get("frames") or []
    model = {r["feature_name"]: r for r in run.model_rows}.get("scene_cut_velocity")
    return stages.shots_stage(run.creative["duration_s"], run.details.get("transitions") or [], strip,
                              _measured_by_name(run).get("scene_cut_velocity"), model)


def _audio_data(run: Run) -> dict:
    return stages.audio_stage(run.local_path, bool(run.creative.get("has_audio")), run.details.get("audio"),
                              run.details.get("transcript"), _measured_by_name(run),
                              {r["feature_name"]: r for r in run.model_rows})


async def _swallow(coro) -> None:
    with contextlib.suppress(StepFailed):
        await coro


def _info(path: str, media_type: str, settings: Settings) -> dict:
    return media.image_info(path) if media_type == "image" else media.video_info(path, settings)


def _measured_card(r: dict, media_type: str) -> dict:
    f = tx.FEATURES_BY_NAME[r["feature_name"]]
    return {"feature_name": f.name, "label": f.label, "applicability": r.get("applicability"),
            "value": results.format_value(f.name, media_type, r.get("raw_value"), r.get("numeric_value"),
                                          r.get("applicability")),
            "evidence": r.get("evidence"), "tool": r.get("model"), "confidence": results._num(r.get("confidence"))}


def _measure_details(d: dict) -> dict:
    out: dict = {}
    if d.get("transitions") is not None:
        out["cuts"] = {"shots": d.get("shots"), "boundaries": d.get("transitions")[:80]}
    if d.get("color"):
        out["color"] = d["color"]
    if d.get("audio"):
        out["audio"] = {k: results._clean(v) for k, v in d["audio"].items()}
    t = d.get("transcript")
    if t:
        out["transcript"] = {"text": (t.get("text") or "")[:2000], "language": t.get("language"),
                             "word_count": t.get("word_count"), "speech_s": t.get("speech_s"), "model": t.get("model")}
    return out


def _stability(stored: list[dict], live: list[dict]) -> Optional[dict]:
    """Live re-run vs the stored fingerprint of the same model: identical banded levels per feature."""
    if not stored or not live:
        return None
    import pandas as pd
    from creative_intel import insights

    def levels(rows, tag):
        df = results.frame(rows)
        df["creative_id"], df["source"] = tag, "model"
        return insights.feature_levels(df).set_index("feature_name")["feature_value"]

    a, b = levels(stored, "stored"), levels(live, "live")
    joined = pd.concat([a.rename("stored"), b.rename("live")], axis=1)
    changed = joined[joined["stored"] != joined["live"]]
    return {"n_same": int(len(joined) - len(changed)), "n": int(len(joined)),
            "changed": [{"feature_name": k, "label": tx.FEATURES_BY_NAME[k].label, "stored": v["stored"],
                         "live": v["live"]} for k, v in changed.iterrows()]}

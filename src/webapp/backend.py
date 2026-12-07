"""Data and service access for the app: SQL warehouse, UC volumes (Files API), Unity Gateway model, Genie.

``RealBackend`` runs as the app's service principal: ``WorkspaceClient()`` / ``Config()`` pick up the
injected OAuth credentials (no token is read, stored or logged here). Warehouse reads use
``databricks-sql-connector`` with the SDK credentials provider; small demo tables are cached in memory.
``webapp.mock_backend.MockBackend`` implements the same methods for local UI development and tests.
"""

from __future__ import annotations

import io
import itertools
import json
import logging
import os
import threading
import time
from datetime import datetime, timezone
from typing import Any, Callable, Optional

import pandas as pd

from creative_intel import fingerprint, gateway, measure, prompt_registry
from creative_intel import prompt_variants as pv
from creative_intel import taxonomy as tx

from . import errors
from .settings import (AUDIENCE_FIT_ENDPOINT, AUDIENCE_FIT_MODEL, EXPERIMENTS, JOBS, READ_TABLES, WRITE_TABLES,
                       Settings, volume_parts)

log = logging.getLogger(__name__)
# display_name in resources/creative_intel.dashboard.yml (development mode adds a "[dev <user>] " prefix)
DASHBOARD_TITLE = "Creative Intelligence - fingerprint, evaluation and audience insights"

MANIFEST_COLUMNS = ("creative_id, brand, product_category, campaign_name, media_type, format, width, height, "
                    "duration_s, file_name, mime_type, size_bytes, title, description, collection, source_url, "
                    "license, license_url, attribution, credit, rights_notes, volume_path")
APP_TABLE = "app_fingerprints"
APP_COLUMNS = tuple(tx.FINGERPRINT_COLUMNS) + ("run_id", "uploaded_by")
_DDL_TYPES = dict(c.strip().split(" ")[:2] for c in tx.FINGERPRINT_DDL.split(","))
_DDL_TYPES.update(run_id="STRING", uploaded_by="STRING")


class Cache:
    """Tiny thread-safe TTL memo: one in-flight load per key."""

    def __init__(self) -> None:
        self._data: dict[str, tuple[float, Any]] = {}
        self._locks: dict[str, threading.Lock] = {}
        self._guard = threading.Lock()

    def get(self, key: str, ttl_s: float, load: Callable[[], Any]) -> Any:
        hit = self._data.get(key)
        if hit and time.monotonic() - hit[0] < ttl_s:
            return hit[1]
        with self._guard:
            lock = self._locks.setdefault(key, threading.Lock())
        with lock:
            hit = self._data.get(key)
            if hit and time.monotonic() - hit[0] < ttl_s:
                return hit[1]
            value = load()
            self._data[key] = (time.monotonic(), value)
            return value

    def clear(self) -> None:
        self._data.clear()


class RealBackend:
    name = "databricks"

    def __init__(self, settings: Settings):
        self.s = settings
        self.cache = Cache()
        self._w = None
        self._client = None
        self._wlock = threading.Lock()
        self._file_locks: dict[str, threading.Lock] = {}
        self._registry = None
        self._prompts: dict[str, tuple] = {}  # alias -> (resolved at, ttl, ResolvedPrompt)
        os.makedirs(os.path.join(settings.work_dir, "library"), exist_ok=True)

    # ---- clients ---------------------------------------------------------------------------------
    @property
    def w(self):
        if self._w is None:
            with self._wlock:
                if self._w is None:
                    from databricks.sdk import WorkspaceClient
                    from databricks.sdk.core import Config

                    self._w = WorkspaceClient(config=Config(http_timeout_seconds=300))
        return self._w

    def _openai(self):
        if self._client is None:
            self._client = gateway.openai_client(self.w, timeout=300.0)
        return self._client

    def query(self, statement: str, params: Optional[dict] = None) -> pd.DataFrame:
        if not self.s.warehouse_id:
            raise RuntimeError("No SQL warehouse configured (DATABRICKS_WAREHOUSE_ID from the sql-warehouse resource)")
        from databricks import sql

        cfg = self.w.config
        host = cfg.host.replace("https://", "").replace("http://", "").rstrip("/")
        with sql.connect(server_hostname=host, http_path=f"/sql/1.0/warehouses/{self.s.warehouse_id}",
                         credentials_provider=lambda: cfg.authenticate) as conn:
            with conn.cursor() as cur:
                cur.execute(statement, params or None)
                if not cur.description:
                    return pd.DataFrame()
                cols = [d[0] for d in cur.description]
                return pd.DataFrame([tuple(r) for r in cur.fetchall()], columns=cols)

    # ---- library tables (cached) -----------------------------------------------------------------
    def library(self) -> list[dict]:
        def load():
            df = self.query(f"SELECT {MANIFEST_COLUMNS} FROM {self.s.table('creative_manifest')} ORDER BY creative_id")
            return df.astype(object).where(df.notna(), None).to_dict("records")

        return self.cache.get("manifest", 600, load)

    def library_item(self, creative_id: str) -> Optional[dict]:
        return next((c for c in self.library() if c["creative_id"] == creative_id), None)

    def library_rows(self, kind: str) -> pd.DataFrame:
        """All rows of a small per-creative table: ``fingerprint``, ``reference``, ``recs``, ``transcripts``."""
        q = {
            "fingerprint": (f"SELECT * FROM {self.s.table('creative_fingerprint')} WHERE model = :model", {"model": self.s.model}),
            "reference": (f"SELECT * FROM {self.s.table('creative_reference_labels')}", None),
            "recs": (f"SELECT creative_id, kpi, segment_id, score, expected_index, n_levels, top_drivers, `rank` "
                     f"FROM {self.s.table('creative_segment_recommendations')} WHERE fingerprint_source = 'model'", None),
            "transcripts": (f"SELECT creative_id, text, language, word_count, speech_s, model "
                            f"FROM {self.s.table('creative_transcripts')}", None),
        }[kind]
        return self.cache.get(f"rows:{kind}", 600, lambda: self.query(*q))

    def affinity(self) -> pd.DataFrame:
        return self.cache.get("affinity", 1800, lambda: self.query(
            f"SELECT segment_id, segment_name, kpi, feature_name, feature_value, feature_category, lift, lift_pct, "
            f"z_score, effect, index_vs_all, index_z, conditional_index, group_baseline_index, n_creatives, impressions "
            f"FROM {self.s.table('audience_feature_affinity')} WHERE fingerprint_source = 'model'"))

    def segments(self) -> pd.DataFrame:
        return self.cache.get("segments", 1800, lambda: self.query(f"SELECT * FROM {self.s.table('audience_segments')}"))

    def library_eval(self) -> pd.DataFrame:
        return self.cache.get("eval", 1800, lambda: self.query(
            f"SELECT feature_name, media_type, reference_source, metric, value, n, evaluated_at "
            f"FROM {self.s.table('fingerprint_eval')} WHERE model = :model", {"model": self.s.model}))

    def eval_coverage(self) -> pd.DataFrame:
        return self.cache.get("coverage", 1800, lambda: self.query(
            f"SELECT feature_name, n_creatives, n_measured, n_human, n_dataset, status "
            f"FROM {self.s.table('fingerprint_eval_coverage')} WHERE model = :model", {"model": self.s.model}))

    def campaign_story(self) -> Optional[dict]:
        def load():
            df = self.query(f"SELECT headline, total_spend, creatives FROM {self.s.table('campaign_story')} LIMIT 1")
            return df.astype(object).where(df.notna(), None).to_dict("records")[0] if len(df) else None

        return self.cache.get("story", 1800, load)

    def freshness(self) -> dict:
        def load():
            tables = ["creative_manifest", "creative_fingerprint", "creative_reference_labels", "fingerprint_eval",
                      "audience_feature_affinity", "creative_segment_recommendations", "campaign_performance"]
            names = ", ".join(f"'{t}'" for t in tables)
            df = self.query(f"SELECT table_name, last_altered FROM `{self.s.catalog}`.information_schema.tables "
                            f"WHERE table_schema = :schema AND table_name IN ({names})", {"schema": self.s.schema})
            fp = self.query(f"SELECT max(extracted_at) AS t FROM {self.s.table('creative_fingerprint')} "
                            f"WHERE model = :model", {"model": self.s.model})
            out = {r["table_name"]: _iso(r["last_altered"]) for r in df.to_dict("records")}
            out["fingerprint_extracted_at"] = _iso(fp["t"].iloc[0]) if len(fp) else None
            return out

        return self.cache.get("freshness", 900, load)

    def identity(self) -> dict:
        def load():
            me = self.w.current_user.me()
            return {"display_name": me.display_name, "user_name": me.user_name, "id": me.id,
                    "kind": "service principal" if os.getenv("DATABRICKS_CLIENT_ID") else "user"}

        return self.cache.get("identity", 3600, load)

    # ---- User persona (user_api.py): metric view KPIs, insight tables, Genie ------------------------
    def kpi_frame(self, dims: tuple = (), filters: Optional[dict] = None, dates: Optional[tuple] = None) -> pd.DataFrame:
        """``campaign_kpis`` measures grouped by ``dims`` (user_api.DIMS keys), filter values bound as parameters;
        ``dates`` limits it to a period (first day, last day)."""
        from . import user_api

        f = user_api.clean_filters(filters)
        sql, params = user_api.kpi_sql(self.s.table(user_api.METRIC_VIEW), dims, f, dates)
        key = "kpi:" + json.dumps([list(dims), sorted(f.items()), list(dates or [])])
        return self.cache.get(key, 300, lambda: self.query(sql, params))

    # ---- the metric-view layer (src/metric_views; webapp/insight_views.py builds the SQL) ------------------------
    def _mv(self, view: str, dims, measures, filters: Optional[dict] = None, quarter: Optional[str] = None,
            levels=None, **kw) -> pd.DataFrame:
        from . import insight_views as iv

        sql, params = iv.mv_sql(self.s.table(view), dims, measures, filters or {}, quarter, levels, **kw)
        key = "mv:" + json.dumps([sql, sorted(params.items())])
        return self.cache.get(key, 300, lambda: self.query(sql, params))

    def feature_metrics(self, kpi: str, filters: Optional[dict] = None, quarter: Optional[str] = None,
                        by_segment: bool = False, levels=None) -> pd.DataFrame:
        """``feature_performance_metrics`` per feature level (x audience): KPI value, lift vs the channel x placement
        baseline (and vs the audience's own baseline), creatives and the KPI's denominator volume."""
        from . import insight_views as iv

        dims = [("feature", "Feature"), ("level", "Level")]
        if by_segment:
            dims = [("segment", "Segment Name"), ("segment_id", "Segment ID")] + dims
        return self._mv(iv.FEATURE_MV, dims, iv.feature_measures(kpi, by_segment), filters, quarter, levels)

    def selection_lift(self, kpi: str, filters: Optional[dict] = None, quarter: Optional[str] = None) -> Optional[float]:
        """The selection's own lift vs the channel x placement baseline (``creative_performance_metrics``, no fan-out)."""
        from . import insight_views as iv

        d = self._mv(iv.CREATIVE_MV, [], [("lift", f"{iv.KPI_NAMES[kpi]} Lift")], filters, quarter)
        return iv._num(d["lift"].iloc[0]) if len(d) else None

    def creative_metrics(self, kpi: str, filters: Optional[dict] = None, quarter: Optional[str] = None) -> pd.DataFrame:
        from . import insight_views as iv

        dims = [("creative_id", "Creative ID"), ("creative_title", "Creative Title"), ("brand", "Brand"),
                ("media_type", "Media Type"), ("platform_fit", "Platform Fit")]
        return self._mv(iv.CREATIVE_MV, dims, iv.creative_measures(kpi), filters, quarter)

    def feature_levels_model(self) -> pd.DataFrame:
        """Each library creative's applicable levels (model fingerprint), for the traits next to a creative."""
        return self.cache.get("levels_model", 1800, lambda: self.query(
            f"SELECT creative_id, feature_name, feature_value FROM {self.s.table('creative_feature_levels')} "
            f"WHERE fingerprint_source = 'model' AND status = 'applicable'"))

    def library_stats(self, filters: Optional[dict] = None) -> tuple[dict, pd.DataFrame]:
        from . import insight_views as iv

        f = {k: v for k, v in (filters or {}).items() if k in ("brand", "media_type")}
        stats = self._mv(iv.LIBRARY_MV, [], [("creatives", "Creatives"), ("videos", "Videos"), ("images", "Images"),
                                             ("vertical", "Vertical Creatives"), ("fingerprinted", "Fingerprinted"),
                                             ("human_labelled_share", "Human Labelled Share")], f, segment=False,
                         filter_dims={"brand": "Brand", "media_type": "Media Type"})
        quality = self._mv(iv.QUALITY_MV, [("feature", "Feature")], [("labels_scored", "Labels Scored")])
        return (stats.iloc[0].to_dict() if len(stats) else {}), quality

    def filter_options(self) -> tuple[pd.DataFrame, pd.DataFrame]:
        mv = self.s.table("campaign_kpis")

        def load():
            combos = self.query(f"SELECT `Brand` AS brand, `Channel` AS channel, `Segment ID` AS segment_id, "
                                f"`Segment Name` AS segment, `Media Type` AS media_type, MEASURE(`Spend`) AS spend "
                                f"FROM {mv} GROUP BY ALL")
            dates = self.query(f"SELECT `Date` AS date, MEASURE(`Impressions`) AS impressions FROM {mv} GROUP BY ALL")
            return combos, dates

        return self.cache.get("kpi_filters", 1800, load)

    def feature_lift(self) -> pd.DataFrame:
        return self.cache.get("feature_lift", 1800, lambda: self.query(
            f"SELECT kpi, feature_name, feature_value, feature_category, lift, lift_pct, z_score, effect, n_creatives, "
            f"impressions FROM {self.s.table('feature_lift')} WHERE fingerprint_source = 'model'"))

    def ask_genie(self, question: str, conversation_id: Optional[str] = None, timeout_s: float = 90.0) -> dict:
        """One question to the Genie space (Conversation API, REST so it works on any SDK version), as the app's
        identity; polls until the message completes, then fetches the first query attachment's result."""
        from . import user_api

        space = self.s.genie_space_id
        if not space:
            return {"error": "No Genie space configured (CI_GENIE_SPACE_ID from the genie-space resource)"}
        api, base = self.w.api_client, f"/api/2.0/genie/spaces/{space}"
        if conversation_id:
            m = api.do("POST", f"{base}/conversations/{conversation_id}/messages", body={"content": question})
            cid, mid = conversation_id, m.get("message_id") or m.get("id")
        else:
            m = api.do("POST", f"{base}/start-conversation", body={"content": question})
            cid, mid = m["conversation_id"], m["message_id"]
        deadline, msg = time.monotonic() + timeout_s, {}
        while time.monotonic() < deadline:
            msg = api.do("GET", f"{base}/conversations/{cid}/messages/{mid}")
            if msg.get("status") in ("COMPLETED", "FAILED", "CANCELLED", "QUERY_RESULT_EXPIRED"):
                break
            time.sleep(1.5)
        out = {"conversation_id": cid, "message_id": mid, "space_id": space}
        status = msg.get("status")
        if status != "COMPLETED":
            err = (msg.get("error") or {}).get("error") if isinstance(msg.get("error"), dict) else msg.get("error")
            return {**out, "error": f"Genie {status or 'timed out'}{': ' + str(err)[:500] if err else ''}"}
        result = None
        q = next((a for a in msg.get("attachments") or [] if (a.get("query") or {}).get("query")), None)
        if q and q.get("attachment_id"):
            try:
                result = api.do("GET", f"{base}/conversations/{cid}/messages/{mid}/attachments/"
                                       f"{q['attachment_id']}/query-result")
            except Exception as e:  # the answer text is still useful without the table
                log.info("genie query result unavailable: %s", e)
        return {**out, **user_api.parse_genie(msg, result)}

    # ---- files ------------------------------------------------------------------------------------
    def library_file(self, creative: dict) -> str:
        """Local copy of a library creative (downloaded once from the creatives volume)."""
        local = os.path.join(self.s.work_dir, "library", os.path.basename(creative["file_name"]))
        if os.path.exists(local):
            return local
        with self._wlock:
            lock = self._file_locks.setdefault(local, threading.Lock())
        with lock:
            if not os.path.exists(local):
                resp = self.w.files.download(creative["volume_path"])
                tmp = local + ".part"
                with open(tmp, "wb") as fh:
                    while True:
                        chunk = resp.contents.read(1 << 20)
                        if not chunk:
                            break
                        fh.write(chunk)
                os.replace(tmp, local)
        return local

    def put_file(self, volume_path: str, local_path: str) -> None:
        with open(local_path, "rb") as fh:
            self.w.files.upload(volume_path, fh, overwrite=True)

    def put_bytes(self, volume_path: str, data: bytes) -> None:
        self.w.files.upload(volume_path, io.BytesIO(data), overwrite=True)

    def get_bytes(self, volume_path: str) -> Optional[bytes]:
        try:
            return self.w.files.download(volume_path).contents.read()
        except Exception:  # missing file (NotFound) or no access: caller regenerates
            return None

    # ---- prompt version (MLflow Prompt Registry) ---------------------------------------------------
    def _prompt_registry(self):
        if self._registry is None:
            with self._wlock:
                if self._registry is None:
                    self._registry = prompt_registry.Registry(cache_ttl_s=0)  # this class caches (prompt_cache_s)
        return self._registry

    def prompt(self, ref: Optional[str] = None, fallback: str = pv.BASELINE) -> "prompt_registry.ResolvedPrompt":
        """A prompt version by alias, name or number (default ``CI_PROMPT_ALIAS``: ``@production``), reused for
        ``prompt_cache_s``. If the registry cannot be read, the code's ``fallback`` version with a note saying why,
        retried after a minute: live runs keep working and their rows name the version actually sent."""
        ref = str(ref or self.s.prompt_alias)
        hit = self._prompts.get(ref)
        if hit and time.monotonic() - hit[0] < hit[1]:
            return hit[2]
        rp = prompt_registry.resolve_or_code(self.s.prompt_name, ref, self._prompt_registry, fallback=fallback)
        ttl = self.s.prompt_cache_s if rp.source == prompt_registry.REGISTRY else 60.0
        self._prompts[ref] = (time.monotonic(), ttl, rp)
        return rp

    def prompts(self) -> list[dict]:
        """Every registered version (newest first) for the app's prompt picker; cached like the alias."""
        return self.cache.get("prompt_versions", self.s.prompt_cache_s,
                              lambda: prompt_registry.list_versions(self.s.prompt_name, self._prompt_registry()))

    def prompt_check(self) -> tuple[str, str]:
        """Self-check: resolve the configured alias now (no cache)."""
        rp = prompt_registry.resolve(self.s.prompt_name, self.s.prompt_alias, self._prompt_registry())
        return "ok", f"{rp.variant} · version {rp.version} · {rp.uri}" + (" · DRIFT vs the registered text" if rp.drift else "")

    # ---- model, measurement ----------------------------------------------------------------------
    def fingerprint(self, creative: dict, data: bytes,
                    prompt: Optional["prompt_registry.ResolvedPrompt"] = None,
                    audio_facts: Optional[dict] = None) -> tuple[list[dict], dict, dict]:
        """``fingerprint.extract_one`` with the given prompt version (default ``@production``) through a recording
        client: also returns the raw answer for the stage view. ``audio_facts``: hybrid frames mode (the tools'
        soundtrack facts, see ``fingerprint.audio_facts``)."""
        prompt = prompt or self.prompt()
        rec = RecordingClient(self._openai())
        rows, run = fingerprint.extract_one(rec, self.s.model, creative, data, video_mode=self.s.video_mode, retries=2,
                                            audio_facts=audio_facts, **prompt.extract_kwargs())
        return rows, run, rec.capture()

    def measure(self, path: str, creative_id: str, media_type: str, tools: tuple[str, ...],
                details: dict, errors: list) -> list[dict]:
        return measure.measure_creative(path, creative_id, media_type, tools, whisper_model=self.s.whisper_model,
                                        details=details, errors=errors)

    # ---- audience-fit model (XGBoost @champion) ------------------------------------------------------
    def audience_fit_scores(self) -> pd.DataFrame:
        """Batch scores of the library (notebook 12): creative x segment x KPI, from the @champion model."""
        return self.cache.get("audience_fit_scores", 600, lambda: self.query(
            f"SELECT creative_id, segment_id, segment_name, kpi, predicted_value, baseline_value, predicted_lift_pct, "
            f"`rank`, model_name, model_version, model_alias FROM {self.s.table('audience_fit_scores')}"))

    def audience_fit_version(self) -> Optional[str]:
        """The model version the endpoint serves (cached; endpoints serve a version, the job keeps it on @champion)."""
        def load():
            ep = self.w.serving_endpoints.get(self.s.audience_fit_endpoint)
            ents = (ep.config.served_entities if ep.config else None) or []
            return str(ents[0].entity_version) if ents else None
        return self.cache.get("audience_fit_version", 600, load)

    def audience_fit(self, rows: pd.DataFrame) -> pd.DataFrame:
        """Score model-input rows on the serving endpoint: one row per input with lift, baseline_value and
        predicted_value. Short timeout: a scale-to-zero endpoint that is still waking up raises, and the caller falls
        back to the statistics-based fit."""
        if not self.s.audience_fit_endpoint:
            raise RuntimeError("no CI_AUDIENCE_FIT_ENDPOINT configured")
        import httpx

        from creative_intel import audience_fit as af

        cfg = self.w.config
        body = rows[list(af.INPUT_COLUMNS)].astype(str).to_dict(orient="split", index=False)
        url = f"{cfg.host.rstrip('/')}/serving-endpoints/{self.s.audience_fit_endpoint}/invocations"
        r = httpx.post(url, json={"dataframe_split": {"columns": body["columns"], "data": body["data"]}},
                       headers=cfg.authenticate(), timeout=self.s.audience_fit_timeout_s)
        if r.status_code >= 400:
            raise RuntimeError(f"audience-fit endpoint returned HTTP {r.status_code}: {r.text[:300]}")
        pred = pd.DataFrame(r.json()["predictions"])
        if len(pred) != len(rows):
            raise RuntimeError(f"audience-fit endpoint returned {len(pred)} rows for {len(rows)}")
        return pred

    def insert_fingerprints(self, rows: list[dict], run_id: str, uploaded_by: Optional[str]) -> dict:
        """Append the run's fingerprint rows to ``app_fingerprints`` (only if the table exists and grants allow)."""
        if not rows:
            return {"status": "skipped", "reason": "no fingerprint rows"}
        table = self.s.table(APP_TABLE)

        def insert(columns: tuple[str, ...]) -> None:
            values, params = [], {}
            for i, r in enumerate(rows):
                ph = []
                for c in columns:
                    v = run_id if c == "run_id" else uploaded_by if c == "uploaded_by" else r.get(c)
                    if isinstance(v, float) and v != v:
                        v = None
                    params[f"p{i}_{c}"] = v
                    ph.append(f"CAST(:p{i}_{c} AS {_DDL_TYPES[c]})")
                values.append("(" + ", ".join(ph) + ")")
            self.query(f"INSERT INTO {table} ({', '.join(columns)}) VALUES " + ", ".join(values), params)

        try:
            insert(APP_COLUMNS)
        except Exception as e:  # a table created before filled_by existed (scripts/grant_app_permissions.py adds it)
            if tx.FILLED_BY_COLUMN not in str(e):
                raise
            insert(tuple(c for c in APP_COLUMNS if c != tx.FILLED_BY_COLUMN))
        return {"status": "inserted", "rows": len(rows), "table": table.replace("`", "")}

    # ---- links and read-only probes (meta.links, GET /api/selfcheck) ------------------------------
    def workspace_host(self) -> Optional[str]:
        host = self.w.config.host or os.getenv("DATABRICKS_HOST")
        return host.rstrip("/") if host else None

    def links(self) -> dict:
        return self.cache.get("links", 3600, self._links)

    def runtime_config(self) -> dict:
        """Rows of ``app_runtime_config`` (written by the setup job): key -> value. Missing table: {}."""
        from .settings import RUNTIME_CONFIG_TABLE

        try:
            df = self.query(f"SELECT key, value FROM {self.s.table(RUNTIME_CONFIG_TABLE)}")
            return {str(k): v for k, v in zip(df["key"], df["value"]) if v is not None}
        except Exception as e:  # noqa: BLE001 - optional: the env vars or "not configured" notes still apply
            log.info("runtime config unavailable: %s", e)
            return {}

    def _links(self) -> dict:
        host = self.workspace_host()
        if not host:
            return build_links(None, self.s)
        jobs, exps = self._job_urls(host), self._experiment_urls(host)
        return build_links(host, self.s, jobs=jobs.get("pipeline"), experiments=exps.get("fingerprint_eval"),
                           labeling=self._labeling_url(), dashboard=self._dashboard_url(host),
                           prompt=exps.get("human_loop"), jobs_by=jobs, experiments_by=exps)

    def _dashboard_url(self, host: str) -> Optional[str]:
        """The bundle's AI/BI dashboard, found by its display name (dev mode prefixes it), so no id is configured.
        Needs CAN_READ for the app identity (grant_app_permissions.py grants it); otherwise null."""
        if self.s.dashboard_id:
            return None  # build_links uses the configured id
        try:
            for d in itertools.islice(self.w.lakeview.list(page_size=100), 500):
                if (d.display_name or "").endswith(DASHBOARD_TITLE):
                    return f"{host}/dashboardsv3/{d.dashboard_id}"
            return None
        except Exception as e:
            log.info("dashboard link unavailable: %s", e)
            return None

    def _job_urls(self, host: str) -> dict:
        """The bundle's jobs by key (settings.JOBS), one bounded scan. A missing grant or a large workspace gives
        fewer (or no) links, never an error. The bundle may prefix names in development mode."""
        out: dict = {}
        try:
            for job in itertools.islice(self.w.jobs.list(limit=100), 300):
                name = (job.settings.name if job.settings else None) or ""
                for key, title in JOBS.items():
                    if key not in out and name.endswith(title):
                        out[key] = f"{host}/jobs/{job.job_id}"
        except Exception as e:
            log.info("job links unavailable: %s", e)
        return out

    def _experiment_urls(self, host: str) -> dict:
        """The demo's MLflow experiments by key (settings.EXPERIMENTS): fingerprint eval (notebook 03), labeling
        (06/07), prompt iteration (08; its Prompts tab moves @production) and audience fit (11/12)."""
        out: dict = {}
        prefix = (getattr(self.s, "experiment_prefix", None) or "").rstrip("-/")
        try:
            if prefix:  # this deployment's experiments by exact path (creative_intel/naming.py)
                for key, name in EXPERIMENTS.items():
                    suffix = name.split("creative-intelligence-", 1)[-1]
                    try:
                        exp = self.w.experiments.get_by_name(f"{prefix}-{suffix}").experiment
                        out[key] = f"{host}/ml/experiments/{exp.experiment_id}"
                    except Exception:  # noqa: BLE001 - not created yet, or no access
                        pass
                return out
            for exp in itertools.islice(self.w.experiments.list_experiments(max_results=100), 300):
                for key, name in EXPERIMENTS.items():
                    if key not in out and (exp.name or "").endswith("/" + name):
                        out[key] = f"{host}/ml/experiments/{exp.experiment_id}"
        except Exception as e:
            log.info("experiment links unavailable: %s", e)
        return out

    def _labeling_url(self) -> Optional[str]:
        """The labeling session's URL, from the mapping table notebook 06 writes. Missing or unreadable: null."""
        if self.s.labeling_url:
            return self.s.labeling_url
        try:
            df = self.query(f"SELECT session_url FROM {self.s.table('labeling_session_items')} "
                            f"WHERE session_url IS NOT NULL LIMIT 1")
            return str(df["session_url"].iloc[0]) if len(df) else None
        except Exception as e:
            log.info("labeling session link unavailable: %s", e)
            return None

    def list_volume(self, volume_path: str) -> str:
        """List a volume (read only): one entry is enough to prove READ_VOLUME."""
        first = next(iter(self.w.files.list_directory_contents(volume_path)), None)
        return f"listed; first entry {first.name}" if first else "listed; the volume is empty"

    def genie_metadata(self) -> dict:
        """The Genie space's metadata (read only; no question is sent)."""
        if not self.s.genie_space_id:
            raise RuntimeError("no CI_GENIE_SPACE_ID configured")
        sp = self.w.api_client.do("GET", f"/api/2.0/genie/spaces/{self.s.genie_space_id}")
        return {"space_id": sp.get("space_id") or self.s.genie_space_id, "title": sp.get("title"),
                "warehouse_id": sp.get("warehouse_id")}

    # ---- warm-up ----------------------------------------------------------------------------------
    def prefetch(self) -> None:
        """Warm the caches so library pages render from memory (each source fails independently)."""
        errors = []
        loaders = [self.library, self.affinity, self.segments, self.library_eval, self.eval_coverage,
                   self.campaign_story, self.freshness, self.identity, self.prompt] + [
            (lambda k=k: self.library_rows(k)) for k in ("fingerprint", "reference", "recs", "transcripts")]
        for load in loaders:
            try:
                load()
            except Exception as e:  # e.g. a table without a SELECT grant: that view shows a note instead
                errors.append(errors.safe_error(e, 200))
        if errors:
            raise RuntimeError(f"{len(errors)} of {len(loaders)} sources failed: " + " | ".join(errors))


class RecordingClient:
    """Wraps an OpenAI client; keeps the last chat-completions response so the app can show the raw answer.
    The request and response objects pass through unchanged (``extract_one`` does all the work)."""

    def __init__(self, client: Any):
        self._client = client
        self.responses: list = []

        class _Completions:
            def create(_self, **kwargs):  # noqa: N805 - nested proxy
                resp = client.chat.completions.create(**kwargs)
                self.responses.append(resp)
                return resp

        class _Chat:
            completions = _Completions()

        self.chat = _Chat()

    def capture(self) -> dict:
        if not self.responses:
            return {"raw_text": None, "finish_reason": None, "attempts": 0}
        resp = self.responses[-1]
        choices = fingerprint._get(resp, "choices") or []
        msg = fingerprint._get(choices[0], "message") if choices else None
        return {"raw_text": fingerprint.message_text(fingerprint._get(msg, "content")),
                "finish_reason": fingerprint._get(choices[0], "finish_reason") if choices else None,
                "attempts": len(self.responses), "response_id": fingerprint._get(resp, "id")}


def build_links(host: Optional[str], s: Settings, jobs: Optional[str] = None, experiments: Optional[str] = None,
                labeling: Optional[str] = None, dashboard: Optional[str] = None, prompt: Optional[str] = None,
                jobs_by: Optional[dict] = None, experiments_by: Optional[dict] = None) -> dict:
    """``meta.links`` for "Open in Databricks". Every value is a URL string or null (never guessed):
    ``workspace``; ``tables`` and ``volumes`` as plain maps; ``jobs`` (the pipeline job); ``mlflow_experiments`` (the
    fingerprint evaluation experiment); ``genie``, ``dashboard``, ``labeling_session`` (from CI_GENIE_SPACE_ID,
    CI_DASHBOARD_ID, CI_LABELING_URL, or the labeling session's own table when the env var is unset); ``prompt``: the
    human-loop experiment, whose Prompts tab lists the prompt's versions and moves ``@production``."""
    base = host.rstrip("/") if host else None

    def url(path: str) -> Optional[str]:
        return f"{base}{path}" if base else None

    tables = {t: (url(f"/explore/data/{s.catalog}/{s.schema}/{t}") if s.catalog and s.schema else None)
              for t in READ_TABLES + WRITE_TABLES}

    def volume(value: Optional[str]) -> Optional[str]:
        p = volume_parts(value)
        return url(f"/explore/data/volumes/{p[0]}/{p[1]}/{p[2]}") if p else None

    return {
        "workspace": base,
        "labeling_session": labeling or s.labeling_url or None,
        "genie": url(f"/genie/rooms/{s.genie_space_id}") if s.genie_space_id else None,
        "dashboard": (url(f"/dashboardsv3/{s.dashboard_id}") if s.dashboard_id else dashboard) if base else None,
        "mlflow_experiments": experiments if base else None,
        "prompt": prompt if base else None,
        "jobs": jobs if base else None,
        # every job and experiment by key (settings.JOBS / EXPERIMENTS): null when not found or not granted
        "jobs_by": {k: (jobs_by or {}).get(k) if base else None for k in JOBS},
        "experiments_by": {k: (experiments_by or {}).get(k) if base else None for k in EXPERIMENTS},
        # the audience-fit model (Unity Catalog, aliases @champion / @challenger) and its serving endpoint
        "model": url(f"/explore/data/models/{s.catalog}/{s.schema}/{AUDIENCE_FIT_MODEL}") if s.catalog and s.schema else None,
        "serving": url(f"/ml/endpoints/{s.audience_fit_endpoint or AUDIENCE_FIT_ENDPOINT}"),
        "tables": tables,
        "volumes": {"creatives": volume(s.creatives_volume), "uploads": volume(s.uploads_volume)},
    }


def _iso(v: Any) -> Optional[str]:
    if v is None or (isinstance(v, float) and v != v):
        return None
    if isinstance(v, datetime):
        return (v if v.tzinfo else v.replace(tzinfo=timezone.utc)).isoformat()
    return str(v)


def to_json(obj: Any) -> bytes:
    def default(o):
        if isinstance(o, datetime):
            return o.isoformat()
        if hasattr(o, "item"):
            return o.item()
        return str(o)

    return json.dumps(obj, default=default, indent=1).encode()

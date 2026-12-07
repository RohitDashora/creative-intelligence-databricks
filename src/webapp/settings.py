"""Runtime settings, read once from the environment.

In the deployed app every resource comes from ``app.yaml`` ``valueFrom`` (warehouse id, model service
name, Genie space id, volume names), so nothing workspace-specific is hardcoded here. Catalog and schema
are derived from the uploads volume's full name.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Optional

from creative_intel.prompt_registry import PRODUCTION, PROMPT_NAME, uc_name

MB = 1024 * 1024

IMAGE_TYPES = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp"}
VIDEO_TYPES = {".mp4": "video/mp4", ".mov": "video/quicktime"}

# Demo tables the app reads (SELECT, through the SQL warehouse) and writes (INSERT). They drive the self-check and
# the "Open in Databricks" table links (meta.links.tables). Read access is one schema-level SELECT grant
# (scripts/grant_app_permissions.py), not app resources.
READ_TABLES = ("creative_manifest", "creative_fingerprint", "creative_feature_levels", "creative_reference_labels",
               "creative_transcripts", "fingerprint_eval", "fingerprint_eval_coverage", "audience_feature_affinity",
               "audience_segments", "creative_segment_recommendations", "campaign_story", "feature_lift",
               "audience_fit_scores",
               # metric views (User persona: Overview, Dashboard, Analyze; src/metric_views)
               "campaign_kpis", "creative_library_metrics", "creative_performance_metrics",
               "feature_performance_metrics", "fingerprint_quality_metrics")
WRITE_TABLES = ("app_fingerprints",)
# Names of the bundle's jobs (resources/*.job.yml) and of the MLflow experiments the notebooks create. The bundle
# prefixes job names in development mode, so links match on the end of the name.
# key -> display name; meta.links.jobs_by / experiments_by use the keys (how.js, archmap.js).
JOBS = {"pipeline": "Creative Intelligence - multimodal fingerprint pipeline",
        "refresh_labels": "Creative Intelligence - refresh with human labels",
        "prompt_iteration": "Creative Intelligence - prompt iteration vs human labels",
        "audience_fit": "Creative Intelligence - audience-fit training",
        "audience_fit_deployment": "Creative Intelligence - audience-fit deployment"}
# One experiment per application: the fingerprint's pipeline evaluation; the human loop (labeling session, human
# labels, prompt-version evaluations, the Prompts tab where @production moves); the audience-fit model.
EXPERIMENTS = {"fingerprint_eval": "creative-intelligence-fingerprint-eval",
               "human_loop": "creative-intelligence-human-loop",
               "audience_fit": "creative-intelligence-audience-fit"}
# the human-loop experiment was the labeling experiment, renamed; runs of notebook 08 before the merge stay in
# creative-intelligence-prompt-iteration (archived, tagged so)
JOB_NAMES = tuple(JOBS.values())
EXPERIMENT_NAMES = tuple(EXPERIMENTS.values())
AUDIENCE_FIT_MODEL = "audience_fit_model"            # Unity Catalog registered model in the demo schema
AUDIENCE_FIT_ENDPOINT = "creative-intel-audience-fit"  # Model Serving endpoint serving @champion


# Things the setup job creates after the app resource is deployed (the Genie space, the audience-fit serving
# endpoint, the dashboard) cannot be app resources: their ids do not exist yet when the bundle is deployed. The setup
# job writes them to this table in the demo schema (creative_intel.runtime_config); the app reads it at start when
# the matching env var is empty.
RUNTIME_CONFIG_TABLE = "app_runtime_config"
RUNTIME_KEYS = {"genie_space_id": "genie_space_id",
                "audience_fit_endpoint": "audience_fit_endpoint", "dashboard_id": "dashboard_id",
                "labeling_url": "labeling_url", "experiment_prefix": "experiment_prefix"}


def with_runtime_config(s: "Settings", values: dict) -> "Settings":
    """Fill the settings the env left empty from ``app_runtime_config`` rows (key -> value). Env always wins."""
    from dataclasses import replace

    upd = {attr: str(values[k]).strip() for k, attr in RUNTIME_KEYS.items()
           if values.get(k) and not getattr(s, attr)}
    return replace(s, **upd) if upd else s


def _flag(name: str, default: str) -> bool:
    return os.getenv(name, default).strip().lower() in ("1", "true", "yes", "on")


def volume_parts(value: Optional[str]) -> Optional[tuple[str, str, str]]:
    """``catalog.schema.volume`` or ``/Volumes/catalog/schema/volume[/...]`` -> the three parts."""
    if not value:
        return None
    v = value.strip().strip("`")
    if v.startswith("/Volumes/"):
        parts = v[len("/Volumes/"):].strip("/").split("/")
    else:
        parts = [p.strip("`") for p in v.split(".")]
    return (parts[0], parts[1], parts[2]) if len(parts) >= 3 and all(parts[:3]) else None


@dataclass(frozen=True)
class Settings:
    use_mock: bool = True
    warehouse_id: Optional[str] = None
    model: str = "system.ai.gemini-4-carbon"
    creatives_volume: Optional[str] = None  # catalog.schema.volume
    uploads_volume: Optional[str] = None
    video_mode: str = "native"
    audio_facts: bool = True  # frames mode: the tools measure the soundtrack and the model gets it as text
    whisper_model: str = "base"
    enable_speech: bool = True
    enable_librosa: bool = True
    work_dir: str = "/tmp/creative-intel"
    max_image_bytes: int = 10 * MB
    max_video_bytes: int = 20 * MB
    max_video_s: float = 60.0
    max_concurrent_runs: int = 2
    max_runs_kept: int = 50
    # audience-fit model (XGBoost, @champion) on Model Serving: uploads are scored live; scale-to-zero, so a cold
    # endpoint answers slowly the first time and the app falls back to the statistics-based fit meanwhile
    audience_fit_endpoint: Optional[str] = None
    audience_fit_timeout_s: float = 25.0
    kpis: tuple[str, ...] = field(default=("ctr", "cvr", "vcr"))
    # the Genie space behind every Ask panel (Overview, Analyze) and its "Open in Databricks" link
    genie_space_id: Optional[str] = None
    # optional "Open in Databricks" target (meta.links); the link is omitted when unset
    dashboard_id: Optional[str] = None
    labeling_url: Optional[str] = None
    # this deployment's MLflow experiments are <prefix>-fingerprint-eval etc. (creative_intel/naming.py); unset =
    # match the original names by suffix
    experiment_prefix: Optional[str] = None
    prewarm_ids: tuple = ()  # library creatives whose stage visuals are computed at start (the tour's two)
    # prompt version for live runs: the MLflow Prompt Registry alias (fingerprint_prompt@production by default)
    prompt_alias: str = PRODUCTION
    prompt_name_override: Optional[str] = None  # catalog.schema.prompt; default: <catalog>.<schema>.fingerprint_prompt
    prompt_cache_s: float = 300.0               # how long a resolved alias is reused (a promotion shows up after this)

    # ---- derived -------------------------------------------------------------------------------
    @property
    def catalog(self) -> Optional[str]:
        p = volume_parts(self.uploads_volume) or volume_parts(self.creatives_volume)
        return p[0] if p else None

    @property
    def schema(self) -> Optional[str]:
        p = volume_parts(self.uploads_volume) or volume_parts(self.creatives_volume)
        return p[1] if p else None

    @property
    def uploads_dir(self) -> Optional[str]:
        p = volume_parts(self.uploads_volume)
        return f"/Volumes/{p[0]}/{p[1]}/{p[2]}" if p else None

    @property
    def creatives_dir(self) -> Optional[str]:
        p = volume_parts(self.creatives_volume)
        return f"/Volumes/{p[0]}/{p[1]}/{p[2]}" if p else None

    @property
    def prompt_name(self) -> Optional[str]:
        """The Unity Catalog prompt that holds the prompt versions' rules (see creative_intel/prompt_registry.py)."""
        if self.prompt_name_override:
            return self.prompt_name_override
        return uc_name(self.catalog, self.schema, PROMPT_NAME) if self.catalog and self.schema else None

    def table(self, name: str) -> str:
        """Fully qualified, backtick-quoted table name in the demo schema."""
        if not (self.catalog and self.schema):
            raise RuntimeError("catalog / schema unknown: set CI_UPLOADS_VOLUME (app.yaml valueFrom)")
        return f"`{self.catalog}`.`{self.schema}`.`{name}`"

    def public(self) -> dict:
        """Non-secret configuration shown in the UI footer and /api/health."""
        return {
            "mock": self.use_mock, "model": self.model, "genie_space_id": self.genie_space_id,
            "audience_fit_endpoint": self.audience_fit_endpoint,
            "warehouse_id": self.warehouse_id, "catalog": self.catalog, "schema": self.schema,
            "creatives_volume": self.creatives_dir, "uploads_volume": self.uploads_dir,
            "video_mode": self.video_mode, "audio_facts": self.audio_facts, "whisper_model": self.whisper_model if self.enable_speech else None,
            "prompt_name": self.prompt_name, "prompt_alias": self.prompt_alias, "prompt_cache_s": self.prompt_cache_s,
            "limits": {"image_mb": self.max_image_bytes // MB, "video_mb": self.max_video_bytes // MB,
                       "video_s": self.max_video_s},
        }

    @classmethod
    def from_env(cls) -> "Settings":
        e = os.environ
        return cls(
            use_mock=_flag("USE_MOCK_BACKEND", "true"),
            warehouse_id=e.get("DATABRICKS_WAREHOUSE_ID") or None,
            model=e.get("CI_MODEL") or cls.model,
            audience_fit_endpoint=e.get("CI_AUDIENCE_FIT_ENDPOINT") or None,
            audience_fit_timeout_s=float(e.get("CI_AUDIENCE_FIT_TIMEOUT_S") or cls.audience_fit_timeout_s),
            creatives_volume=e.get("CI_CREATIVES_VOLUME") or None,
            uploads_volume=e.get("CI_UPLOADS_VOLUME") or None,
            video_mode=e.get("CI_VIDEO_MODE") or cls.video_mode,
            audio_facts=_flag("CI_AUDIO_FACTS", "true"),
            whisper_model=e.get("CI_WHISPER_MODEL") or cls.whisper_model,
            enable_speech=_flag("CI_ENABLE_SPEECH", "true"),
            enable_librosa=_flag("CI_ENABLE_LIBROSA", "true"),
            work_dir=e.get("CI_WORK_DIR") or cls.work_dir,
            max_concurrent_runs=int(e.get("CI_MAX_CONCURRENT_RUNS") or cls.max_concurrent_runs),
            genie_space_id=e.get("CI_GENIE_SPACE_ID") or None,
            dashboard_id=e.get("CI_DASHBOARD_ID") or None,
            labeling_url=e.get("CI_LABELING_URL") or None,
            experiment_prefix=e.get("CI_EXPERIMENT_PREFIX") or None,
            prompt_alias=(e.get("CI_PROMPT_ALIAS") or cls.prompt_alias).strip(),
            prompt_name_override=e.get("CI_PROMPT_NAME") or None,
            prompt_cache_s=float(e.get("CI_PROMPT_CACHE_S") or cls.prompt_cache_s),
            prewarm_ids=tuple(x.strip() for x in (e.get("CI_PREWARM") if e.get("CI_PREWARM") is not None else "CR-0011,CR-0052").split(",") if x.strip()),
        )

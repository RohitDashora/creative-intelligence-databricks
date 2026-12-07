"""In-memory registry of live runs (single-instance app; restarts clear it,
every finished run is also persisted as ``result.json`` in the uploads volume)."""

from __future__ import annotations

import secrets
import threading
import time
from collections import OrderedDict
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any, Optional

# key, title, what it does — rendered as the pipeline stepper
STEP_DEFS: tuple[tuple[str, str, str], ...] = (
    ("store", "Store", "Unity Catalog volume, probe, transcode if needed"),
    ("fingerprint", "Fingerprint", "18 features from the multimodal model via Unity Gateway"),
    ("measure", "Measure", "deterministic tools: shot detector, HSV pixels, RMS + beat, speech-to-text"),
    ("evaluate", "Evaluate", "model vs measured, per-feature tolerance"),
    ("insights", "Insights", "segment scoring on SIMULATED performance"),
    ("persist", "Persist", "result.json in the volume (+ app_fingerprints table)"),
)
STEP_KEYS = tuple(k for k, _, _ in STEP_DEFS)


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def new_id(prefix: str = "") -> str:
    return prefix + datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-") + secrets.token_hex(3)


@dataclass
class Step:
    key: str
    title: str
    subtitle: str
    status: str = "pending"  # pending | queued | running | done | failed | skipped
    started_at: Optional[str] = None
    ended_at: Optional[str] = None
    elapsed_s: Optional[float] = None
    summary: Optional[str] = None
    error: Optional[str] = None
    notes: list[str] = field(default_factory=list)


@dataclass
class Run:
    id: str
    kind: str  # upload | library
    creative: dict
    uploaded_by: Optional[str] = None
    created_at: str = field(default_factory=now_iso)
    steps: dict[str, Step] = field(default_factory=lambda: {k: Step(k, t, s) for k, t, s in STEP_DEFS})
    view: dict[str, Any] = field(default_factory=dict)
    status: str = "queued"  # queued | running | done | failed
    version: int = 0
    finished_at: Optional[str] = None
    elapsed_s: Optional[float] = None
    # local working files (not serialised)
    local_path: Optional[str] = None
    model_input_path: Optional[str] = None
    preview_path: Optional[str] = None
    model_rows: list = field(default_factory=list)
    measured_rows: list = field(default_factory=list)
    details: dict = field(default_factory=dict)           # measure.measure_creative by-products
    stages: dict = field(default_factory=dict)            # stage key -> visual data (GET /api/runs/{id}/stages)
    stage_status: dict = field(default_factory=dict)      # stage key -> running | ready | failed
    stages_rev: int = 0
    assets: dict = field(default_factory=dict)            # name -> (bytes, mime): frames, filmstrip, class maps
    prompt: Any = None                                    # prompt_registry.ResolvedPrompt used by this run
    prompt_ref: Optional[str] = None                      # requested version (alias / number); None = the default
    audio_facts: Optional[dict] = None                    # hybrid frames mode: the tools' soundtrack facts for the model
    _t0: float = field(default_factory=time.monotonic)

    def touch(self) -> None:
        self.version += 1

    def to_dict(self) -> dict:
        return {
            "id": self.id, "kind": self.kind, "creative": self.creative, "uploaded_by": self.uploaded_by,
            "created_at": self.created_at, "finished_at": self.finished_at, "elapsed_s": self.elapsed_s,
            "status": self.status, "version": self.version, "done": self.status in ("done", "failed"),
            "steps": [asdict(self.steps[k]) for k in STEP_KEYS], "view": self.view,
            "preview_url": f"api/runs/{self.id}/media" if self.preview_path else None,
            "server_time": now_iso(), "stage_status": dict(self.stage_status), "stages_rev": self.stages_rev,
        }

    def summary(self) -> dict:
        return {"id": self.id, "kind": self.kind, "status": self.status, "created_at": self.created_at,
                "title": self.creative.get("title") or self.creative.get("file_name"),
                "media_type": self.creative.get("media_type"), "library_id": self.creative.get("library_id"),
                "elapsed_s": self.elapsed_s}


class Registry:
    """Bounded, thread-safe id -> object map (oldest entries are evicted)."""

    def __init__(self, max_items: int = 50):
        self.max_items = max_items
        self._items: "OrderedDict[str, Any]" = OrderedDict()
        self._lock = threading.Lock()

    def add(self, key: str, item: Any) -> Any:
        with self._lock:
            self._items[key] = item
            while len(self._items) > self.max_items:
                self._items.popitem(last=False)
        return item

    def get(self, key: str) -> Optional[Any]:
        with self._lock:
            return self._items.get(key)

    def values(self) -> list:
        with self._lock:
            return list(self._items.values())

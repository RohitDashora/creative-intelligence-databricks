"""Mock backend (``USE_MOCK_BACKEND=true``) for local UI development and the API tests.

Same methods as ``RealBackend``; no workspace access. Library files are generated locally (PIL images; short
ffmpeg test-pattern videos when the bundled ffmpeg is available), fingerprints go through the real
``fingerprint.to_rows`` and the affinity table is a seeded random table with the real schema.
"""

from __future__ import annotations

import io
import json
import os
import re
import subprocess
import threading
import time
from datetime import datetime, timezone
from typing import Optional

import numpy as np
import pandas as pd

from creative_intel import fingerprint, insights, measure, prompt_registry
from creative_intel import prompt_variants as pv
from creative_intel import taxonomy as tx

from . import results
from .settings import Settings

SEGMENTS = [("SEG-GENZ", "Gen Z Urban Trendsetters"), ("SEG-FAMILY", "Young Families"),
            ("SEG-AFFLUENT", "Affluent Professionals 35-54"), ("SEG-VALUE", "Value Seekers"),
            ("SEG-RETIREE", "Active Retirees 65+"), ("SEG-FITNESS", "Fitness Enthusiasts"),
            ("SEG-SMB", "Small Business Owners"), ("SEG-COMMUTER", "Suburban Commuters")]
LIBRARY = [
    ("MK-0001", "image", "Lume serum", "skincare", (233, 170, 140), 1080, 1080),
    ("MK-0002", "image", "Northwind jacket", "apparel", (40, 90, 140), 1200, 800),
    ("MK-0003", "image", "Pixel Forge laptop", "electronics", (25, 25, 40), 1080, 1350),
    ("MK-0004", "image", "Grove coffee", "coffee", (120, 80, 50), 1080, 1080),
    ("MK-0005", "video", "Halo sneakers (test pattern)", "apparel", (200, 60, 60), 640, 360),
    ("MK-0006", "video", "Cove bank (test pattern)", "fintech", (60, 160, 160), 640, 360),
]


def _parsed(media_type: str, seed: int) -> dict:
    """A plausible model answer (the JSON object the prompt asks for)."""
    rng = np.random.default_rng(seed)

    def e(value, conf=0.8, ev="mock evidence", applicable=True):
        return {"applicable": applicable, "value": value, "confidence": round(float(conf), 2), "evidence": ev}

    p = {
        "hook_style": e(["product_reveal", "talent_face", "bold_text"][seed % 3], 0.85, "Product centred in frame at 0.0s"),
        "visual_complexity": e(round(float(rng.uniform(0.2, 0.8)), 2), 0.7, "Two text blocks and one product"),
        "dominant_color_tone": e(["warm", "cool", "dark_moody", "neutral"][seed % 4], 0.75, "Mostly orange background"),
        "brand_exposure_share": e(round(float(rng.uniform(3, 40)), 1), 0.5, "Logo bottom-right"),
        "hero_product_presence": e(round(float(rng.uniform(10, 70)), 1), 0.6, "Product visible most of the time"),
        "brand_prominence": e(round(float(rng.uniform(0.3, 0.9)), 2), 0.7, "Clearly visible logo"),
        "talent_presence": e(["none", "single_person", "multiple_people"][seed % 3], 0.9, "One person at 1.2s"),
        "direct_camera_engagement": e(bool(seed % 2), 0.6, "Looks at the camera", applicable=seed % 3 != 0),
        "context_setting": e(["studio_plain", "outdoor_urban", "home_indoor"][seed % 3], 0.8, "Plain backdrop"),
        "core_message_appeal": e(["functional_benefit", "emotional", "value_price"][seed % 3], 0.7, "'Glows in 7 days'"),
        "on_screen_text_presence": e(round(float(rng.uniform(5, 40)), 1), 0.6, "Headline and tagline"),
        "cta_mechanism": e(["none", "button", "url_text"][seed % 3], 0.8, "No call to action visible"),
    }
    if media_type == "video":
        p.update({
            "scene_cut_velocity": e(round(float(rng.uniform(1.0, 4.0)), 2), 0.5, "About 5 shots in 10 s"),
            "first_brand_mention": e(round(float(rng.uniform(0.5, 6)), 1), 0.6, "Logo at 1.5s"),
            "cta_timing": e(round(float(rng.uniform(4, 9)), 1), 0.6, "End card at 8.0s", applicable=seed % 3 != 0),
            "audio_architecture": e(["voiceover_music", "music_only"][seed % 2], 0.8, "Narration over music"),
            "speech_rate": e(round(float(rng.uniform(120, 190))), 0.5, "Fast narration", applicable=seed % 2 == 0),
            "acoustic_energy": e({"energy": round(float(rng.uniform(0.3, 0.9)), 2), "bpm": int(rng.integers(90, 140))},
                                 0.6, "Upbeat music"),
        })
    return p


class MockBackend:
    name = "mock"

    def __init__(self, settings: Settings, delay_s: float = 2.0, fail: Optional[set] = None):
        self.s, self.delay_s, self.fail = settings, delay_s, set(fail or ())
        self.root = os.path.join(settings.work_dir, "mock")
        self._lock = threading.RLock()
        self._affinity: Optional[pd.DataFrame] = None
        self._rows: dict[str, pd.DataFrame] = {}
        self.inserted: list = []
        self.genie_messages: list = []  # every message sent to the (mock) Genie space, context included

    # ---- library ----------------------------------------------------------------------------------
    def library(self) -> list[dict]:
        out = []
        for cid, mt, title, cat, _rgb, w, h in LIBRARY:
            ext = ".jpg" if mt == "image" else ".mp4"
            fn = f"{cid.lower()}{ext}"
            out.append({"creative_id": cid, "brand": title.split()[0], "product_category": cat, "campaign_name": None,
                        "media_type": mt, "format": "feed_square" if w == h else "instream_landscape", "width": w,
                        "height": h, "duration_s": 6.0 if mt == "video" else None, "file_name": fn,
                        "mime_type": "image/jpeg" if mt == "image" else "video/mp4", "size_bytes": 200_000,
                        "title": title, "description": "Mock creative for local development", "collection": "Mock",
                        "source_url": None, "license": "CC0 1.0", "license_url": None, "attribution": "Generated",
                        "credit": "Generated locally", "rights_notes": None,
                        "volume_path": f"/Volumes/mock/mock/creatives/{fn}"})
        return out

    def library_item(self, creative_id: str) -> Optional[dict]:
        return next((c for c in self.library() if c["creative_id"] == creative_id), None)

    def library_rows(self, kind: str) -> pd.DataFrame:
        with self._lock:
            if not self._rows:
                self._build_rows()
        return self._rows.get(kind, pd.DataFrame())

    def _build_rows(self) -> None:
        now = datetime(2026, 11, 16, 4, 36, tzinfo=timezone.utc)
        fp, ref = [], []
        for i, c in enumerate(self.library()):
            fp += fingerprint.to_rows(c["creative_id"], c["media_type"], _parsed(c["media_type"], i), self.s.model, now,
                                      duration_s=c["duration_s"])
            ref += self._measured(c["creative_id"], c["media_type"], i)
        for r in ref:  # two people labels on one creative, so the human comparison can be shown without a workspace
            if r["creative_id"] == "MK-0005" and r["feature_name"] == "dominant_color_tone":
                for name, value in (("hook_style", "product_reveal"), ("core_message_appeal", "emotional")):
                    f = tx.FEATURES_BY_NAME[name]
                    ref.append({**r, "feature_name": name, "feature_category": f.category, "raw_value": value,
                                "numeric_value": None, "normalized_score": None, "unit": None, "source": "human",
                                "model": "labeling session (mock)", "evidence": "mock human label"})
                break
        self._rows["fingerprint"] = pd.DataFrame(fp)
        self._rows["reference"] = pd.DataFrame(ref)
        levels = insights.feature_levels(pd.DataFrame(fp))
        self._rows["recs"] = insights.segment_recommendations(self.affinity(), levels, ["ctr", "cvr", "vcr"], n=3)
        self._rows["transcripts"] = pd.DataFrame([{"creative_id": "MK-0005", "text": "Run further. Halo.", "language": "en",
                                                   "word_count": 3, "speech_s": 1.5, "model": "mock"}])

    def _measured(self, cid: str, media_type: str, seed: int) -> list[dict]:
        now = datetime.now(timezone.utc)
        tone = ["warm", "cool", "dark_moody", "pastel"][seed % 4]

        def row(name, app, raw, num, ev, tool, conf=1.0):
            f = tx.FEATURES_BY_NAME[name]
            r = dict.fromkeys(tx.FINGERPRINT_COLUMNS)
            r.update(creative_id=cid, media_type=media_type, feature_name=name, feature_category=f.category,
                     applicability=app, raw_value=raw, numeric_value=num, normalized_score=tx.normalize(f, num),
                     unit=f.unit.get(media_type), is_approximate=False, confidence=conf, evidence=ev, source="measured",
                     model=tool, extracted_at=now)
            return r

        rows = [row("dominant_color_tone", "applicable", tone, None, f"HSV pixel shares -> {tone} (mock)",
                    f"hsv-rules ({measure.METHOD_VERSION}, mock)")]
        if media_type == "video":
            rows.append(row("scene_cut_velocity", "applicable", "2.1", 2.1, "3 cuts -> 4 shots over 6 s (mock)",
                            f"shot detector ({measure.METHOD_VERSION}, mock)"))
            rows.append(row("acoustic_energy", "applicable", json.dumps({"energy": 0.55, "bpm": 120.0}), 0.55,
                            "RMS -22 dBFS; 120 BPM (mock)", f"RMS/onset ({measure.METHOD_VERSION}, mock)", 0.75))
            rows.append(row("speech_rate", "applicable" if seed % 2 == 0 else "not_applicable",
                            "150" if seed % 2 == 0 else None, 150.0 if seed % 2 == 0 else None,
                            "faster-whisper: 15 words in 6 s (mock)", "faster-whisper (mock)"))
        return rows

    def affinity(self) -> pd.DataFrame:
        if self._affinity is None:
            rng = np.random.default_rng(7)
            rows = []
            for kpi in ("ctr", "cvr", "vcr", "cpa", "roas"):
                for seg, name in SEGMENTS:
                    base = float(np.exp(rng.normal(0, 0.03)))
                    for f in tx.FEATURES:
                        if kpi != "vcr" and f.category == "Audio and Voice" and rng.random() < 0.3:
                            continue
                        for level in insights.feature_values(f.name):
                            lift = float(rng.normal(0, 0.1))
                            rows.append({"segment_id": seg, "segment_name": name, "kpi": kpi, "feature_name": f.name,
                                         "feature_value": level, "feature_category": f.category, "lift": 1 + lift,
                                         "lift_pct": lift, "z_score": float(rng.normal(0, 1.2)),
                                         "effect": "helps" if lift >= 0 else "hurts", "index_vs_all": float(np.exp(rng.normal(0, 0.05))),
                                         "index_z": float(rng.normal(0, 1)), "conditional_index": float(np.exp(rng.normal(0, 0.06))),
                                         "group_baseline_index": base, "n_creatives": int(rng.integers(5, 30)),
                                         "impressions": int(rng.integers(50_000, 900_000))})
            self._affinity = pd.DataFrame(rows)
        return self._affinity

    def segments(self) -> pd.DataFrame:
        return pd.DataFrame([{"segment_id": s, "segment_name": n} for s, n in SEGMENTS])

    def library_eval(self) -> pd.DataFrame:
        return pd.DataFrame([
            {"feature_name": "dominant_color_tone", "media_type": "image", "reference_source": "measured",
             "metric": "accuracy", "value": 0.667, "n": 48},
            {"feature_name": "dominant_color_tone", "media_type": "video", "reference_source": "measured",
             "metric": "accuracy", "value": 0.69, "n": 29},
            {"feature_name": "scene_cut_velocity", "media_type": "video", "reference_source": "measured",
             "metric": "within_tolerance", "value": 0.828, "n": 29},
            {"feature_name": "speech_rate", "media_type": "video", "reference_source": "measured",
             "metric": "within_tolerance", "value": 0.857, "n": 28},
            {"feature_name": "acoustic_energy", "media_type": "video", "reference_source": "measured",
             "metric": "within_tolerance", "value": 0.828, "n": 29},
            {"feature_name": "acoustic_energy", "media_type": "video", "reference_source": "measured",
             "metric": "bpm_within_10", "value": 0.429, "n": 7},
        ])

    def eval_coverage(self) -> pd.DataFrame:
        evaluated = {"acoustic_energy": (29, 0), "core_message_appeal": (0, 22), "dominant_color_tone": (77, 0),
                     "scene_cut_velocity": (29, 0), "speech_rate": (29, 0)}
        return pd.DataFrame([{"feature_name": f.name, "n_creatives": 77, "n_measured": evaluated.get(f.name, (0, 0))[0],
                              "n_human": 0, "n_dataset": evaluated.get(f.name, (0, 0))[1],
                              "status": "evaluated" if f.name in evaluated else "not_yet_evaluated"} for f in tx.FEATURES])

    def campaign_story(self) -> dict:
        return {"headline": "Mock: $1.1M of $2.2M (51%) went to creatives with known weak patterns (synthetic data).",
                "total_spend": 2211287.32, "creatives": 77}

    def freshness(self) -> dict:
        return {"creative_fingerprint": "2026-11-16T04:40:00+00:00", "fingerprint_extracted_at": "2026-11-16T04:36:36+00:00",
                "audience_feature_affinity": "2026-11-16T05:10:00+00:00"}

    def identity(self) -> dict:
        return {"display_name": "mock-app-service-principal", "user_name": "00000000-mock", "id": "0",
                "kind": "service principal (mock)"}

    def links(self) -> dict:  # no workspace: every link is null (the optional env-var links appear when set)
        from .backend import build_links

        return build_links(None, self.s)

    def prefetch(self) -> None:
        self.library_rows("fingerprint")

    def prompt(self, ref: Optional[str] = None, fallback: str = pv.BASELINE) -> "prompt_registry.ResolvedPrompt":
        """No workspace, so no registry: the code's versions stand in for it (version N = the N-th code version)."""
        names = list(pv.VARIANTS)
        num = prompt_registry.version_number(ref) if ref else None
        by_alias = {prompt_registry.alias_for(n): n for n in names}
        name = names[num - 1] if num and 0 < num <= len(names) else by_alias.get(prompt_registry.alias_for(str(ref or "")),
                                                                               fallback)
        return prompt_registry.from_variant(name, note="mock backend: no Prompt Registry, the code's version is used")

    def prompts(self) -> list[dict]:
        return [{"version": i, "variant": v.name, "summary": f"{v.name}: {v.summary}", "n_rules": str(len(v.rubric_overrides)),
                 "derived_from": list(v.derived_from), "prompt_hash": v.prompt_hash(), "production": v.name == pv.BASELINE}
                for i, v in reversed(list(enumerate(pv.VARIANTS.values(), 1)))]

    # ---- files ------------------------------------------------------------------------------------
    def library_file(self, creative: dict) -> str:
        os.makedirs(self.root, exist_ok=True)
        path = os.path.join(self.root, creative["file_name"])
        if os.path.exists(path):
            return path
        with self._lock:  # one writer, atomic rename: concurrent thumbnail / stage requests never see a partial file
            if not os.path.exists(path):
                spec = next(x for x in LIBRARY if x[0] == creative["creative_id"])
                tmp = path + ".part" + os.path.splitext(path)[1]
                if creative["media_type"] == "image":
                    _make_image(tmp, spec[2], spec[4], spec[5], spec[6])
                else:
                    _make_video(tmp, spec[5], spec[6])
                os.replace(tmp, path)
        return path

    def _local(self, volume_path: str) -> str:
        return os.path.join(self.root, "volumes", volume_path.lstrip("/"))

    def put_file(self, volume_path: str, local_path: str) -> None:
        with open(local_path, "rb") as fh:
            self.put_bytes(volume_path, fh.read())

    def put_bytes(self, volume_path: str, data: bytes) -> None:
        if "put" in self.fail:
            raise PermissionError("mock: no WRITE VOLUME on the uploads volume")
        p = self._local(volume_path)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as fh:
            fh.write(data)

    def get_bytes(self, volume_path: str) -> Optional[bytes]:
        p = self._local(volume_path)
        return open(p, "rb").read() if os.path.exists(p) else None

    # ---- model, measure ------------------------------------------------------------------
    def fingerprint(self, creative: dict, data: bytes,
                    prompt: Optional["prompt_registry.ResolvedPrompt"] = None,
                    audio_facts: Optional[dict] = None) -> tuple[list[dict], dict, dict]:
        time.sleep(self.delay_s * 1.5)
        started = datetime.now(timezone.utc)
        prompt = prompt or self.prompt()
        if "fingerprint" in self.fail:
            return [], {"creative_id": creative["creative_id"], "model": self.s.model, "status": "failed",
                        "error": "PermissionDeniedError: Error code: 403 - mock: no EXECUTE on the model service",
                        "latency_s": 0.1, "started_at": started, "video_mode": "native",
                        "prompt_version": prompt.variant, "prompt_hash": prompt.prompt_hash}, {"raw_text": None}
        seed = sum(data[:64]) % 7
        parsed = _parsed(creative["media_type"], seed)
        video = creative["media_type"] == "video"
        mode = fingerprint.resolve_video_mode(self.s.video_mode, self.s.model) if video else None
        rows = fingerprint.to_rows(creative["creative_id"], creative["media_type"], parsed,
                                   self.s.model, started, video_mode=mode or "native",
                                   duration_s=creative.get("duration_s"), prompt_version=prompt.variant,
                                   audio_facts=audio_facts if mode == "frames" else None)
        capture = {"raw_text": "```json\n" + json.dumps(parsed, indent=1) + "\n```", "finish_reason": "stop", "attempts": 1}
        run = {"creative_id": creative["creative_id"], "model": self.s.model, "status": "ok", "error": None,
               "latency_s": round(self.delay_s * 1.5, 2), "started_at": started,
               "video_mode": mode,
               "prompt_tokens": 4210, "completion_tokens": 1830, "total_tokens": 6040,
               "prompt_version": prompt.variant, "prompt_hash": prompt.prompt_hash}
        return rows, run, capture

    def measure(self, path: str, creative_id: str, media_type: str, tools: tuple, details: dict, errors: list) -> list[dict]:
        time.sleep(self.delay_s)
        if "measure" in self.fail:
            errors.append({"creative_id": creative_id, "tool": "probe", "error": "RuntimeError: mock ffmpeg failure"})
            return []
        rows = [r for r in self._measured(creative_id, media_type, 0) if r["feature_name"] in tools]
        details.update({"probe": {"duration_s": 6.0 if media_type == "video" else None},
                        "color": {"dark": 0.1, "neutral": 0.2, "pastel": 0.1, "warm": 0.5, "cool": 0.1, "mean_value": 0.6,
                                  "saturated_hue_sectors": 2, "reason": "mock"}})
        if media_type == "video":
            details.update({"cuts": [2.0, 4.0], "shots": 3, "transitions": [{"t": 2.0, "kind": "cut"}, {"t": 4.0, "kind": "gradual"}],
                            "transcript": {"text": "Run further with Halo.", "language": "en", "word_count": 4,
                                           "speech_s": 1.6, "model": "mock",
                                           "segments": [{"start": 1.0, "end": 2.6, "text": "Run further with Halo.", "words": 4}]},
                            "audio": {"rms_dbfs": -22.0, "peak_dbfs": -3.0, "energy": 0.56, "silent": False, "bpm": 120.0,
                                      "pulse_clarity": 0.7, "pulse_band": "low", "numpy_bpm": 120.0,
                                      "tempo_method": "numpy onset autocorrelation"}})
        return rows

    # ---- audience-fit model: a stand-in that multiplies the affinity table's conditional indices ------------------
    def _mock_fit(self, rows: pd.DataFrame) -> pd.DataFrame:
        from creative_intel import audience_fit as af
        aff = self.affinity().set_index(["segment_id", "kpi", "feature_name", "feature_value"])["conditional_index"]
        idx = aff.to_dict()
        log_lift = np.zeros(len(rows))
        for i, r in enumerate(rows.to_dict("records")):
            log_lift[i] = sum(np.log(idx.get((r["segment_id"], r["kpi"], f, r[f"f_{f}"]), 1.0)) for f in af.FEATURES)
        base = rows["kpi"].map({"ctr": 0.008, "cvr": 0.03, "vcr": 0.55}).astype(float).to_numpy()
        lift = np.exp(log_lift)
        return pd.DataFrame({"log_lift": log_lift, "lift": lift, "baseline_value": base, "predicted_value": base * lift})

    def audience_fit(self, rows: pd.DataFrame) -> pd.DataFrame:
        time.sleep(min(self.delay_s, 0.5))
        if "audience_fit" in self.fail:
            raise RuntimeError("audience-fit endpoint returned HTTP 503: mock: scaled to zero, waking up")
        return self._mock_fit(rows)

    def audience_fit_version(self) -> Optional[str]:
        return "1"

    def audience_fit_scores(self) -> pd.DataFrame:
        if "audience_fit_scores" in self.fail:
            raise RuntimeError("mock: TABLE_OR_VIEW_NOT_FOUND audience_fit_scores")
        from creative_intel import audience_fit as af, campaign_data as cd
        if "fit_scores" not in self._rows:
            levels = insights.feature_levels(self.library_rows("fingerprint")).assign(fingerprint_source="model")
            lib = pd.DataFrame(self.library())
            cr = af.creative_inputs(levels).merge(lib[["creative_id", "media_type", "product_category"]], on="creative_id")
            pl = pd.DataFrame([{"creative_id": c["creative_id"], "channel": ch, "placement": p}
                               for c in self.library() for ch, p in cd.placements_for(c["media_type"], c.get("format"),
                                                                                      c.get("width"), c.get("height"))])
            rows = af.scoring_frame(pl, cr, self.segments())
            scores = af.aggregate(pd.concat([rows.reset_index(drop=True), self._mock_fit(rows)], axis=1))
            self._rows["fit_scores"] = scores.assign(model_name="mock.audience_fit_model", model_version=1,
                                                     model_alias="champion")
        return self._rows["fit_scores"]

    # ---- User persona (user_api.py): the metric view's arithmetic over a synthetic delivery frame ----------------
    def delivery(self) -> pd.DataFrame:
        """SIMULATED raw counts per creative x placement x segment x week (Jul-Sep 2026), shaped like the rows
        behind campaign_kpis, so every User-persona endpoint agrees with every other one."""
        with self._lock:
            if getattr(self, "_delivery", None) is None:
                self._delivery = _delivery_frame(self.library())
        return self._delivery

    def kpi_frame(self, dims: tuple = (), filters: Optional[dict] = None, dates: Optional[tuple] = None) -> pd.DataFrame:
        from .user_api import aggregate

        if "kpis" in self.fail:
            raise PermissionError("mock: no SELECT on campaign_kpis")
        return aggregate(self.delivery(), dims, filters, dates)

    # ---- the metric-view layer, in pandas: expected = denominator x the pooled channel x placement rate ----------
    EVIDENCE_FLOORS = {"n": 1, "volume": 0}  # 6 mock creatives: show every level
    _KPI_SPEC = {"ctr": ("clicks", "impressions", True, False), "vcr": ("video_completes", "video_starts", False, False),
                 "cvr": ("conversions", "clicks", True, False), "cpa": ("conversions", "spend", True, True),
                 "roas": ("revenue", "spend", True, False)}

    def _cells(self, kpi: str, filters: Optional[dict], quarter: Optional[str]) -> pd.DataFrame:
        if "mv" in self.fail:
            raise PermissionError("mock: no SELECT on the metric views")
        num, den, no_ctv, _ = self._KPI_SPEC[kpi]
        d = self.delivery().copy()
        d["quarter"] = pd.to_datetime(d["week"]).clip(lower=pd.Timestamp("2026-07-01")).dt.to_period("Q").astype(str).str.replace("Q", "-Q")
        ok = (d[den] > 0) & ((d["channel"] != "ctv") if no_ctv else True)
        d = d[ok].copy()
        d["obs"], d["den"] = d[num].astype(float), d[den].astype(float)
        cell = d.groupby(["channel", "placement"])[["obs", "den"]].transform("sum")
        d["exp"] = d["den"] * cell["obs"] / cell["den"]
        segc = d.groupby(["channel", "placement", "segment_id"])[["obs", "den"]].transform("sum")
        d["exp_seg"] = d["den"] * segc["obs"] / segc["den"]
        for k, v in (filters or {}).items():
            col = {"brand": "brand", "channel": "channel", "media_type": "media_type"}.get(k)
            if k == "segment":
                d = d[(d["segment"] == v) | (d["segment_id"] == v)]
            elif col:
                d = d[d[col] == v]
        if quarter:
            d = d[d["quarter"] == quarter]
        return d

    @staticmethod
    def _ratios(g: pd.DataFrame, invert: bool) -> pd.DataFrame:
        if invert:
            g["value"], g["lift"] = g["den"] / g["obs"], g["exp"] / g["obs"]
            if "exp_seg" in g:
                g["lift_audience"] = g["exp_seg"] / g["obs"]
        else:
            g["value"], g["lift"] = g["obs"] / g["den"], g["obs"] / g["exp"]
            if "exp_seg" in g:
                g["lift_audience"] = g["obs"] / g["exp_seg"]
        return g

    def feature_levels_model(self) -> pd.DataFrame:
        if "levels_model" not in self._rows:
            lv = insights.feature_levels(self.library_rows("fingerprint"))
            self._rows["levels_model"] = lv[lv["status"] == "applicable"][["creative_id", "feature_name", "feature_value"]]
        return self._rows["levels_model"]

    def feature_metrics(self, kpi: str, filters: Optional[dict] = None, quarter: Optional[str] = None,
                        by_segment: bool = False, levels=None) -> pd.DataFrame:
        d = self._cells(kpi, filters, quarter).merge(self.feature_levels_model(), on="creative_id")
        d = d.rename(columns={"feature_name": "feature", "feature_value": "level"})
        if levels:
            d = d[(d["feature"] + "=" + d["level"].astype(str)).isin(levels)]
        keys = (["segment", "segment_id"] if by_segment else []) + ["feature", "level"]
        g = d.groupby(keys).agg(obs=("obs", "sum"), den=("den", "sum"), exp=("exp", "sum"), exp_seg=("exp_seg", "sum"),
                                n_creatives=("creative_id", "nunique")).reset_index()
        g = self._ratios(g, self._KPI_SPEC[kpi][3]).rename(columns={"den": "volume"})
        return g[keys + ["value", "lift", "n_creatives", "volume"] + (["lift_audience"] if by_segment else [])]

    def selection_lift(self, kpi: str, filters: Optional[dict] = None, quarter: Optional[str] = None) -> Optional[float]:
        d = self._cells(kpi, filters, quarter)
        if not len(d) or not d["obs"].sum():
            return None
        return float(d["exp"].sum() / d["obs"].sum()) if self._KPI_SPEC[kpi][3] else float(d["obs"].sum() / d["exp"].sum())

    def creative_metrics(self, kpi: str, filters: Optional[dict] = None, quarter: Optional[str] = None) -> pd.DataFrame:
        d = self._cells(kpi, filters, quarter)
        imp = self.delivery().groupby("creative_id")[["impressions", "spend"]].sum()
        g = d.groupby(["creative_id", "creative_title", "brand", "media_type"]).agg(
            obs=("obs", "sum"), den=("den", "sum"), exp=("exp", "sum")).reset_index()
        g = self._ratios(g, self._KPI_SPEC[kpi][3])
        g["actual"], g["expected"] = g["value"], (g["den"] / g["exp"] if self._KPI_SPEC[kpi][3] else g["exp"] / g["den"])
        g["platform_fit"] = None
        return g.join(imp, on="creative_id")[["creative_id", "creative_title", "brand", "media_type", "platform_fit",
                                              "actual", "expected", "lift", "impressions", "spend"]]

    def library_stats(self, filters: Optional[dict] = None) -> tuple[dict, pd.DataFrame]:
        lib = [c for c in self.library() if all(c.get(k) == v for k, v in (filters or {}).items()
                                                if k in ("brand", "media_type"))]
        vertical = sum(1 for c in lib if (c.get("height") or 0) > (c.get("width") or 0) * 1.1)
        stats = {"creatives": len(lib), "videos": sum(c["media_type"] == "video" for c in lib),
                 "images": sum(c["media_type"] == "image" for c in lib), "vertical": vertical,
                 "fingerprinted": len(lib), "human_labelled_share": 0.2}
        ev = self.library_eval()
        quality = pd.DataFrame({"feature": sorted(ev["feature_name"].unique()), "labels_scored": 1})
        return stats, quality

    def filter_options(self) -> tuple[pd.DataFrame, pd.DataFrame]:
        d = self.delivery()
        combos = d[["brand", "channel", "segment_id", "segment", "media_type"]].drop_duplicates()
        return combos, pd.DataFrame({"date": [pd.Timestamp("2026-07-01"), pd.Timestamp("2026-09-28")]})

    def feature_lift(self) -> pd.DataFrame:
        a = self.affinity()
        g = a.groupby(["kpi", "feature_name", "feature_value", "feature_category"], as_index=False).agg(
            lift_pct=("lift_pct", "mean"), z_score=("z_score", "mean"), n_creatives=("n_creatives", "max"),
            impressions=("impressions", "sum"))
        g["z_score"] = g["lift_pct"] / 0.012  # pooled over 8 segments: evidence follows the size of the gap
        g["lift"] = 1 + g["lift_pct"]
        g["effect"] = ["helps" if (lp < 0 if k == "cpa" else lp >= 0) else "hurts" for k, lp in zip(g["kpi"], g["lift_pct"])]
        return g

    def ask_genie(self, question: str, conversation_id: Optional[str] = None, timeout_s: float = 90.0) -> dict:
        time.sleep(min(1.5, self.delay_s))
        self.genie_messages.append(question)
        if "genie" in self.fail:
            return {"error": "mock: no CAN_RUN on the Genie space", "space_id": "mock-space"}
        cid = conversation_id or "mock-conv-1"
        if question.startswith(results.ASK_CONTEXT_HEADER):  # "Ask about this ad": profile + question
            ad = next((ln[len("- Creative: "):] for ln in question.splitlines() if ln.startswith("- Creative: ")), "this ad")
            asked = question.rsplit("Question:", 1)[-1].strip()
            return {"conversation_id": cid, "message_id": "m0", "space_id": "mock-space",
                    "text": (f"**About {ad.split(' (')[0]}** — you asked: *{asked}* In the simulated data, ads with this "
                             "ad's product reveal and voice-over go with a higher CTR for Suburban Commuters (+12%, "
                             "24 creatives, z 2.1); a verbal call to action is worth testing for CVR. Associations in "
                             "simulated data, recommend-only."),
                    "sql": "SELECT * FROM mock.mock.top_features_for_segment('Suburban Commuters', 'ctr')",
                    "description": "Top feature levels for one segment on CTR",
                    "columns": ["feature_name", "feature_value", "lift_pct", "n_creatives"],
                    "rows": [["hook_style", "product_reveal", "12.0", "24"]],
                    "suggested_questions": ["What should we avoid for Suburban Commuters?"]}
        q = question.lower()
        if re.search(r"\b(cr|mk)[- ]?\d+", q) or "about" in q:
            return {"conversation_id": cid, "message_id": "m1", "space_id": "mock-space",
                    "text": ("**MK-0005 · Halo sneakers** is a 6-second video: it opens on a product reveal, shows one "
                             "person outdoors in a city, and leads with a functional benefit (\"Run further\"). "
                             "Upbeat music, voice-over, the brand in the last second. In simulated data it is shown "
                             "most to Gen Z Urban Trendsetters."),
                    "sql": "SELECT * FROM mock.mock.creative_profile('MK-0005')",
                    "description": "Profile of creative MK-0005 from the model fingerprint",
                    "columns": ["creative_id", "title", "hook_style", "core_message_appeal"],
                    "rows": [["MK-0005", "Halo sneakers", "product_reveal", "functional_benefit"]],
                    "suggested_questions": ["Which segments should we target with MK-0005?"]}
        if "segment" in q or "audience" in q or "gen z" in q:
            return {"conversation_id": cid, "message_id": "m2", "space_id": "mock-space",
                    "text": ("In simulated data, for **Gen Z Urban Trendsetters** on CTR the strongest feature levels "
                             "are bold on-screen text (+14% vs the segment baseline, 21 creatives) and a talent face "
                             "in the first second (+9%, 17 creatives). Associations, not causes."),
                    "sql": "SELECT * FROM mock.mock.top_features_for_segment('Gen Z Urban Trendsetters', 'ctr')",
                    "description": "Top feature levels for one segment on CTR",
                    "columns": ["feature_name", "feature_value", "lift_pct", "n_creatives"],
                    "rows": [["hook_style", "bold_text", "14.2", "21"], ["hook_style", "talent_face", "9.1", "17"]],
                    "suggested_questions": ["What should we avoid for Gen Z on CTR?"]}
        by = self.kpi_frame(("channel",), {})
        return {"conversation_id": cid, "message_id": "m3", "space_id": "mock-space",
                "text": "Simulated CTR and CPA by channel (CTV has no clicks, so it is excluded from CTR and CPA).",
                "sql": ("SELECT `Channel`, MEASURE(`CTR`) AS ctr, MEASURE(`CPA`) AS cpa\nFROM mock.mock.campaign_kpis\n"
                        "GROUP BY ALL ORDER BY ctr DESC"),
                "description": "CTR and CPA by channel",
                "columns": ["Channel", "ctr", "cpa"],
                "rows": [[r["channel"], None if r["ctr"] != r["ctr"] else f"{r['ctr']:.4f}",
                          None if r["cpa"] != r["cpa"] else f"{r['cpa']:.2f}"] for r in by.to_dict("records")],
                "suggested_questions": ["Which segment has the lowest CPA?"]}

    def insert_fingerprints(self, rows: list[dict], run_id: str, uploaded_by: Optional[str]) -> dict:
        if "insert" in self.fail:
            raise PermissionError("mock: table app_fingerprints does not exist or no MODIFY")
        self.inserted.append((run_id, len(rows), uploaded_by))
        return {"status": "inserted", "rows": len(rows), "table": "mock.mock.app_fingerprints"}


PLACEMENTS = {"video": [("ctv", "instream"), ("olv", "instream"), ("social", "feed")],
              "image": [("display", "banner"), ("social", "feed"), ("social", "story")]}
_CPM = {"ctv": 32.0, "olv": 14.0, "social": 7.5, "display": 3.5}
_CTR = {("ctv", "instream"): 0.0002, ("olv", "instream"): 0.0045, ("social", "feed"): 0.012,
        ("social", "story"): 0.009, ("display", "banner"): 0.0018}
_VCR = {"ctv": 0.92, "olv": 0.64, "social": 0.31}


def _delivery_frame(library: list[dict]) -> pd.DataFrame:
    """Seeded SIMULATED delivery: expected counts from spend, CPM, CTR, CVR and order value per cell."""
    rng = np.random.default_rng(11)
    weeks = pd.date_range("2026-06-29", periods=13, freq="7D")
    seg_ctr = {s: float(np.exp(rng.normal(0, 0.15))) for s, _ in SEGMENTS}
    seg_cvr = {s: float(np.exp(rng.normal(0, 0.2))) for s, _ in SEGMENTS}
    out = []
    for i, c in enumerate(library):
        q = float(np.exp(rng.normal(0, 0.25)))  # creative quality
        for ch, pl in PLACEMENTS[c["media_type"]]:
            for s, name in SEGMENTS:
                for wk in weeks:
                    spend = float(rng.lognormal(6.2, 0.5))
                    imps = spend / _CPM[ch] * 1000
                    clicks = imps * _CTR[(ch, pl)] * q * seg_ctr[s]
                    conv = clicks * 0.032 * seg_cvr[s]
                    starts = imps * 0.9 if c["media_type"] == "video" else 0.0
                    out.append({"week": wk, "creative_id": c["creative_id"], "creative_title": c["title"],
                                "brand": c["brand"], "media_type": c["media_type"], "channel": ch, "placement": pl,
                                "segment_id": s, "segment": name, "spend": spend, "impressions": round(imps),
                                "clicks": round(clicks), "conversions": round(conv, 1),
                                "revenue": conv * float(rng.normal(78, 6)), "video_starts": round(starts),
                                "video_completes": round(starts * _VCR.get(ch, 0) * (0.9 + 0.2 * q / 2))})
    return pd.DataFrame(out)


def _make_image(path: str, title: str, rgb: tuple, w: int, h: int) -> None:
    from PIL import Image, ImageDraw

    im = Image.new("RGB", (w, h), rgb)
    d = ImageDraw.Draw(im)
    for i in range(0, h, max(1, h // 12)):
        shade = tuple(max(0, min(255, c + (i * 60 // h) - 30)) for c in rgb)
        d.rectangle([0, i, w, i + h // 12], fill=shade)
    d.ellipse([w * 0.3, h * 0.3, w * 0.7, h * 0.7], fill=(250, 245, 235))
    d.rectangle([w * 0.1, h * 0.8, w * 0.9, h * 0.9], fill=(20, 20, 30))
    d.text((w * 0.12, h * 0.82), title.upper(), fill=(255, 255, 255))
    buf = io.BytesIO()
    im.save(buf, format="JPEG", quality=88)
    with open(path, "wb") as fh:
        fh.write(buf.getvalue())


def _make_video(path: str, w: int, h: int, seconds: float = 6.0) -> None:
    cmd = [measure._ffmpeg(), "-hide_banner", "-v", "error", "-y", "-f", "lavfi", "-i",
           f"testsrc2=size={w}x{h}:rate=25:duration={seconds}", "-f", "lavfi", "-i",
           f"sine=frequency=440:duration={seconds}", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
           "-shortest", "-movflags", "+faststart", path]
    subprocess.run(cmd, check=True, capture_output=True, timeout=120)

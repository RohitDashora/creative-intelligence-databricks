"""The User persona's data: KPI tiles, insight cards, the in-app dashboard and the Genie ask box.

Pure query building and shaping, so ``main.py`` stays thin and both backends share one definition:

* KPIs come from the metric view ``campaign_kpis`` (``src/metric_views/campaign_kpis.sql``) with ``MEASURE()``; the
  real backend runs :func:`kpi_sql`, the mock backend aggregates a synthetic frame with :func:`aggregate`, and both
  return the same columns (:data:`MEASURES`). KPIs are ratios of sums; CTR, CVR, CPA and ROAS exclude CTV.
* ``/api/ask`` runs the question through the Genie space (Conversation API) in a background job.

Units: ``ctr``, ``cvr``, ``vcr`` are fractions (0.012 = 1.2 %), ``cpa`` USD, ``roas`` USD per USD. ``lift_pct`` and
``index_pct`` in cards and dashboard rows are percent points (38.2 = +38.2 %).
"""

from __future__ import annotations

import asyncio
import math
import re
import time
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any, Iterable, Mapping, Optional

import pandas as pd

from creative_intel import taxonomy as tx

from . import errors

METRIC_VIEW = "campaign_kpis"
SOURCE = "campaign_kpis (Unity Catalog metric view) · SIMULATED campaign data"

# filter key -> metric view dimension; the segment filter accepts a segment id or name
FILTERS = {"brand": "Brand", "channel": "Channel", "segment": "Segment Name", "media_type": "Media Type"}
# grouping key -> metric view dimension
DIMS = {"brand": "Brand", "channel": "Channel", "segment": "Segment Name", "segment_id": "Segment ID",
        "media_type": "Media Type", "week": "Week", "creative_id": "Creative ID", "creative_title": "Creative Title"}
# output column -> metric view measure
MEASURES = {"spend": "Spend", "impressions": "Impressions", "clicks": "Clicks", "conversions": "Conversions",
            "revenue": "Revenue", "ctr": "CTR", "cvr": "CVR", "cpa": "CPA", "roas": "ROAS", "vcr": "VCR"}
COUNTS = ("spend", "impressions", "clicks", "conversions", "revenue", "video_starts", "video_completes")

# key, label, format, note, higher_is_better
TILES = [
    ("spend", "Spend", "currency", "all channels", None),
    ("impressions", "Impressions", "number", "all channels", None),
    ("ctr", "CTR", "percent", "excl. CTV", True),
    ("cvr", "CVR", "percent", "excl. CTV", True),
    ("cpa", "CPA", "currency", "excl. CTV · lower is better", False),
    ("roas", "ROAS", "ratio", "excl. CTV", True),
    ("vcr", "VCR", "percent", "video placements", True),
]
KPI_LABELS = {"ctr": "CTR", "cvr": "CVR", "vcr": "VCR", "cpa": "CPA", "roas": "ROAS"}
DASHBOARD_TABS = ("performance", "features", "affinity")
SKIP_LEVELS = {"not_applicable", "unknown", "none_detected"}
TOP_FLOOR = 10_000  # minimum impressions for "top creatives"
_FILTER_VALUE = re.compile(r"^[\w .,&'()+/:-]{1,100}$")


# ---------------------------------------------------------------------------------------------------------------
# filters and SQL
# ---------------------------------------------------------------------------------------------------------------
def clean_filters(raw: Optional[Mapping[str, Any]]) -> dict[str, str]:
    """Only the known filter keys with a non-empty, plain value (the values are bound as parameters, never
    formatted into SQL; this also rejects junk before a warehouse round trip)."""
    out = {}
    for k in FILTERS:
        v = str((raw or {}).get(k) or "").strip()
        if not v or v.lower() == "all":
            continue
        if not _FILTER_VALUE.match(v):
            raise ValueError(f"invalid {k} filter")
        out[k] = v
    return out


def kpi_sql(table: str, dims: Iterable[str], filters: Mapping[str, str],
            dates: Optional[tuple] = None) -> tuple[str, dict]:
    """``SELECT <dims>, MEASURE(...) FROM campaign_kpis WHERE <filters> GROUP BY ALL`` with named parameters;
    ``dates`` = (first day, last day) limits it to a period (a quarter)."""
    dims = list(dims)
    bad = [d for d in dims if d not in DIMS]
    if bad:
        raise ValueError(f"unknown dimension(s) {bad}")
    cols = [f"`{DIMS[d]}` AS {d}" for d in dims] + [f"MEASURE(`{m}`) AS {k}" for k, m in MEASURES.items()]
    where, params = [], {}
    for k, v in clean_filters(filters).items():
        if k == "segment":
            where.append("(`Segment Name` = :segment OR `Segment ID` = :segment)")
        else:
            where.append(f"`{FILTERS[k]}` = :{k}")
        params[k] = v
    if dates:
        where.append("`Date` BETWEEN :d0 AND :d1")
        params["d0"], params["d1"] = str(dates[0])[:10], str(dates[1])[:10]
    sql = f"SELECT {', '.join(cols)} FROM {table}"
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " GROUP BY ALL"
    if dims:
        sql += " ORDER BY " + ", ".join(dims)
    return sql, params


def _div(a: pd.Series, b: pd.Series) -> pd.Series:
    b = b.astype(float)
    return a.astype(float) / b.where(b != 0)


def aggregate(df: pd.DataFrame, dims: Iterable[str], filters: Optional[Mapping[str, str]] = None,
              dates: Optional[tuple] = None) -> pd.DataFrame:
    """The metric view's arithmetic in pandas, for a frame of raw counts (one row per delivery cell). Used by the
    mock backend and to test the KPI definitions: ratios of sums, CTR / CVR / CPA / ROAS without CTV."""
    dims = list(dims)
    d = df.copy()
    for k, v in clean_filters(filters).items():
        d = d[(d["segment"] == v) | (d["segment_id"] == v)] if k == "segment" else d[d[k] == v]
    if dates:
        day = pd.to_datetime(d["date"] if "date" in d else d["week"])
        d = d[(day >= pd.Timestamp(dates[0])) & (day <= pd.Timestamp(dates[1]))]
    click = d["channel"] != "ctv"
    for c in ("impressions", "clicks", "conversions", "spend", "revenue"):
        d[f"cc_{c}"] = d[c].where(click, 0)
    keys = dims or ["_all"]
    if not dims:
        d["_all"] = 0
    sums = [*COUNTS, *(f"cc_{c}" for c in ("impressions", "clicks", "conversions", "spend", "revenue"))]
    g = d.groupby(keys, dropna=False)[sums].sum().reset_index()
    g["ctr"] = _div(g["cc_clicks"], g["cc_impressions"])
    g["cvr"] = _div(g["cc_conversions"], g["cc_clicks"])
    g["cpa"] = _div(g["cc_spend"], g["cc_conversions"])
    g["roas"] = _div(g["cc_revenue"], g["cc_spend"])
    g["vcr"] = _div(g["video_completes"], g["video_starts"])
    return g[dims + list(MEASURES)].sort_values(dims).reset_index(drop=True) if dims else g[list(MEASURES)]


# ---------------------------------------------------------------------------------------------------------------
# shaping
# ---------------------------------------------------------------------------------------------------------------
def _num(v: Any) -> Optional[float]:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(f) or math.isinf(f) else f


def _iso_day(v: Any) -> Optional[str]:
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return None
    return pd.Timestamp(v).date().isoformat()


def rows(df: pd.DataFrame, cols: Iterable[str]) -> list[dict]:
    out = []
    for r in df.to_dict("records"):
        o = {}
        for c in cols:
            v = r.get(c)
            if c == "week":
                o[c] = _iso_day(v)
            elif c in MEASURES or c in ("index_pct", "lift_pct", "n_creatives"):
                o[c] = _num(v)
            else:
                o[c] = None if v is None or (isinstance(v, float) and math.isnan(v)) else v
        out.append(o)
    return out


def full_weeks(weekly: pd.DataFrame, period: Optional[Mapping[str, Any]]) -> pd.DataFrame:
    """Weekly rows whose whole Monday-to-Sunday week lies inside the delivery period, sorted. A partial first or last
    week (delivery starts on a Wednesday, ends on a Monday) would read as a false dip or spike in a trend."""
    if not len(weekly):
        return weekly
    weekly = weekly.sort_values("week")
    start, end = (period or {}).get("start"), (period or {}).get("end")
    if not start or not end:
        return weekly
    wk = pd.to_datetime(weekly["week"])
    if wk.dt.tz is not None:  # the warehouse returns UTC timestamps
        wk = wk.dt.tz_convert(None)
    wk = wk.dt.normalize()
    keep = (wk >= pd.Timestamp(start)) & (wk + pd.Timedelta(days=6) <= pd.Timestamp(end))
    return weekly[keep.values]


def kpis_payload(total: pd.DataFrame, weekly: pd.DataFrame, creatives: pd.DataFrame, period: dict,
                 filters: Mapping[str, str]) -> dict:
    t = total.iloc[0].to_dict() if len(total) else {}
    weekly = full_weeks(weekly, period)
    tiles = []
    for key, label, fmt, note, better in TILES:
        tiles.append({"key": key, "label": label, "value": _num(t.get(key)), "format": fmt, "note": note,
                      "higher_is_better": better,
                      "trend": [{"week": _iso_day(r["week"]), "value": _num(r[key])} for r in weekly.to_dict("records")]})
    return {"simulated": True, "source": SOURCE, "period": period, "filters": dict(filters), "tiles": tiles,
            "top_creatives": top_creatives(creatives)}


def top_creatives(df: pd.DataFrame, n: int = 5) -> list[dict]:
    """Top creatives by CTR (CTV excluded), only those with enough impressions for the rate to mean something."""
    if not len(df):
        return []
    floor = max(TOP_FLOOR, 0.2 * float(df["impressions"].median()))
    d = df[(df["impressions"] >= floor) & df["ctr"].notna()].sort_values("ctr", ascending=False).head(n)
    return rows(d, ["creative_id", "creative_title", "brand", "media_type", "ctr", "spend", "impressions"])


def filters_payload(combos: pd.DataFrame, dates: pd.DataFrame) -> dict:
    segs = (combos[["segment_id", "segment"]].drop_duplicates().sort_values("segment")
            if len(combos) else pd.DataFrame(columns=["segment_id", "segment"]))
    uniq = lambda c: sorted({str(v) for v in combos[c].dropna()}) if len(combos) else []  # noqa: E731
    d = pd.to_datetime(dates["date"]) if len(dates) else pd.Series(dtype="datetime64[ns]")
    return {"simulated": True, "source": SOURCE, "brands": uniq("brand"), "channels": uniq("channel"),
            "segments": [{"id": r["segment_id"], "name": r["segment"]} for r in segs.to_dict("records")],
            "media_types": uniq("media_type"),
            "period": {"start": _iso_day(d.min()) if len(d) else None, "end": _iso_day(d.max()) if len(d) else None}}


def feature_label(name: str) -> str:
    f = tx.FEATURES_BY_NAME.get(name)
    return f.label if f else name.replace("_", " ").capitalize()


def level_label(value: Any) -> str:
    return str(value).replace("_", " ")


def _pct(x: Optional[float]) -> Optional[float]:
    return None if x is None else round(100 * x, 1)


def performance_payload(frames: Mapping[str, pd.DataFrame], filters: Mapping[str, str],
                        period: Optional[Mapping[str, Any]] = None) -> dict:
    ks = ["spend", "impressions", "ctr", "cvr", "cpa", "roas", "vcr"]
    return {"simulated": True, "source": SOURCE, "tab": "performance", "filters": dict(filters),
            "period": dict(period) if period else None,
            "by_channel": rows(frames["channel"], ["channel", *ks]),
            "by_segment": rows(frames["segment"], ["segment", "segment_id", *ks]),
            "by_week": rows(full_weeks(frames["week"], period), ["week", "spend", "impressions", "ctr", "cpa"]),
            "by_media_type": rows(frames["media_type"], ["media_type", *ks])}


def _kpi(value: Optional[str]) -> str:
    k = (value or "ctr").lower()
    if k not in KPI_LABELS:
        raise ValueError(f"kpi must be one of {sorted(KPI_LABELS)}")
    return k


def features_payload(lift: Optional[pd.DataFrame], coverage: Optional[pd.DataFrame], kpi: str) -> dict:
    kpi = _kpi(kpi)
    evaluated = set()
    if coverage is not None and len(coverage):
        evaluated = set(coverage.loc[coverage["status"] == "evaluated", "feature_name"])
    out = []
    if lift is not None and len(lift):
        d = lift[(lift["kpi"] == kpi) & (~lift["feature_value"].isin(SKIP_LEVELS))].copy()
        d = d.sort_values("lift_pct", ascending=kpi == "cpa")
        for r in d.to_dict("records"):
            out.append({"feature": r["feature_name"], "feature_label": feature_label(r["feature_name"]),
                        "category": r.get("feature_category"), "level": r["feature_value"],
                        "level_label": level_label(r["feature_value"]), "lift_pct": _pct(_num(r["lift_pct"])),
                        "z_score": _num(r.get("z_score")), "n_creatives": _num(r["n_creatives"]),
                        "effect": r.get("effect"), "evaluated": r["feature_name"] in evaluated})
    return {"simulated": True, "source": "feature_lift · SIMULATED campaign data", "tab": "features", "kpi": kpi,
            "filters_applied": False, "note": "Feature lifts are computed over all brands, channels and audiences.",
            "rows": out}


def affinity_payload(affinity: Optional[pd.DataFrame], kpi: str, max_levels: int = 12) -> dict:
    """Segment x feature-level index (the same creatives in this audience vs all others), for the strongest levels."""
    kpi = _kpi(kpi)
    cells, levels, segments = [], [], []
    if affinity is not None and len(affinity):
        d = affinity[(affinity["kpi"] == kpi) & (~affinity["feature_value"].isin(SKIP_LEVELS))
                     & (affinity["n_creatives"] >= 5)].copy()
        d["key"] = d["feature_name"] + "=" + d["feature_value"].astype(str)
        strength = d.assign(s=d["index_z"].abs()).groupby("key")["s"].max().sort_values(ascending=False)
        keep = list(strength.index[:max_levels])
        d = d[d["key"].isin(keep)]
        segments = sorted(d["segment_name"].unique().tolist())
        for k in keep:
            f, _, v = k.partition("=")
            levels.append({"key": k, "feature": f, "level": v, "label": f"{feature_label(f)}: {level_label(v)}"})
        for r in d.to_dict("records"):
            cells.append({"segment": r["segment_name"], "key": r["key"], "feature": r["feature_name"],
                          "level": r["feature_value"], "index_pct": _pct(_num(r["index_vs_all"]) - 1
                                                                          if _num(r["index_vs_all"]) is not None else None),
                          "z": _num(r.get("index_z")), "n_creatives": _num(r["n_creatives"])})
    return {"simulated": True, "source": "audience_feature_affinity · SIMULATED campaign data", "tab": "affinity",
            "kpi": kpi, "filters_applied": False, "segments": segments, "levels": levels, "cells": cells}


# ---------------------------------------------------------------------------------------------------------------
# Genie ask (background jobs)
# ---------------------------------------------------------------------------------------------------------------
def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass
class AskJob:
    id: str
    question: str
    conversation_id: Optional[str] = None
    status: str = "running"  # running | done | error
    started_at: str = field(default_factory=_now)
    elapsed_s: Optional[float] = None
    text: Optional[str] = None
    sql: Optional[str] = None
    description: Optional[str] = None
    columns: list = field(default_factory=list)
    rows: list = field(default_factory=list)
    suggested_questions: list = field(default_factory=list)
    text_source: Optional[str] = None  # genie | app (summary of a function result) | description
    message_id: Optional[str] = None
    space_id: Optional[str] = None
    error: Optional[str] = None
    message: Optional[str] = None  # what Genie received when the app added context (the ad's profile), else None
    about: Optional[dict] = None   # the creative the question is about (Analyze), else None
    simulated: bool = True
    note: str = "AI-generated by Genie on SIMULATED campaign data. Verify before acting."

    def to_dict(self) -> dict:
        return asdict(self)


def parse_genie(message: Mapping[str, Any], result: Optional[Mapping[str, Any]], max_rows: int = 50) -> dict:
    """A completed Genie message (REST JSON) and its query result -> the ask payload fields."""
    texts, sql, desc, suggested = [], None, None, []
    for a in message.get("attachments") or []:
        if (a.get("text") or {}).get("content"):
            texts.append(a["text"]["content"])
        q = a.get("query") or {}
        if q.get("query") and sql is None:
            sql, desc = q["query"], q.get("description") or q.get("title")
        sq = a.get("suggested_questions")
        if isinstance(sq, dict):
            suggested += sq.get("questions") or []
        elif isinstance(sq, list):
            suggested += sq
    cols, data = [], []
    sr = (result or {}).get("statement_response") or {}
    if sr:
        cols = [c.get("name") for c in ((sr.get("manifest") or {}).get("schema") or {}).get("columns") or []]
        data = ((sr.get("result") or {}).get("data_array") or [])[:max_rows]
    summary = None if texts else summarize_function_result(sql, cols, data)
    text = "\n\n".join(texts) or summary or desc
    return {"text": text, "sql": sql, "description": desc, "columns": cols, "rows": data,
            "text_source": "genie" if texts else ("app" if summary else "description"),
            "suggested_questions": [str(s) for s in suggested][:4]}


# Genie answers a trusted UC function call with its result table and no text. For the space's three functions the
# app writes the sentence from the returned rows (no extra model call); the UI labels it as written by the app.
_FN = re.compile(r"`?(creative_profile|top_features_for_segment|segments_for_creative)`?\s*\(")
_SKIP = {None, "", "not_applicable", "unknown", "none_detected"}


def _words(v: Any) -> Optional[str]:
    s = None if v is None else str(v).strip()
    return None if s in _SKIP else s.replace("_", " ")


def _f(v: Any) -> Optional[float]:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def summarize_function_result(sql: Optional[str], cols: list, rows: list) -> Optional[str]:
    m = _FN.search(sql or "")
    if not m or not cols or not rows:
        return None
    recs = [dict(zip(cols, r)) for r in rows]
    fn = m.group(1)
    if fn == "creative_profile":
        r = recs[0]
        dur = _f(r.get("duration_s"))
        head = f"{r.get('creative_id')} is “{r.get('title')}”, a {_words(r.get('media_type')) or 'creative'}"
        head += f" for {r.get('brand')}" + (f" ({_words(r.get('product_category'))})" if _words(r.get("product_category")) else "")
        head += (f", {dur:.0f} s long." if dur else ".")
        hook = str(r.get("hook_style") or "")
        parts = [("It has no distinct opening hook" if hook == "none" else
                  f"It opens with {_words(hook)}" if _words(hook) else None),
                 (f"its main appeal is {_words(r.get('core_message_appeal'))}" if _words(r.get("core_message_appeal")) else None),
                 (f"talent: {_words(r.get('talent_presence'))}" if _words(r.get("talent_presence")) else None),
                 (f"setting: {_words(r.get('context_setting'))}" if _words(r.get("context_setting")) else None),
                 ("no call to action" if r.get("cta_mechanism") == "none" else
                  f"call to action: {_words(r.get('cta_mechanism'))}" if _words(r.get("cta_mechanism")) else None),
                 (f"sound: {_words(r.get('audio_architecture'))}" if _words(r.get("audio_architecture")) else None)]
        body = "; ".join(p for p in parts if p)
        text = head + (f" {body[0].upper() + body[1:]}." if body else "")
        imp, ctr, spend = _f(r.get("simulated_impressions")), _f(r.get("simulated_ctr_pct")), _f(r.get("simulated_spend_usd"))
        if imp is not None and ctr is not None:
            text += (f" In the simulated campaign data it had {imp:,.0f} impressions and a {ctr:.2f}% CTR"
                     + (f" on ${spend:,.0f} of spend" if spend is not None else "") + " (simulated).")
        return text
    if fn == "top_features_for_segment":
        seg, kpi = recs[0].get("segment_name"), str(recs[0].get("kpi") or "ctr").upper()

        def lv(r):
            p = _f(r.get("lift_pct"))
            return (f"{feature_label(str(r.get('feature_name')))}: {level_label(r.get('feature_value'))}"
                    + (f" ({p:+.0f}%, {r.get('n_creatives')} creatives)" if p is not None else ""))
        best = sorted((r for r in recs if r.get("lens") == "works_best"), key=lambda r: _f(r.get("lens_rank")) or 99)[:3]
        avoid = sorted((r for r in recs if r.get("lens") == "avoid"), key=lambda r: _f(r.get("lens_rank")) or 99)[:2]
        if not best:
            return None
        text = f"In the simulated data, for {seg} on {kpi} the creative features most associated with a better {kpi} are " \
               + "; ".join(lv(r) for r in best) + "."
        if avoid:
            text += " Associated with a weaker result: " + "; ".join(lv(r) for r in avoid) + "."
        return text + " These are associations in simulated data, not causes."
    if fn == "segments_for_creative":
        cid, by = recs[0].get("creative_id"), {}
        for r in sorted(recs, key=lambda r: _f(r.get("segment_rank")) or 99):
            by.setdefault(str(r.get("kpi") or "").upper(), []).append(r)

        def seg(r):
            p = _f(r.get("expected_lift_vs_other_audiences_pct"))
            return f"{r.get('segment_name')}" + (f" ({p:+.0f}%)" if p is not None else "")
        lines = [f"{k}: " + ", ".join(seg(r) for r in v[:3]) for k, v in by.items() if k]
        if not lines:
            return None
        return (f"In the simulated data, the audiences that fit {cid} best, against other audiences, are " + "; ".join(lines)
                + ". The table shows the creative features behind each ranking. Recommend-only, on simulated data.")
    return None


class AskService:
    """Runs ``backend.ask_genie`` per question in a thread; the UI polls ``GET /api/ask/{id}``."""

    def __init__(self, backend: Any, registry: Any, timeout_s: float = 90.0):
        self.backend, self.jobs, self.timeout_s = backend, registry, timeout_s
        self._tasks: set = set()

    def start(self, question: str, conversation_id: Optional[str], message: Optional[str] = None,
              about: Optional[dict] = None) -> AskJob:
        job = AskJob("AQ-" + uuid.uuid4().hex[:10], question, conversation_id, message=message, about=about)
        self.jobs.add(job.id, job)
        task = asyncio.get_running_loop().create_task(self._run(job))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return job

    async def _run(self, job: AskJob) -> None:
        t0 = time.monotonic()
        try:
            res = await asyncio.wait_for(
                asyncio.to_thread(self.backend.ask_genie, job.message or job.question, job.conversation_id, self.timeout_s),
                timeout=self.timeout_s + 10)
            for k, v in res.items():
                if hasattr(job, k):
                    setattr(job, k, v)
            job.status = "error" if res.get("error") else "done"
        except asyncio.TimeoutError:
            job.status, job.error = "error", f"Genie did not answer within {int(self.timeout_s)} s"
        except Exception as e:
            job.status, job.error = "error", errors.safe_error(e, 1000)
        job.elapsed_s = round(time.monotonic() - t0, 1)


__all__ = ["AskJob", "AskService", "DASHBOARD_TABS", "DIMS", "FILTERS", "MEASURES", "METRIC_VIEW", "SOURCE", "TILES",
           "affinity_payload", "aggregate", "clean_filters", "features_payload", "filters_payload", 
           "kpi_sql", "kpis_payload", "parse_genie", "performance_payload", "top_creatives"]

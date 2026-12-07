"""The User persona's insight panels, read from the governed metric-view layer (``src/metric_views``).

Pure query building and shaping, shared by the real backend (SQL on the metric views, parameters bound) and the mock
backend (the same columns from pandas):

* **periods**: the delivery's calendar quarters (the simulated waves). ``compare`` = latest quarter vs the one before.
* **choices** (Overview "Creative choices and <KPI>", Dashboard "What works"): ``feature_performance_metrics`` lift
  of each feature level vs the same channel x placement baseline; with a filter, also vs the selection's average
  (``creative_performance_metrics``), which is what the ranking uses then.
* **attention** (Overview "Creatives that need attention"): ``creative_performance_metrics`` actual vs expected per
  creative (no fan-out), with the traits from the choices chart that explain it.
* **audiences** (Overview "Who responds to what") and the **matrix** (Dashboard "Audience x Creative", Analyze
  "How this creative's traits do with each audience"): three lenses per audience x feature level x KPI - the KPI
  value and the lift vs the audience's own baseline come from ``feature_performance_metrics`` (filterable); the index
  vs other audiences depends on the selection, so it comes from ``audience_feature_affinity`` over all data.
* **library**: ``creative_library_metrics`` and ``fingerprint_quality_metrics``.

Units: lifts are ratios in the API's ``lift`` fields and percent points in ``*_pct`` fields (38.2 = +38.2 %).
Labels are plain language (:func:`phrase`), never raw keys. Every performance number is SIMULATED.
"""

from __future__ import annotations

from datetime import date
from typing import Any, Iterable, Mapping, Optional, Sequence

import pandas as pd

from creative_intel import taxonomy as tx

FEATURE_MV, CREATIVE_MV = "feature_performance_metrics", "creative_performance_metrics"
LIBRARY_MV, QUALITY_MV = "creative_library_metrics", "fingerprint_quality_metrics"
KPIS = ("ctr", "cvr", "cpa", "roas", "vcr")
KPI_NAMES = {"ctr": "CTR", "cvr": "CVR", "cpa": "CPA", "roas": "ROAS", "vcr": "VCR"}
LOWER_BETTER = {"cpa"}
LENSES = (("value", "Value"), ("lift_audience", "Lift vs audience"), ("index", "Index vs other audiences"))
SKIP = {"not_applicable", "unknown", "none_detected"}
MIN_N, MIN_N_FILTERED = 5, 3            # creatives behind a feature level
MIN_VOLUME, MIN_VOLUME_FILTERED = 50_000, 10_000   # KPI denominator volume (impressions for CTR)
ATTENTION_FLOOR = 20_000                # impressions before a creative's gap means something
STRONG_Z = 2.0
MIN_GAP = 0.03                         # an audience's standout trait is at least 3 % better
FILTER_DIMS = {"brand": "Brand", "channel": "Channel", "media_type": "Media Type"}
GROUP_ORDER = ("Visual and Pacing", "Brand and Product", "Talent", "Messaging and Copy", "Audio and Voice")
GROUP_LABELS = {"Visual and Pacing": "Opening & visuals", "Brand and Product": "Brand", "Talent": "People",
                "Messaging and Copy": "Message & CTA", "Audio and Voice": "Sound"}

# feature -> level -> plain-language phrase (what a media planner would say); other levels: "<Feature label>: <level>"
PHRASES: dict[str, dict[str, str]] = {
    "hook_style": {"none": "No opening hook", "product_reveal": "Opens on the product", "talent_face": "Opens on a face",
                   "bold_text": "Opens with bold text", "question_or_problem": "Opens with a question or problem",
                   "action_motion": "Opens on action", "brand_logo": "Opens on the logo"},
    "cta_mechanism": {"none": "No call to action", "verbal": "Spoken call to action", "button": "Button call to action",
                      "url_text": "Web address on screen"},
    "cta_timing": {"early": "Call to action early", "mid": "Call to action mid-ad", "late": "Call to action at the end"},
    "first_brand_mention": {"early": "Brand in the first 2 s", "mid": "Brand at 2-5 s", "late": "Brand appears after 5 s"},
    "direct_camera_engagement": {"true": "Talks to camera", "false": "Nobody talks to camera"},
    "core_message_appeal": {"value_price": "Price / value appeal", "functional_benefit": "Functional benefit",
                            "emotional": "Emotional appeal", "aspirational_lifestyle": "Aspirational lifestyle",
                            "social_proof": "Social proof", "urgency_scarcity": "Urgency / scarcity"},
    "talent_presence": {"none": "No people", "single_person": "One person", "multiple_people": "Several people",
                        "hands_only": "Hands only", "illustrated_character": "Illustrated character"},
    "context_setting": {"home_indoor": "Set at home", "outdoor_urban": "Set in the city", "outdoor_nature": "Set outdoors",
                        "retail_store": "Set in a store", "studio_plain": "Plain studio", "workplace": "Set at work",
                        "abstract_graphic": "Graphic background"},
    "audio_architecture": {"voiceover_music": "Voice-over with music", "voiceover_only": "Voice-over, no music",
                           "music_only": "Music only", "dialogue": "Dialogue"},
    "dominant_color_tone": {"warm": "Warm colours", "cool": "Cool colours", "neutral": "Neutral colours",
                            "pastel": "Pastel colours", "vibrant_multicolor": "Vibrant colours",
                            "dark_moody": "Dark, moody look"},
    "scene_cut_velocity": {"fast": "Fast cuts", "medium": "Medium pace", "slow": "Slow, long shots"},
    "visual_complexity": {"low": "Simple frame", "medium": "Moderately busy frame", "high": "Busy frame"},
    "on_screen_text_presence": {"light": "Little on-screen text", "moderate": "Some on-screen text",
                                "heavy": "Lots of on-screen text"},
    "speech_rate": {"slow": "Slow speech", "conversational": "Conversational speech", "fast": "Fast speech"},
    "acoustic_energy": {"calm": "Calm sound", "moderate": "Moderate energy", "high": "High-energy sound"},
    "hero_product_presence": {"low": "Product seldom on screen", "medium": "Product on screen often",
                              "high": "Product on screen most of the time"},
    "brand_exposure_share": {"low": "Brand seldom on screen", "medium": "Brand on screen often",
                             "high": "Brand on screen most of the time"},
    "brand_prominence": {"low": "Subtle branding", "medium": "Clear branding", "high": "Dominant branding"},
}


def phrase(feature: str, level: Any) -> str:
    lv = str(level)
    p = PHRASES.get(feature, {}).get(lv)
    if p:
        return p
    f = tx.FEATURES_BY_NAME.get(feature)
    return f"{f.label if f else feature.replace('_', ' ').capitalize()}: {lv.replace('_', ' ')}"


def group_of(feature: str) -> str:
    f = tx.FEATURES_BY_NAME.get(feature)
    return GROUP_LABELS.get(f.category, f.category) if f else "Other"


def _num(v: Any) -> Optional[float]:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return None if x != x or x in (float("inf"), float("-inf")) else x


def kpi_key(value: Optional[str], allowed: Iterable[str] = KPIS) -> str:
    k = str(value or "ctr").strip().lower()
    if k not in set(allowed):
        raise ValueError(f"kpi must be one of {', '.join(allowed)}")
    return k


def good_ratio(lift: Optional[float], kpi: str) -> Optional[float]:
    """The lift in the good direction (> 1 is better), so CPA can be ranked with the others."""
    if lift is None or lift <= 0:
        return None
    return 1 / lift if kpi in LOWER_BETTER else lift


# ---------------------------------------------------------------------------------------------------------------
# periods (calendar quarters of the delivery = the simulated waves)
# ---------------------------------------------------------------------------------------------------------------
def _quarter(d: date) -> str:
    return f"{d.year}-Q{(d.month - 1) // 3 + 1}"


def _q_bounds(q: str) -> tuple[date, date]:
    y, n = int(q[:4]), int(q[-1])
    start = date(y, 3 * (n - 1) + 1, 1)
    end = (date(y + 1, 1, 1) if n == 4 else date(y, 3 * n + 1, 1)) - pd.Timedelta(days=1).to_pytimedelta()
    return start, end


def quarters(period: Optional[Mapping[str, Any]]) -> list[str]:
    if not period or not period.get("start") or not period.get("end"):
        return []
    s, e = pd.Timestamp(period["start"]).date(), pd.Timestamp(period["end"]).date()
    out, cur = [], date(s.year, 3 * ((s.month - 1) // 3) + 1, 1)
    while cur <= e:
        out.append(_quarter(cur))
        cur = _q_bounds(_quarter(cur))[1] + pd.Timedelta(days=1).to_pytimedelta()
    return out


def _q_label(q: str) -> str:
    return f"Q{q[-1]} {q[:4]}"


def resolve_period(key: Optional[str], period: Optional[Mapping[str, Any]]) -> dict:
    """``compare`` (latest quarter vs the previous one; the default when there are two), a quarter (``2026-Q3``) or
    ``all``. Returns the options, the chosen key, the quarter to filter the metric views on, the date range for
    ``campaign_kpis`` and the comparison ranges."""
    qs = quarters(period)
    ps, pe = (str(period.get("start")), str(period.get("end"))) if period else (None, None)

    def rng(q):
        s, e = _q_bounds(q)
        return max(str(s), ps or str(s)), min(str(e), pe or str(e))

    options = []
    if len(qs) >= 2:
        options.append({"key": "compare", "label": f"{_q_label(qs[-1])[:2]} vs {_q_label(qs[-2])[:2]}"})
        options += [{"key": q, "label": _q_label(q)} for q in qs]
        options.append({"key": "all", "label": "Both" if len(qs) == 2 else "All"})
    else:
        options.append({"key": "all", "label": "Whole period"})
    keys = {o["key"] for o in options}
    k = key if key in keys else ("compare" if "compare" in keys else "all")
    out = {"key": k, "options": options, "quarters": qs, "quarter": None, "dates": None, "current": None,
           "previous": None}
    if k == "compare":
        out.update(quarter=qs[-1], dates=rng(qs[-1]),
                   current={"key": qs[-1], "label": _q_label(qs[-1]), "start": rng(qs[-1])[0], "end": rng(qs[-1])[1]},
                   previous={"key": qs[-2], "label": _q_label(qs[-2]), "start": rng(qs[-2])[0], "end": rng(qs[-2])[1]})
    elif k != "all":
        out.update(quarter=k, dates=rng(k), current={"key": k, "label": _q_label(k), "start": rng(k)[0], "end": rng(k)[1]})
    return out


def compare_tiles(tiles: list[dict], previous: Optional[Mapping[str, Any]]) -> list[dict]:
    """Add ``previous_value``, ``delta_pct`` (relative change) and ``delta_good`` (better / worse) to KPI tiles."""
    out = []
    for t in tiles:
        t = dict(t)
        pv = _num((previous or {}).get(t["key"])) if previous is not None else None
        v = _num(t.get("value"))
        t["previous_value"] = pv
        t["delta_pct"] = round(100 * (v / pv - 1), 1) if v is not None and pv not in (None, 0) else None
        hib = t.get("higher_is_better")
        t["delta_good"] = (None if t["delta_pct"] is None or hib is None or t["delta_pct"] == 0
                           else (t["delta_pct"] > 0) == bool(hib))
        out.append(t)
    return out


# ---------------------------------------------------------------------------------------------------------------
# SQL on the metric views (parameters bound, names whitelisted)
# ---------------------------------------------------------------------------------------------------------------
def mv_sql(view: str, dims: Sequence[tuple[str, str]], measures: Sequence[tuple[str, str]],
           filters: Mapping[str, str], quarter: Optional[str] = None, levels: Optional[Sequence[str]] = None,
           filter_dims: Mapping[str, str] = FILTER_DIMS, segment: bool = True) -> tuple[str, dict]:
    """``SELECT <dims>, MEASURE(<measures>) FROM <view> WHERE <filters> GROUP BY ALL``. ``filters`` are clean values
    (``user_api.clean_filters``); ``levels`` are ``feature=level`` keys (``clean_levels``)."""
    cols = [f"`{d}` AS {a}" for a, d in dims] + [f"MEASURE(`{m}`) AS {a}" for a, m in measures]
    where, params = [], {}
    for k, v in filters.items():
        if k == "segment":
            if segment:
                where.append("(`Segment Name` = :segment OR `Segment ID` = :segment)")
                params[k] = v
        elif k in filter_dims:
            where.append(f"`{filter_dims[k]}` = :{k}")
            params[k] = v
    if quarter:
        where.append("`Quarter` = :quarter")
        params["quarter"] = quarter
    if levels:
        ors = []
        for i, key in enumerate(levels):
            f, _, lv = key.partition("=")
            ors.append(f"(`Feature` = :f{i} AND `Level` = :l{i})")
            params[f"f{i}"], params[f"l{i}"] = f, lv
        where.append("(" + " OR ".join(ors) + ")")
    sql = f"SELECT {', '.join(cols)} FROM {view}"
    if where:
        sql += " WHERE " + " AND ".join(where)
    return sql + " GROUP BY ALL", params


def clean_levels(raw: Optional[str], max_levels: int = 40) -> list[str]:
    """``hook_style=none,cta_mechanism=verbal`` -> validated keys (known features, plain level values)."""
    out = []
    for key in [x.strip() for x in str(raw or "").split(",") if x.strip()][:max_levels]:
        f, sep, lv = key.partition("=")
        if not sep or f not in tx.FEATURES_BY_NAME or not lv.replace("_", "").replace(".", "").isalnum():
            raise ValueError(f"invalid level {key!r}: expected feature=level")
        out.append(f"{f}={lv}")
    return out


def feature_measures(kpi: str, by_segment: bool = False) -> list[tuple[str, str]]:
    K = KPI_NAMES[kpi]
    m = [("value", K), ("lift", f"{K} Lift"), ("n_creatives", "Creatives"), ("volume", f"{K} Volume")]
    if by_segment:
        m.append(("lift_audience", f"{K} Lift vs Audience"))
    return m


def creative_measures(kpi: str) -> list[tuple[str, str]]:
    K = KPI_NAMES[kpi]
    return [("actual", K), ("expected", f"Expected {K}"), ("lift", f"{K} Lift"), ("impressions", "Impressions"),
            ("spend", "Spend")]


# ---------------------------------------------------------------------------------------------------------------
# shaping
# ---------------------------------------------------------------------------------------------------------------
def _records(df: Optional[pd.DataFrame]) -> list[dict]:
    if df is None or not len(df):
        return []
    return df.astype(object).where(df.notna(), None).to_dict("records")


def _z_map(lift: Optional[pd.DataFrame], kpi: str) -> dict:
    """(feature, level) -> z (positive = goes with a better KPI), from feature_lift over all delivery."""
    if lift is None or not len(lift):
        return {}
    d = lift[lift["kpi"] == kpi]
    return {(r["feature_name"], str(r["feature_value"])): _num(r.get("z_score")) for r in _records(d)}


def choice_rows(kpi: str, frame: Optional[pd.DataFrame], lift: Optional[pd.DataFrame] = None,
                selection_lift: Optional[float] = None, filtered: bool = False,
                floors: Optional[Mapping[str, float]] = None) -> list[dict]:
    """Every feature level with enough evidence, best first (good direction). ``frame``: feature, level, value, lift,
    n_creatives, volume (``feature_performance_metrics``). With ``selection_lift`` the level is also compared with
    the selection's own average, and ``rank`` uses that."""
    zs = _z_map(lift, kpi)
    n_min, v_min = (MIN_N_FILTERED, MIN_VOLUME_FILTERED) if filtered else (MIN_N, MIN_VOLUME)
    if floors:  # a small library (the mock) lowers the evidence floors
        n_min, v_min = min(n_min, floors.get("n", n_min)), min(v_min, floors.get("volume", v_min))
    sel = good_ratio(selection_lift, kpi) if selection_lift else None
    out = []
    for r in _records(frame):
        f, lv = r.get("feature"), str(r.get("level"))
        lift_v, n, vol = _num(r.get("lift")), _num(r.get("n_creatives")) or 0, _num(r.get("volume")) or 0
        g = good_ratio(lift_v, kpi)
        if f is None or lv in SKIP or g is None or n < n_min or vol < v_min:
            continue
        rank = g / sel if sel else g
        z = zs.get((f, lv))
        strong = n >= MIN_N and z is not None and abs(z) >= STRONG_Z and (z > 0) == (rank >= 1)
        out.append({"key": f"{f}={lv}", "feature": f, "level": lv, "label": phrase(f, lv), "group": group_of(f),
                    "feature_label": tx.FEATURES_BY_NAME[f].label if f in tx.FEATURES_BY_NAME else f,
                    "value": _num(r.get("value")), "lift": lift_v,
                    "lift_pct": round(100 * (lift_v - 1), 1) if lift_v is not None else None,
                    "vs_selection_pct": round(100 * (lift_v / selection_lift - 1), 1) if selection_lift else None,
                    "good_pct": round(100 * (rank - 1), 1), "better": rank >= 1, "n_creatives": int(n),
                    "volume": vol, "z_score": z, "evidence": "strong" if strong else "weaker"})
    return sorted(out, key=lambda x: -x["good_pct"])


def choices_payload(kpi: str, rows: list[dict], filtered: bool, period: Mapping[str, Any], top: int = 5) -> dict:
    better = [r for r in rows if r["better"]][:top]
    worse = [r for r in reversed(rows) if not r["better"]][:top]
    basis = "vs_selection" if filtered else "lift"
    return {"simulated": True, "source": f"{FEATURE_MV} (metric view) · SIMULATED campaign data", "kpi": kpi,
            "kpi_name": KPI_NAMES[kpi], "lower_is_better": kpi in LOWER_BETTER, "basis": basis,
            "basis_note": ("Compared with the average ad in this selection, on the same channels and placements."
                           if filtered else "Compared with ads on the same channel and placement."),
            "period": {k: period.get(k) for k in ("key", "quarter")}, "better": better, "worse": worse,
            "n_levels": len(rows), "evidence_rule": f"● strong: z ≥ {STRONG_Z:g} over all delivery and ≥ {MIN_N} ads"}


def features_tab_payload(kpi: str, rows: list[dict], coverage: Optional[pd.DataFrame], filtered: bool,
                         period: Mapping[str, Any]) -> dict:
    """Dashboard "What works": every feature level with enough evidence, best first, filter- and period-aware."""
    evaluated = set()
    if coverage is not None and len(coverage):
        evaluated = set(coverage.loc[coverage["status"] == "evaluated", "feature_name"])
    out = []
    for r in rows:
        out.append({**r, "category": tx.FEATURES_BY_NAME[r["feature"]].category if r["feature"] in tx.FEATURES_BY_NAME else None,
                    "level_label": r["level"].replace("_", " "), "effect": "helps" if r["better"] else "hurts",
                    "evaluated": r["feature"] in evaluated,
                    # the bar the chart draws: vs the selection when filtered, else vs the channel x placement baseline
                    "bar_pct": r["vs_selection_pct"] if filtered and r.get("vs_selection_pct") is not None else r["lift_pct"]})
    return {"simulated": True, "source": f"{FEATURE_MV} (metric view) · SIMULATED campaign data", "tab": "features",
            "kpi": kpi, "kpi_name": KPI_NAMES[kpi], "lower_is_better": kpi in LOWER_BETTER, "filters_applied": True,
            "basis": "vs_selection" if filtered else "lift", "period_key": period.get("key"),
            "periods": period.get("options"),
            "note": ("Lift of the ads with each trait vs the average ad in this selection, on the same channels and "
                     "placements." if filtered else "Lift of the ads with each trait vs ads on the same channel and "
                     "placement, over all brands, channels and audiences."),
            "rows": out}


def attention_payload(kpi: str, creatives: Optional[pd.DataFrame], levels: Optional[pd.DataFrame],
                      choices: list[dict], period: Mapping[str, Any], top: int = 5,
                      only_level: Optional[str] = None) -> dict:
    """Creatives furthest below and above what the same delivery would get, with the traits that explain it.
    ``only_level`` (``feature=level``) keeps the creatives that carry it (a click on the choices chart)."""
    by_key = {c["key"]: c for c in choices}
    lv: dict[str, list[str]] = {}
    for r in _records(levels):
        lv.setdefault(r["creative_id"], []).append(f"{r['feature_name']}={r['feature_value']}")
    items = []
    for r in _records(creatives):
        if only_level and only_level not in lv.get(r["creative_id"], []):
            continue
        imp, g = _num(r.get("impressions")) or 0, good_ratio(_num(r.get("lift")), kpi)
        if imp < ATTENTION_FLOOR or g is None:
            continue
        items.append({"creative_id": r["creative_id"], "title": r.get("creative_title") or r["creative_id"],
                      "brand": r.get("brand"), "media_type": r.get("media_type"), "platform_fit": r.get("platform_fit"),
                      "actual": _num(r.get("actual")), "expected": _num(r.get("expected")),
                      "gap_pct": round(100 * (_num(r.get("lift")) - 1), 1), "good_pct": round(100 * (g - 1), 1),
                      "impressions": imp, "spend": _num(r.get("spend"))})

    def traits(cid: str, better: bool) -> list[dict]:
        mine = [by_key[k] for k in lv.get(cid, []) if k in by_key and by_key[k]["better"] == better]
        mine.sort(key=lambda c: -abs(c["good_pct"]))
        return [{"key": c["key"], "label": c["label"], "good_pct": c["good_pct"]} for c in mine[:2]]

    items.sort(key=lambda x: x["good_pct"])
    under = [dict(x, traits=traits(x["creative_id"], False)) for x in items[:top] if x["good_pct"] < 0]
    over = [dict(x, traits=traits(x["creative_id"], True)) for x in reversed(items[-top:]) if x["good_pct"] > 0]
    return {"simulated": True, "source": f"{CREATIVE_MV} (metric view) · SIMULATED campaign data", "kpi": kpi,
            "kpi_name": KPI_NAMES[kpi], "lower_is_better": kpi in LOWER_BETTER,
            "period": {k: period.get(k) for k in ("key", "quarter")}, "under": under, "over": over,
            "floor_impressions": ATTENTION_FLOOR,
            "level": ({"key": only_level, "label": phrase(*only_level.split("=", 1))} if only_level else None),
            "note": "Each creative against what its own channel and placement mix would get. Simulated delivery."}


def _index_rows(affinity: Optional[pd.DataFrame], kpi: str) -> list[dict]:
    if affinity is None or not len(affinity):
        return []
    d = affinity[(affinity["kpi"] == kpi) & ~affinity["feature_value"].astype(str).isin(SKIP)]
    return _records(d)


def audiences_payload(kpi: str, affinity: Optional[pd.DataFrame], best_fit: Optional[pd.DataFrame],
                      titles: Mapping[str, str], segments: Optional[pd.DataFrame] = None) -> dict:
    """One row per audience: its strongest creative trait vs the other audiences (index, over all data), and the
    model's best-fit creative when the audience-fit scores exist."""
    by_seg: dict[str, list[dict]] = {}
    for r in _index_rows(affinity, kpi):
        by_seg.setdefault(r["segment_id"], []).append(r)
    # best fit = the creative the model rates furthest above the AVERAGE creative for this audience (each score's
    # lift vs the creative's other audiences also carries the audience's own level, which is the same for everyone)
    fits: dict[str, dict] = {}
    rel: dict[str, list[tuple[float, dict]]] = {}
    for r in _records(best_fit):
        p = _num(r.get("predicted_lift_pct"))
        if str(r.get("kpi")) == kpi and p is not None:
            rel.setdefault(r["segment_id"], []).append((1 + p / 100, r))
    for seg, xs in rel.items():
        mean = sum(x for x, _ in xs) / len(xs)
        x, r = max(xs, key=lambda t: t[0])
        fits[seg] = {**r, "vs_other_creatives_pct": round(100 * (x / mean - 1), 1) if mean > 0 else None}
    names = {}
    for r in _records(segments):
        names[r["segment_id"]] = r.get("segment_name")
    rows = []
    for seg in sorted(set(by_seg) | set(names) | set(fits)):
        cands = []
        for r in by_seg.get(seg, []):
            ix, n = _num(r.get("index_vs_all")), _num(r.get("n_creatives")) or 0
            g = good_ratio(ix, kpi)
            if g is None or n < MIN_N:
                continue
            z = _num(r.get("index_z"))
            cands.append((g, z, r))
        name = names.get(seg) or next((r.get("segment_name") for r in by_seg.get(seg, [])), None) or seg
        row = {"segment_id": seg, "segment": name, "trait": None, "best_fit": None}
        cands = [c for c in cands if c[0] - 1 >= MIN_GAP]  # a standout, not noise
        if cands:
            strong = [c for c in cands if c[1] is not None and c[1] >= STRONG_Z]
            g, z, r = max(strong or cands, key=lambda c: c[0])
            row["trait"] = {"key": f"{r['feature_name']}={r['feature_value']}",
                            "label": phrase(r["feature_name"], r["feature_value"]),
                            "index_pct": round(100 * (_num(r["index_vs_all"]) - 1), 1), "good_pct": round(100 * (g - 1), 1),
                            "n_creatives": int(_num(r.get("n_creatives")) or 0),
                            "evidence": "strong" if strong else "weaker"}
        f = fits.get(seg)
        if f:
            cid = f["creative_id"]
            row["best_fit"] = {"creative_id": cid, "title": titles.get(cid) or cid,
                               "vs_other_creatives_pct": f.get("vs_other_creatives_pct"),
                               "predicted_lift_pct": _num(f.get("predicted_lift_pct")),
                               "model": f"{f.get('model_alias') or 'champion'} v{f.get('model_version')}"}
        rows.append(row)
    return {"simulated": True, "kpi": kpi, "kpi_name": KPI_NAMES[kpi], "lower_is_better": kpi in LOWER_BETTER,
            "rows": rows, "best_fit_available": best_fit is not None and len(fits) > 0,
            "source": "audience_feature_affinity (over all data) · audience_fit_scores (@champion) · SIMULATED",
            "note": "Trait: the creative feature that goes with this audience's best KPI compared with the other "
                    "audiences (computed over all data). Best-fit creative: the ad the audience-fit model rates furthest above "
                    "the average ad for this audience."}


def matrix_payload(kpi: str, lens: str, frame: Optional[pd.DataFrame], affinity: Optional[pd.DataFrame],
                   filters_applied: bool, segments_order: Optional[Sequence[str]] = None,
                   levels: Optional[Sequence[str]] = None) -> dict:
    """Features x audiences for one KPI and lens. ``frame`` (lenses value / lift_audience): segment, feature, level,
    value, lift_audience, n_creatives, volume from ``feature_performance_metrics``; lens ``index`` reads ``affinity``."""
    cells, seen = [], {}
    if lens == "index":
        for r in _index_rows(affinity, kpi):
            ix = _num(r.get("index_vs_all"))
            cells.append({"segment": r.get("segment_name"), "feature": r["feature_name"], "level": str(r["feature_value"]),
                          "value": round(100 * (ix - 1), 1) if ix is not None else None,
                          "good": (good_ratio(ix, kpi) or 1) >= 1, "n_creatives": int(_num(r.get("n_creatives")) or 0),
                          "volume": _num(r.get("impressions")), "z": _num(r.get("index_z"))})
    else:
        for r in _records(frame):
            lv = str(r.get("level"))
            if lv in SKIP:
                continue
            if lens == "value":
                v = _num(r.get("value"))
                good = None
            else:
                la = _num(r.get("lift_audience"))
                v = round(100 * (la - 1), 1) if la is not None else None
                good = (good_ratio(la, kpi) or 1) >= 1 if la is not None else None
            cells.append({"segment": r.get("segment"), "feature": r["feature"], "level": lv, "value": v, "good": good,
                          "n_creatives": int(_num(r.get("n_creatives")) or 0), "volume": _num(r.get("volume")), "z": None})
    want = set(levels or [])
    out_cells = []
    for c in cells:
        key = f"{c['feature']}={c['level']}"
        if want and key not in want:
            continue
        c["key"], c["weak"] = key, c["n_creatives"] < MIN_N
        out_cells.append(c)
        seen.setdefault(key, (c["feature"], c["level"]))
    groups = []
    for cat in GROUP_ORDER:
        feats = []
        for f in [x for x in tx.FEATURES if x.category == cat]:
            lvls = sorted([lv for (ff, lv) in seen.values() if ff == f.name])
            if lvls:
                feats.append({"feature": f.name, "label": f.label,
                              "levels": [{"key": f"{f.name}={lv}", "level": lv, "label": phrase(f.name, lv)} for lv in lvls]})
        if feats:
            groups.append({"group": GROUP_LABELS[cat], "features": feats})
    segs = list(segments_order or []) or sorted({c["segment"] for c in out_cells if c["segment"]})
    segs = [s for s in segs if any(c["segment"] == s for c in out_cells)]
    fmt = {"value": {"ctr": "percent", "cvr": "percent", "vcr": "percent", "cpa": "currency", "roas": "ratio"}[kpi]}.get(lens, "pp")
    return {"simulated": True, "tab": "affinity", "kpi": kpi, "kpi_name": KPI_NAMES[kpi], "lens": lens,
            "lenses": [{"key": k, "label": label} for k, label in LENSES], "format": fmt,
            "lower_is_better": kpi in LOWER_BETTER,
            "filters_applied": filters_applied and lens != "index", "segments": segs, "groups": groups,
            "levels": [{"key": k, "feature": f, "level": lv, "label": phrase(f, lv)} for k, (f, lv) in seen.items()],
            "cells": out_cells, "min_creatives": MIN_N,
            "source": (f"{FEATURE_MV} (metric view)" if lens != "index" else "audience_feature_affinity")
                      + " · SIMULATED campaign data",
            "note": {"value": f"The {KPI_NAMES[kpi]} of the ads with each trait, shown to each audience.",
                     "lift_audience": f"The {KPI_NAMES[kpi]} of the ads with each trait vs the same audience's own "
                                      "average on the same channels and placements.",
                     "index": "The same ads with this audience vs with the other audiences, computed over all data "
                              "(filters do not apply to this lens)."}[lens]}


def library_payload(stats: Optional[Mapping[str, Any]], quality: Optional[pd.DataFrame]) -> dict:
    s = dict(stats or {})
    checked = 0
    if quality is not None and len(quality):
        q = quality[(quality["labels_scored"].astype(float) > 0)] if "labels_scored" in quality else quality
        checked = int(q["feature"].nunique())
    num = lambda k: int(_num(s.get(k)) or 0)  # noqa: E731
    return {"creatives": num("creatives"), "videos": num("videos"), "images": num("images"),
            "vertical": num("vertical"), "fingerprinted": num("fingerprinted"),
            "features_checked": checked, "features_total": len(tx.FEATURES),
            "human_labelled_share": _num(s.get("human_labelled_share")),
            "source": f"{LIBRARY_MV} · {QUALITY_MV} (metric views)"}


__all__ = ["KPIS", "LENSES", "PHRASES", "attention_payload", "audiences_payload", "choice_rows", "choices_payload",
           "clean_levels", "compare_tiles", "creative_measures", "feature_measures", "kpi_key", "library_payload",
           "matrix_payload", "mv_sql", "phrase", "quarters", "resolve_period"]

"""Shape pipeline outputs into what the page renders. Pure functions over the ``creative_intel`` modules.

The same shaping serves both paths: a library creative (rows read from the Delta tables) and a live run
(rows returned by ``fingerprint.extract_one`` / ``measure.measure_creative``). Nothing is recomputed
differently from the pipeline: evaluation goes through ``evaluate.compare``, levels through
``insights.feature_levels`` and segment scoring through ``insights.segments_for_creative`` with the
model-source ``audience_feature_affinity`` table.
"""

from __future__ import annotations

import json
import math
from typing import Any, Iterable, Optional

import numpy as np
import pandas as pd

from creative_intel import evaluate, fingerprint, insights, measure
from creative_intel import taxonomy as tx

KPI_LABELS = {"ctr": "CTR", "cvr": "CVR", "vcr": "VCR", "cpa": "CPA", "roas": "ROAS"}
CATEGORY_KEYS = {"Visual and Pacing": "visual", "Brand and Product": "brand", "Talent": "talent",
                 "Messaging and Copy": "msg", "Audio and Voice": "audio"}
MIN_SUGGEST_CREATIVES = 5  # an alternative level must be backed by at least this many creatives


# ---------------------------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------------------------
def frame(rows: Iterable[dict]) -> pd.DataFrame:
    df = pd.DataFrame(list(rows))
    for c in tx.FINGERPRINT_COLUMNS:
        if c not in df.columns:
            df[c] = None
    return df


def _clean(v: Any) -> Any:
    """JSON-safe scalar (NaN / NA -> None, numpy -> python)."""
    if v is None:
        return None
    if isinstance(v, (np.generic,)):
        v = v.item()
    if isinstance(v, float) and not math.isfinite(v):
        return None
    try:
        if pd.isna(v):
            return None
    except (TypeError, ValueError):
        pass
    if hasattr(v, "isoformat"):
        return v.isoformat()
    return v


def records(df: pd.DataFrame, cols: Optional[list[str]] = None) -> list[dict]:
    if df is None or not len(df):
        return []
    cols = cols or list(df.columns)
    return [{c: _clean(r[c]) for c in cols} for r in df[cols].to_dict("records")]


def _num(v: Any) -> Optional[float]:
    v = _clean(v)
    try:
        return None if v is None else float(v)
    except (TypeError, ValueError):
        return None


def _bpm_energy(raw: Any, num: Any) -> tuple[Optional[float], Optional[float]]:
    energy, bpm = _num(num), None
    if isinstance(raw, str) and raw.strip().startswith("{"):
        try:
            d = json.loads(raw)
            energy = _num(d.get("energy")) if energy is None else energy
            bpm = _num(d.get("bpm"))
        except ValueError:
            pass
    return energy, bpm


def pretty(label: Optional[str]) -> Optional[str]:
    return None if label is None else str(label).replace("_", " ")


def format_value(feature_name: str, media_type: str, raw: Any, num: Any, applicability: Any = "applicable") -> str:
    """Human-readable value with its unit, e.g. ``2.4 s per shot``, ``35% of runtime``, ``warm``."""
    if applicability == tx.NOT_APPLICABLE:
        return "not applicable"
    if applicability not in (None, tx.APPLICABLE):
        return "unknown"
    f = tx.FEATURES_BY_NAME[feature_name]
    raw, x = _clean(raw), _num(num)
    t = f.output_type
    if t == "category":
        return pretty(raw) or "unknown"
    if t == "boolean":
        return {"true": "yes", "false": "no"}.get(str(raw).lower(), "unknown")
    if t == "bpm_energy":
        energy, bpm = _bpm_energy(raw, num)
        if energy is None:
            return "unknown"
        return f"energy {energy:.2f} · " + (f"{bpm:.0f} BPM" if bpm is not None else "no clear beat")
    if x is None:
        x = _num(raw)
    if x is None:
        return "unknown"
    if t == "score":
        return f"{x:.2f} of 1"
    if t == "percent":
        return f"{x:.0f}% of {'canvas area' if media_type == 'image' else 'runtime'}"
    if t == "wpm":
        return f"{x:.0f} words/min"
    if t == "seconds":
        return f"{x:.1f} s per shot" if feature_name == "scene_cut_velocity" else f"at {x:.1f} s"
    return str(raw)


def measurable(feature_name: str, media_type: str) -> bool:
    return feature_name in measure.MEASURABLE_FEATURES and tx.FEATURES_BY_NAME[feature_name].applies_to(media_type)


# ---------------------------------------------------------------------------------------------
# Fingerprint
# ---------------------------------------------------------------------------------------------
def fingerprint_view(rows: list[dict], media_type: str) -> dict:
    """18 feature cards grouped by the 5 taxonomy categories."""
    by_name = {r["feature_name"]: r for r in rows}
    groups, counts = [], {"applicable": 0, "not_applicable": 0, "unknown": 0, "approximate": 0}
    for cat in tx.CATEGORIES:
        feats = []
        for f in (f for f in tx.FEATURES if f.category == cat):
            r = by_name.get(f.name, {})
            app = _clean(r.get("applicability")) or tx.UNKNOWN
            counts[app if app in counts else "unknown"] += 1
            counts["approximate"] += bool(f.approximate and app == tx.APPLICABLE)
            feats.append({
                "name": f.name, "label": f.label, "definition": f.definition, "output_type": f.output_type,
                "applicability": app, "value": format_value(f.name, media_type, r.get("raw_value"),
                                                            r.get("numeric_value"), app),
                "raw_value": _clean(r.get("raw_value")), "numeric_value": _num(r.get("numeric_value")),
                "unit": f.unit.get(media_type), "approximate": f.approximate,
                "confidence": _num(r.get("confidence")), "evidence": _clean(r.get("evidence")),
                "applies_to_media": f.applies_to(media_type), "measurable": measurable(f.name, media_type),
                "filled_by": _clean(r.get("filled_by")) or "model",
            })
        groups.append({"category": cat, "key": CATEGORY_KEYS.get(cat, "visual"), "features": feats})
    meta = rows[0] if rows else {}
    filled = {_clean(r.get("filled_by")) for r in rows}
    return {"groups": groups, "counts": counts, "model": _clean(meta.get("model")),
            "prompt_version": _clean(meta.get("prompt_version")), "extracted_at": _clean(meta.get("extracted_at")),
            # hybrid frames mode: the model saw still frames plus the tools' transcript and audio facts, not the sound
            "hybrid_frames": bool(filled & {"tools", "transcript"})}


# ---------------------------------------------------------------------------------------------
# Evaluation
# ---------------------------------------------------------------------------------------------
def tolerance_text(feature_name: str, media_type: str) -> str:
    f = tx.FEATURES_BY_NAME[feature_name]
    if f.output_type in ("category", "boolean"):
        return "exact label"
    if f.output_type == "bpm_energy":
        return f"energy ±{evaluate.TOLERANCE['bpm_energy']:g}; tempo ±{evaluate.BPM_TOLERANCE:g} BPM"
    unit = {"seconds": "s", "percent": "pts", "wpm": "wpm", "score": ""}[f.output_type]
    return f"±{evaluate.TOLERANCE[f.output_type]:g} {unit}".strip()


def _library_metric(library_eval: Optional[pd.DataFrame], feature: str, media_type: str, source: str) -> Optional[dict]:
    if library_eval is None or not len(library_eval):
        return None
    e = library_eval[(library_eval["feature_name"] == feature) & (library_eval["media_type"] == media_type)
                     & (library_eval["reference_source"] == source)]
    if not len(e):
        return None
    m = {r["metric"]: (_num(r["value"]), int(r["n"])) for r in e.to_dict("records")}
    for metric in ("within_tolerance", "accuracy"):
        if metric in m and m[metric][0] is not None:
            v, n = m[metric]
            text = (f"{v:.0%} within tolerance" if metric == "within_tolerance" else f"{v:.0%} accurate")
            text = f"Library: {text} (n={n} {media_type}s)"
            extra = m.get("bpm_within_10")
            if extra and extra[0] is not None:
                text += f"; tempo {extra[0]:.0%} within ±{evaluate.BPM_TOLERANCE:g} BPM (n={extra[1]})"
            return {"metric": metric, "value": v, "n": n, "text": text}
    return None


def evaluation_view(model_rows: list[dict], reference_rows: list[dict], media_type: str,
                    library_eval: Optional[pd.DataFrame] = None,
                    coverage: Optional[pd.DataFrame] = None, live: bool = True) -> dict:
    """Model vs reference, per feature that has a reference, via ``evaluate.compare``."""
    lib_cov = library_coverage(coverage)
    if not reference_rows:
        return {"rows": [], "n_reference": 0, "n_agree": 0, "n_features": len(tx.FEATURES),
                "headline": "No reference labels for this creative: all 18 features are model estimates only.",
                "coverage_note": _coverage_note(0, [], live), "library_coverage": lib_cov}
    ref, mod = frame(reference_rows), frame(model_rows)
    if not len(mod):
        mod = frame([{"creative_id": r["creative_id"], "feature_name": r["feature_name"]} for r in reference_rows])
    comp = evaluate.compare(ref, mod)
    by_ref = {r["feature_name"]: r for r in reference_rows}
    out, agree = [], 0
    order = {f.name: i for i, f in enumerate(tx.FEATURES)}
    for r in sorted(comp.to_dict("records"), key=lambda r: order.get(r["feature_name"], 99)):
        name = r["feature_name"]
        f = tx.FEATURES_BY_NAME[name]
        a_true, a_pred = r["applicability_true"], r["applicability_pred"]
        correct, within = _clean(r.get("correct")), _clean(r.get("within_tolerance"))
        abs_err = _num(r.get("abs_error"))
        bpm = None
        if a_true != a_pred:
            verdict = "mismatch"
            reason = ("model returned no value" if a_pred in ("unknown", "missing") else
                      f"applicability: model says {pretty(a_pred)}, reference says {pretty(a_true)}")
        elif a_true != tx.APPLICABLE:
            verdict, reason = "match", f"both {pretty(a_true)}"
        elif correct is not None:
            verdict = "match" if correct else "mismatch"
            reason = "same label" if correct else "different label"
        elif within is not None:
            verdict = "match" if within else "mismatch"
            reason = (f"off by {abs_err:.2f}" if f.output_type in ("score", "bpm_energy") else
                      f"off by {abs_err:.1f}") if abs_err is not None else ""
        else:
            verdict, reason = "not_scored", "not comparable"
        if name == "acoustic_energy" and a_true == tx.APPLICABLE and a_pred == tx.APPLICABLE:
            _, b_true = _bpm_energy(r.get("raw_value_true"), None)
            _, b_pred = _bpm_energy(r.get("raw_value_pred"), None)
            if b_true is not None and b_pred is not None:
                bpm = {"reference": b_true, "model": b_pred, "abs_error": abs(b_true - b_pred),
                       "within": abs(b_true - b_pred) <= evaluate.BPM_TOLERANCE}
            else:
                bpm = {"reference": b_true, "model": b_pred, "abs_error": None, "within": None}
        agree += verdict == "match"
        ref_row = by_ref.get(name, {})
        out.append({
            "feature_name": name, "label": f.label, "category": f.category, "approximate": f.approximate,
            "reference_source": r["reference_source"], "reference_tool": _clean(ref_row.get("model")),
            "reference_evidence": _clean(ref_row.get("evidence")),
            "model_value": format_value(name, media_type, r.get("raw_value_pred"), r.get("numeric_value_pred"), a_pred),
            "reference_value": format_value(name, media_type, r.get("raw_value_true"), r.get("numeric_value_true"), a_true),
            "tolerance": tolerance_text(name, media_type), "verdict": verdict, "reason": reason,
            "abs_error": abs_err, "bpm": bpm, "model_confidence": _num(r.get("confidence")),
            "library_metric": _library_metric(library_eval, name, media_type, r["reference_source"]),
        })
    n = len(out)
    names = [o["label"] for o in out]
    return {"rows": out, "n_reference": n, "n_agree": agree, "n_features": len(tx.FEATURES),
            "headline": f"Model agrees with {agree} of {n} reference{'s' if n != 1 else ''}",
            "coverage_note": _coverage_note(n, names, live, sources=sorted({o['reference_source'] for o in out})),
            "library_coverage": lib_cov}


def _coverage_note(n: int, names: list[str], live: bool, sources: Iterable[str] = ("measured",)) -> str:
    rest = len(tx.FEATURES) - n
    what = ("a reference measured live with deterministic tools" if live
            else "a " + " / ".join(sources) + " reference label")
    if not n:
        return f"0 of 18 features have {what}; all 18 are model estimates only."
    return (f"{n} of 18 features have {what}: {', '.join(names)}; "
            f"the other {rest} are model estimates only — not evaluated.")


def library_coverage(coverage: Optional[pd.DataFrame]) -> Optional[dict]:
    """``fingerprint_eval_coverage`` -> how many of the 18 features have any reference label."""
    if coverage is None or not len(coverage):
        return None
    ev = coverage[coverage["status"] == "evaluated"]
    by = {"measured": int((ev["n_measured"] > 0).sum()), "dataset": int((ev["n_dataset"] > 0).sum()),
          "human": int((ev["n_human"] > 0).sum())}
    n = int(len(ev))
    parts = [f"{k} {v}" for k, v in by.items()]
    return {"n_evaluated": n, "by_source": by, "features": sorted(ev["feature_name"].tolist()),
            "text": f"Across the library, {n} of 18 features have reference labels ({', '.join(parts)}); "
                    f"the other {18 - n} are model estimates only."}


# ---------------------------------------------------------------------------------------------
# Insights (SIMULATED performance)
# ---------------------------------------------------------------------------------------------
def kpis_for(media_type: str, kpis: Iterable[str]) -> list[str]:
    return [k for k in kpis if k != "vcr" or media_type == "video"]


def levels_view(levels: pd.DataFrame, creative_id: str) -> list[dict]:
    mine = levels[levels["creative_id"] == creative_id]
    out = []
    for r in mine.to_dict("records"):
        f = tx.FEATURES_BY_NAME[r["feature_name"]]
        out.append({"feature_name": f.name, "label": f.label, "category": f.category,
                    "key": CATEGORY_KEYS.get(f.category), "status": r["status"], "level": r["feature_value"],
                    "numeric_value": _num(r["numeric_value"]), "banded": f.output_type not in ("category", "boolean"),
                    "approximate": f.approximate})
    return out


def _driver(r: dict) -> dict:
    ci = _num(r.get("conditional_index"))
    return {"feature_name": r["feature_name"], "label": tx.FEATURES_BY_NAME[r["feature_name"]].label,
            "level": r["feature_value"], "effect_pct": None if ci is None else ci - 1.0,
            "lift_pct": _num(r.get("lift_pct")), "z_score": _num(r.get("z_score")),
            "n_creatives": int(r["n_creatives"]) if _clean(r.get("n_creatives")) is not None else None,
            "conditional_index": ci}


def insights_view(model_rows: list[dict], media_type: str, creative_id: str, affinity: pd.DataFrame,
                  segments: Optional[pd.DataFrame] = None, kpis: Iterable[str] = ("ctr", "cvr", "vcr"),
                  recs: Optional[pd.DataFrame] = None, n: int = 3, model_fit: Optional[pd.DataFrame] = None,
                  fit_source: Optional[str] = None) -> dict:
    """Banded levels, top-``n`` segments per KPI with helping / hurting levels, and suggestions.

    ``model_fit`` (this creative's rows of ``audience_fit_scores``, or the endpoint's scores aggregated the same way:
    segment_id, kpi, predicted_lift_pct, rank) ranks the segments with the trained audience-fit model when given;
    the "because" drivers still come from the affinity table. ``fit_source`` names what ranked them.

    ``recs`` (rows of ``creative_segment_recommendations`` for this creative) is used for the ranking
    when given (library path); otherwise segments are scored live with ``segments_for_creative``.
    Effects are the affinity table's conditional (ridge) indices: the KPI multiple associated with a
    level in that segment, holding the creative's other levels fixed. Simulated data; associations only.
    """
    fp = frame(model_rows)
    fp["creative_id"] = creative_id
    fp["source"] = "model"
    levels = insights.feature_levels(fp)
    lv = levels_view(levels, creative_id)
    mine = levels[(levels["creative_id"] == creative_id) & (levels["status"] == tx.APPLICABLE)][
        ["feature_name", "feature_value"]]
    names = {}
    if segments is not None and len(segments):
        names = dict(zip(segments["segment_id"], segments["segment_name"]))
    if "segment_name" in affinity.columns:
        names.update({k: v for k, v in zip(affinity["segment_id"], affinity["segment_name"]) if isinstance(v, str)})

    blocks, suggestions = [], []
    for kpi in kpis_for(media_type, kpis):
        a = affinity[affinity["kpi"] == kpi]
        spec = insights.KPIS[kpi]
        mf = model_fit[model_fit["kpi"] == kpi] if model_fit is not None and len(model_fit) else None
        use_model = mf is not None and len(mf) > 0
        block = {"kpi": kpi, "label": KPI_LABELS.get(kpi, kpi.upper()), "definition": spec.note,
                 "segments": [], "error": None,
                 "ranking_source": "model" if use_model else ("table" if recs is not None else "live")}
        if a.empty and not use_model:
            block["error"] = f"No affinity rows for {kpi.upper()} in the model-source table."
            blocks.append(block)
            continue
        if use_model:
            top = mf.sort_values("rank").head(n).assign(
                expected_index=lambda d: 1.0 + pd.to_numeric(d["predicted_lift_pct"], errors="coerce") / 100.0,
                score=lambda d: pd.to_numeric(d.get("predicted_value"), errors="coerce") if "predicted_value" in d else None)
        elif recs is not None:
            top = recs[recs["kpi"] == kpi].sort_values("rank").head(n)
        else:
            try:
                top = insights.segments_for_creative(a, levels, creative_id, kpi, n=n)
            except ValueError as e:
                block["error"] = str(e)
                blocks.append(block)
                continue
        matched_all = a.merge(mine, on=["feature_name", "feature_value"], how="inner")
        for rank, t in enumerate(top.to_dict("records"), 1):
            seg = t["segment_id"]
            m = matched_all[(matched_all["segment_id"] == seg) & matched_all["conditional_index"].notna()]
            drivers = sorted((_driver(r) for r in m.to_dict("records")), key=lambda d: -abs(d["effect_pct"] or 0))
            helps = [d for d in drivers if (d["effect_pct"] or 0) > 0][:4]
            hurts = [d for d in drivers if (d["effect_pct"] or 0) < 0][:4]
            n_unscored = int(len(mine)) - int(m["feature_name"].nunique())
            seg_rows = a[a["segment_id"] == seg]
            for d in hurts:
                # alternatives must exist for this media type (no spoken CTA on a still image)
                banned = fingerprint.AUDIO_ONLY_LABELS.get(d["feature_name"], ()) if media_type == "image" else ()
                alt = seg_rows[(seg_rows["feature_name"] == d["feature_name"]) & (seg_rows["feature_value"] != d["level"])
                               & ~seg_rows["feature_value"].isin(banned)
                               & seg_rows["conditional_index"].notna() & (seg_rows["n_creatives"] >= MIN_SUGGEST_CREATIVES)]
                if not len(alt):
                    continue
                best = alt.sort_values("conditional_index", ascending=False).iloc[0]
                gain = float(best["conditional_index"]) / d["conditional_index"] - 1.0
                if gain <= 0.005:
                    continue
                suggestions.append({
                    "kpi": kpi, "kpi_label": block["label"], "segment_id": seg, "segment_name": names.get(seg, seg),
                    "feature_name": d["feature_name"], "label": d["label"], "current": d["level"],
                    "current_effect_pct": d["effect_pct"], "current_n": d["n_creatives"],
                    "alternative": best["feature_value"], "alternative_effect_pct": float(best["conditional_index"]) - 1.0,
                    "alternative_n": int(best["n_creatives"]), "gain_pct": gain})
            block["segments"].append({
                "rank": int(t.get("rank") or rank), "segment_id": seg, "segment_name": names.get(seg, seg),
                "expected_index": _num(t.get("expected_index")), "score": _num(t.get("score")),
                "n_levels": int(len(m)), "n_unscored": max(0, n_unscored), "helps": helps, "hurts": hurts,
            })
        blocks.append(block)

    # "Consider changing": the creative's most negative levels (deduplicated by feature), with the best
    # alternative level for that KPI x segment.
    picked, seen = [], set()
    for s in sorted(suggestions, key=lambda s: (s["current_effect_pct"], -s["gain_pct"])):
        if s["feature_name"] in seen:
            continue
        seen.add(s["feature_name"])
        picked.append(s)
        if len(picked) == 3:
            break
    return {"levels": lv, "kpis": blocks, "consider": picked, "n_applicable_levels": int(len(mine)),
            "fit_source": fit_source or ("statistics (stored ranking)" if recs is not None else "statistics"),
            "note": "SIMULATED performance: campaign results are generated from planted effects. Effects are "
                    "associations in that data (conditional on the creative's other features), not causal claims."}


# ---------------------------------------------------------------------------------------------
# "Ask about this ad": the ad's profile in the Genie message
# ---------------------------------------------------------------------------------------------
ASK_CONTEXT_HEADER = "About this ad (context from the Creative Intelligence app):"
MAX_CONTEXT_LEVELS = 18


def ask_context(question: str, creative: dict, view: dict) -> str:
    """The message the app sends to Genie for a question about one creative: a compact profile of the ad (its banded
    fingerprint levels and the app's top audiences per KPI), then the user's question. For a library creative Genie may
    also look it up (creative_profile, segments_for_creative); a new upload is not in the tables, so this context is its
    only profile."""
    lv = (view.get("insights") or {}).get("levels") or []
    applicable = [f"{x['feature_name']}={x['level']}" for x in lv if x.get("status") == tx.APPLICABLE][:MAX_CONTEXT_LEVELS]
    approx = [x["feature_name"] for x in lv if x.get("status") == tx.APPLICABLE and x.get("approximate")]
    library_id = creative.get("library_id") or (creative.get("creative_id") if not str(
        creative.get("creative_id") or "").startswith(("UP-", "LR-")) else None)
    what = (creative.get("title") or creative.get("file_name") or "untitled") + f" ({creative.get('media_type') or 'creative'}"
    what += (f", {float(creative['duration_s']):.0f} s" if creative.get("duration_s") else "") + ")"
    lines = [ASK_CONTEXT_HEADER,
             f"- Creative: {what}" + (f", library creative_id {library_id}" if library_id else
                                      ", a NEW upload that is not in the tables: use only this profile"),
             "- Feature levels (as in creative_feature_levels): " + ("; ".join(applicable) or "none")]
    if approx:
        lines.append("- Approximate (model-estimated): " + ", ".join(approx))
    for b in ((view.get("insights") or {}).get("kpis") or [])[:3]:
        segs = ", ".join(f"{s['segment_name']} x{s['expected_index']:.2f}" for s in (b.get("segments") or [])[:3]
                         if s.get("expected_index") is not None)
        if segs:
            lines.append(f"- Top audiences for {b.get('label') or str(b.get('kpi', '')).upper()} (index vs other audiences): {segs}")
    lines += ["- Performance data is SIMULATED: answer with associations, recommend-only.", "",
              f"Question: {question.strip()}"]
    return "\n".join(lines)

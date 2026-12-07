"""Compare a model Creative Fingerprint against reference labels (measured / human / dataset).

Only creative × feature pairs that have a reference label are scored; metrics are reported per
reference source so "model vs measured" and "model vs human" are never blended.

Metrics per feature (and media type):
* category / boolean: accuracy on creatives where both sides are applicable.
* numeric: mean absolute error and the share within a feature-specific tolerance.
* applicability agreement: did the model say applicable / not_applicable / unknown
  where the reference says so? (Catches guessing, e.g. a speech rate for a
  video with no speech.)
* coverage: share of applicable ground-truth rows for which the model returned a value.
"""

from __future__ import annotations

import json
from typing import Optional

import pandas as pd

from . import taxonomy as tx

# Tolerance for "close enough" on numeric features, in the feature's own unit.
TOLERANCE = {
    "score": 0.2,
    "seconds": 1.5,
    "percent": 15.0,
    "wpm": 25.0,
    "bpm_energy": 0.25,
}
BPM_TOLERANCE = 10.0


def _bpm(raw: Optional[str]) -> Optional[float]:
    if not raw:
        return None
    try:
        value = json.loads(raw).get("bpm")
        return None if value is None else float(value)
    except (ValueError, AttributeError, TypeError):
        return None


def tool_filled_keys(model: pd.DataFrame) -> set[tuple]:
    """``(creative_id, feature_name)`` of model-fingerprint rows whose value the audio tools filled (hybrid frames mode,
    ``filled_by = 'tools'``): they agree with the measured reference by construction, so they are not model accuracy."""
    if model is None or "filled_by" not in getattr(model, "columns", ()):
        return set()
    m = model[model["filled_by"] == "tools"]
    return set(zip(m["creative_id"], m["feature_name"]))


def compare(truth: pd.DataFrame, model: pd.DataFrame) -> pd.DataFrame:
    """Row-level comparison: one row per creative × feature present in the truth.

    Creative × feature pairs the audio tools filled in the model fingerprint (``filled_by = 'tools'``) are left out:
    scoring a measurement against itself is not model accuracy (see :func:`tool_filled_keys`)."""
    key = ["creative_id", "feature_name"]
    skip = tool_filled_keys(model)
    if skip:
        keep = lambda d: ~pd.Series(list(zip(d["creative_id"], d["feature_name"])), index=d.index).isin(skip)  # noqa: E731
        truth, model = truth[keep(truth)], model[keep(model)]
    truth = truth.assign(reference_source=truth["source"] if "source" in truth else "reference")
    t = truth[key + ["media_type", "applicability", "raw_value", "numeric_value", "reference_source"]]
    m = model[key + ["applicability", "raw_value", "numeric_value", "confidence", "model"]
              + (["filled_by"] if "filled_by" in model.columns else [])]
    df = t.merge(m, on=key, how="left", suffixes=("_true", "_pred"))
    df["applicability_pred"] = df["applicability_pred"].fillna("missing")
    df["feature_category"] = df["feature_name"].map(lambda n: tx.FEATURES_BY_NAME[n].category)
    df["output_type"] = df["feature_name"].map(lambda n: tx.FEATURES_BY_NAME[n].output_type)
    df["applicability_match"] = df["applicability_true"] == df["applicability_pred"]

    both = (df["applicability_true"] == tx.APPLICABLE) & (df["applicability_pred"] == tx.APPLICABLE)
    is_cat = df["output_type"].isin(["category", "boolean"])
    df["correct"] = pd.NA
    df.loc[both & is_cat, "correct"] = (
        df.loc[both & is_cat, "raw_value_true"].str.lower() == df.loc[both & is_cat, "raw_value_pred"].str.lower()
    )
    num = both & ~is_cat
    df["abs_error"] = pd.NA
    df.loc[num, "abs_error"] = (df.loc[num, "numeric_value_true"] - df.loc[num, "numeric_value_pred"]).abs()
    tol = df["output_type"].map(TOLERANCE)
    df["within_tolerance"] = pd.NA
    df.loc[num, "within_tolerance"] = df.loc[num, "abs_error"].astype(float) <= tol[num]
    # Tempo is a second number inside acoustic_energy.
    ae = num & (df["feature_name"] == "acoustic_energy")
    if ae.any():
        bpm_t = df.loc[ae, "raw_value_true"].map(_bpm)
        bpm_p = df.loc[ae, "raw_value_pred"].map(_bpm)
        df.loc[ae, "bpm_abs_error"] = (bpm_t - bpm_p).abs()
    return df


def summarize(comparison: pd.DataFrame) -> pd.DataFrame:
    """Per feature × media type × reference source metrics, tidy (one metric per row)."""
    out = []
    for (feature, media, ref_source), g in comparison.groupby(["feature_name", "media_type", "reference_source"]):
        f = tx.FEATURES_BY_NAME[feature]
        applicable_true = g[g["applicability_true"] == tx.APPLICABLE]
        base = {
            "feature_name": feature,
            "feature_label": f.label,
            "feature_category": f.category,
            "media_type": media,
            "reference_source": ref_source,
            "output_type": f.output_type,
            "is_approximate": f.approximate,
        }

        def add(metric: str, value, n: int):
            out.append({**base, "metric": metric, "value": None if value is None else float(value), "n": int(n)})

        add("applicability_agreement", g["applicability_match"].mean(), len(g))
        if len(applicable_true):
            add("coverage", (applicable_true["applicability_pred"] == tx.APPLICABLE).mean(), len(applicable_true))
        scored = g.dropna(subset=["correct"]) if f.output_type in ("category", "boolean") else g.dropna(subset=["abs_error"])
        if not len(scored):
            continue
        if f.output_type in ("category", "boolean"):
            add("accuracy", scored["correct"].astype(bool).mean(), len(scored))
        else:
            add("mae", scored["abs_error"].astype(float).mean(), len(scored))
            add("within_tolerance", scored["within_tolerance"].astype(bool).mean(), len(scored))
            if "bpm_abs_error" in scored and scored["bpm_abs_error"].notna().any():
                bpm = scored["bpm_abs_error"].dropna()
                add("bpm_within_10", (bpm <= BPM_TOLERANCE).mean(), len(bpm))
    return pd.DataFrame(out)


def headline(summary: pd.DataFrame) -> dict:
    """Single-number readouts for the demo narrative."""
    acc = summary[summary["metric"] == "accuracy"]
    tol = summary[summary["metric"] == "within_tolerance"]
    agree = summary[summary["metric"] == "applicability_agreement"]

    def wmean(d):
        return None if d.empty else float((d["value"] * d["n"]).sum() / d["n"].sum())

    return {
        "categorical_accuracy": wmean(acc),
        "numeric_within_tolerance": wmean(tol),
        "applicability_agreement": wmean(agree),
        "features_evaluated": int(summary["feature_name"].nunique()),
    }

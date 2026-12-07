"""The audience-fit model: which audience segments a creative fits, learned from (simulated) delivery.

One XGBoost regressor for every KPI (``ctr``, ``cvr``, ``vcr``; ``kpi`` is an input), trained in notebook
``11_train_audience_fit`` and served from Unity Catalog (``<catalog>.<schema>.audience_fit_model``)::

    rows = training_frame(perf, levels, segments)     # creative x segment x channel x placement x kpi, log-lift target
    train, held_out = split(rows["creative_id"])      # by creative: the score is on creatives the model never saw
    X = encode(rows, meta)                            # one-hot, column order fixed by the model's meta
    metrics(y, prediction, weight, rows)              # weighted RMSE (primary), R2, segment-ranking agreement
    decide(challenger, champion, margin)              # the promotion gate
    aggregate(scored)                                 # per creative x segment x kpi, lift vs the other audiences

Target: ``log(smoothed rate / channel x placement baseline)`` per KPI, so CTR (~0.5%), CVR (~3%) and VCR (~50%) share
one scale and one model; the prediction converts back as ``baseline x exp(prediction)``. Rates are smoothed with
``SMOOTH_EVENTS`` pseudo-events at the baseline (small cells move towards "no lift"), and each row weighs its
denominator volume (impressions, clicks or video starts), normalised per KPI so every KPI counts the same.

Everything here is pandas / NumPy (unit-tested without xgboost); ``audience_fit_model.py`` is the MLflow pyfunc that
wraps the booster for serving. All performance is SIMULATED: the model learns planted effects, it shows the method.
"""

from __future__ import annotations

import hashlib
import math
from typing import Any, Iterable, Mapping, Optional, Sequence

import numpy as np
import pandas as pd

from . import taxonomy as tx

KPIS = ("ctr", "cvr", "vcr")
# KPI -> (numerator, denominator, channels excluded): the definitions of insights.KPIS
KPI_DEF = {"ctr": ("clicks", "impressions", ("ctv",)), "cvr": ("conversions", "clicks", ("ctv",)),
           "vcr": ("video_completes", "video_starts", ())}
FEATURES = tuple(tx.FEATURE_NAMES)                    # the 18 fingerprint features, as input columns f_<name>
FEATURE_COLUMNS = tuple(f"f_{n}" for n in FEATURES)
CONTEXT_COLUMNS = ("kpi", "channel", "placement", "media_type", "product_category", "segment_id", "age_bracket",
                   "income_tier")
INPUT_COLUMNS = CONTEXT_COLUMNS + FEATURE_COLUMNS     # the model's input schema (all strings)
SMOOTH_EVENTS = 5.0
MIN_DENOMINATOR = 50                                  # rows with fewer impressions / clicks / starts are dropped
HOLDOUT_SHARE = 0.25
_SALT = "creative-intelligence-audience-fit-v1"       # fixed: a creative stays on the same side across runs
MIN_TRAIN_CREATIVES = 4                        # fewer cannot fit a model worth gating; setup stops with a clear message
PRIMARY_METRIC = "holdout_weighted_rmse"              # lower is better; the gate compares this
MODEL_NAME = "audience_fit_model"
ENDPOINT_NAME = "creative-intel-audience-fit"
EXPERIMENT = "creative-intelligence-audience-fit"     # /Users/<user>/<EXPERIMENT>


# ---------------------------------------------------------------------------------------------------- data
def creative_inputs(levels: pd.DataFrame) -> pd.DataFrame:
    """One row per creative with its 18 feature levels as ``f_<feature>`` strings, from ``creative_feature_levels``
    (model fingerprint). Not applicable / unknown are kept as values: they are information, not gaps."""
    lv = levels.copy()
    if "fingerprint_source" in lv.columns:
        lv = lv[lv["fingerprint_source"] == "model"]
    val = np.where(lv["status"].eq("applicable"), lv["feature_value"].astype(str), lv["status"].astype(str))
    lv = lv.assign(v=val)
    wide = lv.pivot_table(index="creative_id", columns="feature_name", values="v", aggfunc="first")
    wide = wide.reindex(columns=list(FEATURES)).fillna("unknown")
    wide.columns = [f"f_{c}" for c in wide.columns]
    return wide.reset_index()


def training_frame(perf: pd.DataFrame, levels: pd.DataFrame, segments: pd.DataFrame,
                   kpis: Sequence[str] = KPIS) -> pd.DataFrame:
    """creative x segment x channel x placement x kpi rows with the inputs, ``num``, ``den``, ``baseline``, ``y``
    (log-lift target) and ``weight``. Ratios of sums over all days and waves."""
    keys = ["creative_id", "segment_id", "channel", "placement", "media_type", "product_category"]
    counts = sorted({c for k in kpis for c in KPI_DEF[k][:2]})
    agg = perf.groupby(keys, as_index=False)[counts].sum()
    seg = segments[["segment_id", "age_bracket", "income_tier"]].drop_duplicates("segment_id")
    cr = creative_inputs(levels)
    out = []
    for k in kpis:
        num, den, excl = KPI_DEF[k]
        d = agg[~agg["channel"].isin(excl) & (agg[den] >= MIN_DENOMINATOR)].copy()
        if k == "vcr":
            d = d[d["media_type"] == "video"]
        if d.empty:
            continue
        base = d.groupby(["channel", "placement"])[[num, den]].sum()
        base = (base[num] / base[den]).rename("baseline")
        d = d.join(base, on=["channel", "placement"])
        d = d[d["baseline"] > 0]
        rate = (d[num] + SMOOTH_EVENTS) / (d[den] + SMOOTH_EVENTS / d["baseline"])
        d = d.assign(kpi=k, num=d[num], den=d[den], y=np.log(rate / d["baseline"]))
        d["weight"] = d["den"] / d["den"].sum()
        out.append(d[keys + ["kpi", "num", "den", "baseline", "y", "weight"]])
    rows = pd.concat(out, ignore_index=True)
    rows = rows.merge(seg, on="segment_id", how="left").merge(cr, on="creative_id", how="inner")
    for c in INPUT_COLUMNS:
        rows[c] = _text(rows[c])
    return rows


def _text(col: pd.Series) -> pd.Series:
    """An input column as strings, missing values as "unknown" (any dtype: a numeric column of NaN included)."""
    return col.astype(object).where(col.notna(), "unknown").astype(str)


def baselines(rows: pd.DataFrame) -> dict[str, float]:
    """``"kpi|channel|placement" -> baseline rate`` (the model's meta; the serving path converts lift to a rate)."""
    b = rows.drop_duplicates(["kpi", "channel", "placement"])
    return {f"{r.kpi}|{r.channel}|{r.placement}": float(r.baseline) for r in b.itertuples()}


def split(creative_ids: Iterable[str], holdout_share: float = HOLDOUT_SHARE) -> tuple[list[str], list[str]]:
    """Deterministic train / held-out split of creatives by a salted hash: a creative stays on the same side in every
    run (with the same share), so a champion trained earlier has never seen today's held-out creatives either."""
    ids = sorted(set(creative_ids))
    held = [c for c in ids if int(hashlib.sha256(f"{_SALT}:{c}".encode()).hexdigest()[:8], 16) / 0xFFFFFFFF < holdout_share]
    if ids and not held and holdout_share > 0:
        held = ids[:1]
    if len(held) == len(ids) and len(ids) > 1:
        held = held[:-1]
    return [c for c in ids if c not in set(held)], held


# ---------------------------------------------------------------------------------------------------- encoding
def build_meta(rows: pd.DataFrame, extra: Optional[Mapping[str, Any]] = None) -> dict:
    """Categories per input column (sorted, so the one-hot layout is stable) and the baselines."""
    cats = {c: sorted(rows[c].astype(str).unique().tolist()) for c in INPUT_COLUMNS}
    columns = [f"{c}={v}" for c in INPUT_COLUMNS for v in cats[c]]
    return {"input_columns": list(INPUT_COLUMNS), "categories": cats, "columns": columns,
            "baselines": baselines(rows), "kpis": sorted(rows["kpi"].unique().tolist()), **(extra or {})}


def encode(df: pd.DataFrame, meta: Mapping[str, Any]) -> pd.DataFrame:
    """One-hot in the model's column order. Unseen values (a new segment, a new level) encode as all zeros."""
    cols = meta["columns"]
    pos = {c: i for i, c in enumerate(cols)}
    X = np.zeros((len(df), len(cols)), dtype=np.float32)
    for c in meta["input_columns"]:
        vals = (df[c].astype(str) if c in df.columns else pd.Series(["unknown"] * len(df), index=df.index)).to_numpy()
        idx = np.array([pos.get(f"{c}={v}", -1) for v in vals])
        hit = idx >= 0
        X[np.nonzero(hit)[0], idx[hit]] = 1.0
    return pd.DataFrame(X, columns=cols, index=df.index)


def to_prediction(df: pd.DataFrame, log_lift: np.ndarray, meta: Mapping[str, Any]) -> pd.DataFrame:
    """The pyfunc output: lift, the channel x placement baseline and the predicted rate for each input row."""
    base = np.array([meta["baselines"].get(f"{k}|{c}|{p}", np.nan)
                     for k, c, p in zip(df["kpi"].astype(str), df["channel"].astype(str), df["placement"].astype(str))])
    lift = np.exp(np.asarray(log_lift, dtype=float))
    return pd.DataFrame({"log_lift": np.asarray(log_lift, dtype=float), "lift": lift, "baseline_value": base,
                         "predicted_value": base * lift}, index=df.index)


# ---------------------------------------------------------------------------------------------------- evaluation
def _wrmse(y, p, w) -> float:
    w = np.asarray(w, float)
    return float(np.sqrt(np.sum(w * (np.asarray(y) - np.asarray(p)) ** 2) / np.sum(w)))


def metrics(rows: pd.DataFrame, log_lift: np.ndarray, prefix: str = "holdout_") -> dict[str, float]:
    """Weighted RMSE (primary) and MAE of the log-lift, weighted R2 against "no lift", and how well the predicted
    order of segments matches the observed order for the same creative, KPI and placement (Spearman, weighted by
    volume) plus top-segment agreement (the predicted best segment is in the observed top 3)."""
    y, w, p = rows["y"].to_numpy(), rows["weight"].to_numpy(), np.asarray(log_lift, float)
    out = {f"{prefix}weighted_rmse": _wrmse(y, p, w),
           f"{prefix}weighted_mae": float(np.sum(w * np.abs(y - p)) / np.sum(w)),
           f"{prefix}no_model_rmse": _wrmse(y, np.zeros_like(y), w)}
    out[f"{prefix}weighted_r2"] = 1.0 - (out[f"{prefix}weighted_rmse"] / out[f"{prefix}no_model_rmse"]) ** 2 \
        if out[f"{prefix}no_model_rmse"] > 0 else 0.0
    d = rows[["creative_id", "kpi", "channel", "placement", "y", "den"]].assign(p=p)
    rhos, ws, hits, n = [], [], 0, 0
    for _, g in d.groupby(["creative_id", "kpi", "channel", "placement"]):
        if len(g) < 3 or g["y"].nunique() < 2 or g["p"].nunique() < 2:
            continue
        rho = g["y"].rank().corr(g["p"].rank())
        if not math.isnan(rho):
            rhos.append(rho), ws.append(g["den"].sum())
        hits += int(g["p"].idxmax() in g.nlargest(3, "y").index)
        n += 1
    out[f"{prefix}segment_rank_spearman"] = float(np.average(rhos, weights=ws)) if rhos else float("nan")
    out[f"{prefix}top_segment_in_top3"] = hits / n if n else float("nan")
    for k, g in rows.assign(p=p).groupby("kpi"):
        out[f"{prefix}weighted_rmse_{k}"] = _wrmse(g["y"], g["p"], g["weight"])
    return out


def decide(challenger: Mapping[str, float], champion: Optional[Mapping[str, float]], margin: float,
           metric: str = PRIMARY_METRIC, challenger_version: Optional[int] = None,
           champion_version: Optional[int] = None) -> dict:
    """The promotion gate. Promote when there is no champion, or when the challenger's primary metric (lower is
    better) improves on the champion's by at least ``margin`` (relative), both measured on the same held-out
    creatives. Returns the decision with the numbers behind it (logged as gate.json).

    A run about the version that already is @champion (a re-run of the deployment job, or setup deploying the
    first version twice) has nothing to compare: it passes as ``already_champion``, so the deploy is a no-op and
    the approval step never waits for a person over it."""
    c = float(challenger[metric])
    if challenger_version is not None and champion_version is not None and int(challenger_version) == int(champion_version):
        return {"promote": True, "already_champion": True, "metric": metric, "challenger": c, "champion": c,
                "relative_improvement": 0.0, "margin": margin,
                "reason": f"v{int(challenger_version)} is already @champion: nothing to deploy"}
    if champion is None or champion.get(metric) is None or not np.isfinite(champion.get(metric)):
        return {"promote": True, "reason": "no champion yet", "metric": metric, "challenger": c, "champion": None,
                "relative_improvement": None, "margin": margin}
    ch = float(champion[metric])
    rel = (ch - c) / ch if ch > 0 else 0.0
    ok = rel >= margin
    return {"promote": bool(ok), "metric": metric, "challenger": c, "champion": ch, "relative_improvement": rel,
            "margin": margin, "reason": (f"challenger improves {metric} by {rel:.1%} (>= {margin:.1%})" if ok else
                                         f"challenger improves {metric} by {rel:.1%} (< {margin:.1%}): keep the champion")}


# MLflow 3 deployment job (job "Creative Intelligence - audience-fit deployment"): its approval task is named
# APPROVAL_TASK, and passes when the model version carries the tag APPROVAL_TASK = "Approved" (set by the Approve
# button on the model version page, or by the evaluation task when the gate passes and auto_approve is on).
APPROVAL_TASK = "approval_check"
APPROVED = "Approved"


def approved(tags: Optional[Mapping[str, str]]) -> bool:
    return str((tags or {}).get(APPROVAL_TASK, "")).strip().lower() == APPROVED.lower()


def auto_approve(decision: Mapping[str, Any], enabled: bool) -> bool:
    """The evaluation task approves on the model's behalf only when the gate passed and auto-approval is on;
    otherwise the version waits for a person (the approval task fails until then)."""
    if decision.get("already_champion"):
        return True  # nothing changes when the version is already @champion: never wait for a person over it
    return bool(enabled and decision.get("promote"))


def resolve_version(model_version: Optional[str], challenger: Optional[int]) -> int:
    """The version a deployment-job run is about: the job parameter model_version (set by the trigger on a new
    version), or @challenger when the job is started by hand without one."""
    v = str(model_version or "").strip()
    if v:
        return int(float(v))
    if challenger is None:
        raise ValueError("no model_version given and no @challenger alias to fall back on")
    return int(challenger)


# ---------------------------------------------------------------------------------------------------- scoring
def scoring_frame(placements: pd.DataFrame, creatives: pd.DataFrame, segments: pd.DataFrame,
                  kpis: Sequence[str] = KPIS) -> pd.DataFrame:
    """Every (creative, channel, placement) in ``placements`` x every segment x KPI, with the model inputs. ``creatives``
    has creative_id, media_type, product_category and the f_<feature> columns. ``placements`` may carry ``volume``
    (the creative's own delivery in that placement), used to weight placements when aggregating."""
    base = placements.merge(creatives, on="creative_id", how="inner")
    seg = segments.reindex(columns=["segment_id", "segment_name", "age_bracket", "income_tier"]).drop_duplicates("segment_id")
    seg = seg.assign(segment_name=seg["segment_name"].fillna(seg["segment_id"]))
    rows = base.merge(seg, how="cross")
    out = []
    for k in kpis:
        r = rows.copy()
        r["kpi"] = k
        if KPI_DEF[k][2]:
            r = r[~r["channel"].isin(KPI_DEF[k][2])]
        if k == "vcr":
            r = r[r["media_type"] == "video"]
        out.append(r)
    rows = pd.concat(out, ignore_index=True)
    if "volume" not in rows.columns:
        rows["volume"] = 1.0
    for c in INPUT_COLUMNS:
        rows[c] = _text(rows[c]) if c in rows.columns else "unknown"
    return rows


def aggregate(scored: pd.DataFrame) -> pd.DataFrame:
    """Per creative x segment x KPI: the predicted rate and baseline (placement-weighted by the creative's own volume),
    the lift against the creative's other audiences, and the segment rank (1 = best fit)."""
    s = scored.assign(_w=scored["volume"].astype(float).clip(lower=1e-9))
    s = s.assign(_p=s["predicted_value"] * s["_w"], _b=s["baseline_value"] * s["_w"])
    g = s.groupby(["creative_id", "segment_id", "segment_name", "kpi"], as_index=False)[["_p", "_b", "_w"]].sum()
    g["predicted_value"], g["baseline_value"] = g["_p"] / g["_w"], g["_b"] / g["_w"]
    tot = g.groupby(["creative_id", "kpi"])["predicted_value"].transform("sum")
    n = g.groupby(["creative_id", "kpi"])["predicted_value"].transform("size")
    others = (tot - g["predicted_value"]) / (n - 1).where(n > 1)
    g["predicted_lift_pct"] = (100.0 * (g["predicted_value"] / others - 1.0)).round(2)
    g["rank"] = g.groupby(["creative_id", "kpi"])["predicted_value"].rank(ascending=False, method="first").astype(int)
    return g.drop(columns=["_p", "_b", "_w"]).sort_values(["creative_id", "kpi", "rank"]).reset_index(drop=True)


SCORES_COLUMNS = ("creative_id", "segment_id", "segment_name", "kpi", "predicted_value", "baseline_value",
                  "predicted_lift_pct", "rank", "model_name", "model_version", "model_alias", "scored_at", "simulated")


def endpoint_rows(fingerprint_levels: Mapping[str, str], media_type: str, product_category: Optional[str],
                  placements: Sequence[tuple[str, str]], segments: pd.DataFrame,
                  kpis: Sequence[str] = KPIS) -> pd.DataFrame:
    """The serving request for one (uploaded) creative: its levels x placements x segments x KPIs, in INPUT_COLUMNS."""
    cr = pd.DataFrame([{"creative_id": "upload", "media_type": media_type,
                        "product_category": product_category or "unknown",
                        **{f"f_{n}": str(fingerprint_levels.get(n, "unknown")) for n in FEATURES}}])
    pl = pd.DataFrame([{"creative_id": "upload", "channel": c, "placement": p} for c, p in placements])
    return scoring_frame(pl, cr, segments, kpis)


__all__ = ["APPROVAL_TASK", "APPROVED", "approved", "auto_approve", "resolve_version", "CONTEXT_COLUMNS", "ENDPOINT_NAME", "EXPERIMENT", "FEATURE_COLUMNS", "HOLDOUT_SHARE", "INPUT_COLUMNS", "KPIS",
           "MODEL_NAME", "PRIMARY_METRIC", "SCORES_COLUMNS", "aggregate", "build_meta", "creative_inputs", "decide",
           "encode", "endpoint_rows", "metrics", "scoring_frame", "split", "to_prediction", "training_frame"]

"""Creative insights: which creative features work, for which audience.

Inputs
------
* A long-format Creative Fingerprint (``taxonomy.FINGERPRINT_COLUMNS``) from either the
  generator (``source="generator"``, ground truth) or the model (``source="model"``).
* ``campaign_performance`` (CONTRACTS section 4).

Feature levels
--------------
Every creative x feature is reduced to one *level* string (see ``feature_levels``):

* category features -> the taxonomy label (``value_price``); labels outside the taxonomy -> ``unknown``
* boolean features  -> ``"true"`` / ``"false"``
* numeric features  -> a business band (``first_brand_mention`` -> ``early``/``mid``/``late``),
  thresholds in ``NUMERIC_BANDS`` (``band_definitions()`` returns them as a table)
* ``not_applicable`` -> the feature does not exist for this creative (e.g. audio on an image,
  camera engagement with no talent). Applicability by media type always follows the taxonomy,
  even if a model claims otherwise.
* ``unknown`` -> should exist but the value is missing: the model said ``unknown``, returned an
  unparseable value, or omitted the feature. Ground truth may have a value where the model
  has ``unknown``; we never impute it.

Lift tables exclude ``not_applicable`` and ``unknown`` levels by default (they are not creative
choices). The feature matrix keeps them as explicit indicator columns.

Public API
----------
``feature_levels`` / ``feature_matrix`` (fingerprint -> levels / model matrix), ``kpi_frame``,
``feature_lift`` (primary, interpretable; ``by="segment_id"`` = affinity), ``audience_feature_affinity``
(all KPIs stacked, CONTRACTS section 5), ``feature_importance`` (gradient boosting + SHAP or
permutation), the helpers ``top_features_for_segment``, ``segments_for_creative`` and its
batch form ``segment_recommendations``, and ``band_definitions`` (numeric band thresholds as a table).

Performance: every function accepts a long fingerprint, but when running many KPIs / creatives
compute ``feature_levels`` / ``feature_matrix`` once and pass them in, and pass
``aggregate_performance(daily)`` instead of the daily table (same results, far fewer rows).

All results are associational, computed on synthetic data with planted effects.
"""

from __future__ import annotations

import json
import math
from typing import Iterable, Optional, Union

import numpy as np
import pandas as pd

from . import taxonomy as tx

APPLICABLE = tx.APPLICABLE
NA_LEVEL = "not_applicable"
UNKNOWN_LEVEL = "unknown"
MISSING_LEVELS = (NA_LEVEL, UNKNOWN_LEVEL)

NUMERIC_TYPES = ("score", "seconds", "percent", "wpm", "bpm_energy")

_INF = math.inf
# feature -> ((upper bound, exclusive), label) ... ; a dict keys bands by media type where the
# unit differs (share of canvas area for images vs share of runtime for videos).
NUMERIC_BANDS: dict[str, Union[tuple, dict]] = {
    "scene_cut_velocity": ((1.5, "fast"), (3.5, "medium"), (_INF, "slow")),  # seconds per shot
    "visual_complexity": ((0.35, "low"), (0.65, "medium"), (_INF, "high")),
    "first_brand_mention": ((2.0, "early"), (5.0, "mid"), (_INF, "late")),  # seconds
    "brand_exposure_share": {
        "image": ((3.0, "low"), (10.0, "medium"), (_INF, "high")),  # % of canvas area
        "video": ((20.0, "low"), (50.0, "medium"), (_INF, "high")),  # % of runtime
    },
    "hero_product_presence": {
        "image": ((15.0, "low"), (40.0, "medium"), (_INF, "high")),
        "video": ((30.0, "low"), (65.0, "medium"), (_INF, "high")),
    },
    "brand_prominence": ((0.35, "low"), (0.65, "medium"), (_INF, "high")),
    "on_screen_text_presence": {
        "image": ((8.0, "light"), (20.0, "moderate"), (_INF, "heavy")),
        "video": ((30.0, "light"), (70.0, "moderate"), (_INF, "heavy")),
    },
    "cta_timing": ((3.0, "early"), (8.0, "mid"), (_INF, "late")),  # seconds
    "speech_rate": ((130.0, "slow"), (170.0, "conversational"), (_INF, "fast")),  # wpm
    "acoustic_energy": ((0.35, "calm"), (0.65, "moderate"), (_INF, "high")),  # energy 0-1
}
assert set(NUMERIC_BANDS) == {f.name for f in tx.FEATURES if f.output_type in NUMERIC_TYPES}


def _bands(feature_name: str, media_type: str) -> tuple:
    b = NUMERIC_BANDS[feature_name]
    return b[media_type] if isinstance(b, dict) else b


def band_label(feature_name: str, media_type: str, value: Optional[float]) -> str:
    """Band a numeric value; ``unknown`` when the value is missing."""
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return UNKNOWN_LEVEL
    for upper, label in _bands(feature_name, media_type):
        if value < upper:
            return label
    return UNKNOWN_LEVEL  # unreachable: last band is open-ended


def band_definitions() -> pd.DataFrame:
    """The numeric banding as a table (for docs, dashboards and the demo story)."""
    rows = []
    for f in tx.FEATURES:
        if f.name not in NUMERIC_BANDS:
            continue
        for media in f.media:
            lo = 0.0 if f.value_range is None else f.value_range[0]
            for upper, label in _bands(f.name, media):
                rows.append({"feature_name": f.name, "media_type": media, "feature_value": label,
                             "lower_inclusive": lo, "upper_exclusive": None if upper == _INF else upper,
                             "unit": f.unit.get(media, "score 0-1")})
                lo = upper
    return pd.DataFrame(rows)


def feature_values(feature_name: str) -> tuple[str, ...]:
    """The analysable levels of a feature (excluding not_applicable / unknown)."""
    f = tx.FEATURES_BY_NAME[feature_name]
    if f.output_type == "category":
        return f.values
    if f.output_type == "boolean":
        return ("true", "false")
    return tuple(dict.fromkeys(lbl for m in f.media for _, lbl in _bands(f.name, m)))


# ---------------------------------------------------------------------------
# Fingerprint -> levels / matrix
# ---------------------------------------------------------------------------

def _numeric(feature: tx.Feature, raw, num) -> float:
    if num is not None and not (isinstance(num, float) and math.isnan(num)):
        return float(num)
    if raw is None or (isinstance(raw, float) and math.isnan(raw)):
        return math.nan
    text = str(raw).strip()
    try:
        if feature.output_type == "bpm_energy" and text.startswith("{"):
            energy = json.loads(text).get("energy")
            return math.nan if energy is None else float(energy)
        return float(text)
    except (ValueError, TypeError, AttributeError):
        return math.nan


def _level(feature: tx.Feature, media_type: str, status: str, raw, num) -> tuple[str, str, float]:
    """-> (status, level, numeric value). Invalid or unparseable values become ``unknown``."""
    if not feature.applies_to(media_type):
        return NA_LEVEL, NA_LEVEL, math.nan
    if status in MISSING_LEVELS:
        return status, status, math.nan
    if feature.output_type in ("category", "boolean"):
        label = "" if raw is None or (isinstance(raw, float) and math.isnan(raw)) else str(raw).strip().lower()
        if feature.output_type == "boolean":
            label = {"true": "true", "1": "true", "yes": "true",
                     "false": "false", "0": "false", "no": "false"}.get(label, "")
        valid = feature_values(feature.name)
        return (APPLICABLE, label, math.nan) if label in valid else (UNKNOWN_LEVEL, UNKNOWN_LEVEL, math.nan)
    value = _numeric(feature, raw, num)
    if math.isnan(value):
        return UNKNOWN_LEVEL, UNKNOWN_LEVEL, math.nan
    return APPLICABLE, band_label(feature.name, media_type, value), value


def feature_levels(fingerprint_long: pd.DataFrame) -> pd.DataFrame:
    """One row per creative x feature (all 18): creative_id, media_type, feature_name,
    output_type, status, feature_value (level), numeric_value.

    Accepts ground truth or model output. If several extractions exist for a creative x feature,
    the latest ``extracted_at`` wins. Missing feature rows are completed as ``not_applicable``
    (feature outside the media type) or ``unknown`` (should exist but was not returned).
    """
    fp = fingerprint_long
    if "source" in fp.columns and fp["source"].dropna().nunique() > 1:
        raise ValueError("fingerprint mixes sources %s; pass one source (generator or model) at a time"
                         % sorted(fp["source"].dropna().unique()))
    if "extracted_at" in fp.columns:
        fp = fp.sort_values("extracted_at", na_position="first", kind="stable")
    fp = fp.drop_duplicates(["creative_id", "feature_name"], keep="last")
    fp = fp[fp["feature_name"].isin(tx.FEATURE_NAMES)]
    media = fp.groupby("creative_id")["media_type"].first().str.lower()

    def column(name: str) -> list:
        return fp[name].tolist() if name in fp.columns else [None] * len(fp)

    # plain dict lookups: a per-row ``DataFrame.loc`` here dominated the whole insights run
    by_key = dict(zip(zip(fp["creative_id"].tolist(), fp["feature_name"].tolist()),
                      zip(column("applicability"), column("raw_value"), column("numeric_value"))))
    rows = []
    for cid, mt in media.items():
        for f in tx.FEATURES:
            r = by_key.get((cid, f.name))
            if r is not None:
                applicability, raw, num = r
                status = str(applicability or UNKNOWN_LEVEL).strip().lower()
                if status not in (APPLICABLE, NA_LEVEL, UNKNOWN_LEVEL):
                    status = UNKNOWN_LEVEL
                st, lvl, val = _level(f, mt, status, raw, num)
            else:
                st, lvl, val = _level(f, mt, UNKNOWN_LEVEL, None, None)
            rows.append((cid, mt, f.name, f.output_type, st, lvl, val))
    return pd.DataFrame(rows, columns=["creative_id", "media_type", "feature_name", "output_type",
                                       "status", "feature_value", "numeric_value"])


def _as_levels(features: pd.DataFrame) -> pd.DataFrame:
    """Accept a long fingerprint or an already computed ``feature_levels`` frame."""
    if {"feature_value", "status"}.issubset(features.columns):
        return features
    if {"feature_name", "applicability"}.issubset(features.columns):
        return feature_levels(features)
    raise ValueError("expected a long-format fingerprint or the output of feature_levels()")


def feature_matrix(fingerprint_long: pd.DataFrame) -> pd.DataFrame:
    """One row per creative (index ``creative_id``), model-ready.

    * category / boolean -> one-hot ``feature=level`` for every taxonomy level (stable columns).
    * numeric -> one column ``feature`` in raw units (seconds, %, wpm, score, energy).
    * every feature also gets ``feature=not_applicable`` and ``feature=unknown`` 0/1 indicators.
    * not_applicable: one-hot columns 0 (the creative truly has none of the levels), numeric NaN.
    * unknown: one-hot columns NaN and numeric NaN (we do not know the value; tree models
      handle NaN natively). Nothing is silently zero-filled.
    """
    lv = _as_levels(fingerprint_long)
    ids = sorted(lv["creative_id"].unique())
    out: dict[str, pd.Series] = {}
    for f in tx.FEATURES:
        sub = lv[lv["feature_name"] == f.name].set_index("creative_id").reindex(ids)
        status = sub["status"].fillna(UNKNOWN_LEVEL)
        is_na, is_unknown = status.eq(NA_LEVEL), status.eq(UNKNOWN_LEVEL)
        if f.output_type in ("category", "boolean"):
            for v in feature_values(f.name):
                col = sub["feature_value"].eq(v).astype(float)
                out[f"{f.name}={v}"] = col.mask(is_unknown)
        else:
            out[f.name] = sub["numeric_value"].astype(float)
        out[f"{f.name}={NA_LEVEL}"] = is_na.astype(float)
        out[f"{f.name}={UNKNOWN_LEVEL}"] = is_unknown.astype(float)
    m = pd.DataFrame(out, index=pd.Index(ids, name="creative_id"))
    return m


def _as_matrix(features: pd.DataFrame) -> pd.DataFrame:
    """Accept a long fingerprint / levels frame, or an already built feature matrix."""
    if "feature_name" in features.columns:
        return feature_matrix(features)
    return features


# ---------------------------------------------------------------------------
# KPIs
# ---------------------------------------------------------------------------
class KpiSpec:
    """KPI = num / den (or den / num when ``invert``, i.e. CPA = spend / conversions).
    Internally every KPI is handled as a "good-direction" rate num/den, which keeps zero
    conversions well defined; ``den`` is also the aggregation weight."""

    def __init__(self, num: str, den: str, invert: bool = False, exclude_channels: tuple = (),
                 higher_is_better: bool = True, note: str = ""):
        self.num, self.den, self.invert = num, den, invert
        self.exclude_channels, self.higher_is_better, self.note = exclude_channels, higher_is_better, note


KPIS: dict[str, KpiSpec] = {
    "ctr": KpiSpec("clicks", "impressions", exclude_channels=("ctv",),
                   note="clicks / impressions; CTV excluded (not a click channel)"),
    "vcr": KpiSpec("video_completes", "video_starts", note="completes / starts; video placements only"),
    "cvr": KpiSpec("conversions", "clicks", exclude_channels=("ctv",), note="conversions / clicks"),
    "cpa": KpiSpec("conversions", "spend", invert=True, exclude_channels=("ctv",), higher_is_better=False,
                   note="spend / conversions (lower is better)"),
    "roas": KpiSpec("revenue", "spend", exclude_channels=("ctv",), note="revenue / spend"),
}
# KPIs dominated by product economics are also adjusted for product category (see _with_expected).
CATEGORY_ADJUSTED_KPIS = ("cvr", "cpa", "roas")


def _spec(kpi: str) -> KpiSpec:
    if kpi not in KPIS:
        raise ValueError(f"unknown kpi {kpi!r}; expected one of {sorted(KPIS)}")
    return KPIS[kpi]


def _as_list(by) -> list[str]:
    return [] if by is None else ([by] if isinstance(by, str) else list(by))


# Creative x cell grain of every insight; product category and media type belong to the creative.
PERFORMANCE_KEYS = ("creative_id", "channel", "placement", "product_category", "media_type")
PERFORMANCE_MEASURES = ("impressions", "clicks", "video_starts", "video_completes", "conversions",
                        "spend", "revenue")


def aggregate_performance(performance: pd.DataFrame, by=None) -> pd.DataFrame:
    """Sum daily performance to creative x channel x placement (x ``by``, e.g. ``"segment_id"``;
    product category / media type are kept), dropping the date grain.

    Every KPI here is a ratio of summed counts, so ``kpi_frame``, ``feature_lift``,
    ``audience_feature_affinity`` and ``feature_importance`` accept this frame in place of the
    daily table: build it once, reuse it across KPIs and fingerprint sources (~100x fewer rows).
    Built with the same ``by`` as the call it feeds, results are bit-identical; a finer aggregate
    (e.g. by segment, fed to a call without ``by``) only re-orders float sums (last-bit drift in
    spend / revenue based values). ``by`` / ``adjust_for`` columns must be in the aggregate."""
    p = performance
    keys = [k for k in PERFORMANCE_KEYS if k in p.columns]
    keys = list(dict.fromkeys(keys[:3] + _as_list(by) + keys[3:]))
    measures = [c for c in PERFORMANCE_MEASURES if c in p.columns and c not in keys]
    return p.groupby(keys, observed=True, sort=True, dropna=False)[measures].sum().reset_index()


def kpi_frame(performance: pd.DataFrame, kpi: str,
              grain: Iterable[str] = ("creative_id", "channel", "placement")) -> pd.DataFrame:
    """Aggregate daily performance to ``grain`` and compute the KPI from summed counts
    (ratio of sums, i.e. volume weighted). Rows where the KPI is undefined are dropped
    (no video starts for VCR, no clicks for CVR, excluded channels); CPA is NaN where a
    group has spend but no conversions. ``weight`` is the KPI denominator volume
    (impressions, video starts, clicks or spend)."""
    spec, grain = _spec(kpi), list(grain)
    p = performance
    if spec.exclude_channels and "channel" in p.columns:
        p = p[~p["channel"].isin(spec.exclude_channels)]
    cols = list(dict.fromkeys(["impressions", "spend", spec.num, spec.den]))
    agg = p.groupby(grain, observed=True, sort=True)[cols].sum().reset_index()
    agg = agg[agg[spec.den] > 0].reset_index(drop=True)
    if spec.invert:
        agg[kpi] = (agg[spec.den] / agg[spec.num].where(agg[spec.num] > 0)).astype(float)
    else:
        agg[kpi] = (agg[spec.num] / agg[spec.den]).astype(float)
    agg["weight"] = agg[spec.den].astype(float)
    return agg


def _adjust_column(performance: pd.DataFrame, kpi: str, adjust_for) -> Optional[str]:
    if adjust_for == "auto":
        return "product_category" if kpi in CATEGORY_ADJUSTED_KPIS and "product_category" in performance.columns else None
    return adjust_for


def _with_expected(kf: pd.DataFrame, spec: KpiSpec, cell: list[str], adjust: Optional[str]) -> pd.DataFrame:
    """Add ``obs`` (numerator) and ``exp`` (numerator expected at the cell baseline rate).

    exp = den x (cell rate). With ``adjust`` (product category for conversion KPIs) exp is
    further scaled by the category's own over/under-performance vs the cell baseline,
    computed *leaving the creative out*, so a creative is never compared with itself."""
    kf = kf.copy()
    kf["obs"] = kf[spec.num].astype(float)
    tot = kf.groupby(cell, observed=True)[[spec.num, spec.den]].transform("sum")
    kf["exp"] = kf[spec.den] * tot[spec.num] / tot[spec.den]
    if adjust:
        g = kf.groupby(adjust, observed=True)[["obs", "exp"]].transform("sum")
        i = kf.groupby([adjust, "creative_id"], observed=True)[["obs", "exp"]].transform("sum")
        rest_exp = g["exp"] - i["exp"]
        idx = ((g["obs"] - i["obs"]) / rest_exp.where(rest_exp > 0)).fillna(1.0).clip(0.2, 5.0)
        kf["exp"] = kf["exp"] * idx
    return kf


def _feature_meta() -> pd.DataFrame:
    return pd.DataFrame([(f.name, f.category, f.output_type) for f in tx.FEATURES],
                        columns=["feature_name", "feature_category", "output_type"])


def _ratio_stats(m: pd.DataFrame, cg: pd.DataFrame, keys: list[str], group_keys: list[str],
                 exp_col: str) -> pd.DataFrame:
    """Observed / expected ratio per ``keys`` with a creative-clustered standard error.

    ``m``: creative x group x level rows; ``cg``: creative x group rows (for pooled dispersion).
    The creative-level dispersion is the larger of within-level and pooled (all creatives in the
    group), so a handful of similar creatives cannot produce an overconfident z-score."""
    m = m.assign(_o2=m["obs"] ** 2 / m[exp_col], _e2=m[exp_col] ** 2)
    a = m.groupby(keys, observed=True).agg(obs=("obs", "sum"), exp=(exp_col, "sum"),
                                           o2=("_o2", "sum"), e2=("_e2", "sum"))
    good = a["obs"] / a["exp"]
    var = (a["o2"] / a["exp"] - good ** 2).clip(lower=0)
    c = cg.assign(_o2=cg["obs"] ** 2 / cg[exp_col])
    if group_keys:
        p = c.groupby(group_keys, observed=True)[["obs", exp_col, "_o2"]].sum()
        pooled = (p["_o2"] / p[exp_col] - (p["obs"] / p[exp_col]) ** 2).rename("pooled").reset_index()
        pooled = a.reset_index()[keys].merge(pooled, on=group_keys, how="left")["pooled"].to_numpy()
    else:
        o, e = c["obs"].sum(), c[exp_col].sum()
        pooled = c["_o2"].sum() / e - (o / e) ** 2
    var = np.maximum(var.to_numpy(), pooled)
    n_eff = (a["exp"] ** 2 / a["e2"]).to_numpy()
    n_cr = m.groupby(keys, observed=True)["creative_id"].nunique().to_numpy()
    se = np.where(n_cr > 1, np.sqrt(var / np.clip(n_eff - 1, 1, None)), np.nan)
    se = np.where(se > 0, se, np.nan)
    return pd.DataFrame({"good": good.to_numpy(), "se": se, "z": (good.to_numpy() - 1) / se}, index=a.index)


def _conditional_effects(cg: pd.DataFrame, lv: pd.DataFrame, by_cols: list[str], alpha: float = 2.0) -> pd.DataFrame:
    """Per group, a weighted ridge of the creative-centered log ratio on one-hot levels, so each
    level's effect is estimated *holding the creative's other levels fixed* (marginal lifts
    double count: when value_price lifts the Value Seekers baseline, every other level looks
    negative there). Returns by_cols + feature_name, feature_value, coef, intercept (log, good
    direction)."""
    from sklearn.linear_model import Ridge
    onehot = (lv.assign(col=lv["feature_name"] + "=" + lv["feature_value"], one=1.0)
              .pivot_table(index="creative_id", columns="col", values="one", fill_value=0.0))
    rows = []
    d = cg[cg["exp_c"].notna() & (cg["exp_c"] > 0)]
    for key, g in d.groupby(by_cols, observed=True):
        g = g[g["creative_id"].isin(onehot.index)]
        if len(g) < 5:
            continue
        X = onehot.loc[g["creative_id"]].to_numpy()
        y = np.log((g["obs"] + 5.0) / (g["exp_c"] + 5.0)).to_numpy()
        w = (g["exp_c"] / g["exp_c"].mean()).clip(upper=5.0).to_numpy()
        r = Ridge(alpha=alpha).fit(X, y, sample_weight=w)
        key = key if isinstance(key, tuple) else (key,)
        for col, coef in zip(onehot.columns, r.coef_):
            name, _, level = col.partition("=")
            rows.append((*key, name, level, float(coef), float(r.intercept_)))
    return pd.DataFrame(rows, columns=by_cols + ["feature_name", "feature_value", "coef", "intercept"])


def feature_lift(performance: pd.DataFrame, features: pd.DataFrame, kpi: str, by=None,
                 min_creatives: int = 5, min_impressions: int = 50_000,
                 include_missing: bool = False, adjust_for="auto") -> pd.DataFrame:
    """Interpretable lift: KPI of creatives with a feature level vs the channel x placement
    baseline (x ``by`` group, e.g. segment), as an observed / expected ratio.

    For each creative and cell, expected = KPI denominator x the cell's pooled rate, so a
    level's lift = sum(observed) / sum(expected): impression (volume) weighted and immune to
    channel mix. ``lift`` is in KPI terms (CPA lift < 1 is good); ``effect`` says whether it
    helps or hurts; ``z_score`` (positive = helps) uses a creative-clustered standard error.
    Levels below ``min_creatives`` / ``min_impressions`` are dropped. ``not_applicable`` /
    ``unknown`` levels are excluded unless ``include_missing``.

    With ``by`` (e.g. ``"segment_id"``: the audience x feature affinity table) more columns:
    ``index_vs_all`` compares the *same creatives* in this group vs in all other groups
    (expected = cell baseline x the creative's own ratio elsewhere), which cancels creative
    quality and effects common to every audience: > 1 means the level works *especially* well
    here; ``index_z`` is its z-score (positive = helps more here). ``conditional_index`` is the
    same comparison from a per-group ridge over all levels jointly (holding the creative's other
    features fixed) and ``group_baseline_index`` its intercept; ``segments_for_creative`` uses them.

    ``features``: long fingerprint (model or ground truth) or ``feature_levels`` output.
    """
    spec, by_cols = _spec(kpi), _as_list(by)
    cell = list(dict.fromkeys(["channel", "placement"] + by_cols))
    adjust = _adjust_column(performance, kpi, adjust_for)
    kf = kpi_frame(performance, kpi, list(dict.fromkeys(["creative_id"] + cell + ([adjust] if adjust else []))))
    kf = _with_expected(kf, spec, cell, adjust)
    cg = (kf.groupby(["creative_id"] + by_cols, observed=True)
          .agg(obs=("obs", "sum"), exp=("exp", "sum"), den=(spec.den, "sum"),
               impressions=("impressions", "sum"), spend=("spend", "sum"))
          .reset_index())
    cg = cg[cg["exp"] > 0].reset_index(drop=True)
    if by_cols:  # creative-centered expectation: this creative's ratio in the *other* groups
        tot = cg.groupby("creative_id")[["obs", "exp"]].transform("sum")
        rest = tot["exp"] - cg["exp"]
        cg["exp_c"] = cg["exp"] * ((tot["obs"] - cg["obs"]) / rest.where(rest > 0))
    lv = _as_levels(features)[["creative_id", "feature_name", "feature_value", "status"]]
    if not include_missing:
        lv = lv[lv["status"] == APPLICABLE]
    m = cg.merge(lv, on="creative_id", how="inner")
    keys = by_cols + ["feature_name", "feature_value"]
    a = m.groupby(keys, observed=True).agg(
        n_creatives=("creative_id", "nunique"), impressions=("impressions", "sum"), spend=("spend", "sum"),
        obs=("obs", "sum"), exp=("exp", "sum"), den=("den", "sum"))
    st = _ratio_stats(m, cg, keys, by_cols, "exp")
    good = st["good"]  # good-direction ratio (conversions per $ for CPA)
    a["z_score"] = st["z"].round(2)
    if spec.invert:
        a["lift"] = a["exp"] / a["obs"].where(a["obs"] > 0)
        a["kpi_value"] = a["den"] / a["obs"].where(a["obs"] > 0)
        a["baseline_value"] = a["den"] / a["exp"]
    else:
        a["lift"], a["kpi_value"], a["baseline_value"] = good, a["obs"] / a["den"], a["exp"] / a["den"]
    a["lift_pct"] = a["lift"] - 1
    a["effect"] = np.where(good >= 1, "helps", "hurts")
    extra = []
    if by_cols:
        ok = m["exp_c"].notna() & (m["exp_c"] > 0)
        cg_ok = cg[cg["exp_c"].notna() & (cg["exp_c"] > 0)]
        ix = _ratio_stats(m[ok], cg_ok, keys, by_cols, "exp_c")
        a["index_vs_all"] = (1 / ix["good"]) if spec.invert else ix["good"]
        a["index_z"] = ix["z"].round(2)
        extra = ["index_vs_all", "index_z", "conditional_index", "group_baseline_index"]
    a["kpi"] = kpi
    a = a.reset_index()
    if by_cols:
        ce = _conditional_effects(cg, lv, by_cols)
        a = a.merge(ce, on=keys, how="left")
        sign = -1.0 if spec.invert else 1.0  # back to KPI terms
        # too few creatives for the per-group ridge: _conditional_effects is empty and the merge leaves object
        # columns of NaN; coerce, so those cells get NaN instead of a TypeError
        a["conditional_index"] = np.exp(sign * pd.to_numeric(a["coef"], errors="coerce"))
        a["group_baseline_index"] = np.exp(sign * pd.to_numeric(a["intercept"], errors="coerce"))
    a = a[(a["n_creatives"] >= min_creatives) & (a["impressions"] >= min_impressions)]
    a = a.merge(_feature_meta(), on="feature_name", how="left")
    cols = by_cols + ["kpi", "feature_name", "feature_value", "feature_category", "lift", "lift_pct",
                      "z_score", "effect"] + extra + ["kpi_value", "baseline_value", "n_creatives",
                                                      "impressions", "spend"]
    return a[cols].sort_values(by_cols + ["z_score"], ascending=[True] * len(by_cols) + [False]).reset_index(drop=True)


def audience_feature_affinity(performance: pd.DataFrame, features: pd.DataFrame,
                              kpis: Iterable[str] = ("ctr", "vcr", "cvr", "cpa", "roas"),
                              segments: Optional[pd.DataFrame] = None, **kwargs) -> pd.DataFrame:
    """``audience_feature_affinity`` (CONTRACTS section 5): segment x feature x level lift vs the
    segment's own channel x placement baseline, for several KPIs stacked.

    Levels and the performance aggregate (``aggregate_performance``; exact at this grain) are
    computed once and shared by all KPIs."""
    levels = _as_levels(features)
    adjust = kwargs.get("adjust_for", "auto")
    extra = [adjust] if isinstance(adjust, str) and adjust != "auto" and adjust in performance.columns else []
    perf = aggregate_performance(performance, ["segment_id"] + extra)
    out = pd.concat([feature_lift(perf, levels, k, by="segment_id", **kwargs) for k in kpis],
                    ignore_index=True)
    if segments is not None:
        out = out.merge(segments[["segment_id", "segment_name"]], on="segment_id", how="left")
    return out


# ---------------------------------------------------------------------------
# Model-based importance
# ---------------------------------------------------------------------------
def _single_thread():
    """Tiny data: thread start-up dominates tree fit/predict, so run single threaded."""
    try:
        from threadpoolctl import threadpool_limits  # a scikit-learn dependency
        return threadpool_limits(1)
    except ImportError:  # pragma: no cover
        import contextlib
        return contextlib.nullcontext()


def _fit_model(X: pd.DataFrame, y: np.ndarray, w: np.ndarray, seed: int):
    """Shallow, regularized boosting: demo data has ~50-150 creative x placement rows."""
    try:
        import xgboost as xgb  # Databricks ML runtime
        model = xgb.XGBRegressor(n_estimators=200, max_depth=2, learning_rate=0.05, subsample=0.8,
                                 colsample_bytree=0.8, min_child_weight=3.0, reg_lambda=1.0,
                                 random_state=seed, n_jobs=1)
        name = "xgboost"
    except Exception:  # not installed, or installed without its native runtime (e.g. no libomp)
        from sklearn.ensemble import HistGradientBoostingRegressor
        model = HistGradientBoostingRegressor(max_iter=200, max_depth=2, learning_rate=0.05,
                                              min_samples_leaf=6, l2_regularization=1.0, random_state=seed)
        name = "sklearn_hgb"
    model.fit(X, y, sample_weight=w)
    return model, name


def _predict_variants(model, X: pd.DataFrame, variants: list, max_cells: int = 4_000_000) -> np.ndarray:
    """Predictions for copies of ``X`` with one column replaced, as a (len(variants), n) array.

    ``variants``: (column, scalar or length-n values). The copies are stacked and scored in a few
    large ``predict`` calls instead of one call per copy; tree predictions are row-wise, so the
    values are the same as predicting each copy on its own."""
    base = X.to_numpy(dtype=float)
    n, pos = len(X), {c: i for i, c in enumerate(X.columns)}
    per_call = max(1, max_cells // max(1, n * X.shape[1]))
    out = []
    for s in range(0, len(variants), per_call):
        chunk = variants[s:s + per_call]
        block = np.tile(base, (len(chunk), 1))
        for k, (col, values) in enumerate(chunk):
            block[k * n:(k + 1) * n, pos[col]] = values
        out.append(np.asarray(model.predict(pd.DataFrame(block, columns=X.columns))).reshape(len(chunk), n))
    return np.concatenate(out) if out else np.empty((0, n))


def _permutation_importances(model, X: pd.DataFrame, y, w, seed: int, n_repeats: int, cols: list) -> np.ndarray:
    """``sklearn.inspection.permutation_importance(..., scoring="neg_mean_squared_error")``'s
    ``importances_mean`` for ``cols`` only: the same seeds, permutations and scorer (so the same
    values), with all permuted copies scored in a few batched ``predict`` calls."""
    from sklearn.metrics import mean_squared_error
    from sklearn.utils import check_random_state
    col_seed = check_random_state(seed).randint(np.iinfo(np.int32).max + 1)  # one seed, reused per column
    variants = []
    for col in cols:
        rs, idx, values = check_random_state(col_seed), np.arange(len(X)), X[col].to_numpy(dtype=float)
        for _ in range(n_repeats):  # permutations compound across repeats, as in sklearn
            rs.shuffle(idx)
            values = values[idx]
            variants.append((col, values))
    baseline = -mean_squared_error(y, model.predict(X), sample_weight=w)
    scores = np.array([-mean_squared_error(y, p, sample_weight=w) for p in _predict_variants(model, X, variants)])
    return np.mean(baseline - scores.reshape(len(cols), n_repeats), axis=1)


def _importances(model, X: pd.DataFrame, y, w, seed: int, n_repeats: int, cols: list) -> tuple[np.ndarray, str]:
    """Importance of ``cols`` (mean |SHAP|, else in-sample permutation importance)."""
    try:
        import shap
        sv = np.asarray(shap.TreeExplainer(model).shap_values(X))
        imp = np.average(np.abs(sv), axis=0, weights=w)
        return imp[[X.columns.get_loc(c) for c in cols]], "shap"
    except Exception:  # shap missing, or the model type is unsupported by the installed shap
        imp = _permutation_importances(model, X, y, w, seed, n_repeats, cols)
        return np.clip(imp, 0, None), "permutation"


def feature_importance(performance: pd.DataFrame, features: pd.DataFrame, kpi: str, by=None,
                       seed: int = 0, n_repeats: int = 10, adjust_for="auto") -> pd.DataFrame:
    """Gradient boosting on creative x channel x placement aggregates (x ``by``, e.g.
    ``by="segment_id"`` so trees can pick up audience interactions).

    Target: log(KPI / expected KPI at the channel x placement baseline) (smoothed with 5
    pseudo-events; conversion KPIs also category-adjusted like ``feature_lift``), weighted by
    expected volume. Features: ``feature_matrix`` columns (NaN = unknown / not applicable,
    handled natively by the trees); controls: channel x placement (and ``by``) one-hot.
    Importance: mean |SHAP| if ``shap`` is importable, else permutation importance (in-sample).
    ``direction`` (+/-) is the model's partial-dependence sign on the KPI (level present vs
    absent, or 75th vs 25th percentile for numeric); ``effect`` says helps/hurts (CPA aware).
    One row per matrix column (``feature=level`` for categories, ``feature`` for numerics).
    """
    spec, by_cols = _spec(kpi), _as_list(by)
    cell = list(dict.fromkeys(["channel", "placement"] + by_cols))
    adjust = _adjust_column(performance, kpi, adjust_for)
    kf = kpi_frame(performance, kpi, list(dict.fromkeys(["creative_id"] + cell + ([adjust] if adjust else []))))
    kf = _with_expected(kf, spec, cell, adjust)
    kf = kf.groupby(["creative_id"] + cell, observed=True)[["obs", "exp"]].sum().reset_index()
    fm = _as_matrix(features)
    data = kf.merge(fm, left_on="creative_id", right_index=True, how="inner").reset_index(drop=True)
    y = np.log((data["obs"] + 5.0) / (data["exp"] + 5.0)).to_numpy()
    if spec.invert:
        y = -y  # log CPA ratio
    w = (data["exp"] / data["exp"].mean()).to_numpy()
    feat_cols = [c for c in fm.columns if data[c].notna().any() and data[c].nunique(dropna=True) > 1]
    ctrl = pd.get_dummies(data[cell].astype(str).agg("|".join, axis=1), prefix="ctrl", dtype=float)
    if by_cols:
        ctrl = pd.concat([ctrl, pd.get_dummies(data[by_cols].astype(str), prefix="ctrl", dtype=float)], axis=1)
    X = pd.concat([data[feat_cols].astype(float), ctrl], axis=1)
    with _single_thread():
        model, model_name = _fit_model(X, y, w, seed)
        imp, imp_name = _importances(model, X, y, w, seed, n_repeats, feat_cols)
        rows = _partial_effects(model, X, w, feat_cols, imp, spec, kpi, f"{model_name}+{imp_name}")
    out = pd.DataFrame(rows)
    out["n_obs"] = len(data)
    total = out["importance"].sum()
    out["importance_share"] = out["importance"] / total if total > 0 else 0.0
    out = out.merge(_feature_meta()[["feature_name", "feature_category"]], on="feature_name", how="left")
    return out.sort_values("importance", ascending=False).reset_index(drop=True)


def _partial_effects(model, X, w, feat_cols, imp, spec: KpiSpec, kpi: str, method: str) -> list[dict]:
    variants = []
    for col in feat_cols:
        vals = X[col].dropna()
        lo, hi = ((0.0, 1.0) if set(vals.unique()) <= {0.0, 1.0}
                  else (float(vals.quantile(0.25)), float(vals.quantile(0.75))))
        variants += [(col, hi), (col, lo)]
    pred = _predict_variants(model, X, variants)  # one batch instead of 2 predict calls per column
    rows = []
    for j, col in enumerate(feat_cols):
        delta = float(np.average(pred[2 * j] - pred[2 * j + 1], weights=w))
        name, _, level = col.partition("=")
        better = (delta < 0) if spec.invert else (delta > 0)  # delta is on log(KPI)
        rows.append({"kpi": kpi, "feature": col, "feature_name": name, "feature_value": level or None,
                     "importance": float(imp[j]), "direction": "+" if delta > 0 else ("-" if delta < 0 else "0"),
                     "effect": ("helps" if better else "hurts") if delta != 0 else "none",
                     "partial_effect": delta, "method": method})
    return rows


# ---------------------------------------------------------------------------
# Segment helpers (the Genie space's UC functions of the same names mirror them)
# ---------------------------------------------------------------------------
def top_features_for_segment(affinity: pd.DataFrame, segment_id: str, kpi: str, n: int = 5,
                             effect: str = "helps", min_z: float = 1.0, rank_by: str = "lift") -> pd.DataFrame:
    """"Which creative features work for audience X": the segment's strongest feature levels for a
    KPI, ranked by lift vs the segment baseline (``rank_by="index_vs_all"`` ranks by what works
    *especially* for this segment). ``effect="hurts"`` lists what to avoid. Levels with weak
    evidence (|z| < ``min_z``) are dropped unless fewer than ``n`` remain."""
    a = affinity[(affinity["segment_id"] == segment_id) & (affinity["kpi"] == kpi)].copy()
    a = a[a["effect"] == effect]
    strong = a[a["z_score"].abs() >= min_z]
    a = strong if len(strong) >= n else a
    good = 1 / a[rank_by] if _spec(kpi).invert else a[rank_by]
    a = a.assign(_score=good).sort_values("_score", ascending=(effect == "hurts")).drop(columns="_score")
    return a.head(n).reset_index(drop=True)


def segments_for_creative(affinity: pd.DataFrame, features: pd.DataFrame, creative_id: str, kpi: str,
                          n: int = 3) -> pd.DataFrame:
    """"Which segments should we target with creative Y": score every segment by the creative's
    feature levels using the affinity table's conditional (ridge) effects:
    score = log(segment baseline index) + sum of log(conditional_index) over the creative's
    applicable levels, in good-direction log units (CPA aware). ``expected_index`` is the implied
    KPI multiple vs how the same creative would do across the other audiences; ``top_drivers``
    lists the biggest contributions. Works for a new creative too: only its fingerprint is needed.
    For many creatives x KPIs use ``segment_recommendations`` (same results, one pass).
    """
    lv = _as_levels(features)
    mine = lv[(lv["creative_id"] == creative_id) & (lv["status"] == APPLICABLE)][["feature_name", "feature_value"]]
    if mine.empty:
        raise ValueError(f"no applicable fingerprint rows for creative {creative_id!r}")
    a = affinity[affinity["kpi"] == kpi]
    sign = -1.0 if _spec(kpi).invert else 1.0
    m = a.merge(mine, on=["feature_name", "feature_value"], how="inner").dropna(subset=["conditional_index"])
    m = m.assign(contribution=sign * np.log(m["conditional_index"]),
                 driver=m["feature_name"] + "=" + m["feature_value"])
    base = a.groupby("segment_id")["group_baseline_index"].first()
    rows = []
    for seg in sorted(a["segment_id"].unique()):
        g = m[m["segment_id"] == seg].sort_values("contribution", key=np.abs, ascending=False)
        score = float(g["contribution"].sum() + sign * np.log(base.get(seg, 1.0)))
        rows.append({"creative_id": creative_id, "kpi": kpi, "segment_id": seg, "score": score,
                     "expected_index": float(np.exp(sign * score)), "n_levels": int(len(g)),
                     "top_drivers": "; ".join(f"{d} ({c:+.0%})" for d, c in
                                              zip(g["driver"].head(3), np.expm1(g["contribution"].head(3))))})
    s = pd.DataFrame(rows).sort_values(["score", "segment_id"], ascending=[False, True])
    return s.head(n).reset_index(drop=True)


def segment_recommendations(affinity: pd.DataFrame, features: pd.DataFrame,
                            kpis: Iterable[str] = ("ctr", "cvr", "vcr"), n: int = 3) -> pd.DataFrame:
    """``segments_for_creative`` for every creative x KPI in one pass (the
    ``creative_segment_recommendations`` table): the same scores, drivers and order, plus ``rank``
    (1 = best segment). Rows are ordered by creative_id, then ``kpis`` order, then rank. The
    affinity merge, log contributions and segment baselines are computed once per KPI instead of
    once per creative. Creatives without applicable fingerprint rows are skipped (the per-creative
    function raises for them)."""
    lv = _as_levels(features)
    app = lv.loc[lv["status"] == APPLICABLE, ["creative_id", "feature_name", "feature_value"]]
    ids = sorted(app["creative_id"].unique())
    cols = ["creative_id", "kpi", "segment_id", "score", "expected_index", "n_levels", "top_drivers"]
    rows = []
    for k, kpi in enumerate(kpis):
        a = affinity[affinity["kpi"] == kpi]
        if a.empty or not ids:
            continue
        sign = -1.0 if _spec(kpi).invert else 1.0
        segs = sorted(a["segment_id"].unique())
        seg_term = a.groupby("segment_id")["group_baseline_index"].first()
        seg_term = [sign * np.log(seg_term.get(s, 1.0)) for s in segs]
        m = a.merge(app, on=["feature_name", "feature_value"], how="inner").dropna(subset=["conditional_index"])
        contrib = (sign * np.log(m["conditional_index"])).to_numpy(dtype=float)
        driver = (m["feature_name"] + "=" + m["feature_value"]).to_numpy(dtype=object)
        group = (pd.Categorical(m["creative_id"], categories=ids).codes.astype(np.int64) * len(segs)
                 + pd.Categorical(m["segment_id"], categories=segs).codes)
        order = np.lexsort((-np.abs(contrib), group))  # per creative x segment, biggest |contribution| first
        contrib, driver, group = contrib[order], driver[order], group[order]
        bounds = np.searchsorted(group, np.arange(len(ids) * len(segs) + 1))
        for i, cid in enumerate(ids):
            for j, seg in enumerate(segs):
                lo, hi = bounds[i * len(segs) + j], bounds[i * len(segs) + j + 1]
                c = contrib[lo:hi]
                score = float(c.sum() + seg_term[j])
                drivers = "; ".join(f"{d} ({x:+.0%})" for d, x in zip(driver[lo:lo + 3], np.expm1(c[:3])))
                rows.append((i, k, cid, kpi, seg, score, float(np.exp(sign * score)), int(hi - lo), drivers))
    s = pd.DataFrame(rows, columns=["_c", "_k"] + cols)
    s = s.sort_values(["_c", "_k", "score", "segment_id"], ascending=[True, True, False, True])
    s["rank"] = s.groupby(["_c", "_k"]).cumcount() + 1
    return s[s["rank"] <= n][cols + ["rank"]].reset_index(drop=True)

"""The governed metric-view layer (``src/metric_views/*.sql``): statements in dependency order, and parity checks.

Every metric view is checked against the number it must reproduce, computed another way:

==============================  ==========================================  ===========================================
metric view                     source                                      checked against
==============================  ==========================================  ===========================================
``campaign_kpis``               ``campaign_performance`` (+ 3 dimensions)   plain SQL on ``campaign_performance``
``feature_performance_metrics`` ``feature_performance_base`` (a view)       ``feature_lift`` (notebook 05)
``fingerprint_quality_metrics`` ``fingerprint_quality_base`` (a view)       ``fingerprint_eval`` (notebook 03)
``creative_library_metrics``    ``creative_catalog``                        plain SQL on ``creative_catalog``
``audience_fit_metrics``        ``audience_fit_scores``                     plain SQL on ``audience_fit_scores``
==============================  ==========================================  ===========================================

Files: ``*_base.sql`` are plain views created first; the others are metric views. A ``-- requires: <table>`` line
names a table that another pipeline step builds: the definition is skipped (and said so) until it exists. Placeholders
are replaced, never ``str.format``-ed (the YAML has braces): ``{catalog}``, ``{schema}`` and ``{feature_meta}`` (the
taxonomy's feature names, labels, groups, output types and evaluation tolerances, so SQL never retypes them).
Not metric views, on purpose: "especially for this audience vs the others" (``audience_feature_affinity``,
``top_features_for_segment``) depends on the selection, and per-creative rankings are functions.
"""

from __future__ import annotations

import glob
import os
import re
from dataclasses import dataclass
from typing import Callable, Iterable, Optional, Sequence

from . import evaluate
from . import taxonomy as tx

MV_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "metric_views"))
_REQUIRES = re.compile(r"^--\s*requires:\s*([\w, ]+)$", re.M)


def _sql_str(v: Optional[str]) -> str:
    return "CAST(NULL AS STRING)" if v is None else "'" + str(v).replace("'", "''") + "'"


def feature_meta() -> str:
    """``VALUES`` rows (feature_name, feature_label, feature_group, output_type, tolerance) from the taxonomy."""
    rows = []
    for f in tx.FEATURES:
        tol = evaluate.TOLERANCE.get(f.output_type)
        rows.append(f"({_sql_str(f.name)}, {_sql_str(f.label)}, {_sql_str(f.category)}, {_sql_str(f.output_type)}, "
                    f"{'CAST(NULL AS DOUBLE)' if tol is None else f'CAST({tol} AS DOUBLE)'})")
    return ", ".join(rows)


@dataclass(frozen=True)
class Definition:
    file: str
    name: str        # the object it creates
    sql: str
    kind: str        # "base view" | "metric view"
    requires: tuple  # tables built elsewhere that must exist first


def definitions(catalog: str, schema: str, mv_dir: str = MV_DIR) -> list[Definition]:
    """Every definition, base views first, with its placeholders filled in."""
    out = []
    meta = feature_meta()
    for path in glob.glob(os.path.join(mv_dir, "*.sql")):
        raw = open(path, encoding="utf-8").read()
        requires = tuple(t.strip() for m in _REQUIRES.findall(raw) for t in m.split(",") if t.strip())
        sql = raw.replace("{catalog}", catalog).replace("{schema}", schema).replace("{feature_meta}", meta)
        m = re.search(r"CREATE OR REPLACE VIEW\s+\S+?\.(\w+)\s", sql)
        name = m.group(1) if m else os.path.basename(path)[:-4]
        kind = "metric view" if "WITH METRICS" in sql else "base view"
        out.append(Definition(os.path.basename(path), name, sql, kind, requires))
    return sorted(out, key=lambda d: (d.kind != "base view", d.file))


# ---------------------------------------------------------------------------------------------------------------
# parity: the metric view's numbers vs the same numbers computed another way
# ---------------------------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Parity:
    view: str
    what: str
    mv_sql: str      # key columns first, then values
    ref_sql: str     # same keys and value order
    n_keys: int
    names: tuple     # value names, for messages
    subset: bool = False  # the reference keeps only some keys (e.g. feature_lift's minimum creatives): compare those


def _fq(catalog: str, schema: str) -> str:
    return f"`{catalog}`.`{schema}`"


def parity_checks(catalog: str, schema: str, model: Optional[str] = None) -> list[Parity]:
    fq = _fq(catalog, schema)
    kpis = ("ctr", "cvr", "cpa", "roas", "vcr")
    lift_cols = ", ".join(f"MEASURE(`{k.upper()} Lift`)" for k in kpis)
    ref_lift = ", ".join(f"MAX(CASE WHEN kpi = '{k}' THEN lift END)" for k in kpis)
    q_metrics = ("applicability_agreement", "accuracy", "within_tolerance", "mae", "bpm_within_10")
    model_filter = f" AND model = '{model}'" if model else ""
    return [
        Parity("campaign_kpis", "plain SQL on campaign_performance, per channel",
               f"SELECT `Channel`, MEASURE(`Spend`), MEASURE(`CTR`), MEASURE(`VCR`), MEASURE(`CVR`), MEASURE(`CPA`), "
               f"MEASURE(`ROAS`) FROM {fq}.campaign_kpis GROUP BY ALL",
               f"SELECT channel, SUM(spend), "
               f"SUM(clicks) FILTER (WHERE channel <> 'ctv') / NULLIF(SUM(impressions) FILTER (WHERE channel <> 'ctv'), 0), "
               f"SUM(video_completes) / NULLIF(SUM(video_starts), 0), "
               f"SUM(conversions) FILTER (WHERE channel <> 'ctv') / NULLIF(SUM(clicks) FILTER (WHERE channel <> 'ctv'), 0), "
               f"SUM(spend) FILTER (WHERE channel <> 'ctv') / NULLIF(SUM(conversions) FILTER (WHERE channel <> 'ctv'), 0), "
               f"SUM(revenue) FILTER (WHERE channel <> 'ctv') / NULLIF(SUM(spend) FILTER (WHERE channel <> 'ctv'), 0) "
               f"FROM {fq}.campaign_performance GROUP BY channel",
               1, ("spend", "ctr", "vcr", "cvr", "cpa", "roas")),
        Parity("feature_performance_metrics", "feature_lift (notebook 05), per feature level and KPI",
               f"SELECT `Feature`, `Level`, {lift_cols} FROM {fq}.feature_performance_metrics GROUP BY ALL",
               f"SELECT feature_name, feature_value, {ref_lift} FROM {fq}.feature_lift "
               f"WHERE fingerprint_source = 'model' GROUP BY ALL",
               2, tuple(f"{k}_lift" for k in kpis), subset=True),
        Parity("feature_performance_metrics", "audience_feature_affinity (notebook 05): KPI value and lift vs the "
               "audience's own baseline, per audience x feature level x KPI",
               f"SELECT `Segment ID`, `Feature`, `Level`, "
               + ", ".join(f"MEASURE(`{k.upper()}`), MEASURE(`{k.upper()} Lift vs Audience`)" for k in kpis)
               + f" FROM {fq}.feature_performance_metrics GROUP BY ALL",
               f"SELECT segment_id, feature_name, feature_value, "
               + ", ".join(f"MAX(CASE WHEN kpi = '{k}' THEN kpi_value END), MAX(CASE WHEN kpi = '{k}' THEN lift END)"
                           for k in kpis)
               + f" FROM {fq}.audience_feature_affinity WHERE fingerprint_source = 'model' GROUP BY ALL",
               3, tuple(x for k in kpis for x in (f"{k}_value", f"{k}_lift_vs_audience")), subset=True),
        Parity("creative_performance_metrics", "plain SQL on campaign_performance, per channel",
               f"SELECT `Channel`, MEASURE(`Spend`), MEASURE(`Impressions`), MEASURE(`CTR`), MEASURE(`CPA`) "
               f"FROM {fq}.creative_performance_metrics GROUP BY ALL",
               f"SELECT channel, SUM(spend), SUM(impressions), "
               f"SUM(clicks) FILTER (WHERE channel <> 'ctv') / NULLIF(SUM(impressions) FILTER (WHERE channel <> 'ctv'), 0), "
               f"SUM(spend) FILTER (WHERE channel <> 'ctv') / NULLIF(SUM(conversions) FILTER (WHERE channel <> 'ctv'), 0) "
               f"FROM {fq}.campaign_performance GROUP BY channel",
               1, ("spend", "impressions", "ctr", "cpa")),
        Parity("fingerprint_quality_metrics", "fingerprint_eval (notebook 03), per feature x media type x source",
               f"SELECT `Feature`, `Media Type`, `Reference Source`, MEASURE(`Applicability Agreement`), "
               f"MEASURE(`Accuracy`), MEASURE(`Within Tolerance`), MEASURE(`MAE`), MEASURE(`Tempo Within 10 BPM`), "
               f"MEASURE(`Comparisons`) "
               f"FROM {fq}.fingerprint_quality_metrics GROUP BY ALL",
               "SELECT feature_name, media_type, reference_source, "
               + ", ".join(f"MAX(CASE WHEN metric = '{m}' THEN value END)" for m in q_metrics)
               + f", MAX(CASE WHEN metric = 'applicability_agreement' THEN n END) "
               f"FROM {fq}.fingerprint_eval WHERE TRUE{model_filter} GROUP BY ALL",
               3, q_metrics + ("n",)),
        Parity("creative_library_metrics", "plain SQL on creative_catalog, per media type",
               f"SELECT `Media Type`, MEASURE(`Creatives`), MEASURE(`Vertical Share`), MEASURE(`Avg Duration`) "
               f"FROM {fq}.creative_library_metrics GROUP BY ALL",
               f"SELECT media_type, COUNT(DISTINCT creative_id), "
               f"AVG(CASE WHEN orientation = 'vertical' THEN 1.0 ELSE 0.0 END), AVG(duration_s) "
               f"FROM {fq}.creative_catalog GROUP BY media_type",
               1, ("creatives", "vertical_share", "avg_duration")),
        Parity("audience_fit_metrics", "plain SQL on audience_fit_scores, per KPI x segment",
               f"SELECT `KPI`, `Segment Name`, MEASURE(`Scores`), MEASURE(`Avg Predicted Lift`) "
               f"FROM {fq}.audience_fit_metrics WHERE `Model Alias` = 'champion' GROUP BY ALL",
               f"SELECT kpi, segment_name, COUNT(1), AVG(predicted_lift_pct) FROM {fq}.audience_fit_scores "
               f"WHERE model_alias = 'champion' GROUP BY ALL",
               2, ("scores", "avg_predicted_lift")),
    ]


def _same(x, y, rel: float) -> bool:
    if x is None or y is None:
        return x is None and y is None
    x, y = float(x), float(y)
    return abs(x - y) <= rel * max(1.0, abs(y))


def compare(mv_rows: Sequence[Sequence], ref_rows: Sequence[Sequence], n_keys: int, names: Iterable[str],
            subset: bool = False, rel: float = 1e-6) -> tuple[bool, list[str], int]:
    """(ok, problems, values compared). Rows are key columns then values. With ``subset`` only the reference's keys
    must be in the metric view (and a value the reference leaves NULL is not compared); otherwise both sides must have
    the same keys."""
    names = list(names)
    mv = {tuple(r[:n_keys]): r[n_keys:] for r in mv_rows}
    ref = {tuple(r[:n_keys]): r[n_keys:] for r in ref_rows}
    problems, n = [], 0
    missing = [k for k in ref if k not in mv]
    if missing:
        problems.append(f"{len(missing)} reference keys missing from the metric view, e.g. {missing[0]}")
    if not subset:
        extra = [k for k in mv if k not in ref]
        if extra:
            problems.append(f"{len(extra)} metric-view keys not in the reference, e.g. {extra[0]}")
    for k, rv in ref.items():
        if k not in mv:
            continue
        for name, x, y in zip(names, mv[k], rv):
            if subset and y is None:
                continue
            n += 1
            if not _same(x, y, rel):
                problems.append(f"{k} {name}: metric view {x} vs reference {y}")
    return (not problems and n > 0), problems, n


def parity_skippable(p: Parity, ref_rows: Sequence[Sequence]) -> bool:
    """A subset check (the reference keeps only feature levels with enough creatives, e.g. feature_lift) has nothing
    to compare when its reference is empty: a small library, such as a handful of your own creatives, can have no
    level with enough support. That is reported as skipped, not as a failure. A full (non-subset) check with an empty
    reference still fails."""
    return bool(p.subset) and len(ref_rows) == 0


__all__ = ["Definition", "MV_DIR", "Parity", "compare", "definitions", "feature_meta", "parity_checks",
           "parity_skippable"]

"""Reference labels: what the fingerprint is evaluated against and what drives the simulation.

Real creatives have no answer key. Reference labels therefore carry their origin in ``source``:

* ``measured`` — computed with deterministic tools (``measure.py``)
* ``human``    — labelled by people (MLflow labeling session)
* ``dataset``  — annotations shipped with an open dataset

Evaluation only scores features that have a reference label. The synthetic campaign simulation
needs a value for every feature, so the *simulation reference* is assembled per creative × feature by
precedence ``human > dataset > measured > model`` (a reference model run fills the remaining gaps).
The chosen origin is kept in ``reference_source``; ``source`` is set to ``"reference"`` so downstream
modules see a single, consistent source.
"""

from __future__ import annotations

from typing import Iterable, Optional

import pandas as pd

from . import taxonomy as tx

PRECEDENCE: tuple[str, ...] = ("human", "dataset", "measured", "model")
KEY = ["creative_id", "feature_name"]


def reference_labels(*frames: Optional[pd.DataFrame]) -> pd.DataFrame:
    """Stack measured / human / dataset label frames into one table (evaluation reference).

    When the same creative × feature has several reference sources, the highest-precedence one wins.
    """
    parts = [f for f in frames if f is not None and len(f)]
    if not parts:
        return pd.DataFrame(columns=list(tx.FINGERPRINT_COLUMNS))
    df = pd.concat(parts, ignore_index=True)
    unknown = set(df["source"]) - set(PRECEDENCE)
    if unknown:
        raise ValueError(f"unexpected reference sources: {sorted(unknown)}")
    return _pick(df).reindex(columns=list(tx.FINGERPRINT_COLUMNS))


def simulation_reference(model_fingerprint: pd.DataFrame, labels: Optional[pd.DataFrame] = None) -> pd.DataFrame:
    """One row per creative × feature for every creative in the model fingerprint.

    ``labels`` are reference labels (any of human / dataset / measured). Where a label is missing, the
    reference model run's value is used. Returns ``FINGERPRINT_COLUMNS`` plus ``reference_source``.
    """
    fp = model_fingerprint.copy()
    fp["source"] = "model"
    parts = [fp] + ([labels] if labels is not None and len(labels) else [])
    df = _pick(pd.concat(parts, ignore_index=True))
    df["reference_source"] = df["source"]
    df["source"] = "reference"
    return df.reindex(columns=list(tx.FINGERPRINT_COLUMNS) + ["reference_source"]).reset_index(drop=True)


def coverage(labels: pd.DataFrame, creatives: Iterable[str]) -> pd.DataFrame:
    """Per feature: how many creatives have a reference label, from which source, or none yet."""
    creatives = list(creatives)
    rows = []
    for f in tx.FEATURES:
        sub = labels[labels["feature_name"] == f.name] if len(labels) else labels
        by_source = sub.groupby("source")["creative_id"].nunique().to_dict() if len(sub) else {}
        rows.append({
            "feature_name": f.name, "feature_label": f.label, "feature_category": f.category,
            "n_creatives": len(creatives),
            "n_measured": by_source.get("measured", 0),
            "n_human": by_source.get("human", 0),
            "n_dataset": by_source.get("dataset", 0),
            "status": "evaluated" if by_source else "not_yet_evaluated",
        })
    return pd.DataFrame(rows)


def _pick(df: pd.DataFrame) -> pd.DataFrame:
    rank = {s: i for i, s in enumerate(PRECEDENCE)}
    df = df.assign(_rank=df["source"].map(rank))
    df = df.sort_values(KEY + ["_rank"], kind="stable").drop_duplicates(KEY, keep="first")
    return df.drop(columns="_rank")

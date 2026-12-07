"""Static checks on the Databricks notebooks (src/notebooks/*.py) that catch run-time-only failures offline.

The notebooks run top to bottom on serverless; a name used above its import only fails there (it did once:
03_evaluate used pyspark's F before importing it). Also guards the small-library paths found in a live run of a
library of only your own creatives."""

from __future__ import annotations

import glob
import os
import re
import sys

import pytest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
NOTEBOOKS = sorted(glob.glob(os.path.join(ROOT, "src", "notebooks", "*.py")))

# alias -> the import line that defines it
ALIASES = {
    "F": r"from pyspark\.sql import functions as F",
    "pd": r"import pandas as pd",
    "np": r"import numpy as np",
    "json": r"^\s*import json\b",
    "os": r"^\s*import os\b",
    "sys": r"^\s*import sys\b",
    "mlflow": r"^\s*import mlflow\b",
    "time": r"^\s*import time\b",
}


@pytest.mark.parametrize("path", NOTEBOOKS, ids=[os.path.basename(p) for p in NOTEBOOKS])
def test_no_alias_used_before_its_import(path):
    lines = open(path, encoding="utf-8").read().split("\n")
    for alias, imp in ALIASES.items():
        first_import = next((i for i, ln in enumerate(lines) if re.search(imp, ln)), None)
        first_use = next((i for i, ln in enumerate(lines)
                          if re.search(rf"(?<![\w.]){alias}\.", ln) and not ln.lstrip().startswith("#")
                          and not re.search(imp, ln)), None)
        if first_use is None:
            continue
        assert first_import is not None and first_import < first_use, (
            f"{os.path.basename(path)}:{first_use + 1}: {alias} is used before it is imported")


def test_insights_writes_typed_empty_tables():
    """With a small library a lift table can be empty; notebook 05 must write it with a typed schema (Spark cannot
    infer one from zero rows), not crash."""
    src = open(os.path.join(ROOT, "src", "notebooks", "05_insights.py"), encoding="utf-8").read()
    assert "def _ddl(" in src and "createDataFrame([], schema=_ddl(" in src


def test_insights_empty_frames_keep_their_dtypes():
    """The typed-empty-table fix relies on the insights functions returning typed empty frames."""
    sys.path.insert(0, os.path.join(ROOT, "src"))
    from creative_intel import campaign_data as cd, insights as ins

    manifest, gt = cd.example_inputs()
    ids = sorted(manifest["creative_id"])[:5]
    tables = cd.generate(manifest[manifest["creative_id"].isin(ids)], gt[gt["creative_id"].isin(ids)])
    levels = ins.feature_levels(gt[gt["creative_id"].isin(ids)])
    lift = ins.feature_lift(ins.aggregate_performance(tables["campaign_performance"]), levels, "ctr")
    if len(lift):
        pytest.skip("this synthetic library has enough support for a lift; nothing to check")
    assert lift["lift"].dtype.kind == "f" and lift["n_creatives"].dtype.kind in "iu"


def test_dataset_labels_are_limited_to_the_library():
    """A library of your own creatives must not carry the open dataset's labels for sample creatives it lacks."""
    src = open(os.path.join(ROOT, "src", "notebooks", "01_measure_reference.py"), encoding="utf-8").read()
    assert 'dataset["creative_id"].isin(in_library)' in src


def test_subset_parity_with_an_empty_reference_is_skipped_not_failed():
    """A library of a handful of your own creatives leaves feature_lift / audience_feature_affinity empty; their
    parity checks are subset checks and must be skipped, while a full check with an empty reference still fails."""
    sys.path.insert(0, os.path.join(ROOT, "src"))
    from creative_intel import metric_views as mvs

    subset = mvs.Parity("v", "what", "SELECT 1", "SELECT 1", 2, ("x",), subset=True)
    full = mvs.Parity("v", "what", "SELECT 1", "SELECT 1", 2, ("x",), subset=False)
    assert mvs.parity_skippable(subset, []) is True
    assert mvs.parity_skippable(subset, [("a", "b", 1.0)]) is False
    assert mvs.parity_skippable(full, []) is False
    ok, problems, n = mvs.compare([], [], 2, ("x",), subset=False)
    assert not ok and n == 0  # an empty full comparison still fails


def test_segment_recommendations_table_is_always_written():
    """segments_for_creative (a Genie function) reads creative_segment_recommendations, so notebook 05 must write
    it even when a small library yields no recommendation (it once skipped the table, and setup failed at Genie)."""
    src = open(os.path.join(ROOT, "src", "notebooks", "05_insights.py"), encoding="utf-8").read()
    assert 'out["creative_segment_recommendations"].append(rec.assign(**tag))' in src
    assert "if len(rec):" not in src


def test_missing_prewarm_creative_is_logged_without_a_traceback():
    """A library of your own files has no CR-0011 / CR-0052 (the default prewarm ids): the app must skip them with a
    one-line note, not log a traceback at every start."""
    src = open(os.path.join(ROOT, "src", "webapp", "service.py"), encoding="utf-8").read()
    i_nil, i_exc = src.index("except NotInLibrary"), src.index('log.exception("library stages for %s failed"')
    assert i_nil < i_exc and "raise NotInLibrary(" in src

"""The metric-view layer: definitions in dependency order, placeholders filled, parity comparison logic."""

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from creative_intel import metric_views as mvs  # noqa: E402
from creative_intel import table_docs  # noqa: E402
from creative_intel import taxonomy as tx  # noqa: E402


def test_definitions_fill_placeholders_and_create_base_views_first():
    defs = mvs.definitions("cat", "sch")
    names = [d.name for d in defs]
    assert {"campaign_kpis", "creative_performance_base", "feature_performance_base", "feature_performance_metrics",
            "creative_performance_metrics", "fingerprint_quality_base", "fingerprint_quality_metrics",
            "creative_library_metrics"} <= set(names)
    kinds = [d.kind for d in defs]
    assert kinds == sorted(kinds, key=lambda k: k != "base view")  # every base view before every metric view
    assert names.index("creative_performance_base") < names.index("feature_performance_base")  # it reads it
    for d in defs:
        assert "{catalog}" not in d.sql and "{schema}" not in d.sql and "{feature_meta}" not in d.sql, d.file
        assert re.search(rf"CREATE OR REPLACE VIEW cat\.sch\.{d.name}\s", d.sql), d.file
        if d.kind == "metric view":
            assert "WITH METRICS" in d.sql and "comment:" in d.sql
    lib = next(d for d in defs if d.name == "creative_library_metrics")
    assert lib.requires == ("creative_catalog",)


def test_feature_meta_comes_from_the_taxonomy():
    meta = mvs.feature_meta()
    assert meta.count("(") >= len(tx.FEATURES)
    for f in tx.FEATURES:
        assert f"'{f.name}'" in meta
    assert "CAST(0.2 AS DOUBLE)" in meta and "CAST(NULL AS DOUBLE)" in meta  # score tolerance; none for categories


def test_every_metric_view_measure_and_dimension_is_documented():
    for d in mvs.definitions("c", "s"):
        if d.kind != "metric view":
            continue
        yaml = d.sql.split("$$")[1]
        blocks = re.split(r"\n  - name: ", yaml)[1:]
        for b in blocks:
            if b.strip().startswith(("dim_", "lv_")):
                continue  # joins
            assert "comment:" in b and "display_name:" in b, (d.name, b.splitlines()[0])


def test_base_views_are_documented_in_table_docs():
    for name in ("creative_performance_base", "feature_performance_base", "fingerprint_quality_base"):
        doc = table_docs.TABLES[name]
        assert doc["comment"] and all(doc["columns"].values())
    stmts, _ = table_docs.statements("c", "s", {"feature_performance_base": ["ctr_exp_seg", "feature_label"]})
    assert stmts[1].startswith("COMMENT ON COLUMN `c`.`s`.`feature_performance_base`.`ctr_exp_seg` IS")


def test_compare_checks_keys_and_values():
    ok, problems, n = mvs.compare([("a", 1.0, 2.0), ("b", 3.0, None)], [("a", 1.0, 2.0), ("b", 3.0, None)], 1, ["x", "y"])
    assert ok and not problems and n == 4
    ok, problems, _ = mvs.compare([("a", 1.0)], [("a", 1.1)], 1, ["x"])
    assert not ok and "metric view 1.0 vs reference 1.1" in problems[0]
    ok, _, n = mvs.compare([("a", 1.0), ("b", 2.0)], [("a", 1.0)], 1, ["x"], subset=True)
    assert ok and n == 1  # the reference keeps only some keys (feature_lift's minimum creatives)
    ok, problems, _ = mvs.compare([("a", 1.0)], [("a", 1.0), ("b", 2.0)], 1, ["x"], subset=True)
    assert not ok and "missing from the metric view" in problems[0]


def test_parity_checks_cover_every_metric_view():
    checked = {p.view for p in mvs.parity_checks("c", "s", "m")}
    views = {d.name for d in mvs.definitions("c", "s") if d.kind == "metric view"}
    assert views - checked <= {"audience_fit_metrics"}  # added once the audience-fit job has run
    assert checked - views <= {"audience_fit_metrics"}


def _split_top(s: str) -> list[str]:
    out, depth, cur = [], 0, ""
    for ch in s:
        depth += (ch == "(") - (ch == ")")
        if ch == "," and depth == 0:
            out.append(cur)
            cur = ""
        else:
            cur += ch
    return out + [cur]


def _select_columns(sql: str, start: int, expand: dict) -> list[str]:
    """Output column names of the SELECT list that starts at ``start`` (up to its top-level FROM)."""
    body = sql[start + len("SELECT"):]
    depth, end = 0, None
    for m in re.finditer(r"\(|\)|\bFROM\b", body):
        tok = m.group(0)
        depth += (tok == "(") - (tok == ")")
        if tok == "FROM" and depth == 0:
            end = m.start()
            break
    cols = []
    for item in _split_top(body[:end]):
        item = re.sub(r"--[^\n]*", "", item).strip()
        if not item:
            continue
        m = re.search(r"\bAS\s+(\w+)\s*$", item, re.I)
        if m:
            cols.append(m.group(1))
        elif item.endswith(".*"):
            cols += expand[item[:-2].split(".")[-1]]
        else:
            cols.append(item.split(".")[-1])
    return cols


def _last_select(sql: str) -> int:
    return [m.start() for m in re.finditer(r"(?m)^SELECT\b", sql)][-1]


def test_every_base_view_column_has_a_table_docs_comment():
    """notebook 09 (the last task of every job) fails on an undocumented column: catch it here first."""
    defs = {d.name: d.sql for d in mvs.definitions("c", "s") if d.kind == "base view"}
    cp = _select_columns(defs["creative_performance_base"], _last_select(defs["creative_performance_base"]), {})
    fp = _select_columns(defs["feature_performance_base"], _last_select(defs["feature_performance_base"]), {"r": cp})
    q = defs["fingerprint_quality_base"]
    j = _select_columns(q, q.index("SELECT", q.index("j AS (")), {})
    fq = _select_columns(q, _last_select(q), {"j": j})
    for name, cols in (("creative_performance_base", cp), ("feature_performance_base", fp), ("fingerprint_quality_base", fq)):
        assert len(cols) > 10, (name, cols)
        documented = table_docs.TABLES[name]["columns"]
        missing = [c for c in cols if not documented.get(c)]
        assert not missing, f"{name}: columns without a comment in table_docs.py: {missing}"
        assert set(documented) == set(cols), f"{name}: table_docs documents columns the view does not have: {set(documented) - set(cols)}"


# --- the category index of creative_performance_base (regression: 2026-12-01, Azure staging) -------------------------
# With the category totals as a GROUP BY joined back to the per-creative rows, identical queries through
# feature_performance_metrics (grouped by audience x feature level) returned different CPA / ROAS lifts from run to
# run: the engine sometimes computed the category totals over only the creatives that carry the level. The view now
# uses window sums partitioned by product_category, which a creative filter cannot move below.

def _base_sql() -> str:
    return (Path(__file__).resolve().parents[1] / "src" / "metric_views" / "creative_performance_base.sql").read_text()


def test_category_totals_are_window_sums_not_an_aggregate_joined_back():
    sql = re.sub(r"--[^\n]*", "", _base_sql())
    assert len(re.findall(r"WINDOW\s+w\s+AS\s+\(PARTITION\s+BY\s+product_category\)", sql)) == 2  # both lenses
    assert not re.search(r"GROUP\s+BY\s+product_category", sql)
    assert not re.search(r"JOIN\s+cats?\s+ON", sql)


def test_category_index_is_over_the_whole_category_not_the_levels_creatives():
    """The defect's effect, offline: six creatives of one category in one cell, two of them carry the level.
    feature_lift (what the metric view must equal) computes the leave-one-out category index over all six, so a
    level's lift must not depend on which other creatives have level rows; the bad plan restricted the category
    totals to the level's creatives, which gives 1.0 here instead of 0.4."""
    import pandas as pd

    from creative_intel import insights

    conv = {"CR-A": 50, "CR-B": 30, "CR-C": 10, "CR-D": 10, "CR-E": 10, "CR-F": 10}
    perf = pd.DataFrame([{"creative_id": c, "channel": "social", "placement": "feed", "product_category": "snacks",
                          "media_type": "video", "segment_id": "SEG-1", "impressions": 100_000, "clicks": 1_000,
                          "video_starts": 0, "video_completes": 0, "conversions": n, "spend": 1_000.0,
                          "revenue": 10.0 * n} for c, n in conv.items()])
    perf = pd.concat([perf, perf.assign(segment_id="SEG-2")], ignore_index=True)  # a second, identical audience

    def level_rows(ids, value, feature="hook_style"):
        return [{"creative_id": c, "feature_name": feature, "feature_value": value, "status": insights.APPLICABLE}
                for c in ids]

    def cpa_lift(levels):
        out = insights.feature_lift(perf, pd.DataFrame(levels), "cpa", by="segment_id", min_creatives=1,
                                    min_impressions=0)
        return float(out.loc[(out["feature_value"] == "product_reveal") & (out["segment_id"] == "SEG-1"), "lift"].iloc[0])

    reveal = level_rows(["CR-A", "CR-B"], "product_reveal")
    others = level_rows(["CR-C", "CR-D", "CR-E", "CR-F"], "none")
    # rate 120 / 6000 = 0.02, expected 20 each; leave-one-out index A = 70/100, B = 90/100 -> expected 14 + 18 = 32
    assert abs(cpa_lift(reveal + others) - 32 / 80) < 1e-9
    # the same when the other creatives carry no hook level at all (only another feature): the index is over the
    # category's delivery, not over the creatives that carry the level
    assert abs(cpa_lift(reveal + level_rows(["CR-C", "CR-D", "CR-E", "CR-F"], "none", "cta_mechanism")) - 32 / 80) < 1e-9
    # what the bad plan computed (category totals over A and B only): rate 0.04, index 0.75 / 1.25 -> 80 / 80
    rate, o, e = 80 / 2000, 80, 80
    assert abs((1000 * rate * (o - 50) / (e - 40) + 1000 * rate * (o - 30) / (e - 40)) / 80 - 1.0) < 1e-9

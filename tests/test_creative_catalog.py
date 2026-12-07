"""creative_catalog: the SQL definition, its column list and its documentation stay in step."""

import re

from creative_intel import catalog, table_docs, taxonomy


def test_sql_names_every_documented_column_once():
    sql = catalog.build_sql("c", "s")
    assert sql.startswith("CREATE OR REPLACE TABLE `c`.`s`.creative_catalog")
    final = sql[sql.rindex("\nSELECT"):]
    for col in catalog.columns():
        assert re.search(rf"\b{col}\b", final), col
    assert set(catalog.columns()) == set(table_docs.TABLES["creative_catalog"]["columns"])
    assert len(catalog.columns()) == len(set(catalog.columns()))


def test_every_taxonomy_feature_has_a_column():
    assert set(catalog.FEATURE_COLUMNS) == {f.name for f in taxonomy.FEATURES}
    cols = set(catalog.columns())
    assert {c for c, _ in catalog.FEATURE_COLUMNS.values()} <= cols
    assert {f"{catalog.FEATURE_COLUMNS[f][0]}_confidence" for f in catalog.CONFIDENCE} <= cols


def test_category_groups_are_disjoint_and_layout_thresholds_ordered():
    seen = [v for vals in catalog.CATEGORY_GROUPS.values() for v in vals]
    assert len(seen) == len(set(seen))
    ts = [t for t, _ in catalog._RATIOS]  # noqa: SLF001
    assert ts == sorted(ts)


def test_keys_cover_every_creative_table_and_skip_missing_ones():
    stmts = catalog.constraint_sql("c", "s")
    assert any("creative_manifest_pk PRIMARY KEY" in s for s in stmts)
    assert sum("FOREIGN KEY" in s for s in stmts) == len(catalog.CHILDREN)
    few = catalog.constraint_sql("c", "s", existing={"creative_manifest", "creative_catalog"})
    assert not any("creative_transcripts" in s for s in few)

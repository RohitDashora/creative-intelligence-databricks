"""Every table the code writes, and every column of the row shapes defined in code, has a comment in table_docs."""

from __future__ import annotations

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from creative_intel import fingerprint, table_docs, taxonomy  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
FP_TABLES = ("creative_fingerprint", "creative_reference_labels", "fingerprint_experiments", "app_fingerprints")


def cols(ddl: str) -> list[str]:
    return [c.strip().split(" ")[0] for c in ddl.split(",")]


def test_every_written_table_is_documented():
    written = set()
    for nb in (ROOT / "src" / "notebooks").glob("*.py"):
        text = nb.read_text()
        written |= set(re.findall(r'(?:saveAsTable\(f["\']|TABLE |table\(f["\']|FROM )\{fq\}\.`?([a-z_]+)', text))
        written |= set(re.findall(r'^append\([^,]+, "([a-z_]+)"', text, re.M))
    written |= {"app_fingerprints", "fingerprint_eval_dataset", "fingerprint_eval", "fingerprint_eval_coverage"}
    written -= {"information_schema"}
    missing = sorted(t for t in written if t not in table_docs.TABLES)
    assert not missing, f"tables written by the code without docs: {missing}"


def test_row_shapes_defined_in_code_are_fully_documented():
    for t in FP_TABLES:
        assert set(cols(taxonomy.FINGERPRINT_DDL)) <= set(table_docs.TABLES[t]["columns"]), t
    for t in ("fingerprint_runs", "fingerprint_experiment_runs"):
        assert set(cols(fingerprint.RUN_DDL)) <= set(table_docs.TABLES[t]["columns"]), t
    assert {"variant", "iteration_id", "run_id"} <= set(table_docs.TABLES["fingerprint_experiments"]["columns"])
    assert {"run_id", "uploaded_by"} <= set(table_docs.TABLES["app_fingerprints"]["columns"])
    results = ("iteration_id variant baseline_variant model prompt_hash reference_source scope feature metric value n "
               "delta_vs_baseline mlflow_run_id evaluated_at prompt_uri").split()
    assert set(results) <= set(table_docs.TABLES["prompt_iteration_results"]["columns"])


def test_comments_are_non_empty_within_limits_and_simulated_tables_say_so():
    simulated = ("campaigns", "campaign_performance", "audience_segments", "synthetic_truth_effects", "campaign_story",
                 "campaign_story_patterns", "feature_lift", "audience_feature_affinity", "feature_importance",
                 "creative_segment_recommendations")
    for t, d in table_docs.TABLES.items():
        assert 80 <= len(d["comment"]) <= table_docs.MAX_TABLE, t
        for c, text in d["columns"].items():
            assert text and len(text) <= table_docs.MAX_COLUMN, (t, c)
    for t in simulated:
        assert table_docs.TABLES[t]["comment"].startswith(table_docs.SIM), t


def test_statements_escape_and_report_undocumented():
    stmts, und = table_docs.statements("cat", "sch", {"creative_transcripts": ["creative_id", "text", "brand_new"],
                                                       "mystery": ["a"]})
    assert stmts[0].startswith("COMMENT ON TABLE `cat`.`sch`.`creative_transcripts` IS '")
    assert any(s.startswith("COMMENT ON COLUMN `cat`.`sch`.`creative_transcripts`.`text` IS") for s in stmts) and not any("brand_new" in s for s in stmts)
    assert und == {"creative_transcripts": ["brand_new"], "mystery": ["a"]}
    quoted = [s for s in stmts if "speech" in s.lower()][0]
    assert "\\'" not in quoted or quoted.count("'") % 2 == 0
    s, _ = table_docs.statements("c", "s", {"creative_fingerprint": ["raw_value"]})
    assert "\\\"energy\\\"" not in s[1] and "{\"energy\"" in s[1]  # double quotes kept, single quotes escaped

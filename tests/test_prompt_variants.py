"""Tests for creative_intel.prompt_variants and the variant threading in fingerprint. No network."""

from __future__ import annotations

import difflib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from creative_intel import evaluate  # noqa: E402
from creative_intel import fingerprint as fp  # noqa: E402
from creative_intel import prompt_variants as pv  # noqa: E402
from creative_intel import taxonomy as tx  # noqa: E402

NOW = datetime(2026, 11, 16, 12, 0, tzinfo=timezone.utc)
CASES = [("image", None, None), ("video", None, None), ("video", 50.2, None),
         ("video", 16.0, fp.frame_times(16.0, 8))]


def call(v, media_type, duration_s, times):
    return v.prompt(media_type, duration_s, times)


def default(media_type, duration_s, times):
    return fp.build_prompt(media_type, duration_s, times) if times else fp.build_prompt(media_type, duration_s)


# ---------------------------------------------------------------------------------------------
# Prompts: fp-v1 is production, variants differ only where intended
# ---------------------------------------------------------------------------------------------
@pytest.mark.parametrize("media_type,duration_s,times", CASES)
def test_fp_v1_is_byte_identical_to_the_default_prompt(media_type, duration_s, times):
    base = pv.get(pv.BASELINE)
    assert pv.BASELINE == tx.PROMPT_VERSION == "fp-v1"
    assert call(base, media_type, duration_s, times) == default(media_type, duration_s, times)
    kw = base.extract_kwargs()
    assert kw == {"rubric_overrides": None, "exemplars": None, "prompt_version": "fp-v1"}
    assert fp.build_prompt(media_type, duration_s, times, rubric_overrides={}, exemplars="  ") == \
        default(media_type, duration_s, times)


def _added_lines(old: str, new: str) -> tuple[list[str], list[str]]:
    diff = list(difflib.ndiff(old.splitlines(), new.splitlines()))
    return [d[2:] for d in diff if d.startswith("+ ")], [d[2:] for d in diff if d.startswith("- ")]


@pytest.mark.parametrize("name", [n for n in pv.names() if n != pv.BASELINE])
@pytest.mark.parametrize("media_type,duration_s,times", CASES)
def test_variants_only_add_their_clarifications(name, media_type, duration_s, times):
    v = pv.get(name)
    parent = pv.get(v.parent)
    base = default(media_type, duration_s, times)
    prompt = call(v, media_type, duration_s, times)
    added, removed = _added_lines(base, prompt)
    assert removed == []  # nothing of the production prompt is lost or reworded
    requested = {f.name for f in fp.requested_features(media_type, frames_mode=times is not None)}
    expected = [f"Clarification: {v.rubric_overrides[f.name]}" for f in tx.FEATURES
                if f.name in v.rubric_overrides and f.name in requested]
    clarifications = [line for line in added if line.startswith("Clarification: ")]
    assert clarifications == expected
    others = [line for line in added if not line.startswith("Clarification: ")]
    if v.exemplars:
        assert others[0] == "## Worked examples" and v.exemplar_text.splitlines() == others[1:-1]
        assert prompt.index("## Worked examples") < prompt.index("## Output")
    else:
        assert others == []
    # each clarification sits inside its own feature block, right under the rubric
    for name_ in v.rubric_overrides:
        if name_ in requested:
            block = prompt.split(f"### {name_} ")[1].split("\n### ")[0].splitlines()
            rubric_at = next(i for i, line in enumerate(block) if line.startswith("Rubric: "))
            assert block[rubric_at + 1] == f"Clarification: {v.rubric_overrides[name_]}"
    if v.parent != pv.BASELINE:  # a child differs from its parent only by its own additions
        _, removed_vs_parent = _added_lines(call(parent, media_type, duration_s, times), prompt)
        reworded = {f"Clarification: {parent.rubric_overrides[k]}" for k in parent.rubric_overrides
                    if v.rubric_overrides.get(k) != parent.rubric_overrides[k]}
        assert set(removed_vs_parent) <= reworded


def test_image_prompt_skips_video_only_overrides_and_frames_skip_audio():
    v = pv.get("fp-v2")
    assert "voiceover_music. Choose voiceover_only" not in v.prompt("image")
    assert "voiceover_music. Choose voiceover_only" in v.prompt("video", 30.0)
    assert "voiceover_music. Choose voiceover_only" not in v.prompt("video", 16.0, fp.frame_times(16.0, 8))
    assert v.rubric_overrides["hook_style"] in v.prompt("image")


def test_overrides_are_short_auditable_and_on_taxonomy_features():
    for v in pv.VARIANTS.values():
        assert set(v.rubric_overrides) <= set(tx.FEATURE_NAMES)
        for name, rule in v.rubric_overrides.items():
            assert len(rule.split()) <= 100, (v.name, name)
            assert name in v.targets, f"{v.name}.{name}: every override says which disagreement it targets"
            assert "\n" not in rule
        if v.name != pv.BASELINE:
            assert v.derived_from and v.parent in pv.VARIANTS
    assert pv.get("fp-v2").rubric_overrides.keys() == {"audio_architecture", "core_message_appeal",
                                                       "hook_style", "direct_camera_engagement"}


def test_invalid_variants_are_rejected():
    with pytest.raises(ValueError, match="unknown features"):
        pv.PromptVariant(name="x", summary="", rubric_overrides={"hook_styles": "typo"})
    with pytest.raises(ValueError, match="not allowed"):
        pv.PromptVariant(name="x", summary="", exemplars=(pv.Exemplar("d", (("hook_style", "explosion"),), "w"),))
    with pytest.raises(ValueError, match="production prompt"):
        pv.PromptVariant(name=pv.BASELINE, summary="", rubric_overrides={"hook_style": "x"})
    with pytest.raises(ValueError, match="unknown features"):
        fp.build_prompt("image", rubric_overrides={"nope": "x"})
    with pytest.raises(KeyError, match="available"):
        pv.get("fp-v9")


def test_parse_variants_hash_describe_and_diff():
    assert [v.name for v in pv.parse_variants(" fp-v1, fp-v2 ,fp-v1,")] == ["fp-v1", "fp-v2"]
    with pytest.raises(ValueError):
        pv.parse_variants(" , ")
    hashes = {v.prompt_hash() for v in pv.VARIANTS.values()}
    assert len(hashes) == len(pv.VARIANTS) and all(len(h) == 12 for h in hashes)
    assert pv.get("fp-v2").prompt_hash() == pv.get("fp-v2").prompt_hash()
    text = pv.describe("fp-v2")
    assert "fp-v2" in text and "CR-0012" in text and "in-sample" in text
    for rule in pv.get("fp-v2").rubric_overrides.values():
        assert rule in text
    assert "identical to the production prompt" in pv.describe("fp-v1")
    diff = pv.prompt_diff("fp-v2", "video")
    plus = [line for line in diff.splitlines() if line.startswith("+") and not line.startswith("+++")]
    assert len(plus) == 4 and all(line.startswith("+Clarification: ") for line in plus)
    assert not [line for line in diff.splitlines() if line.startswith("-") and not line.startswith("---")]


# ---------------------------------------------------------------------------------------------
# Threading through extraction: the prompt sent and the rows' prompt_version
# ---------------------------------------------------------------------------------------------
def good_answer(media_type: str) -> dict:
    def val(f):
        return {"category": f.values[0] if f.values else None, "boolean": True, "score": 0.5, "percent": 40,
                "seconds": 2.5, "wpm": 150, "bpm_energy": {"energy": 0.7, "bpm": 120}}[f.output_type]
    return {f.name: {"applicable": True, "value": val(f), "confidence": 0.9, "evidence": "at 1s"}
            for f in tx.features_for(media_type)}


class FakeClient:
    def __init__(self):
        self.calls = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        self.calls.append(kwargs)
        types = [p["type"] for p in kwargs["messages"][0]["content"]]
        media = "video" if "video_url" in types else "image"
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(good_answer(media))),
                                                        finish_reason="stop")])


def png_bytes() -> bytes:
    import io

    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (32, 32), "red").save(buf, format="PNG")
    return buf.getvalue()


CREATIVES = [{"creative_id": "CR-0001", "media_type": "image", "mime_type": "image/png", "duration_s": None},
             {"creative_id": "CR-0002", "media_type": "video", "mime_type": "video/mp4", "duration_s": 15.0}]


def load(c):
    return png_bytes() if c["media_type"] == "image" else b"fake-mp4"


def sent_prompt(call_kwargs) -> str:
    return call_kwargs["messages"][0]["content"][-1]["text"]


def test_rows_carry_the_variants_prompt_version_and_prompt_is_sent():
    for name in pv.names():
        v = pv.get(name)
        client = FakeClient()
        rows, runs = fp.extract_batch(client, "m", CREATIVES, load, max_workers=2, extracted_at=NOW,
                                      **v.extract_kwargs())
        assert all(r["status"] == "ok" for r in runs) and len(rows) == 36
        assert {r["prompt_version"] for r in rows} == {name}
        by_media = {("video" if "video_url" in json.dumps(c["messages"]) else "image"): sent_prompt(c)
                    for c in client.calls}
        assert by_media["image"] == v.prompt("image")
        assert by_media["video"] == v.prompt("video", 15.0)
    # default call: production prompt and version, unchanged
    client = FakeClient()
    rows, _ = fp.extract_one(client, "m", CREATIVES[0], png_bytes())
    assert {r["prompt_version"] for r in rows} == {tx.PROMPT_VERSION}
    assert sent_prompt(client.calls[0]) == fp.build_prompt("image")
    assert {r["prompt_version"] for r in fp.to_rows("C", "image", {}, "m", NOW, prompt_version="fp-v2")} == {"fp-v2"}


def test_changed_prompt_without_its_own_version_is_refused():
    overrides = dict(pv.get("fp-v2").rubric_overrides)
    with pytest.raises(ValueError, match="prompt_version"):
        fp.extract_batch(FakeClient(), "m", CREATIVES, load, rubric_overrides=overrides)
    with pytest.raises(ValueError, match="prompt_version"):
        fp.extract_batch(FakeClient(), "m", CREATIVES, load, exemplars="Example 1", prompt_version="fp-v1")
    client = FakeClient()
    rows, run = fp.extract_one(client, "m", CREATIVES[0], png_bytes(), rubric_overrides=overrides)
    assert rows == [] and run["status"] == "failed" and "prompt_version" in run["error"] and client.calls == []


def test_build_messages_accepts_variant_kwargs():
    kw = {k: v for k, v in pv.get("fp-v2-fewshot").extract_kwargs().items() if k != "prompt_version"}
    parts = fp.build_messages("image", png_bytes(), "image/png", **kw)[0]["content"]
    assert parts[-1]["text"] == pv.get("fp-v2-fewshot").prompt("image")


# ---------------------------------------------------------------------------------------------
# Scoring: hits, metrics, deltas, flips, verdict
# ---------------------------------------------------------------------------------------------
def ref(cid, feature, value, media="image", source="human", applicability="applicable", numeric=None):
    return {"creative_id": cid, "media_type": media, "feature_name": feature, "applicability": applicability,
            "raw_value": value, "numeric_value": numeric, "source": source}


def pred(cid, feature, value, applicability="applicable", numeric=None, variant="fp-v1"):
    return {"creative_id": cid, "feature_name": feature, "applicability": applicability, "raw_value": value,
            "numeric_value": numeric, "confidence": 0.9, "model": "m", "evidence": f"{variant} says {value}",
            "prompt_version": variant}


HUMAN = pd.DataFrame([
    ref("A", "hook_style", "product_reveal", "video"),
    ref("A", "audio_architecture", "voiceover_only", "video"),
    ref("A", "core_message_appeal", "emotional", "video"),
    ref("B", "core_message_appeal", "functional_benefit"),
    ref("B", "direct_camera_engagement", "true"),
    ref("C", "talent_presence", "single_person"),
])
MEASURED = pd.DataFrame([
    ref("A", "dominant_color_tone", "warm", "video", "measured"),
    ref("B", "dominant_color_tone", "neutral", source="measured"),
    ref("A", "speech_rate", "140", "video", "measured", numeric=140.0),
])


def model_frame(variant, overrides=None):
    base = {("A", "hook_style"): "action_motion", ("A", "audio_architecture"): "voiceover_music",
            ("A", "core_message_appeal"): "functional_benefit", ("B", "core_message_appeal"): "functional_benefit",
            ("B", "direct_camera_engagement"): None, ("C", "talent_presence"): "single_person",
            ("A", "dominant_color_tone"): "warm", ("B", "dominant_color_tone"): "neutral",
            ("A", "speech_rate"): "150"}
    base.update(overrides or {})
    rows = []
    for (cid, feature), value in base.items():
        if value is None:
            rows.append(pred(cid, feature, None, applicability="not_applicable", variant=variant))
        elif feature == "speech_rate":
            rows.append(pred(cid, feature, value, numeric=float(value), variant=variant))
        else:
            rows.append(pred(cid, feature, value, variant=variant))
    return pd.DataFrame(rows)


def hits_for(model_rows, refs=None):
    refs = pd.concat([HUMAN, MEASURED], ignore_index=True) if refs is None else refs
    return pv.attach_evidence(pv.label_hits(evaluate.compare(refs, model_rows)), model_rows)


def test_label_hits_semantics():
    h = hits_for(model_frame("fp-v1")).set_index(["creative_id", "feature_name"])
    assert not h.loc[("A", "hook_style"), "hit"]
    assert not h.loc[("B", "direct_camera_engagement"), "hit"]  # applicable vs not_applicable is a miss
    assert h.loc[("B", "direct_camera_engagement"), "pred"] == "not_applicable"
    assert h.loc[("C", "talent_presence"), "hit"] and h.loc[("B", "core_message_appeal"), "hit"]
    assert h.loc[("A", "speech_rate"), "hit"]  # 150 vs 140 within the 25 wpm tolerance
    assert h.loc[("A", "hook_style"), "evidence_pred"] == "fp-v1 says action_motion"
    missing = hits_for(model_frame("fp-v1").iloc[1:]).set_index(["creative_id", "feature_name"])
    assert not missing.loc[("A", "hook_style"), "hit"] and missing.loc[("A", "hook_style"), "pred"] == "missing"


def test_variant_metrics_deltas_flips_and_verdict():
    v1 = hits_for(model_frame("fp-v1"))
    v2 = hits_for(model_frame("fp-v2", {("A", "hook_style"): "product_reveal",
                                        ("A", "core_message_appeal"): "emotional",
                                        ("B", "core_message_appeal"): "emotional",      # regression
                                        ("B", "dominant_color_tone"): "warm"}))          # measured regression
    held_out = ["B", "C"]
    results = pd.concat([pv.variant_metrics(v1, "fp-v1"), pv.variant_metrics(v1, "fp-v1", "held_out", held_out),
                         pv.variant_metrics(v2, "fp-v2"), pv.variant_metrics(v2, "fp-v2", "held_out", held_out)],
                        ignore_index=True)
    results = pv.with_deltas(results, "fp-v1")
    assert list(results.columns[:7]) == list(pv.RESULT_COLUMNS)

    def val(variant, col="value", scope="all", source="human", feature=pv.ALL, metric="agreement"):
        r = results[(results.variant == variant) & (results.scope == scope) & (results.reference_source == source)
                    & (results.feature == feature) & (results.metric == metric)]
        assert len(r) == 1, (variant, scope, source, feature, metric)
        return r.iloc[0][col]

    assert val("fp-v1") == pytest.approx(2 / 6) and val("fp-v1", "n") == 6
    assert val("fp-v2") == pytest.approx(3 / 6)
    assert val("fp-v2", "delta_vs_baseline") == pytest.approx(1 / 6)
    assert val("fp-v1", "delta_vs_baseline") == 0
    assert val("fp-v1", metric="accuracy") == pytest.approx(2 / 5)  # B camera engagement not scored for accuracy
    assert val("fp-v1", metric="applicability_agreement") == pytest.approx(5 / 6)
    assert val("fp-v2", scope="held_out") == pytest.approx(1 / 3) and val("fp-v1", scope="held_out") == pytest.approx(2 / 3)
    assert val("fp-v2", feature="hook_style", metric="accuracy") == 1.0
    assert val("fp-v2", source="measured", feature="dominant_color_tone", col="delta_vs_baseline") == pytest.approx(-0.5)
    assert val("fp-v1", source="measured", feature="speech_rate", metric="mae") == pytest.approx(10.0)
    assert results[(results.feature == pv.ALL) & (results.metric == "mae")].empty

    f = pv.flips(v1, v2)
    by = f.set_index(["creative_id", "feature_name"])["change"]
    assert by[("A", "hook_style")] == "fixed" and by[("A", "core_message_appeal")] == "fixed"
    assert by[("B", "core_message_appeal")] == "broken" and by[("A", "audio_architecture")] == "still_wrong"
    assert by[("C", "talent_presence")] == "still_right" and by[("B", "dominant_color_tone")] == "broken"
    assert f.set_index(["creative_id", "feature_name"])["pred_changed"].sum() == 4
    assert pv.flips(v1, v1)["pred_changed"].sum() == 0

    text = pv.verdict(results, f, baseline="fp-v1", candidate="fp-v2", n_creatives=3, n_held_out=2)
    assert "fp-v2 vs fp-v1 on 3 human-labelled creatives (6 labels)" in text
    assert "33.3% -> 50.0% (+16.7 pts)" in text
    assert "held-out (2 creatives" in text and "-33.3 pts" in text
    assert "fixed (2)" in text and "regressions (1): B core_message_appeal (functional_benefit -> emotional" in text
    assert "measured:" in text and "dominant_color_tone -50.0 pts" in text and "fixed 0, broken 1" in text
    assert "one label is 16.7 pts" in text and "anecdotal" in text
    no_held = pv.verdict(results[results.scope == "all"], f, baseline="fp-v1", candidate="fp-v2", n_creatives=3)
    assert "in-sample" in no_held
    assert "no human labels" in pv.verdict(results, f, baseline="fp-v1", candidate="fp-v3", n_creatives=3)


def _creatives():
    return [{"creative_id": "A", "media_type": "video", "title": "Toy ad"},
            {"creative_id": "B", "media_type": "image", "title": "Car ad"},
            {"creative_id": "C", "media_type": "image", "title": ""}]


def test_eval_records_shape_no_media_and_held_out_tags():
    refs = pd.concat([HUMAN, MEASURED], ignore_index=True)
    recs = pv.eval_records(refs, _creatives() + [{"creative_id": "Z", "media_type": "image"}], held_out_ids=["C"])
    assert [r["inputs"]["creative_id"] for r in recs] == ["A", "B", "C"]
    a = recs[0]
    assert a["inputs"] == {"creative_id": "A", "media_type": "video", "title": "Toy ad"}
    assert a["expectations"]["human.hook_style"] == "product_reveal"
    assert all(isinstance(v, str) for r in recs for v in r["expectations"].values())  # UC datasets keep no nesting
    ref_rows = json.loads(a["expectations"][pv.REFERENCE_ROWS])
    assert {"source": "measured", "feature_name": "speech_rate", "applicability": "applicable", "raw_value": "140",
            "numeric_value": 140.0} in ref_rows
    assert a["tags"] == {"held_out": "false", "sources": "human,measured"} and recs[2]["tags"]["held_out"] == "true"
    json.dumps(recs)  # serialisable: no media, no NaN


def test_scorer_feedback_matches_the_pandas_tables():
    """The MLflow scorer (one record at a time) and label_hits on the whole frame give the same answer per label."""
    refs = pd.concat([HUMAN, MEASURED], ignore_index=True)
    model_rows = model_frame("fp-v2", {("A", "hook_style"): "product_reveal"})
    whole = hits_for(model_rows, refs).set_index(["reference_source", "creative_id", "feature_name"])["hit"]
    outs = pv.table_outputs(model_rows)
    per_label = {}
    for rec in pv.eval_records(refs, _creatives()):
        cid = rec["inputs"]["creative_id"]
        for item in pv.feedback_items(rec["inputs"], outs.get(cid), rec["expectations"]):
            src, feature = item["name"].split(".", 1)
            per_label[(src, cid, feature)] = item["value"]
            assert "model:" in item["rationale"] and f"{src}:" in item["rationale"]
    assert per_label == {k: bool(v) for k, v in whole.items()}
    assert per_label[("human", "A", "hook_style")] is True and per_label[("human", "A", "audio_architecture")] is False
    assert per_label[("measured", "A", "speech_rate")] is True  # 150 vs 140 within tolerance, numbers survive JSON


def test_failed_call_is_a_miss_with_the_error_in_the_rationale():
    rec = pv.eval_records(HUMAN, _creatives())[0]
    out = pv.predict_outputs([], {"status": "failed", "error": "RateLimitError: 429"})
    items = pv.feedback_items(rec["inputs"], out, rec["expectations"])
    assert items and not any(i["value"] for i in items)
    assert all("RateLimitError" in i["rationale"] for i in items)
    assert pv.feedback_items(rec["inputs"], None, rec["expectations"])  # no outputs at all: still scored, as misses


def test_predict_outputs_is_json_safe():
    import numpy as np

    rows = [{"feature_name": "speech_rate", "applicability": "applicable", "raw_value": "150",
             "numeric_value": np.float64(150.0), "confidence": float("nan"), "evidence": "x", "extracted_at": NOW},
            {"feature_name": "hook_style", "applicability": "not_applicable", "raw_value": None, "numeric_value": None,
             "confidence": None, "evidence": None}]
    out = pv.predict_outputs(rows, {"status": "ok", "latency_s": np.float64(1.5), "prompt_hash": "abc", "secret": 1})
    json.dumps(out)
    assert out["labels"] == {"speech_rate": "150", "hook_style": "not_applicable"}
    assert out["rows"][0]["numeric_value"] == 150.0 and out["rows"][0]["confidence"] is None
    assert "extracted_at" not in out["rows"][0] and "secret" not in out["run"] and out["run"]["latency_s"] == 1.5


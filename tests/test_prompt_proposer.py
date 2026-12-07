"""Tests for creative_intel.prompt_proposer (notebook 08's "propose a version" step). No network."""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from creative_intel import evaluate  # noqa: E402
from creative_intel import prompt_proposer as pp  # noqa: E402
from creative_intel import prompt_registry as pr  # noqa: E402
from creative_intel import prompt_variants as pv  # noqa: E402

NAME = "cat.sch.fingerprint_prompt"


def test_split_is_deterministic_balanced_and_disjoint():
    ids = [f"CR-{i:04d}" for i in range(1, 11)]
    train, held = pp.split(ids, 0.4)
    assert (train, held) == pp.split(list(reversed(ids)), 0.4)
    assert len(held) == 4 and not set(train) & set(held) and sorted(train + held) == ids
    assert pp.split(["A", "B"], 0.4)[1] and pp.split(["A", "B"], 0.4)[0]     # at least one on each side
    assert pp.split(["A"], 0.4) == (["A"], []) and pp.split(ids, 0) == (ids, [])
    # adding creatives never moves an existing one across the split when the share keeps its rank cut
    assert set(pp.split(ids + ["CR-0099"], 0.4)[1]) & set(held)


def _hits():
    truth = pd.DataFrame([
        {"creative_id": "A", "media_type": "video", "feature_name": "hook_style", "applicability": "applicable",
         "raw_value": "product_reveal", "numeric_value": None, "source": "human"},
        {"creative_id": "B", "media_type": "video", "feature_name": "hook_style", "applicability": "applicable",
         "raw_value": "product_reveal", "numeric_value": None, "source": "human"},
        {"creative_id": "A", "media_type": "video", "feature_name": "cta_mechanism", "applicability": "applicable",
         "raw_value": "verbal", "numeric_value": None, "source": "human"},
    ])
    model = pd.DataFrame([
        {"creative_id": c, "feature_name": f, "applicability": "applicable", "raw_value": v, "numeric_value": None,
         "confidence": 0.9, "model": "m", "evidence": f"model saw {v}"}
        for c, f, v in [("A", "hook_style", "action_motion"), ("B", "hook_style", "action_motion"),
                        ("A", "cta_mechanism", "verbal")]])
    return pv.attach_evidence(pv.label_hits(evaluate.compare(truth, model)), model)


def test_disagreements_only_human_misses_on_train_creatives():
    cases = pp.disagreements(_hits(), ["A"], {("A", "hook_style"): "the car is the product"})
    assert list(cases) == ["hook_style"] and len(cases["hook_style"]) == 1
    c = cases["hook_style"][0]
    assert (c["people_said"], c["model_said"], c["labeler_note"]) == ("product_reveal", "action_motion",
                                                                     "the car is the product")
    assert c["model_evidence"] == "model saw action_motion"


def test_messages_carry_the_rubric_and_no_creative_ids():
    base = pr.from_variant("fp-v1")
    text = pp.build_messages(base, pp.disagreements(_hits(), ["A", "B"]))[0]["content"]
    assert "### hook_style" in text and "Rubric:" in text and "Allowed values: product_reveal" in text
    assert "Current clarification: none" in text and "re-check the label" in text
    assert " A:" not in text and "(A)" not in text  # ids stay out of the request


def test_parse_keeps_only_asked_features_and_the_format_boundary():
    raw = ('```json\n{"hook_style": {"clarification": "If the first focal point is the product,\\n choose '
           'product_reveal.", "why": "the product moves"}, "audio_architecture": {"clarification": null, '
           '"why": "re-check the label"}, "not_asked": {"clarification": "x"}, "talent_presence": {"clarification": "'
           + "y" * 700 + '"}}\n```')
    out = pp.parse(raw, ["hook_style", "audio_architecture", "talent_presence"])
    assert out["hook_style"]["clarification"] == "If the first focal point is the product, choose product_reveal."
    assert out["audio_architecture"] == {"clarification": None, "why": "re-check the label"}
    assert out["talent_presence"]["clarification"] is None and "dropped" in out["talent_presence"]["why"]
    assert "not_asked" not in out and pp.parse("no json here", ["hook_style"]) == {}


def test_merged_and_next_variant():
    base = dict(pv.get("fp-v3").rubric_overrides)
    m = pp.merged(base, {"hook_style": {"clarification": "new rule"}, "audio_architecture": {"clarification": None}})
    assert m["hook_style"] == "new rule" and m["audio_architecture"] == base["audio_architecture"]
    assert pp.next_variant(["fp-v1", "fp-v3", "fp-v2-fewshot", "v7", None]) == "fp-v4"
    assert pp.next_variant([]) == "fp-v1"


class FakeRegistry:
    def __init__(self):
        self.store, self.aliases = [], {}

    def versions(self, name):
        return list(self.store)

    def register(self, name, template, commit_message, tags):
        v = SimpleNamespace(name=name, version=len(self.store) + 1, template=template, tags=dict(tags),
                            commit_message=commit_message)
        self.store.append(v)
        return v

    def set_alias(self, name, alias, version):
        self.aliases[alias] = version


def test_register_a_proposal_renders_back_exactly_and_never_touches_production():
    reg = FakeRegistry()
    overrides = pp.merged({}, {"hook_style": {"clarification": "If the first focal point is the product, choose "
                                                                "product_reveal."}})
    ver, name, action = pp.register(NAME, "fp-v4", overrides, reg, parent="fp-v1", derived_from=["A"],
                                    summary="proposed from fp-v1's disagreements")
    assert (ver, name, action) == (1, "fp-v4", "registered") and reg.aliases == {"fp_v4": 1}
    rp = pr.from_version(reg.store[0])  # the registered text passes the render-back check
    assert rp.variant == "fp-v4" and rp.rubric_overrides == overrides and rp.derived_from == ("A",)
    assert reg.store[0].tags["source"] == pp.SOURCE
    again = pp.register(NAME, "fp-v5", overrides, reg, parent="fp-v1", derived_from=["A"], summary="same text")
    assert again == (1, "fp-v4", "already registered") and len(reg.store) == 1
    with pytest.raises(ValueError):
        pr.ResolvedPrompt(pv.BASELINE, overrides)  # a proposal can never be named fp-v1


def test_propose_retries_a_cut_off_answer_with_more_tokens():
    answer = '{"hook_style": {"clarification": "Judge the first three seconds.", "why": "w"}}'
    budgets = []

    class Client:
        class chat:  # noqa: N801
            class completions:  # noqa: N801
                @staticmethod
                def create(**kw):
                    budgets.append(kw["max_tokens"])
                    cut = len(budgets) == 1
                    msg = SimpleNamespace(content=answer[:20] if cut else answer)
                    choice = SimpleNamespace(message=msg, finish_reason="length" if cut else "stop")
                    return SimpleNamespace(choices=[choice], usage=None)

    cases = pp.disagreements(_hits(), ["A"])
    proposal, raw, usage = pp.propose(Client(), "m", pr.from_variant("fp-v1"), cases, max_tokens=100)
    assert budgets == [100, 200] and usage["finish_reason"] == "stop"
    assert proposal["hook_style"]["clarification"] == "Judge the first three seconds."

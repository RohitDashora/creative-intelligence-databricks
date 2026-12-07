"""Tests for creative_intel.prompt_registry: template round trip, hash pins, sync / resolve / promote on a fake
registry, and the app's fallback. No network, no MLflow server."""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from creative_intel import fingerprint as fp  # noqa: E402
from creative_intel import prompt_registry as pr  # noqa: E402
from creative_intel import prompt_variants as pv  # noqa: E402
from creative_intel import taxonomy as tx  # noqa: E402

NAME = "cat.sch.fingerprint_prompt"

# The prompt text of every version, pinned. These are the hashes logged in MLflow (iteration pi-20261116-134941) and
# registered as versions 1-4. If one changes, the text the model receives changed: do not update the pin, give the
# changed version a new name (and bump taxonomy.PROMPT_VERSION if the taxonomy changed), then register it.
PINNED = {"fp-v1": "4a9d409cd04b", "fp-v2": "ee743cb91668", "fp-v2-fewshot": "7745adade878", "fp-v3": "1eb1481742d6"}


@pytest.mark.parametrize("name", sorted(PINNED))
def test_prompt_text_is_pinned(name):
    assert pv.get(name).prompt_hash() == PINNED[name], (
        f"the prompt text of {name} changed: rows already in the tables say {name} for the old text. Give the "
        "changed version a new name (bump taxonomy.PROMPT_VERSION if the taxonomy changed) and register it.")


def test_every_code_version_is_pinned():
    assert set(pv.VARIANTS) == set(PINNED), "pin the hash of the new version in PINNED"


def test_base_hash_is_the_production_taxonomy_prompt():
    assert pv.BASELINE == tx.PROMPT_VERSION and fp.prompt_hash() == PINNED[pv.BASELINE]


@pytest.mark.parametrize("name", sorted(pv.VARIANTS))
def test_template_round_trip_renders_the_same_prompt(name):
    v = pv.get(name)
    overrides, exemplars = pr.parse(pr.render(v))
    assert overrides == {k: " ".join(t.split()) for k, t in v.rubric_overrides.items()}
    assert exemplars == v.exemplar_text
    rp = pr.ResolvedPrompt(v.name, overrides, exemplars)
    for media, dur in (("image", None), ("video", None), ("video", 30.0)):
        assert rp.prompt(media, dur) == v.prompt(media, dur)
    assert rp.prompt_hash == v.prompt_hash()


def test_template_is_the_full_prompt_free_of_template_variables():
    t = pr.render(pv.get("fp-v3"))
    assert t == pv.get("fp-v3").prompt("video") and "{{" not in t
    assert "### hook_style (" in t and "Clarification: " in t and "## Output" in t
    assert "Clarification: " not in pr.render(pv.get("fp-v1"))
    assert pr.parse(pr.render(pv.get("fp-v1"))) == ({}, None)


def _with_clarification(text, feature, rule):
    """Insert a Clarification line under a feature's rubric, the way a person would in the registry UI."""
    lines = text.splitlines()
    i = next(k for k, line in enumerate(lines) if line.startswith(f"### {feature} ("))
    j = next(k for k in range(i, len(lines)) if lines[k].startswith("Rubric: "))
    return "\n".join(lines[:j + 1] + [f"Clarification: {rule}"] + lines[j + 1:])


def test_parse_rejects_unknown_features_and_duplicate_clarifications():
    base = pr.render(pv.get("fp-v1"))
    with pytest.raises(ValueError, match="unknown feature"):
        pr.parse(base.replace("### hook_style (", "### not_a_feature (", 1))
    twice = _with_clarification(_with_clarification(base, "hook_style", "a"), "hook_style", "b")
    with pytest.raises(ValueError, match="more than one"):
        pr.parse(twice)
    with pytest.raises(pr.PromptTextMismatch, match="Features"):
        pr.parse("not a fingerprint prompt")


def test_a_version_edited_outside_the_clarifications_is_refused():
    edited = pr.render(pv.get("fp-v1")).replace("Pick the single device", "Choose the single device")
    x = SimpleNamespace(name=NAME, version=5, template=edited, tags={})
    with pytest.raises(pr.PromptTextMismatch, match="outside the Clarification"):
        pr.from_version(x)


def test_alias_names():
    assert pr.alias_for("fp-v2-fewshot") == "fp_v2_fewshot" and pr.alias_for("FP-V3") == "fp_v3"


def test_resolved_prompt_guards_and_kwargs():
    with pytest.raises(ValueError, match="no rules"):
        pr.ResolvedPrompt(pv.BASELINE, {"hook_style": "a rule"})
    rp = pr.from_variant("fp-v2")
    assert rp.extract_kwargs()["prompt_version"] == "fp-v2" and rp.source == pr.CODE and rp.uri is None
    assert rp.extract_kwargs() == {**pv.get("fp-v2").extract_kwargs()}
    reg = pr.ResolvedPrompt("fp-v2", rp.rubric_overrides, None, source=pr.REGISTRY, name=NAME, version=2,
                            alias="fp_v2", registered_hash="000000000000")
    assert reg.uri == f"prompts:/{NAME}/2" and reg.drift
    d = reg.to_dict()
    assert d["variant"] == "fp-v2" and d["version"] == 2 and d["drift"] and set(d["rules"]) == set(rp.rubric_overrides)


# ---------------------------------------------------------------------------------------------
# A fake registry with the calls prompt_registry makes
# ---------------------------------------------------------------------------------------------
class FakeRegistry:
    def __init__(self):
        self.store: dict[str, list] = {}
        self.aliases: dict[tuple, int] = {}
        self.calls: list = []

    def versions(self, name):
        return list(self.store.get(name, []))

    def register(self, name, template, commit_message, tags):
        vs = self.store.setdefault(name, [])
        v = SimpleNamespace(name=name, version=len(vs) + 1, template=template, tags=dict(tags),
                            commit_message=commit_message)
        vs.append(v)
        self.calls.append(("register", tags["variant"]))
        return v

    def set_alias(self, name, alias, version):
        self.aliases[(name, alias)] = int(version)
        self.calls.append(("alias", alias, int(version)))

    def by_alias(self, name, alias):
        ver = self.aliases.get((name, alias))
        return None if ver is None else self.store[name][ver - 1]

    def by_version(self, name, version):
        vs = self.store.get(name, [])
        return vs[version - 1] if 0 < version <= len(vs) else None


def test_sync_registers_new_versions_once_and_creates_production_on_fp_v1():
    reg = FakeRegistry()
    report = pr.sync(NAME, pv.VARIANTS.values(), reg)
    assert [r["action"] for r in report] == ["registered"] * 4 + ["production alias created"]
    assert reg.by_alias(NAME, "production").tags["variant"] == "fp-v1"
    assert reg.by_alias(NAME, "fp_v3").tags["prompt_hash"] == PINNED["fp-v3"]
    again = pr.sync(NAME, pv.VARIANTS.values(), reg)
    assert [r["action"] for r in again] == ["unchanged"] * 4 and len(reg.store[NAME]) == 4


def test_sync_never_moves_production_and_refuses_a_changed_text_under_an_old_name():
    reg = FakeRegistry()
    pr.sync(NAME, pv.VARIANTS.values(), reg)
    pr.promote(NAME, "fp-v3", reg)
    pr.sync(NAME, pv.VARIANTS.values(), reg)
    assert reg.by_alias(NAME, "production").tags["variant"] == "fp-v3"
    changed = pv.PromptVariant(name="fp-v2", summary="edited", parent="fp-v1",
                               rubric_overrides={"hook_style": "a different rule"})
    with pytest.raises(ValueError, match="new name"):
        pr.sync(NAME, [changed], reg)


def test_resolve_and_promote():
    reg = FakeRegistry()
    pr.sync(NAME, pv.VARIANTS.values(), reg)
    prod = pr.resolve(NAME, "production", reg)
    assert (prod.variant, prod.version, prod.source, prod.drift) == ("fp-v1", 1, pr.REGISTRY, False)
    v3 = pr.resolve(NAME, "fp_v3", reg)
    assert v3.prompt_hash == pv.get("fp-v3").prompt_hash() and v3.uri == f"prompts:/{NAME}/4"
    p = pr.promote(NAME, "fp-v3", reg)
    assert p == {"alias": "production", "variant": "fp-v3", "version": 4, "previous_version": 1,
                 "previous_variant": "fp-v1"}
    assert pr.resolve(NAME, "production", reg).variant == "fp-v3"
    with pytest.raises(LookupError):
        pr.resolve(NAME, "nope", reg)
    with pytest.raises(LookupError):
        pr.promote(NAME, "fp-v9", reg)


def test_a_version_made_in_the_registry_ui_is_used_with_no_code_change():
    reg = FakeRegistry()
    pr.sync(NAME, pv.VARIANTS.values(), reg)
    text = _with_clarification(pr.render(pv.get("fp-v1")), "hook_style", "Judge the first frame only.")
    reg.register(NAME, text, "copied fp-v1, one clarification", {"variant": "fp-v4", "derived_from": "CR-0012"})
    rp = pr.resolve(NAME, "5", reg)
    assert (rp.variant, rp.version, rp.alias) == ("fp-v4", 5, None)
    assert rp.rubric_overrides == {"hook_style": "Judge the first frame only."} and rp.derived_from == ("CR-0012",)
    assert "Clarification: Judge the first frame only." in rp.prompt("image")  # the other forms get the same rule
    untagged = SimpleNamespace(name=NAME, version=7, template=text, tags={})
    assert pr.from_version(untagged).variant == "v7"
    listed = pr.list_versions(NAME, reg)
    assert [r["version"] for r in listed] == [5, 4, 3, 2, 1] and [r["production"] for r in listed].count(True) == 1
    assert pr.promote(NAME, "v5", reg)["variant"] == "fp-v4" and pr.resolve(NAME, "production", reg).version == 5


def test_version_numbers():
    assert [pr.version_number(x) for x in (4, "4", "v4", "V12", "fp_v3", "production", "v")] == [4, 4, 4, 12, None, None, None]


def test_resolve_or_code_falls_back_and_says_why():
    def broken():
        raise PermissionError("no access to the prompt")

    rp = pr.resolve_or_code(NAME, "production", broken)
    assert rp.source == pr.CODE and rp.variant == "fp-v1" and "PermissionError" in rp.note
    rp = pr.resolve_or_code(None, "production", broken, fallback="fp-v3")
    assert rp.variant == "fp-v3" and "catalog / schema unknown" in rp.note
    reg = FakeRegistry()
    pr.sync(NAME, pv.VARIANTS.values(), reg)
    assert pr.resolve_or_code(NAME, "production", lambda: reg).source == pr.REGISTRY


def test_run_records_carry_the_prompt_version_and_hash():
    class Client:
        class chat:  # noqa: N801
            class completions:  # noqa: N801
                @staticmethod
                def create(**kw):
                    msg = SimpleNamespace(content='{"hook_style": {"applicable": true, "value": "product_reveal", '
                                                  '"confidence": 0.8, "evidence": "the product first"}}')
                    return SimpleNamespace(choices=[SimpleNamespace(message=msg, finish_reason="stop")], usage=None)

    c = {"creative_id": "X", "media_type": "image", "mime_type": "image/png"}
    from PIL import Image
    import io

    buf = io.BytesIO()
    Image.new("RGB", (8, 8)).save(buf, "PNG")
    rows, run = fp.extract_one(Client(), "m", c, buf.getvalue(), **pv.get("fp-v3").extract_kwargs())
    assert run["status"] == "ok" and run["prompt_version"] == "fp-v3" and run["prompt_hash"] == PINNED["fp-v3"]
    assert {r["prompt_version"] for r in rows} == {"fp-v3"} and tuple(run) == fp.RUN_COLUMNS

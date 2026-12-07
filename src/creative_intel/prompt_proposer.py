"""Draft a new prompt version from the production prompt's disagreements with the human labels (notebook 08).

The LLM drafts the rule, people judge it, a person promotes it::

    train, held_out = split(human_ids, 0.4)              # held-out creatives are never shown to the proposer
    cases = disagreements(prod_hits, train, human_notes)  # @production vs the human labels, train creatives only
    proposal, raw = propose(client, model, production, cases)
    overrides = merged(production.rubric_overrides, proposal)
    version = register(name, "fp-v4", overrides, registry, parent=..., derived_from=train, summary=...)

A proposal is at most one ``Clarification:`` line per feature that disagrees (the same boundary as a version written
by hand: definitions, rubrics, labels and the output format stay the taxonomy's). It can also decline ("re-check the
label") when the model's evidence suggests the human label is wrong. Registering never moves ``@production``: that is
a person's decision in the MLflow UI, after the evaluation of the new version against ``@production`` on the
held-out creatives.

This is a lightweight form of ``mlflow.genai.optimize_prompts`` (GEPA), which rewrites the whole template and needs
many more labelled examples and model calls than a demo has.
"""

from __future__ import annotations

import hashlib
import re
from typing import Any, Iterable, Mapping, Optional, Sequence

import pandas as pd

from . import fingerprint as fp
from . import prompt_registry as pr
from . import taxonomy as tx

SOURCE = "proposed-by-08"
MAX_RULE_CHARS = 600
_SALT = "creative-intelligence-holdout-v1"  # fixed: a creative stays on the same side of the split across runs


def split(creative_ids: Iterable[str], holdout_share: float) -> tuple[list[str], list[str]]:
    """Deterministic train / held-out split by a hash of the creative id. With two or more creatives and a share
    above 0, at least one is held out and at least one is kept for training."""
    ids = sorted(set(creative_ids))
    if not ids or holdout_share <= 0:
        return ids, []
    order = sorted(ids, key=lambda c: hashlib.sha256(f"{_SALT}:{c}".encode()).hexdigest())
    k = round(len(ids) * min(holdout_share, 1.0))
    k = max(1, min(k, len(ids) - 1)) if len(ids) >= 2 else 0
    held = sorted(order[:k])
    return [c for c in ids if c not in held], held


def disagreements(hits: pd.DataFrame, creative_ids: Iterable[str],
                  human_notes: Optional[Mapping[tuple, str]] = None) -> dict[str, list[dict]]:
    """Per feature, the human labels the production prompt disagrees with, on the given creatives only."""
    ids = set(creative_ids)
    notes = human_notes or {}
    h = hits[(hits["reference_source"] == "human") & ~hits["hit"].astype(bool) & hits["creative_id"].isin(ids)]
    out: dict[str, list[dict]] = {}
    for r in h.sort_values(["feature_name", "creative_id"]).itertuples():
        ev = getattr(r, "evidence_pred", None)
        out.setdefault(r.feature_name, []).append({
            "creative_id": r.creative_id, "media_type": r.media_type, "people_said": str(r.truth),
            "model_said": str(r.pred), "model_evidence": ev if isinstance(ev, str) else None,
            "labeler_note": notes.get((r.creative_id, r.feature_name)) or None})
    return out


def _allowed(f: tx.Feature) -> str:
    if f.output_type == "category":
        return ", ".join(f.values)
    if f.output_type == "boolean":
        return "true, false"
    return f"a number ({', '.join(f'{k}: {v}' for k, v in f.unit.items())})" if f.unit else "a number"


def build_messages(base: pr.ResolvedPrompt, cases: Mapping[str, Sequence[Mapping]]) -> list[dict]:
    """One text-only request: the rubric of every feature that disagrees, its current clarification and the cases."""
    blocks = []
    for name, items in cases.items():
        f = tx.FEATURES_BY_NAME[name]
        lines = [f"### {name} ({f.label})", f"Definition: {f.definition}", f"Rubric: {f.rubric}",
                 f"Allowed values: {_allowed(f)}",
                 f"Current clarification: {base.rubric_overrides.get(name) or 'none'}", "Disagreements:"]
        for c in items:
            lines.append(f"- a {c['media_type']}: people said {c['people_said']}; the model said {c['model_said']}"
                         + (f" (model evidence: {c['model_evidence'][:240]})" if c.get("model_evidence") else "")
                         + (f" (labeler note: {c['labeler_note'][:200]})" if c.get("labeler_note") else ""))
        blocks.append("\n".join(lines))
    text = "\n".join([
        "You improve the instructions of an ad-analysis prompt. People labelled some ads and the model disagreed with",
        "them on the features below. For each feature, write at most ONE clarification: a general decision rule that",
        "would make the model choose what people chose in cases like these.",
        "",
        "Rules for a clarification:",
        "1. One or two sentences, at most 60 words, plain text on a single line.",
        "2. General: do not name ads, brands, products, people, dates or ids; describe the situation instead.",
        "3. Use only the allowed values; never invent, rename or remove a label.",
        "4. It replaces the current clarification of that feature, so keep what still holds.",
        "5. If the model's evidence suggests the people's label is wrong (for example it cites something checkable),",
        "   return null for that feature and say \"re-check the label\" in why. Do not write a rule to fit a wrong label.",
        "",
        'Return ONE JSON object and nothing else: {"<feature_name>": {"clarification": "<rule>" or null, "why": "<one '
        'sentence>"}} with exactly the feature names below as keys.',
        "",
        "\n\n".join(blocks),
    ])
    return [{"role": "user", "content": text}]


def parse(text: str, features: Iterable[str]) -> dict[str, dict]:
    """The model's answer -> ``{feature: {"clarification": str | None, "why": str}}`` for the asked features only.
    A rule that breaks the boundary (several lines, too long, a template variable) is dropped, with the reason."""
    wanted = set(features)
    try:
        obj = fp.parse_response(text)
    except ValueError:
        return {}
    out = {}
    for name, v in obj.items():
        if name not in wanted:
            continue
        v = v if isinstance(v, dict) else {"clarification": v}
        rule = v.get("clarification")
        why = str(v.get("why") or "").strip()
        if isinstance(rule, str):
            rule = " ".join(rule.split())
            if not rule or rule.lower() in ("null", "none"):
                rule = None
            elif len(rule) > MAX_RULE_CHARS or "{{" in rule:
                why, rule = f"dropped: the rule broke the format ({len(rule)} characters). {why}".strip(), None
        else:
            rule = None
        out[name] = {"clarification": rule, "why": why}
    return out


def propose(client: Any, model: str, base: pr.ResolvedPrompt, cases: Mapping[str, Sequence[Mapping]],
            retries: int = 3, max_tokens: int = 16384) -> tuple[dict[str, dict], str, dict]:
    """Ask the model once (again, with twice the token budget, if its answer was cut off). Returns ``(proposal,
    raw_text, usage)``; ``usage["finish_reason"]`` says how the answer ended. An empty proposal means the answer could
    not be read: the caller must say so, not report "no change". Thinking models spend part of ``max_tokens`` before
    they answer, so the budget is larger than the answer needs."""
    messages = build_messages(base, cases)
    proposal, text, usage = {}, "", {}
    for budget in (max_tokens, 2 * max_tokens):
        text, finish, usage = fp._with_retries(  # noqa: SLF001 - the same retry policy as extraction
            lambda b=budget: fp._complete(client, model, messages, b, None, False), retries, 2.0)  # noqa: SLF001
        usage = {**(usage or {}), "finish_reason": finish, "max_tokens": budget}
        proposal = parse(text, cases)
        if proposal or finish != "length":
            break
    return proposal, text, usage


def merged(base_overrides: Mapping[str, str], proposal: Mapping[str, Mapping]) -> dict[str, str]:
    """The production clarifications with the proposed ones applied (a null proposal keeps the current one)."""
    out = dict(base_overrides)
    out.update({k: v["clarification"] for k, v in proposal.items() if v.get("clarification")})
    return out


def next_variant(existing: Iterable[str]) -> str:
    """``fp-v<N+1>`` after the highest ``fp-v<N>`` already used (registry tags and code names)."""
    nums = [int(m.group(1)) for x in existing if (m := re.fullmatch(r"fp-v(\d+)", str(x or "")))]
    return f"fp-v{max(nums, default=0) + 1}"


def register(name: str, variant: str, overrides: Mapping[str, str], registry: Any, *, parent: str,
             derived_from: Sequence[str], summary: str, exemplars: Optional[str] = None) -> tuple[int, str, str]:
    """Register the version (unless the same text is already registered) and point its alias at it. Never touches
    ``@production``. Returns ``(version, variant, action)``."""
    template = fp.build_prompt(pr.SHOWN_AS, rubric_overrides=dict(overrides) or None, exemplars=exemplars)
    h = fp.prompt_hash(dict(overrides) or None, exemplars)
    for x in registry.versions(name):
        if (x.tags or {}).get("prompt_hash") == h:
            return int(x.version), (x.tags or {}).get("variant") or f"v{x.version}", "already registered"
    tags = {"variant": variant, "parent": parent, "prompt_hash": h, "base_hash": fp.prompt_hash(),
            "taxonomy_prompt_version": tx.PROMPT_VERSION, "derived_from": ",".join(derived_from) or "none",
            "n_rules": str(len(overrides)), "n_examples": "0" if not exemplars else "1", "shown_as": pr.SHOWN_AS,
            "source": SOURCE}
    created = registry.register(name, template, commit_message=f"{variant}: {summary}"[:500], tags=tags)
    registry.set_alias(name, pr.alias_for(variant), int(created.version))
    return int(created.version), variant, "registered"


def describe(proposal: Mapping[str, Mapping], cases: Mapping[str, Sequence[Mapping]], base: pr.ResolvedPrompt,
             variant: str, train: Sequence[str], held_out: Sequence[str]) -> str:
    """Markdown for the MLflow run (proposal.md): what was asked, what was proposed and why."""
    lines = [f"# {variant}: proposed from {base.variant}'s disagreements with the human labels",
             f"Train creatives (shown to the proposer): {', '.join(train) or 'none'}",
             f"Held-out creatives (never shown): {', '.join(held_out) or 'none'}", ""]
    for name, items in cases.items():
        p = proposal.get(name) or {}
        lines.append(f"## {name}")
        lines += [f"- people said {c['people_said']}, model said {c['model_said']} ({c['creative_id']})" for c in items]
        lines.append(f"- current: {base.rubric_overrides.get(name) or 'none'}")
        said = p.get("clarification") or ("no change" if p else "no answer for this feature")
        lines.append(f"- proposed: {said}" + (f" — {p['why']}" if p.get("why") else ""))
        lines.append("")
    return "\n".join(lines)


__all__ = ["SOURCE", "build_messages", "describe", "disagreements", "merged", "next_variant", "parse", "propose",
           "register", "split"]

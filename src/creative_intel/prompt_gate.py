"""The gate and the approval tags of the prompt-iteration job (notebooks 08, 16 and 17).

The same shape as the audience-fit model's MLflow 3 deployment job, for a prompt (deployment jobs only support
Unity Catalog models)::

    propose (08) -> evaluation (08) -> gate passed? -> approval_check (16) -> promote (17) -> refresh (pipeline)

* The **gate** recommends; it never approves. A candidate passes when, on the held-out human labels (creatives no
  evaluated version was written from), it fixes at least ``margin_labels`` more labels than it breaks and breaks at
  most ``max_regressions`` of them. The default margin is 3 labels: re-running the same prompt changes 2 to 4
  human-labelled predictions, so a smaller gain is indistinguishable from noise.
* **A person approves**: the version tag ``approval_check`` = ``Approved`` (``scripts/sync_prompts.py --approve``,
  which also records who, when and why). ``approval_check`` fails until then; repairing the run continues it.
* **promote** moves ``@production`` to the approved version and records the move on the version.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Iterable, Mapping, Optional

import pandas as pd

ALL = "ALL"
APPROVAL_TAG = "approval_check"  # also the approval task's key, as in the model's deployment job
APPROVED = "Approved"
DEFAULT_MARGIN_LABELS = 3        # net held-out labels; run-to-run noise of the same prompt is 2-4 labels
DEFAULT_MAX_REGRESSIONS = 2      # held-out human labels the candidate may break


@dataclass
class Gate:
    candidate: str
    version: Optional[int]
    baseline: str
    passed: bool
    reason: str
    heldout_agreement: Optional[float] = None
    baseline_agreement: Optional[float] = None
    delta_pts: Optional[float] = None
    n_labels: int = 0
    fixed: int = 0
    broken: int = 0
    margin_labels: int = DEFAULT_MARGIN_LABELS
    max_regressions: int = DEFAULT_MAX_REGRESSIONS

    @property
    def net(self) -> int:
        return self.fixed - self.broken

    def to_dict(self) -> dict:
        return {**asdict(self), "net": self.net}


def _agreement(results: pd.DataFrame, variant: str, scope: str = "held_out", source: str = "human") -> Optional[dict]:
    r = results[(results["variant"] == variant) & (results["scope"] == scope) & (results["reference_source"] == source)
                & (results["metric"] == "agreement") & (results["feature"] == ALL)]
    if r.empty or pd.isna(r.iloc[0]["value"]):
        return None
    return {"value": float(r.iloc[0]["value"]), "n": int(r.iloc[0]["n"])}


def evaluate_gate(results: pd.DataFrame, flip_table: pd.DataFrame, *, baseline: str, candidate: str,
                  version: Optional[int], held_out_ids: Iterable[str], margin_labels: int = DEFAULT_MARGIN_LABELS,
                  max_regressions: int = DEFAULT_MAX_REGRESSIONS) -> Gate:
    """Candidate vs baseline (@production) on the held-out human labels. ``flip_table`` is
    ``prompt_variants.flips(baseline_hits, candidate_hits)``."""
    held = set(held_out_ids)
    g = Gate(candidate, version, baseline, False, "", margin_labels=int(margin_labels),
             max_regressions=int(max_regressions))
    if not held:
        g.reason = ("no held-out labels: every human-labelled creative was used to write an evaluated version's rules, "
                    "so the comparison is in-sample. Label more creatives first.")
        return g
    b, c = _agreement(results, baseline), _agreement(results, candidate)
    if b is None or c is None:
        g.reason = f"no held-out human agreement for {'the baseline' if b is None else candidate}"
        return g
    f = flip_table[(flip_table["reference_source"] == "human") & flip_table["creative_id"].isin(held)]
    g.fixed, g.broken = int((f["change"] == "fixed").sum()), int((f["change"] == "broken").sum())
    g.heldout_agreement, g.baseline_agreement, g.n_labels = c["value"], b["value"], c["n"]
    g.delta_pts = round(100 * (c["value"] - b["value"]), 1)
    head = (f"{candidate} vs {baseline} on {g.n_labels} held-out human labels: {100 * b['value']:.1f}% -> "
            f"{100 * c['value']:.1f}% ({g.delta_pts:+.1f} pts), fixed {g.fixed}, broken {g.broken}, net {g.net:+d}")
    if g.net < g.margin_labels:
        g.reason = f"{head}: below the margin of {g.margin_labels} labels (run-to-run noise is 2-4 labels)"
    elif g.broken > g.max_regressions:
        g.reason = f"{head}: breaks more than {g.max_regressions} held-out labels"
    else:
        g.passed = True
        g.reason = f"{head}: passes (margin {g.margin_labels} labels, at most {g.max_regressions} broken). A person approves."
    return g


def choose(gates: Iterable[Gate]) -> Optional[Gate]:
    """The candidate to put up for approval: the passing one with the largest net gain (then the largest delta)."""
    passing = [g for g in gates if g.passed]
    return max(passing, key=lambda g: (g.net, g.delta_pts or 0.0)) if passing else None


def gate_tags(g: Gate, eval_run_id: Optional[str], iteration_id: str) -> dict[str, str]:
    """Prompt-version tags written by the evaluation task (strings, as the registry stores them)."""
    def s(x):
        return "" if x is None else str(x)
    return {"gate_passed": "true" if g.passed else "false", "gate_reason": g.reason[:500],
            "heldout_agreement": s(g.heldout_agreement), "baseline_agreement": s(g.baseline_agreement),
            "gate_delta_pts": s(g.delta_pts), "gate_net_labels": str(g.net), "gate_baseline": g.baseline,
            "eval_run_id": s(eval_run_id), "iteration_id": iteration_id}


def approval_state(tags: Mapping[str, str], version: int, prompt_name: str) -> tuple[bool, str]:
    """``(approved, message)`` for the approval task, from the version's tags."""
    if (tags or {}).get(APPROVAL_TAG) == APPROVED:
        who = tags.get("approved_by") or "a person"
        why = tags.get("approval_reason")
        return True, f"version {version} approved by {who}" + (f": {why}" if why else "")
    return False, (f"waiting for approval: review the evaluation runs in the human-loop experiment, then approve "
                   f"version {version} of {prompt_name}: .venv/bin/python scripts/sync_prompts.py --profile PROFILE "
                   f"--catalog {prompt_name.split('.')[0]} --approve {version} --reason \"...\" (or set the version tag "
                   f"{APPROVAL_TAG}={APPROVED} in the Prompts tab if your workspace lets you edit version tags), then "
                   f"repair this run. @production does not move until then.")


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def approval_tags(user: str, reason: str, at: Optional[str] = None) -> dict[str, str]:
    if not (reason or "").strip():
        raise ValueError("an approval needs a reason (what you reviewed and why you accept the regressions)")
    return {APPROVAL_TAG: APPROVED, "approved_by": user, "approved_at": at or _now(), "approval_reason": reason[:500]}


def promotion_tags(previous_variant: Optional[str], previous_version: Optional[int], user: str,
                   at: Optional[str] = None) -> dict[str, str]:
    return {"promoted_from": f"{previous_variant or '?'} (version {previous_version})", "promoted_by": user,
            "promoted_at": at or _now()}


__all__ = ["APPROVAL_TAG", "APPROVED", "DEFAULT_MARGIN_LABELS", "DEFAULT_MAX_REGRESSIONS", "Gate", "approval_state",
           "approval_tags", "choose", "evaluate_gate", "gate_tags", "promotion_tags"]

"""Prompt variants for the Creative Fingerprint, as data, and the scoring that compares them.

The model's weights never change. What improves is the prompt: decision rules added under a
feature's rubric (``rubric_overrides``), optionally worked examples as text (``exemplars``), and the
model choice. Every change is measured against human reference labels::

    v = get("fp-v2")
    print(describe(v))                                     # what changed, and why
    rows, runs = fingerprint.extract_batch(client, model, creatives, load_bytes, **v.extract_kwargs())

``fp-v1`` is the production prompt, unchanged (``taxonomy.PROMPT_VERSION``). A variant's prompt is
``fp-v1`` plus one ``Clarification:`` line per overridden feature (plus a worked-examples section for
few-shot variants), so ``prompt_diff(v)`` is the whole change.

Each variant also records ``derived_from``: the creatives whose disagreements its rules were written
to fix. Scores on those creatives are in-sample. The honest number comes from labelled creatives
that were not used to write the rules (``scope = "held_out"`` in :func:`variant_metrics`).

Scoring is pure pandas on top of :func:`creative_intel.evaluate.compare` (used by notebook 08):

* ``label_hits``       one row per reference label: does the variant agree with it?
* ``variant_metrics``  per feature and ``ALL``: agreement, accuracy, within tolerance, MAE, with ``n``
* ``with_deltas``      ``delta_vs_baseline`` per scope, reference source, feature and metric
* ``flips``            per label: fixed / broken / still wrong / still right vs the baseline
* ``verdict``          the plain-text readout, small-sample caveat included
"""

from __future__ import annotations

import difflib
import json
import math
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Iterable, Mapping, Optional, Sequence

import pandas as pd

from . import evaluate
from . import fingerprint as fp
from . import taxonomy as tx

BASELINE = tx.PROMPT_VERSION  # the production prompt, no overrides
ALL = "ALL"                   # feature name used for the across-features rollup
CATEGORICAL = ("category", "boolean")
RESULT_COLUMNS = ("variant", "scope", "reference_source", "feature", "metric", "value", "n")


# ---------------------------------------------------------------------------------------------
# Variants as data
# ---------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Exemplar:
    """A worked example given to the model as text (no media): what a creative shows and its labels."""

    description: str
    labels: tuple[tuple[str, str], ...]  # (feature name, label)
    why: str

    def render(self, i: int) -> str:
        labels = "; ".join(f"{name} = {value}" for name, value in self.labels)
        return f"Example {i}: {self.description}\n-> {labels}. Why: {self.why}"


@dataclass(frozen=True)
class PromptVariant:
    name: str                                    # written as prompt_version on every row
    summary: str                                 # one line, for slides and MLflow
    parent: Optional[str] = None
    rubric_overrides: Mapping[str, str] = field(default_factory=dict)  # feature -> decision rule
    targets: Mapping[str, str] = field(default_factory=dict)           # feature -> disagreement it targets
    exemplars: tuple[Exemplar, ...] = ()
    derived_from: tuple[str, ...] = ()           # creative ids the rules were written to fix (in-sample)

    def __post_init__(self):
        for attr in ("rubric_overrides", "targets"):
            object.__setattr__(self, attr, MappingProxyType(dict(getattr(self, attr))))
        unknown = sorted((set(self.rubric_overrides) | set(self.targets)) - set(tx.FEATURE_NAMES))
        if unknown:
            raise ValueError(f"{self.name}: unknown features {unknown}")
        for ex in self.exemplars:
            for name, value in ex.labels:
                f = tx.FEATURES_BY_NAME[name]
                allowed = f.values if f.output_type == "category" else ("true", "false")
                if value not in allowed:
                    raise ValueError(f"{self.name}: exemplar label {name}={value!r} is not allowed")
        if self.name == BASELINE and (self.rubric_overrides or self.exemplars):
            raise ValueError(f"{BASELINE} is the production prompt and takes no overrides")

    @property
    def exemplar_text(self) -> Optional[str]:
        if not self.exemplars:
            return None
        return "\n".join(["These creatives were labelled by people; follow the same reasoning."]
                         + [ex.render(i) for i, ex in enumerate(self.exemplars, 1)])

    def extract_kwargs(self) -> dict:
        """Keyword arguments for ``fingerprint.extract_one`` / ``extract_batch`` / ``build_messages``
        (``build_messages`` ignores ``prompt_version``: drop it there)."""
        return {"rubric_overrides": dict(self.rubric_overrides) or None,
                "exemplars": self.exemplar_text, "prompt_version": self.name}

    def prompt(self, media_type: str, duration_s: Optional[float] = None,
               frame_times: Optional[list[float]] = None) -> str:
        return fp.build_prompt(media_type, duration_s, frame_times,
                               rubric_overrides=dict(self.rubric_overrides) or None,
                               exemplars=self.exemplar_text)

    def prompt_hash(self) -> str:
        """12 hex chars identifying the prompt text (image + native video templates)."""
        return fp.prompt_hash(dict(self.rubric_overrides) or None, self.exemplar_text)


# Decision rules, one per disagreement category seen in the first human labels.
_AUDIO = ("If there is narration and any music can be heard under it, even a quiet background score, "
          "choose voiceover_music. Choose voiceover_only only when the narration has no music at all. "
          "Give the time at which the music is audible in the evidence.")
_APPEAL = ("Name the lever the creative as a whole leans on (visuals, tone and copy), not the number of "
           "product facts it lists. Facts set in a story of family, fun or excitement are emotional; facts "
           "shown as status or an ideal way of living are aspirational_lifestyle; functional_benefit only "
           "when the creative is mainly a demonstration of what the product does. Vintage ads (1930s-60s) "
           "often list features while selling family life or children's excitement: judge that framing. "
           "Tie-break: value_price > urgency_scarcity > social_proof > aspirational_lifestyle > emotional > "
           "functional_benefit.")
_HOOK = ("If the first focal point is the advertised product itself, choose product_reveal even when it "
         "moves (cars racing, a toy in action, the product being used). Choose action_motion only when the "
         "motion that grabs attention is not the product (people, scenery, effects) or the product cannot "
         "be recognised yet.")
_CAMERA = ("Judge the eyes, not the body: true only if a person or character looks straight into the lens "
           "(eye contact with the viewer) at some point, for about a second or more; false if they face the "
           "camera but look at each other, the product or off-screen.")
_ANIMAL = ("Animals: a featured animal (a pet or mascot posed as a subject of the ad) counts as a "
           "character: choose illustrated_character, the closest label for a non-human character, rather "
           "than none. Choose none only when no person, animal or drawn character is featured.")

_FP_V2_TARGETS = {
    "audio_architecture": "2 vintage TV spots: human voiceover_only vs model voiceover_music. The model "
                          "cites a music bed; the labeler may not have listened. This sharpens the definition "
                          "and may well confirm the model (then fix the label, not the prompt).",
    "core_message_appeal": "human aspirational_lifestyle / emotional vs model functional_benefit: the model "
                           "counts the product facts in the copy instead of the framing.",
    "hook_style": "toy race-car spot: human product_reveal vs model action_motion; the thing in motion is "
                  "the product.",
    "direct_camera_engagement": "1939 car ad: human true vs model false; define engagement as eye contact "
                                "with the lens.",
}
_FP_V2_FROM = ("CR-0012", "CR-0013")  # The Trip (1940 Chevrolet), Gilbert slot racers

_VARIANTS: tuple[PromptVariant, ...] = (
    PromptVariant(
        name=BASELINE,
        summary="Production prompt: the taxonomy rubric as is.",
    ),
    PromptVariant(
        name="fp-v2",
        parent=BASELINE,
        summary="fp-v1 + 4 decision rules for the first human-vs-model disagreements (audio bed, message "
                "appeal, hook product-vs-motion, eye contact).",
        rubric_overrides={"audio_architecture": _AUDIO, "core_message_appeal": _APPEAL,
                          "hook_style": _HOOK, "direct_camera_engagement": _CAMERA},
        targets=_FP_V2_TARGETS,
        derived_from=_FP_V2_FROM,
    ),
    PromptVariant(
        name="fp-v2-fewshot",
        parent="fp-v2",
        summary="fp-v2 + 2 human-labelled vintage spots described as text (few-shot, no media).",
        rubric_overrides={"audio_architecture": _AUDIO, "core_message_appeal": _APPEAL,
                          "hook_style": _HOOK, "direct_camera_engagement": _CAMERA},
        targets=_FP_V2_TARGETS,
        exemplars=(
            Exemplar("a 1960s black-and-white toy commercial that opens on the advertised slot cars racing "
                     "round the track; an excited announcer lists features while children play.",
                     (("hook_style", "product_reveal"), ("core_message_appeal", "emotional")),
                     "the moving object in the hook is the product itself; the features serve excitement "
                     "and fun."),
            Exemplar("a 1940 colour car commercial: a family loads its luggage and drives off to visit "
                     "grandma while the voiceover mentions roominess, economy and '175 modern features'.",
                     (("core_message_appeal", "aspirational_lifestyle"),),
                     "the features are framed as the modern family's ideal trip."),
        ),
        derived_from=_FP_V2_FROM,
    ),
    PromptVariant(
        name="fp-v3",
        parent="fp-v2",
        summary="fp-v2 + animals count as characters (talent presence and eye contact), from the pet-tent "
                "ad labelled later.",
        rubric_overrides={"audio_architecture": _AUDIO, "core_message_appeal": _APPEAL,
                          "hook_style": _HOOK,
                          "direct_camera_engagement": _CAMERA + " A featured animal counts: judge its eyes "
                                                                "the same way.",
                          "talent_presence": _ANIMAL},
        targets={**_FP_V2_TARGETS,
                 "talent_presence": "pet-tent ad: human illustrated_character + eye contact for a dog, model "
                                    "none / not applicable. The taxonomy has no animal label (taxonomy gap: "
                                    "an `animal` value would be cleaner than this convention).",
                 "direct_camera_engagement": _FP_V2_TARGETS["direct_camera_engagement"]
                 + " Pet-tent ad: the dog looks into the lens."},
        derived_from=_FP_V2_FROM + ("CR-0036",),  # Camp Ivy pet tent
    ),
)
VARIANTS: Mapping[str, PromptVariant] = MappingProxyType({v.name: v for v in _VARIANTS})


def names() -> list[str]:
    return list(VARIANTS)


def get(name: str) -> PromptVariant:
    try:
        return VARIANTS[name.strip()]
    except KeyError:
        raise KeyError(f"unknown prompt variant {name!r}; available: {', '.join(VARIANTS)}") from None


def parse_variants(spec: str | Iterable[str]) -> list[PromptVariant]:
    """``"fp-v1, fp-v2"`` (or a list) -> variants, in order, without duplicates."""
    items = spec.split(",") if isinstance(spec, str) else list(spec)
    out: list[PromptVariant] = []
    for item in (i.strip() for i in items):
        if item and item not in [v.name for v in out]:
            out.append(get(item))
    if not out:
        raise ValueError("no prompt variants given")
    return out


def describe(variant: PromptVariant | str) -> str:
    """Markdown: what the variant changes vs the production prompt, and why."""
    v = get(variant) if isinstance(variant, str) else variant
    head = f"**{v.name}** (prompt `{v.prompt_hash()}`" + (f", parent {v.parent}" if v.parent else "") + ")"
    lines = [head, v.summary]
    if not v.rubric_overrides and not v.exemplars:
        lines.append("No overrides: identical to the production prompt.")
        return "\n".join(lines)
    if v.derived_from:
        lines.append(f"Written from the labels of: {', '.join(v.derived_from)} (scores there are in-sample).")
    for name, rule in v.rubric_overrides.items():
        lines.append(f"- `{name}`: {rule}")
        if v.targets.get(name):
            lines.append(f"  - targets: {v.targets[name]}")
    for i, ex in enumerate(v.exemplars, 1):
        lines.append(f"- example {i}: {ex.description} -> "
                     + ", ".join(f"{k}={val}" for k, val in ex.labels))
    return "\n".join(lines)


def prompt_diff(variant: PromptVariant | str, media_type: str = "video",
                baseline: PromptVariant | str = BASELINE) -> str:
    """Unified diff of the variant's prompt against the baseline's (the whole change, auditable)."""
    v = get(variant) if isinstance(variant, str) else variant
    b = get(baseline) if isinstance(baseline, str) else baseline
    return "\n".join(difflib.unified_diff(b.prompt(media_type).splitlines(), v.prompt(media_type).splitlines(),
                                          fromfile=f"{b.name} ({media_type})", tofile=f"{v.name} ({media_type})",
                                          lineterm="", n=1))


# ---------------------------------------------------------------------------------------------
# Scoring
# ---------------------------------------------------------------------------------------------
def label_hits(comparison: pd.DataFrame) -> pd.DataFrame:
    """``evaluate.compare`` output + ``hit``: does the model agree with the reference label?

    Categories / yes-no: same applicability and, when both are applicable, the same value. Numbers: same
    applicability and, when both are applicable, within the feature's tolerance. A missing or unknown
    prediction is a miss. This is the "model agreed on k of n labels" number.
    """
    df = comparison.copy()
    both = (df["applicability_true"] == tx.APPLICABLE) & (df["applicability_pred"] == tx.APPLICABLE)
    is_cat = df["output_type"].isin(CATEGORICAL)
    value_ok = df["correct"].where(is_cat, df["within_tolerance"]).fillna(False).astype(bool)
    df["hit"] = df["applicability_match"].astype(bool) & (value_ok | ~both)
    df["truth"] = df["raw_value_true"].where(df["applicability_true"] == tx.APPLICABLE, df["applicability_true"])
    df["pred"] = df["raw_value_pred"].where(df["applicability_pred"] == tx.APPLICABLE, df["applicability_pred"])
    return df


def attach_evidence(hits: pd.DataFrame, model_rows: pd.DataFrame) -> pd.DataFrame:
    """Add the model's ``evidence`` and ``confidence`` (as ``evidence_pred`` / ``confidence_pred``)."""
    cols = ["creative_id", "feature_name", "evidence"]
    ev = model_rows[cols].rename(columns={"evidence": "evidence_pred"})
    out = hits.merge(ev, on=["creative_id", "feature_name"], how="left")
    if "confidence" in out and "confidence_pred" not in out:
        out = out.rename(columns={"confidence": "confidence_pred"})
    return out


def _metric_rows(g: pd.DataFrame, feature: str, output_types: Sequence[str]) -> list[dict]:
    rows = [{"feature": feature, "metric": "agreement", "value": float(g["hit"].mean()), "n": len(g)},
            {"feature": feature, "metric": "applicability_agreement",
             "value": float(g["applicability_match"].astype(bool).mean()), "n": len(g)}]
    cat = g[g["output_type"].isin(CATEGORICAL)].dropna(subset=["correct"])
    if len(cat) and set(output_types) & set(CATEGORICAL):
        rows.append({"feature": feature, "metric": "accuracy", "value": float(cat["correct"].astype(bool).mean()),
                     "n": len(cat)})
    num = g[~g["output_type"].isin(CATEGORICAL)].dropna(subset=["abs_error"])
    if len(num):
        rows.append({"feature": feature, "metric": "within_tolerance",
                     "value": float(num["within_tolerance"].astype(bool).mean()), "n": len(num)})
        if feature != ALL:  # MAE across features with different units means nothing
            rows.append({"feature": feature, "metric": "mae", "value": float(num["abs_error"].astype(float).mean()),
                         "n": len(num)})
    return rows


def variant_metrics(hits: pd.DataFrame, variant: str, scope: str = "all",
                    creative_ids: Optional[Iterable[str]] = None) -> pd.DataFrame:
    """Per reference source x feature, plus an ``ALL`` rollup: ``agreement`` (every label),
    ``applicability_agreement``, ``accuracy`` (categories, both applicable), ``within_tolerance`` and
    ``mae`` (numbers). Media types are pooled. ``creative_ids`` restricts the labels (e.g. held-out)."""
    df = hits if creative_ids is None else hits[hits["creative_id"].isin(set(creative_ids))]
    out = []
    for src, s in df.groupby("reference_source"):
        for feature, g in s.groupby("feature_name"):
            out += [{"reference_source": src, **r} for r in _metric_rows(g, feature, g["output_type"].unique())]
        out += [{"reference_source": src, **r} for r in _metric_rows(s, ALL, s["output_type"].unique())]
    res = pd.DataFrame(out, columns=["reference_source", "feature", "metric", "value", "n"])
    res.insert(0, "scope", scope)
    res.insert(0, "variant", variant)
    return res.reindex(columns=list(RESULT_COLUMNS))


def with_deltas(results: pd.DataFrame, baseline: str) -> pd.DataFrame:
    """Add ``baseline_variant`` and ``delta_vs_baseline`` (value minus the baseline's value for the same
    scope, reference source, feature and metric; null where the baseline has no such metric)."""
    key = ["scope", "reference_source", "feature", "metric"]
    base = results[results["variant"] == baseline][key + ["value"]].rename(columns={"value": "_base"})
    out = results.merge(base, on=key, how="left")
    out["delta_vs_baseline"] = out["value"] - out["_base"]
    out["baseline_variant"] = baseline
    return out.drop(columns="_base")


def flips(baseline_hits: pd.DataFrame, candidate_hits: pd.DataFrame) -> pd.DataFrame:
    """Per reference label: baseline vs candidate prediction and ``change`` in ``fixed`` (wrong -> right),
    ``broken`` (right -> wrong), ``still_wrong``, ``still_right``; ``pred_changed`` if the prediction
    itself changed (also useful for run-to-run noise between two runs of the same prompt)."""
    key = ["creative_id", "feature_name", "reference_source"]
    b = baseline_hits[key + ["media_type", "truth", "pred", "hit"]]
    c = candidate_hits[key + ["pred", "hit"]]
    df = b.merge(c, on=key, how="outer", suffixes=("_baseline", "_candidate"))
    hb = df["hit_baseline"].fillna(False).astype(bool)
    hc = df["hit_candidate"].fillna(False).astype(bool)
    df["change"] = "still_wrong"
    df.loc[hb & hc, "change"] = "still_right"
    df.loc[~hb & hc, "change"] = "fixed"
    df.loc[hb & ~hc, "change"] = "broken"
    df["pred_changed"] = df["pred_baseline"].fillna("missing") != df["pred_candidate"].fillna("missing")
    return df.sort_values(key).reset_index(drop=True)


def _pct(x: Optional[float]) -> str:
    return "n/a" if x is None or pd.isna(x) else f"{100 * x:.1f}%"


def _pts(x: Optional[float]) -> str:
    return "n/a" if x is None or pd.isna(x) else f"{100 * x:+.1f} pts"


def _get(results: pd.DataFrame, variant: str, scope: str, source: str, feature: str = ALL,
         metric: str = "agreement") -> Optional[pd.Series]:
    r = results[(results["variant"] == variant) & (results["scope"] == scope)
                & (results["reference_source"] == source) & (results["feature"] == feature)
                & (results["metric"] == metric)]
    return None if r.empty else r.iloc[0]


def _flip_list(df: pd.DataFrame, change: str, limit: int = 8) -> str:
    sel = df[df["change"] == change]
    items = [f"{r.creative_id} {r.feature_name} ("
             + (f"{r.pred_baseline} -> {r.pred_candidate}" if r.pred_changed else f"model {r.pred_candidate}")
             + f"; human {r.truth})" for r in sel.itertuples()]
    more = f", +{len(items) - limit} more" if len(items) > limit else ""
    return ", ".join(items[:limit]) + more if items else "none"


def verdict(results: pd.DataFrame, flip_table: pd.DataFrame, *, baseline: str, candidate: str,
            n_creatives: int, n_held_out: int = 0, source: str = "human") -> str:
    """Plain-text readout of candidate vs baseline: headline agreement on the human labels, held-out,
    fixed / broken labels, regression checks on the other reference sources, and the sample-size caveat."""
    lines = []
    b, c = _get(results, baseline, "all", source), _get(results, candidate, "all", source)
    if b is None or c is None:
        return f"{candidate} vs {baseline}: no {source} labels to compare."
    n = int(c["n"])
    lines.append(f"{candidate} vs {baseline} on {n_creatives} {source}-labelled creatives ({n} labels): agreement "
                 f"{_pct(b['value'])} -> {_pct(c['value'])} ({_pts(c['value'] - b['value'])}).")
    hb, hc = _get(results, baseline, "held_out", source), _get(results, candidate, "held_out", source)
    if hb is not None and hc is not None:
        lines.append(f"  held-out ({n_held_out} creatives not used to write the rules, {int(hc['n'])} labels): "
                     f"{_pct(hb['value'])} -> {_pct(hc['value'])} ({_pts(hc['value'] - hb['value'])}).")
    else:
        lines.append("  held-out: none yet: every labelled creative was used to write the rules, so this is "
                     "in-sample. New labels are the real test.")
    f = flip_table[flip_table["reference_source"] == source]
    lines.append(f"  fixed ({(f['change'] == 'fixed').sum()}): {_flip_list(f, 'fixed')}")
    lines.append(f"  regressions ({(f['change'] == 'broken').sum()}): {_flip_list(f, 'broken')}")
    lines.append(f"  still wrong ({(f['change'] == 'still_wrong').sum()}): {_flip_list(f, 'still_wrong')}")
    checks = []
    for src in sorted(set(results["reference_source"]) - {source}):
        rb, rc = _get(results, baseline, "all", src), _get(results, candidate, "all", src)
        if rb is None or rc is None:
            continue
        moved = []
        cur = results[(results["variant"] == candidate) & (results["scope"] == "all")
                      & (results["reference_source"] == src) & (results["metric"] == "agreement")
                      & (results["feature"] != ALL)]
        for r in cur.itertuples():
            d = r.delta_vs_baseline if "delta_vs_baseline" in cur else None
            if d is not None and not pd.isna(d) and abs(d) > 1e-9:
                moved.append(f"{r.feature} {_pts(d)} (n={int(r.n)})")
        fs = flip_table[flip_table["reference_source"] == src]
        churn = f"fixed {(fs['change'] == 'fixed').sum()}, broken {(fs['change'] == 'broken').sum()}"
        checks.append(f"{src}: {_pct(rb['value'])} -> {_pct(rc['value'])} ({_pts(rc['value'] - rb['value'])}, "
                      f"{int(rc['n'])} labels; {churn})"
                      + (f"; moved: {', '.join(moved)}" if moved else "; no feature moved in total"))
    if checks:
        lines.append("  regression check vs other references (same creatives): " + " | ".join(checks))
    lines.append(f"  caveat: {n} labels on {n_creatives} creatives, so one label is {100 / max(n, 1):.1f} pts. "
                 "Treat this as anecdotal: it shows the loop works, it does not prove the prompt is better.")
    return "\n".join(lines)


# ---------------------------------------------------------------------------------------------
# MLflow evaluation (mlflow.genai.evaluate): one record per labelled creative, scored per label
# ---------------------------------------------------------------------------------------------
# The scorer below and the pandas tables above use the same functions (evaluate.compare -> label_hits), so the
# per-label feedback in the MLflow UI and the numbers in prompt_iteration_results always agree.
_PRED_COLS = ("feature_name", "applicability", "raw_value", "numeric_value", "confidence", "evidence")


def _safe(x):
    """JSON-safe scalar: NaN / NA -> None, numpy scalars -> Python."""
    if x is None:
        return None
    if hasattr(x, "item") and not isinstance(x, (str, bytes)):
        x = x.item()
    if isinstance(x, float) and math.isnan(x):
        return None
    try:
        return None if pd.isna(x) else x
    except (TypeError, ValueError):
        return x


def _shown(applicability, raw_value) -> str:
    return str(raw_value) if applicability == tx.APPLICABLE else str(applicability)


REFERENCE_ROWS = "reference_rows"  # the expectation that carries the exact reference rows (a JSON string)


def eval_records(refs: pd.DataFrame, creatives: Sequence[Mapping], held_out_ids: Iterable[str] = ()) -> list[dict]:
    """One ``mlflow.genai.evaluate`` record per creative that has reference labels.

    * ``inputs``: what identifies the creative. The predict function loads the file itself, so no media ever goes
      into a record or a trace.
    * ``expectations``: one readable label per reference, keyed ``<source>.<feature>`` (``human.hook_style`` =
      ``"product_reveal"``, or ``"not_applicable"``), plus ``reference_rows``: the same references as a JSON string
      with applicability, raw and numeric value, which is what the scorer compares (``evaluate.compare``). Values are
      plain strings because an evaluation dataset in Unity Catalog does not keep nested objects.
    * ``tags``: ``held_out`` (human-labelled, not used to write any rule) and the reference sources present.
    """
    held = set(held_out_ids)
    by_id = {c["creative_id"]: c for c in creatives}
    out = []
    for cid, g in refs.groupby("creative_id", sort=True):
        c = by_id.get(cid)
        if c is None:
            continue
        rows = [{"source": r.source, "feature_name": r.feature_name, "applicability": r.applicability,
                 "raw_value": _safe(r.raw_value), "numeric_value": _safe(r.numeric_value)} for r in g.itertuples()]
        exp = {f"{r['source']}.{r['feature_name']}": _shown(r["applicability"], r["raw_value"]) for r in rows}
        exp[REFERENCE_ROWS] = json.dumps(rows, sort_keys=True)
        out.append({"inputs": {"creative_id": cid, "media_type": c["media_type"], "title": c.get("title") or ""},
                    "expectations": exp,
                    "tags": {"held_out": str(cid in held).lower(), "sources": ",".join(sorted(set(g["source"])))}})
    return out


def predict_outputs(rows: Sequence[Mapping], run: Mapping) -> dict:
    """What a predict function returns for one creative (JSON-safe, no media): the labels to read in the MLflow UI,
    the long-format rows the scorer compares, and the run record (status, error, latency, tokens, prompt)."""
    keep = ("status", "error", "latency_s", "video_mode", "prompt_tokens", "completion_tokens", "total_tokens",
            "prompt_version", "prompt_hash")
    return {"labels": {r["feature_name"]: _shown(r["applicability"], r["raw_value"]) for r in rows},
            "rows": [{k: _safe(r.get(k)) for k in _PRED_COLS} for r in rows],
            "run": {k: _safe(run.get(k)) for k in keep}}


def record_hits(inputs: Mapping, outputs: Optional[Mapping], expectations: Mapping, model: str = "") -> pd.DataFrame:
    """``label_hits`` for one evaluation record: the scorer's view of one creative (a failed call is a miss)."""
    rows = expectations.get(REFERENCE_ROWS)
    rows = json.loads(rows) if isinstance(rows, str) else list(rows or [])
    truth = pd.DataFrame([{"creative_id": inputs["creative_id"], "media_type": inputs["media_type"], **r} for r in rows],
                         columns=["creative_id", "media_type", "source", "feature_name", "applicability", "raw_value",
                                  "numeric_value"])
    truth["numeric_value"] = pd.to_numeric(truth["numeric_value"], errors="coerce")
    pred_rows = list((outputs or {}).get("rows") or [])
    pred = pd.DataFrame(pred_rows, columns=list(_PRED_COLS)).assign(creative_id=inputs["creative_id"], model=model)
    pred["numeric_value"] = pd.to_numeric(pred["numeric_value"], errors="coerce")
    hits = label_hits(evaluate.compare(truth, pred))
    return attach_evidence(hits, pred)


def feedback_items(inputs: Mapping, outputs: Optional[Mapping], expectations: Mapping) -> list[dict]:
    """One item per reference label: ``name`` (``human.hook_style``), ``value`` (agrees?) and a ``rationale`` with the
    model's answer and evidence. The MLflow scorer wraps each in a ``Feedback``."""
    hits = record_hits(inputs, outputs, expectations)
    err = ((outputs or {}).get("run") or {}).get("error")
    items = []
    for r in hits.itertuples():
        ev = r.evidence_pred if isinstance(r.evidence_pred, str) and r.evidence_pred else None
        answered = not pd.isna(r.pred) and r.pred != "missing"
        model_says = (f"model: {r.pred}" + (f" ({ev[:160]})" if ev else "")) if answered else \
            f"model: no answer ({err or 'no row for this feature'})"
        items.append({"name": f"{r.reference_source}.{r.feature_name}", "value": bool(r.hit),
                      "rationale": f"{model_says}; {r.reference_source}: {r.truth}"})
    return items


def table_outputs(model_rows: pd.DataFrame) -> dict[str, dict]:
    """``predict_outputs`` for rows already in a table (e.g. production ``creative_fingerprint``): scored with the same
    scorer, without any model call."""
    out = {}
    for cid, g in model_rows.groupby("creative_id", sort=True):
        recs = g.to_dict("records")
        out[cid] = predict_outputs(recs, {"status": "ok", "prompt_version": g["prompt_version"].iloc[0]})
    return out


__all__ = [
    "ALL", "BASELINE", "Exemplar", "PromptVariant", "REFERENCE_ROWS", "RESULT_COLUMNS", "VARIANTS", "attach_evidence", "describe",
    "eval_records", "feedback_items", "flips", "get", "label_hits", "names", "parse_variants", "predict_outputs",
    "prompt_diff", "record_hits", "table_outputs", "variant_metrics", "verdict", "with_deltas",
]

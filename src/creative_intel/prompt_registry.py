"""Prompt versions in the MLflow Prompt Registry (Unity Catalog), and the alias the app and the jobs load.

Why a registry: the prompt is what the human-in-the-loop evaluation improves. Each version is registered, evaluated
against the human labels (notebook 08), and a person moves ``@production`` to the version they trust. The app and the
jobs load ``@production``; the code keeps the taxonomy prompt (``fp-v1``) as the fallback::

    <catalog>.<schema>.fingerprint_prompt          (one prompt, versions are immutable)
      version 1  fp-v1          the taxonomy prompt                aliases: production, fp_v1
      version 2  fp-v2          fp-v1 + 4 Clarification lines      alias:   fp_v2
      version 3  fp-v2-fewshot  fp-v2 + worked examples            alias:   fp_v2_fewshot
      version 4  fp-v3          fp-v1 + 5 Clarification lines      alias:   fp_v3

What a version holds: the full prompt the model reads, as shown for a video (images and still frames get the same
rules; the code builds those forms). What a new version can change: the ``Clarification:`` line under any feature's
rubric, and the ``## Worked examples`` section, which is what a disagreement with the human labels produces. The rest
(definitions, rubrics, allowed labels, the output format) is the data contract in ``taxonomy.py``: the parser, the
tables and the dashboard depend on it.

Every load re-renders the version from its rules and compares the result with the registered text
(:class:`PromptTextMismatch` if they differ: the taxonomy changed, or the text was edited outside the clarifications and
examples). Nothing is ever applied silently.

Who does what:

* :func:`sync` registers each version of ``prompt_variants.py`` whose text is new and points its alias (``fp_v3``) at
  it; ``production`` is created once, on fp-v1. Versions can also be created in the registry UI (copy a version, edit a
  clarification); notebook 08 evaluates them by alias or version number.
* :func:`promote` (or moving the alias in the MLflow UI) changes production: a person's decision.
* Rows carry ``prompt_version`` = the version's ``variant`` tag (``fp-v3``), or ``v<N>`` for an untagged version.
"""

from __future__ import annotations

import difflib
import logging
import re
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, Iterable, Mapping, Optional

from . import fingerprint as fp
from . import prompt_variants as pv
from . import taxonomy as tx

log = logging.getLogger(__name__)

PROMPT_NAME = "fingerprint_prompt"
PRODUCTION = "production"
CODE = "code"          # ResolvedPrompt.source: the code's version (prompt_variants.py), not the registry
REGISTRY = "registry"
SHOWN_AS = "video"     # the form a version is registered in (it describes all 18 features)
# prompt-level tags (shown at the top of the registry page): how the registered text relates to what is sent
PROMPT_TAGS = {
    "forms": "registered as the video form (18 features); images (12) and still frames (15, no audio) are built "
             "from the same clarifications",
    "editable": "Clarification lines and the Worked examples section; the rest comes from taxonomy.py",
    "fallback": "the code's taxonomy prompt (fp-v1) when the registry cannot be read",
}
_FEATURE = re.compile(r"^### (?P<name>[a-z0-9_]+) \(")
_CLAR = "Clarification: "


class PromptTextMismatch(ValueError):
    """A registered text that the code does not render back exactly (see the module docstring)."""


# ---------------------------------------------------------------------------------------------
# Full prompt text <-> rules
# ---------------------------------------------------------------------------------------------
def render(variant: pv.PromptVariant) -> str:
    """The registry template of a code version: its full prompt, as shown for a video."""
    text = variant.prompt(SHOWN_AS)
    if "{{" in text:
        raise ValueError(f"{variant.name}: '{{{{' would be read as a template variable by the registry")
    return text


def _section(text: str, heading: str) -> Optional[str]:
    m = re.search(rf"^## {re.escape(heading)}[^\n]*\n(.*?)(?=^## |\Z)", text, re.S | re.M)
    return m.group(1) if m else None


def parse(template: str) -> tuple[dict[str, str], Optional[str]]:
    """Full prompt text -> ``(rubric_overrides, exemplars)``: the ``Clarification:`` line of each feature and the
    ``## Worked examples`` section. Unknown features or a repeated clarification raise ``ValueError``."""
    features = _section(template, "Features")
    if features is None:
        raise PromptTextMismatch("no '## Features' section: this is not a Creative Fingerprint prompt")
    overrides: dict[str, str] = {}
    current = None
    for line in features.splitlines():
        m = _FEATURE.match(line)
        if m:
            current = m.group("name")
            if current not in tx.FEATURES_BY_NAME:
                raise ValueError(f"unknown feature section '### {current}'")
        elif line.startswith(_CLAR):
            if current is None:
                raise ValueError("a Clarification line before any feature section")
            if current in overrides:
                raise ValueError(f"{current} has more than one Clarification line: merge them into one")
            overrides[current] = line[len(_CLAR):].strip()
    ex = _section(template, "Worked examples")
    return {k: v for k, v in overrides.items() if v}, (ex.strip() or None) if ex is not None else None


def check(template: str, overrides: Mapping[str, str], exemplars: Optional[str], where: str = "") -> None:
    """The registered text must be exactly what the code renders from its rules."""
    rendered = fp.build_prompt(SHOWN_AS, rubric_overrides=dict(overrides) or None, exemplars=exemplars)
    if rendered.strip() == template.strip():
        return
    diff = "\n".join(list(difflib.unified_diff(template.strip().splitlines(), rendered.strip().splitlines(),
                                               "registered", "rendered by the code", lineterm="", n=0))[:12])
    raise PromptTextMismatch(
        f"{where or 'the prompt'} differs from what the code renders from its rules: either the taxonomy changed "
        "since it was registered, or the text was edited outside the Clarification lines and the Worked examples "
        f"section (only those are applied).\n{diff}")


def version_tags(variant: pv.PromptVariant) -> dict[str, str]:
    return {"variant": variant.name, "parent": variant.parent or "none", "prompt_hash": variant.prompt_hash(),
            "base_hash": fp.prompt_hash(), "taxonomy_prompt_version": tx.PROMPT_VERSION,
            "derived_from": ",".join(variant.derived_from) or "none", "n_rules": str(len(variant.rubric_overrides)),
            "n_examples": str(len(variant.exemplars)), "shown_as": SHOWN_AS, "source": "prompt_variants.py"}


def alias_for(variant: str) -> str:
    """The alias that names a version in the registry: ``fp-v2-fewshot`` -> ``fp_v2_fewshot``."""
    return re.sub(r"[^a-z0-9_]", "_", variant.strip().lower())


def uc_name(catalog: str, schema: str, prompt: str = PROMPT_NAME) -> str:
    return f"{catalog}.{schema}.{prompt}"


def version_number(ref: Any) -> Optional[int]:
    """``4``, ``"4"`` or ``"v4"`` -> 4; anything else (an alias or a version name) -> None."""
    s = str(ref).strip().lower()
    s = s[1:] if s.startswith("v") and s[1:].isdigit() else s
    return int(s) if s.isdigit() else None


# ---------------------------------------------------------------------------------------------
# A resolved prompt version: what extraction needs, plus where it came from
# ---------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class ResolvedPrompt:
    variant: str                                  # written as prompt_version on every row
    rubric_overrides: Mapping[str, str] = field(default_factory=dict)
    exemplars: Optional[str] = None
    source: str = CODE                            # "registry" or "code"
    name: Optional[str] = None                    # registry prompt name (catalog.schema.prompt)
    version: Optional[int] = None                 # registry version number
    alias: Optional[str] = None                   # the alias it was loaded by (None: by version number)
    registered_hash: Optional[str] = None         # prompt_hash tag written when the version was registered
    derived_from: tuple = ()                      # creatives its rules were written from (in-sample for them)
    summary: Optional[str] = None                 # commit message
    note: Optional[str] = None

    def __post_init__(self):
        object.__setattr__(self, "rubric_overrides", MappingProxyType(dict(self.rubric_overrides)))
        object.__setattr__(self, "derived_from", tuple(self.derived_from))
        if self.variant == pv.BASELINE and (self.rubric_overrides or self.exemplars):
            raise ValueError(f"a version named {pv.BASELINE!r} must have no rules: it is the taxonomy prompt as is")

    @property
    def uri(self) -> Optional[str]:
        return f"prompts:/{self.name}/{self.version}" if self.name and self.version is not None else None

    @property
    def prompt_hash(self) -> str:
        return fp.prompt_hash(dict(self.rubric_overrides) or None, self.exemplars)

    @property
    def drift(self) -> bool:
        """True if the hash recorded at registration differs from the text rendered now."""
        return bool(self.registered_hash) and self.registered_hash != self.prompt_hash

    def extract_kwargs(self) -> dict:
        """Keyword arguments for ``fingerprint.extract_one`` / ``extract_batch``."""
        return {"rubric_overrides": dict(self.rubric_overrides) or None, "exemplars": self.exemplars,
                "prompt_version": self.variant}

    def prompt(self, media_type: str, duration_s: Optional[float] = None,
               frame_times: Optional[list[float]] = None) -> str:
        return fp.build_prompt(media_type, duration_s, frame_times, rubric_overrides=dict(self.rubric_overrides) or None,
                               exemplars=self.exemplars)

    def diff(self, other: "ResolvedPrompt", media_type: str = SHOWN_AS) -> str:
        """Unified diff of this version's prompt against ``other`` (the whole change)."""
        return "\n".join(difflib.unified_diff(other.prompt(media_type).splitlines(), self.prompt(media_type).splitlines(),
                                              other.variant, self.variant, lineterm="", n=1))

    def describe(self) -> str:
        where = (f"{self.uri}" + (f" (alias {self.alias})" if self.alias else "")) if self.uri else "code (prompt_variants.py)"
        rules = ", ".join(self.rubric_overrides) or "none"
        return (f"{self.variant} from {where}; clarifications: {rules}; examples: {'yes' if self.exemplars else 'no'}; "
                f"prompt hash {self.prompt_hash}" + (f"; written from {', '.join(self.derived_from)}" if self.derived_from
                                                     else "") + (f"; {self.note}" if self.note else ""))

    def to_dict(self) -> dict:
        return {"variant": self.variant, "source": self.source, "name": self.name, "version": self.version,
                "alias": self.alias, "uri": self.uri, "hash": self.prompt_hash, "registered_hash": self.registered_hash,
                "drift": self.drift, "rules": list(self.rubric_overrides), "examples": bool(self.exemplars),
                "derived_from": list(self.derived_from), "summary": self.summary, "note": self.note}


def from_variant(variant: pv.PromptVariant | str, note: Optional[str] = None) -> ResolvedPrompt:
    v = pv.get(variant) if isinstance(variant, str) else variant
    return ResolvedPrompt(v.name, dict(v.rubric_overrides), v.exemplar_text, source=CODE,
                          derived_from=v.derived_from, summary=v.summary, note=note)


def _tag_list(value: Optional[str]) -> tuple:
    return tuple(x.strip() for x in (value or "").split(",") if x.strip() and x.strip() != "none")


def from_version(pv_obj: Any, alias: Optional[str] = None) -> ResolvedPrompt:
    """A registry ``PromptVersion`` (``name``, ``version``, ``template``, ``tags``) -> :class:`ResolvedPrompt`, after
    checking that the code renders its text back exactly."""
    tags = dict(getattr(pv_obj, "tags", None) or {})
    template = pv_obj.template if isinstance(pv_obj.template, str) else str(pv_obj.template)
    where = f"prompts:/{pv_obj.name}/{pv_obj.version}"
    overrides, exemplars = parse(template)
    check(template, overrides, exemplars, where)
    return ResolvedPrompt(tags.get("variant") or f"v{pv_obj.version}", overrides, exemplars, source=REGISTRY,
                          name=pv_obj.name, version=int(pv_obj.version), alias=alias,
                          registered_hash=tags.get("prompt_hash"), derived_from=_tag_list(tags.get("derived_from")),
                          summary=getattr(pv_obj, "commit_message", None))


# ---------------------------------------------------------------------------------------------
# Registry I/O (thin, so the logic above and below is testable without a workspace)
# ---------------------------------------------------------------------------------------------
def _not_found(e: Exception) -> bool:
    text = f"{type(e).__name__} {e}".upper()
    return any(k in text for k in ("NOT_FOUND", "NOTFOUND", "DOES NOT EXIST", "RESOURCE_DOES_NOT_EXIST", "NOT FOUND"))


class Registry:
    """The MLflow Prompt Registry in Unity Catalog, as the identity running this code (``Config`` auth)."""

    def __init__(self, cache_ttl_s: Optional[float] = None):
        import mlflow
        from mlflow import MlflowClient

        mlflow.set_tracking_uri("databricks")
        mlflow.set_registry_uri("databricks-uc")
        self._mlflow = mlflow
        self._client = MlflowClient(tracking_uri="databricks", registry_uri="databricks-uc")
        self.cache_ttl_s = cache_ttl_s

    def versions(self, name: str) -> list:
        out, token = [], None
        try:
            while True:
                page = self._client.search_prompt_versions(name, max_results=100, page_token=token)
                out += list(page)
                token = getattr(page, "token", None)
                if not token:
                    break
        except Exception as e:  # the prompt does not exist yet
            if _not_found(e):
                return []
            raise
        return sorted(out, key=lambda x: int(x.version))

    def register(self, name: str, template: str, commit_message: str, tags: Mapping[str, str]):
        return self._mlflow.genai.register_prompt(name=name, template=template, commit_message=commit_message,
                                                  tags=dict(tags))

    def set_prompt_tag(self, name: str, key: str, value: str) -> None:
        self._client.set_prompt_tag(name, key, value)

    def set_alias(self, name: str, alias: str, version: int) -> None:
        self._mlflow.genai.set_prompt_alias(name=name, alias=alias, version=int(version))

    def set_version_tags(self, name: str, version: int, tags: Mapping[str, str]) -> None:
        """Tags on one version (the gate's verdict, the approval, the promotion; see prompt_gate.py)."""
        for key, value in tags.items():
            self._client.set_prompt_version_tag(name, str(int(version)), key, str(value))

    def version_tags(self, name: str, version: int) -> dict:
        return dict(self._client.get_prompt_version(name, str(int(version))).tags or {})

    def by_alias(self, name: str, alias: str):
        """The version an alias points to, or None if the prompt or the alias does not exist. ``load_prompt``: inside a
        trace this links the version to the trace; inside a run, to the run."""
        return self.load(f"prompts:/{name}@{alias}")

    def by_version(self, name: str, version: int):
        return self.load(f"prompts:/{name}/{int(version)}")

    def load(self, uri: str):
        try:
            return self._mlflow.genai.load_prompt(uri, cache_ttl_seconds=self.cache_ttl_s)
        except Exception as e:
            if _not_found(e):
                return None
            raise


# ---------------------------------------------------------------------------------------------
# Sync, resolve, list, promote
# ---------------------------------------------------------------------------------------------
def sync(name: str, variants: Iterable[pv.PromptVariant], registry: Any, *,
         production_default: str = pv.BASELINE) -> list[dict]:
    """Register every code version whose prompt text is not in the registry yet, and point its alias at it.

    * A version whose ``prompt_hash`` is already registered under the same name is left as it is.
    * A known name with a different text raises ``ValueError``: two texts must never share a ``prompt_version``
      (rows would be mislabelled). Give the changed version a new name instead. If the taxonomy changed, every name
      changes: bump ``taxonomy.PROMPT_VERSION`` and the version names.
    * ``production`` is set to ``production_default`` only if it does not exist. After that only :func:`promote` (or
      the MLflow UI) moves it.

    Returns one row per version: ``variant, version, action, alias, prompt_hash``.
    """
    existing = registry.versions(name)
    by_variant: dict[str, list] = {}
    for x in existing:
        by_variant.setdefault((x.tags or {}).get("variant"), []).append(x)
    report, version_of = [], {}
    for v in variants:
        h = v.prompt_hash()
        same = [x for x in by_variant.get(v.name, []) if (x.tags or {}).get("prompt_hash") == h]
        if same:
            ver, action = int(same[-1].version), "unchanged"
        elif by_variant.get(v.name):
            old = by_variant[v.name][-1]
            raise ValueError(
                f"{v.name}: the prompt text changed since it was registered (version {old.version}, hash "
                f"{(old.tags or {}).get('prompt_hash')}; now {h}). Two texts must not share a name: give the changed "
                f"version a new name in prompt_variants.py (and bump taxonomy.PROMPT_VERSION if the taxonomy changed).")
        else:
            created = registry.register(name, render(v), commit_message=f"{v.name}: {v.summary}"[:500],
                                        tags=version_tags(v))
            ver, action = int(created.version), "registered"
        registry.set_alias(name, alias_for(v.name), ver)
        version_of[v.name] = ver
        report.append({"variant": v.name, "version": ver, "action": action, "alias": alias_for(v.name),
                       "prompt_hash": h})
    if hasattr(registry, "set_prompt_tag"):
        for key, value in PROMPT_TAGS.items():
            registry.set_prompt_tag(name, key, value)
    if registry.by_alias(name, PRODUCTION) is None:
        if production_default not in version_of:
            raise ValueError(f"{production_default} is not among the synced versions, so production cannot be set")
        registry.set_alias(name, PRODUCTION, version_of[production_default])
        report.append({"variant": production_default, "version": version_of[production_default],
                       "action": "production alias created", "alias": PRODUCTION,
                       "prompt_hash": pv.get(production_default).prompt_hash()})
    return report


def resolve(name: str, ref: Any, registry: Any) -> ResolvedPrompt:
    """Load a version by alias (``production``, ``fp_v3``), by a code version's name (``fp-v3``) or by number (``4``,
    ``v4``). Raises ``LookupError`` if it does not exist, :class:`PromptTextMismatch` if its text does not render back."""
    num = version_number(ref)
    if num is not None:
        x, alias = registry.by_version(name, num), None
    else:
        alias = alias_for(str(ref))
        x = registry.by_alias(name, alias)
    if x is None:
        raise LookupError(f"prompts:/{name}{'/' + str(num) if num is not None else '@' + alias} does not exist: run "
                          "prompt_registry.sync (scripts/sync_prompts.py, or notebook 02 / 08)")
    return from_version(x, alias=alias)


def resolve_or_code(name: Optional[str], ref: Any, registry_factory: Any,
                    fallback: str = pv.BASELINE) -> ResolvedPrompt:
    """:func:`resolve`, or the code's ``fallback`` version with a note saying why (the app must keep working when
    the registry cannot be read). The rows then say ``fallback``: what was actually sent."""
    try:
        if not name:
            raise LookupError("no registry prompt name (catalog / schema unknown)")
        return resolve(name, ref, registry_factory())
    except Exception as e:  # noqa: BLE001 - any failure falls back, and says so
        why = f"{type(e).__name__}: {e}"[:300]
        log.warning("prompt registry not used, falling back to the code's %s: %s", fallback, why)
        return from_variant(fallback, note=f"registry not used ({why}); the code's {fallback} is used instead")


def list_versions(name: str, registry: Any) -> list[dict]:
    """Every registered version, newest first, for a picker: ``version, variant, summary, rules, production``."""
    prod = registry.by_alias(name, PRODUCTION)
    prod_v = int(prod.version) if prod is not None else None
    out = []
    for x in registry.versions(name):
        tags = x.tags or {}
        out.append({"version": int(x.version), "variant": tags.get("variant") or f"v{x.version}",
                    "summary": getattr(x, "commit_message", None), "n_rules": tags.get("n_rules"),
                    "derived_from": list(_tag_list(tags.get("derived_from"))), "prompt_hash": tags.get("prompt_hash"),
                    "production": int(x.version) == prod_v})
    return sorted(out, key=lambda r: -r["version"])


def promote(name: str, ref: Any, registry: Any, alias: str = PRODUCTION) -> dict:
    """Point ``alias`` (default ``production``) at a version (by name, alias or number). A person's decision: the
    pipeline extracts with it on its next run; the app's live runs pick it up within its cache time."""
    num = version_number(ref)
    target = registry.by_version(name, num) if num is not None else registry.by_alias(name, alias_for(str(ref)))
    if target is None:
        raise LookupError(f"{ref} is not registered in {name}: run sync first, or give a version number")
    before = registry.by_alias(name, alias)
    registry.set_alias(name, alias, int(target.version))
    return {"alias": alias, "variant": (target.tags or {}).get("variant") or f"v{target.version}",
            "version": int(target.version), "previous_version": int(before.version) if before is not None else None,
            "previous_variant": ((before.tags or {}).get("variant") if before is not None else None)}


__all__ = [
    "CODE", "PRODUCTION", "PROMPT_NAME", "PromptTextMismatch", "REGISTRY", "Registry", "ResolvedPrompt", "SHOWN_AS",
    "alias_for", "check", "from_variant", "from_version", "list_versions", "parse", "promote", "render", "resolve",
    "resolve_or_code", "sync", "uc_name", "version_number", "version_tags",
]

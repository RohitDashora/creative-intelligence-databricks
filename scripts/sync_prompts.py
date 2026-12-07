"""Register the prompt versions of ``src/creative_intel/prompt_variants.py`` in the MLflow Prompt Registry (Unity Catalog).

    .venv/bin/python scripts/sync_prompts.py --profile <profile> --catalog <catalog>
    ... --list                     # show the registered versions and aliases only
    ... --promote fp-v3            # point @production at fp-v3 directly (reset after a demo: --promote fp-v1)
    ... --approve 5 --reason "..." # approve version 5 for the prompt-iteration job (it then promotes it)

Idempotent: a version whose prompt text is already registered is left as it is, and ``@production`` is created
(on fp-v1) only if it does not exist yet. Notebooks 02 and 08 run the same sync, so this script is for setting up
or inspecting from a laptop. Uses your CLI profile (Config auth); no tokens are handled here.
"""

from __future__ import annotations

import argparse
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

from creative_intel import prompt_gate as pg  # noqa: E402
from creative_intel import prompt_registry as pr  # noqa: E402
from creative_intel import prompt_variants as pv  # noqa: E402



def _uc_name(value: str) -> str:
    """argparse type: a plain catalog / schema name (it is interpolated into SQL as a quoted identifier)."""
    import argparse as _ap
    import re as _re
    if not _re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_-]{0,254}", (value or "").strip()):
        raise _ap.ArgumentTypeError(f"not a plain Unity Catalog name (letters, digits, _ or -): {value!r}")
    return value.strip()

def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--profile", required=True, help="Databricks CLI profile (never chosen automatically)")
    ap.add_argument("--catalog", required=True, type=_uc_name)
    ap.add_argument("--schema", default="creative_intelligence_demo", type=_uc_name)
    ap.add_argument("--list", action="store_true", help="only list the registered versions and aliases")
    ap.add_argument("--promote", metavar="VARIANT", help="point @production at this version after syncing")
    ap.add_argument("--approve", metavar="VERSION", type=int,
                    help="approve this version for the prompt-iteration job (tag approval_check=Approved; the job's "
                         "promote task then moves @production when you repair the run)")
    ap.add_argument("--reason", default="", help="with --approve: what you reviewed and why you accept it (required)")
    a = ap.parse_args()

    os.environ["DATABRICKS_CONFIG_PROFILE"] = a.profile
    os.environ.setdefault("MLFLOW_DISABLE_AGENT_HINT", "1")
    name = pr.uc_name(a.catalog, a.schema)
    reg = pr.Registry(cache_ttl_s=0)

    if not a.list:
        for r in pr.sync(name, pv.VARIANTS.values(), reg):
            print(f"  {r['action']:<24} {r['variant']:<14} version {r['version']:<3} @{r['alias']:<14} {r['prompt_hash']}")
    if a.approve is not None:
        from databricks.sdk import WorkspaceClient

        tags = reg.version_tags(name, a.approve)
        if tags.get("gate_passed") != "true":
            print(f"note: version {a.approve} did not pass the gate ({tags.get('gate_reason', 'not evaluated')}); "
                  "approving it anyway is your call")
        me = WorkspaceClient(profile=a.profile).current_user.me().user_name
        reg.set_version_tags(name, a.approve, pg.approval_tags(me, a.reason))
        print(f"approved version {a.approve} ({tags.get('variant', '?')}) as {me}. Now repair the prompt-iteration job "
              "run (Jobs → the run → Repair run): approval_check passes, promote moves @production.")
    if a.promote:
        p = pr.promote(name, a.promote, reg)
        print(f"@production: {p['previous_variant']} (version {p['previous_version']}) -> {p['variant']} "
              f"(version {p['version']}). Re-run the pipeline job to rewrite the stored fingerprints with it.")

    print(f"\n{name}")
    versions = reg.versions(name)
    aliases_of: dict[int, list[str]] = {}
    for alias in [pr.PRODUCTION] + sorted({pr.alias_for((x.tags or {}).get("variant") or "") for x in versions} - {""}):
        target = reg.by_alias(name, alias)  # UC version listings do not include aliases: resolve each one
        if target is not None:
            aliases_of.setdefault(int(target.version), []).append(f"@{alias}")
    for x in versions:
        tags = x.tags or {}
        aliases = ", ".join(aliases_of.get(int(x.version), [])) or "-"
        print(f"  version {x.version:<3} {tags.get('variant', '?'):<14} hash {tags.get('prompt_hash', '?')}  {aliases}")
    prod = pr.resolve(name, pr.PRODUCTION, reg)
    print(f"\nproduction: {prod.describe()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

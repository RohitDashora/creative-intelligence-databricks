"""Workspace-level names that are not inside the demo schema: MLflow experiment paths.

Two deployments in one workspace (a dev and a prod target, or two people) must never share an experiment, a serving
endpoint or a Genie space, because setup writes to them and teardown deletes them. The bundle therefore derives these
names from its own variables (``experiment_prefix``, ``audience_fit_endpoint``, ``genie_title``, all defaulting from
the app name) and passes them to every job. An empty prefix keeps the original paths
(``/Users/<you>/creative-intelligence-<suffix>``), for notebooks run by hand.
"""

from __future__ import annotations

LEGACY_EXPERIMENT_BASE = "creative-intelligence"
EXPERIMENT_SUFFIXES = ("fingerprint-eval", "human-loop", "audience-fit")


def experiment_path(prefix: str | None, user: str, suffix: str) -> str:
    """``<prefix>-<suffix>`` (prefix = a workspace path such as /Users/<you>/<app name>), or the original path."""
    p = (prefix or "").strip().rstrip("-/")
    return f"{p}-{suffix}" if p else f"/Users/{user}/{LEGACY_EXPERIMENT_BASE}-{suffix}"


"""OpenAI-compatible client for Databricks Unity Gateway model services.

Auth comes from the Databricks SDK's unified auth (notebook/job runtime identity,
or a CLI profile when run locally). No token is read or stored here: the SDK
produces fresh auth headers on every request, so long batch runs survive token
refresh.
"""

from __future__ import annotations

from typing import Optional

UNIFIED_CHAT_PATH = "/ai-gateway/mlflow/v1"


def workspace_client(profile: Optional[str] = None):
    from databricks.sdk import WorkspaceClient

    return WorkspaceClient(profile=profile) if profile else WorkspaceClient()


def openai_client(w=None, *, timeout: float = 300.0, max_retries: int = 0, profile: Optional[str] = None):
    """Return an ``openai.OpenAI`` client pointed at the Unity Gateway unified API.

    ``max_retries`` defaults to 0 because ``fingerprint.extract_batch`` owns retries.
    """
    import httpx
    from openai import OpenAI

    w = w or workspace_client(profile)
    cfg = w.config

    class _SdkAuth(httpx.Auth):
        def auth_flow(self, request):
            for key, value in cfg.authenticate().items():
                request.headers[key] = value
            yield request

    return OpenAI(
        api_key="databricks-sdk-auth",  # placeholder; real auth is injected per request
        base_url=cfg.host.rstrip("/") + UNIFIED_CHAT_PATH,
        http_client=httpx.Client(auth=_SdkAuth(), timeout=timeout),
        max_retries=max_retries,
    )

"""Error text that is safe to show in the app.

The app reports failures in place (a step's error, a panel's note) instead of a blank panel, so error text reaches
the browser. Two rules keep that safe:

* ``safe_error`` is the only way an exception becomes user-visible text: the exception type and its message with
  anything that looks like a credential removed (bearer tokens, Databricks personal access tokens, ``token=`` /
  ``password=`` style values, credentials in URLs), cut to a length.
* Unexpected server errors (the app's catch-all handler) return a generic message and an error id only; the
  detail goes to the app log under that id (``unexpected``).
"""

from __future__ import annotations

import logging
import re
import uuid

_REDACT = [
    (re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]{8,}"), "Bearer [redacted]"),
    (re.compile(r"\bdapi[0-9a-f]{20,}\b"), "[redacted]"),
    (re.compile(r"\b(?:dose|dkea)[0-9a-f]{20,}\b"), "[redacted]"),
    (re.compile(r"(?i)\b(access_token|token|password|passwd|secret|client_secret|api_key|apikey)"
                r"(\s*[=:]\s*|\"\s*:\s*\")([^\s&\"',;]+)"), r"\1\2[redacted]"),
    (re.compile(r"(?i)(https?://)[^/\s:@]+:[^/\s@]+@"), r"\1[redacted]@"),
]


def redact(text: str) -> str:
    """``text`` with credential-like substrings replaced by ``[redacted]``."""
    for rx, rep in _REDACT:
        text = rx.sub(rep, text)
    return text


def safe_error(e: BaseException, limit: int = 300) -> str:
    """``"<ExceptionType>: <message>"`` with credentials redacted, at most ``limit`` characters."""
    return redact(f"{type(e).__name__}: {e}")[:limit]


def unexpected(log: logging.Logger, e: BaseException) -> dict:
    """Log an unexpected error with a short id and return the body to send instead of its detail."""
    eid = uuid.uuid4().hex[:12]
    log.error("unexpected error %s", eid, exc_info=(type(e), e, e.__traceback__))
    return {"error": f"Unexpected server error (error id {eid}). The app log has the details.", "error_id": eid}

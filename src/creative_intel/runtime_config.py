"""``app_runtime_config``: ids the setup job creates after the app is deployed.

The app resource is deployed before ``setup`` runs, so the Genie space cannot be an app resource (its id does not
exist yet). Setup records it here; the app reads the table at start (``webapp.settings.with_runtime_config``) when the
matching env var is empty. Keys: see ``KEYS`` and ``webapp.settings.RUNTIME_KEYS``. Plain SQL, so notebooks and tests share it.
"""

from __future__ import annotations

TABLE = "app_runtime_config"
KEYS = ("genie_space_id", "audience_fit_endpoint", "dashboard_id", "labeling_url", "experiment_prefix")


def _q(x: str) -> str:
    return "'" + str(x).replace("\\", "\\\\").replace("'", "\\'") + "'"


def ddl(fq: str) -> str:
    # Several setup tasks each write their own key, so this table is merged into, never replaced.
    return (f"CREATE TABLE IF NOT EXISTS {fq}.{TABLE} (key STRING NOT NULL, value STRING, updated_at TIMESTAMP) "
            "COMMENT 'Ids created by the setup job after the app was deployed (the Genie space); "
            "the app reads them at start'")


def merge(fq: str, values: dict) -> str:
    """One MERGE for the given keys (unknown keys are rejected; None deletes the key)."""
    bad = set(values) - set(KEYS)
    if bad:
        raise ValueError(f"unknown runtime config keys: {sorted(bad)}")
    rows = " UNION ALL ".join(f"SELECT {_q(k)} AS key, {('NULL' if v is None else _q(v))} AS value"
                              for k, v in sorted(values.items()))
    return (f"MERGE INTO {fq}.{TABLE} t USING ({rows}) s ON t.key = s.key "
            "WHEN MATCHED AND s.value IS NULL THEN DELETE "
            "WHEN MATCHED THEN UPDATE SET t.value = s.value, t.updated_at = current_timestamp() "
            "WHEN NOT MATCHED AND s.value IS NOT NULL THEN INSERT (key, value, updated_at) "
            "VALUES (s.key, s.value, current_timestamp())")


def put(spark, fq: str, **values) -> None:
    spark.sql(ddl(fq))
    spark.sql(merge(fq, values))

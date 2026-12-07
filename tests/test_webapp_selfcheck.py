"""Self-check (GET /api/selfcheck), meta.links and the link builder. Mock backend plus small fakes; no workspace.

    .venv/bin/python -m pytest tests/test_webapp_selfcheck.py -q
"""

import os
import sys
import time

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from fastapi.testclient import TestClient  # noqa: E402

from webapp import selfcheck  # noqa: E402
from webapp.backend import build_links  # noqa: E402
from webapp.main import create_app  # noqa: E402
from webapp.mock_backend import MockBackend  # noqa: E402
from webapp.service import Warmup  # noqa: E402
from webapp.settings import READ_TABLES, WRITE_TABLES, Settings  # noqa: E402

VALID = {"ok", "failed", "skipped"}


def _settings(tmp_path, **kw):
    base = dict(use_mock=True, work_dir=str(tmp_path / "work"), uploads_volume="cat.sch.uploads",
                creatives_volume="cat.sch.creatives", genie_space_id="space-test", warehouse_id="wh-1")
    base.update(kw)
    os.makedirs(base["work_dir"], exist_ok=True)
    return Settings(**base)


def _ready_warmup():
    w = Warmup(None, Settings())
    w.state["speech"] = {"status": "ready", "detail": "faster-whisper 1.x base int8 (CPU)"}
    w.state["tempo"] = {"status": "ready", "detail": "librosa 0.10 beat_track"}
    return w


class FakeWorkspace(MockBackend):
    """Looks like RealBackend to the self-check (has query / list_volume / genie_metadata) without a workspace."""

    def __init__(self, settings, fail_table=None, sleep_s=0.0):
        super().__init__(settings, delay_s=0.0)
        self.fail_table, self.sleep_s, self.queries = fail_table, sleep_s, []

    def query(self, statement, params=None):
        import pandas as pd

        self.queries.append(statement)
        time.sleep(self.sleep_s)
        if self.fail_table and f"`{self.fail_table}`" in statement:  # exact name, not the _coverage sibling
            raise RuntimeError("PERMISSION_DENIED: boom")
        return pd.DataFrame({"ok": [1]})

    def list_volume(self, volume_path):
        return f"listed; first entry {volume_path.rsplit('/', 1)[-1]}.mp4"

    def genie_metadata(self):
        return {"space_id": "space-test", "title": "Creative Intelligence", "warehouse_id": "wh-1"}


def _by_id(report):
    return {c["id"]: c for c in report["checks"]}


def test_mock_selfcheck_skips_workspace_checks_and_never_fails(tmp_path):
    s = _settings(tmp_path)
    backend = MockBackend(s, delay_s=0.0)
    c = TestClient(create_app(s, backend, warm=False))
    c.__enter__()
    try:
        r = c.get("/api/selfcheck")
        assert r.status_code == 200
        body = r.json()
        assert body["status"] == "ok" and body["counts"]["failed"] == 0
        assert sum(body["counts"].values()) == len(body["checks"])
        ids = [x["id"] for x in body["checks"]]
        assert len(ids) == len(set(ids))
        for x in body["checks"]:
            assert x["status"] in VALID and x["detail"] and isinstance(x["ms"], int)
        by = _by_id(body)
        assert by["warehouse"]["status"] == "skipped" and "mock" in by["warehouse"]["detail"]
        assert by["volume:uploads"]["status"] == "skipped" and by["genie"]["status"] == "skipped"
        assert by["model"]["status"] == "skipped" and "completion" in by["model"]["detail"]
        for t in READ_TABLES + WRITE_TABLES:
            assert by[f"table:{t}"]["status"] == "skipped"
    finally:
        c.__exit__(None, None, None)


def test_every_declared_read_table_is_checked(tmp_path):
    report = selfcheck.run_selfcheck(FakeWorkspace(_settings(tmp_path)), _settings(tmp_path), _ready_warmup())
    by = _by_id(report)
    for t in READ_TABLES:
        assert f"table:{t}" in by
    assert "table:app_fingerprints" in by  # the insert target is checked too


def test_failures_are_reported_per_check_with_detail(tmp_path):
    s = _settings(tmp_path)
    backend = FakeWorkspace(s, fail_table="fingerprint_eval")
    report = selfcheck.run_selfcheck(backend, s, _ready_warmup())
    by = _by_id(report)
    assert report["status"] == "failed" and report["counts"]["failed"] == 1
    assert by["table:fingerprint_eval"]["status"] == "failed"
    assert "PERMISSION_DENIED: boom" in by["table:fingerprint_eval"]["detail"]
    assert by["table:creative_manifest"]["status"] == "ok"
    assert by["warehouse"]["status"] == "ok" and by["warehouse"]["resource"] == "sql-warehouse"
    assert by["volume:creatives"]["status"] == "ok" and by["volume:creatives"]["resource"] == "creatives-volume"
    assert by["genie"]["status"] == "ok" and "Creative Intelligence" in by["genie"]["detail"]
    assert by["genie"]["resource"] == "genie-space"
    assert by["model"]["status"] == "skipped"
    assert any("SELECT 1 FROM `cat`.`sch`.`fingerprint_eval` LIMIT 1" in q for q in backend.queries)


def test_budget_time_boxes_a_slow_check(tmp_path):
    s = _settings(tmp_path)
    backend = FakeWorkspace(s, sleep_s=2.0)
    t0 = time.monotonic()
    report = selfcheck.run_selfcheck(backend, s, _ready_warmup(), budget_s=0.3)
    elapsed = time.monotonic() - t0
    assert elapsed < 1.5, f"the run must return near its budget, took {elapsed:.2f}s"
    by = _by_id(report)
    assert by["warehouse"]["status"] == "failed" and "budget" in by["warehouse"]["detail"]
    assert report["budget_s"] == 0.3


@pytest.mark.parametrize("state, expected", [
    ({"status": "ready", "detail": "faster-whisper ready"}, "ok"),
    ({"status": "loading", "detail": "downloading"}, "skipped"),
    ({"status": "pending", "detail": None}, "skipped"),
    ({"status": "unavailable", "detail": "disabled (CI_ENABLE_SPEECH=false)"}, "skipped"),
    ({"status": "unavailable", "detail": "whisper model could not be loaded: OSError"}, "failed"),
])
def test_warmup_states_map_to_check_status(tmp_path, state, expected):
    w = Warmup(None, Settings())
    w.state["speech"] = state
    status, _ = selfcheck._warmup(w, "speech")
    assert status == expected


def test_warmup_checks_appear_for_whisper_and_librosa(tmp_path):
    report = selfcheck.run_selfcheck(MockBackend(_settings(tmp_path), delay_s=0.0), _settings(tmp_path), _ready_warmup())
    by = _by_id(report)
    assert by["warmup:speech"]["status"] == "ok" and by["warmup:tempo"]["status"] == "ok"


def test_links_for_a_workspace(tmp_path):
    s = _settings(tmp_path, genie_space_id="gs-1", dashboard_id="dash-1", labeling_url="https://lab.example/x")
    links = build_links("https://ws.example.com/", s, jobs="https://ws.example.com/jobs/7",
                        experiments="https://ws.example.com/ml/experiments/9")
    assert links["workspace"] == "https://ws.example.com"
    assert links["tables"]["creative_manifest"] == "https://ws.example.com/explore/data/cat/sch/creative_manifest"
    assert set(links["tables"]) == set(READ_TABLES) | set(WRITE_TABLES)
    assert links["volumes"] == {"creatives": "https://ws.example.com/explore/data/volumes/cat/sch/creatives",
                                "uploads": "https://ws.example.com/explore/data/volumes/cat/sch/uploads"}
    assert links["genie"] == "https://ws.example.com/genie/rooms/gs-1"
    assert links["dashboard"] == "https://ws.example.com/dashboardsv3/dash-1"
    assert links["labeling_session"] == "https://lab.example/x"
    assert links["jobs"] == "https://ws.example.com/jobs/7"
    assert links["mlflow_experiments"] == "https://ws.example.com/ml/experiments/9"


def test_links_are_null_when_they_cannot_be_built(tmp_path):
    links = build_links(None, _settings(tmp_path))
    assert links["workspace"] is None and links["jobs"] is None and links["mlflow_experiments"] is None
    assert links["genie"] is None and links["dashboard"] is None and links["labeling_session"] is None
    assert all(v is None for v in links["tables"].values()) and links["volumes"] == {"creatives": None, "uploads": None}


def test_labeling_session_falls_back_to_its_table_and_tolerates_failure(tmp_path):
    import pandas as pd

    from webapp.backend import RealBackend

    def real(s, query):  # RealBackend needs no workspace until a call that uses the SDK; query is stubbed here
        rb = RealBackend(s)
        rb.query = query
        return rb

    s = _settings(tmp_path)

    def found(statement, params=None):
        assert "`labeling_session_items`" in statement and "session_url" in statement
        return pd.DataFrame({"session_url": ["https://lab.example/session-1"]})

    def unreadable(statement, params=None):
        raise RuntimeError("PERMISSION_DENIED: labeling_session_items")

    assert real(s, found)._labeling_url() == "https://lab.example/session-1"
    assert real(s, unreadable)._labeling_url() is None
    # the env var wins: the table is not queried at all
    assert real(_settings(tmp_path, labeling_url="https://env.example/x"), unreadable)._labeling_url() == "https://env.example/x"


def test_optional_link_env_vars_are_read(monkeypatch):
    monkeypatch.setenv("CI_GENIE_SPACE_ID", "gs-9")
    monkeypatch.setenv("CI_DASHBOARD_ID", "dash-9")
    monkeypatch.setenv("CI_LABELING_URL", "https://lab.example/9")
    s = Settings.from_env()
    assert (s.genie_space_id, s.dashboard_id, s.labeling_url) == ("gs-9", "dash-9", "https://lab.example/9")


def test_meta_links_on_the_mock_are_nulls(tmp_path):
    s = _settings(tmp_path)
    c = TestClient(create_app(s, MockBackend(s, delay_s=0.0), warm=False))
    c.__enter__()
    try:
        links = c.get("/api/meta", headers={"x-forwarded-email": "x@example.com"}).json()["links"]
        assert links["workspace"] is None and links["volumes"] == {"creatives": None, "uploads": None}
        assert set(links["tables"]) == set(READ_TABLES) | set(WRITE_TABLES)
        assert all(v is None for v in links["tables"].values())
    finally:
        c.__exit__(None, None, None)

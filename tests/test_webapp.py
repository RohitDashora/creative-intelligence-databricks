"""API tests for the Creative Intelligence app with the mock backend (no workspace access).

    .venv/bin/python -m pytest tests/test_webapp*.py -q
"""

import io
import json
import os
import subprocess
import sys
import time

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from fastapi.testclient import TestClient  # noqa: E402
from PIL import Image  # noqa: E402

from creative_intel import measure  # noqa: E402
from webapp.main import create_app  # noqa: E402
from webapp.mock_backend import MockBackend  # noqa: E402
from webapp.settings import Settings  # noqa: E402

USER = {"x-forwarded-email": "planner@example.com"}


def _settings(tmp_path, **kw):
    base = dict(use_mock=True, work_dir=str(tmp_path / "work"), uploads_volume="cat.sch.uploads",
                creatives_volume="cat.sch.creatives", genie_space_id="space-test", warehouse_id="wh-1")
    base.update(kw)
    os.makedirs(base["work_dir"], exist_ok=True)
    return Settings(**base)


@pytest.fixture
def make_client(tmp_path):
    clients = []

    def make(fail=None, **kw):
        s = _settings(tmp_path, **kw)
        backend = MockBackend(s, delay_s=0.0, fail=fail)
        c = TestClient(create_app(s, backend))
        c.__enter__()
        clients.append(c)
        return c, backend, s

    yield make
    for c in clients:
        c.__exit__(None, None, None)


def _png(w=320, h=200, color=(220, 90, 40)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (w, h), color).save(buf, "PNG")
    return buf.getvalue()


def _video(path, seconds=2.0, codec="libx264", ext_args=()):
    cmd = [measure._ffmpeg(), "-hide_banner", "-v", "error", "-y", "-f", "lavfi", "-i",
           f"testsrc2=size=160x120:rate=15:duration={seconds}", "-f", "lavfi", "-i",
           f"sine=frequency=440:duration={seconds}", "-c:v", codec, "-pix_fmt", "yuv420p", "-c:a", "aac",
           "-shortest", *ext_args, str(path)]
    subprocess.run(cmd, check=True, capture_output=True, timeout=120)
    return path.read_bytes()


def _wait(client, run_id, timeout=30):
    deadline = time.time() + timeout
    while time.time() < deadline:
        run = client.get(f"/api/runs/{run_id}").json()
        if run["done"]:
            return run
        time.sleep(0.05)
    raise AssertionError(f"run {run_id} did not finish: {run}")


def _steps(run):
    return {s["key"]: s for s in run["steps"]}


# ---------------------------------------------------------------------------------------------
def test_health_meta_and_identity(make_client):
    c, _, _ = make_client()
    h = c.get("/api/health").json()
    assert h["status"] == "ok" and h["backend"] == "mock"
    m = c.get("/api/meta", headers=USER).json()
    assert m["user"]["email"] == "planner@example.com"
    assert m["app_identity"]["display_name"] == "mock-app-service-principal"
    assert m["prompt_version"] == "fp-v1" and m["measure_version"] == measure.METHOD_VERSION
    assert m["coverage"]["n_evaluated"] == 5 and "5 of 18" in m["coverage"]["text"]
    assert m["config"]["catalog"] == "cat" and m["config"]["schema"] == "sch"
    assert m["config"]["uploads_volume"] == "/Volumes/cat/sch/uploads"
    assert "service principal" in m["auth_note"]


def test_index_and_static_assets(make_client):
    c, _, _ = make_client()
    page = c.get("/")
    assert page.status_code == 200 and "static/app.js" in page.text
    for asset in ("app.js", "app.css", "favicon.svg"):
        assert c.get(f"/static/{asset}").status_code == 200


def test_library_list_detail_and_404(make_client):
    c, _, _ = make_client()
    lib = c.get("/api/library").json()
    assert lib["count"] == 6
    assert {"thumbnail_url", "media_url", "license", "credit"} <= set(lib["items"][0])

    v = c.get("/api/library/MK-0005").json()  # video
    assert v["source"] == "tables"
    groups = v["fingerprint"]["groups"]
    assert len(groups) == 5 and sum(len(g["features"]) for g in groups) == 18
    assert v["evaluation"]["n_reference"] == 6
    assert {r["reference_source"] for r in v["evaluation"]["rows"]} == {"measured", "human"}
    assert sorted(r["reference_source"] for r in v["evaluation"]["rows"]).count("human") == 2  # the mock's people labels
    kpis = [b["kpi"] for b in v["insights"]["kpis"]]
    assert kpis == ["ctr", "cvr", "vcr"]
    # ranked by the audience-fit model's batch scores (audience_fit_scores); drivers still from the affinity table
    assert all(b["ranking_source"] == "model" and len(b["segments"]) == 3 for b in v["insights"]["kpis"])
    assert v["insights"]["fit_source"] == "model @champion v1"

    img = c.get("/api/library/MK-0001").json()
    assert [b["kpi"] for b in img["insights"]["kpis"]] == ["ctr", "cvr"]  # no VCR for images
    audio = next(g for g in img["fingerprint"]["groups"] if g["category"] == "Audio and Voice")
    assert {f["applicability"] for f in audio["features"]} == {"not_applicable"}

    assert c.get("/api/library/CR-9999").status_code == 404


def test_thumbnail_and_media_with_range(make_client):
    c, _, _ = make_client()
    t = c.get("/api/library/MK-0001/thumbnail")
    assert t.status_code == 200 and t.headers["content-type"] == "image/jpeg" and t.content[:3] == b"\xff\xd8\xff"
    vt = c.get("/api/library/MK-0005/thumbnail")
    assert vt.status_code == 200 and vt.content[:3] == b"\xff\xd8\xff"
    part = c.get("/api/library/MK-0005/media", headers={"Range": "bytes=0-99"})
    assert part.status_code == 206 and len(part.content) == 100


def test_upload_image_runs_every_step(make_client):
    c, backend, s = make_client()
    r = c.post("/api/runs", files={"file": ("summer ad.png", _png(), "image/png")}, headers=USER)
    assert r.status_code == 202, r.text
    run = _wait(c, r.json()["run_id"])
    steps = _steps(run)
    assert run["status"] == "done"
    assert all(steps[k]["status"] == "done" for k in steps), steps
    assert all(steps[k]["elapsed_s"] is not None for k in steps)
    assert run["creative"]["volume_path"] == f"/Volumes/cat/sch/uploads/{run['id']}/summer_ad.png"
    assert run["uploaded_by"] == "planner@example.com"
    v = run["view"]
    assert sum(len(g["features"]) for g in v["fingerprint"]["groups"]) == 18
    assert v["fingerprint_run"]["total_tokens"] == 6040 and "6,040 tokens" in steps["fingerprint"]["summary"]
    assert v["evaluation"]["n_reference"] == 1  # an image: only dominant colour tone is measurable
    assert "1 of 18 features" in v["evaluation"]["coverage_note"]
    assert [b["kpi"] for b in v["insights"]["kpis"]] == ["ctr", "cvr"]
    assert v["insights"]["kpis"][0]["ranking_source"] == "model"  # the audience-fit endpoint (@champion)
    assert v["insights"]["fit_source"].startswith("model @champion v1")
    # persisted: result.json in the (mock) uploads volume + table insert
    saved = backend.get_bytes(v["persisted"]["result_json"])
    doc = json.loads(saved)
    assert doc["id"] == run["id"] and len(doc["model_rows"]) == 18
    assert backend.inserted == [(run["id"], 18, "planner@example.com")]
    # preview of the uploaded file
    assert c.get(run["preview_url"].replace("api/", "/api/")).content == _png()
    assert any(x["id"] == run["id"] for x in c.get("/api/runs").json()["runs"])


@pytest.mark.parametrize("name, data, status, text", [
    ("ad.gif", b"GIF89a....", 415, "Unsupported file type"),
    ("ad.mp4", _png(), 415, "content is image"),
    ("ad.png", b"\x89PNG\r\n\x1a\n" + b"\x00" * 64, 422, "cannot be decoded"),
    ("ad.jpg", b"", 422, "empty"),
    ("ad.png", b"not really a png at all", 415, "content check failed"),
])
def test_upload_rejections(make_client, name, data, status, text):
    c, _, _ = make_client()
    r = c.post("/api/runs", files={"file": (name, data, "application/octet-stream")})
    assert r.status_code == status, r.text
    assert text in r.json()["error"]
    assert c.get("/api/runs").json()["runs"] == []


def test_upload_size_limits(make_client):
    c, _, _ = make_client(max_image_bytes=10_000)
    r = c.post("/api/runs", files={"file": ("big.png", _png(1200, 900, (1, 2, 3)) + b"\x00" * 20_000, "image/png")})
    assert r.status_code == 413 and "limit is" in r.json()["error"]


def test_video_duration_limit(make_client, tmp_path):
    c, _, _ = make_client(max_video_s=1.0)
    data = _video(tmp_path / "long.mp4", seconds=2.0)
    r = c.post("/api/runs", files={"file": ("long.mp4", data, "video/mp4")})
    assert r.status_code == 413 and "2.0 s long" in r.json()["error"]


def test_mov_upload_is_transcoded_for_the_model(make_client, tmp_path):
    c, _, _ = make_client()
    data = _video(tmp_path / "clip.mov", seconds=1.5, codec="mpeg4", ext_args=("-f", "mov"))
    r = c.post("/api/runs", files={"file": ("clip.mov", data, "video/quicktime")})
    assert r.status_code == 202, r.text
    run = _wait(c, r.json()["run_id"])
    store = _steps(run)["store"]
    assert store["status"] == "done"
    assert run["creative"]["model_input"]["reason"].startswith("container video/quicktime")
    assert run["creative"]["model_input"]["volume_path"].endswith("/model_input.mp4")
    assert any("transcoded for the model" in n for n in store["notes"])
    assert run["status"] == "done" and [b["kpi"] for b in run["view"]["insights"]["kpis"]] == ["ctr", "cvr", "vcr"]
    preview = c.get(run["preview_url"].replace("api/", "/api/"))
    assert preview.headers["content-type"] == "video/mp4"


def test_fingerprint_failure_is_shown_inline(make_client):
    c, _, _ = make_client(fail={"fingerprint"})
    r = c.post("/api/runs", files={"file": ("ad.png", _png(), "image/png")})
    run = _wait(c, r.json()["run_id"])
    steps = _steps(run)
    assert run["status"] == "failed"
    assert steps["fingerprint"]["status"] == "failed" and "403" in steps["fingerprint"]["error"]
    assert steps["measure"]["status"] == "done"  # independent of the model call
    assert steps["evaluate"]["status"] == "skipped" and steps["insights"]["status"] == "skipped"
    assert steps["persist"]["status"] == "done"
    assert "fingerprint" not in run["view"] and run["view"]["fingerprint_run"]["status"] == "failed"


def test_table_insert_failure_is_a_note_not_a_failure(make_client):
    c, _, _ = make_client(fail={"insert"})
    run = _wait(c, c.post("/api/runs", files={"file": ("ad.png", _png(), "image/png")}).json()["run_id"])
    persist = _steps(run)["persist"]
    assert run["status"] == "done" and persist["status"] == "done"
    assert persist["summary"] == "result.json written (table insert skipped)"
    assert run["view"]["persisted"]["table"]["status"] == "skipped"


def test_volume_write_failure_fails_the_store_step(make_client):
    c, _, _ = make_client(fail={"put"})
    run = _wait(c, c.post("/api/runs", files={"file": ("ad.png", _png(), "image/png")}).json()["run_id"])
    steps = _steps(run)
    assert steps["store"]["status"] == "failed" and "WRITE VOLUME" in steps["store"]["error"]
    assert all(steps[k]["status"] == "skipped" for k in ("fingerprint", "measure", "evaluate", "insights", "persist"))


def test_library_rerun_reports_stability(make_client):
    c, _, _ = make_client()
    r = c.post("/api/library/MK-0005/runs", headers=USER)
    assert r.status_code == 202
    run = _wait(c, r.json()["run_id"])
    assert run["kind"] == "library" and run["status"] == "done"
    assert run["creative"]["library_id"] == "MK-0005"
    st = run["view"]["evaluation"]["stability"]
    assert st["n"] == 18 and 0 <= st["n_same"] <= 18
    assert c.post("/api/library/CR-404/runs").status_code == 404


def test_rerun_an_upload_copies_its_file_into_a_new_run(make_client):
    c, _, _ = make_client()
    first = _wait(c, c.post("/api/runs", files={"file": ("ad.png", _png(), "image/png")}, headers=USER).json()["run_id"])
    r = c.post(f"/api/runs/{first['id']}/rerun", headers=USER)
    assert r.status_code == 202 and r.json()["vs"] == first["id"]
    again = _wait(c, r.json()["run_id"])
    assert again["id"] != first["id"] and again["kind"] == "upload" and again["status"] == "done"
    assert again["creative"]["creative_id"] == again["id"] and again["creative"]["file_name"] == first["creative"]["file_name"]
    assert c.get(f"/api/runs/{again['id']}/media").status_code == 200
    assert c.get(f"/api/runs/{first['id']}").status_code == 200  # the earlier reading is kept


def test_rerun_a_library_run_starts_a_library_run(make_client):
    c, _, _ = make_client()
    first = _wait(c, c.post("/api/library/MK-0005/runs", headers=USER).json()["run_id"])
    r = c.post(f"/api/runs/{first['id']}/rerun", headers=USER)
    assert r.status_code == 202
    again = _wait(c, r.json()["run_id"])
    assert again["kind"] == "library" and again["creative"]["library_id"] == "MK-0005"


def test_rerun_unknown_or_evicted(make_client):
    import shutil
    c, _, _ = make_client()
    assert c.post("/api/runs/UP-nope/rerun").status_code == 404
    first = _wait(c, c.post("/api/runs", files={"file": ("ad.png", _png(), "image/png")}).json()["run_id"])
    shutil.rmtree(os.path.dirname(c.app.state.pipeline.runs.get(first["id"]).local_path))
    r = c.post(f"/api/runs/{first['id']}/rerun")
    assert r.status_code == 410 and "upload it again" in r.json()["detail"]


def _ask_done(c, job_id):
    for _ in range(100):
        job = c.get(f"/api/ask/{job_id}").json()
        if job["status"] != "running":
            return job
        time.sleep(0.05)
    return job


def test_ask_about_this_ad_sends_the_profile_to_genie(make_client):
    c, backend, _ = make_client()
    run = _wait(c, c.post("/api/runs", files={"file": ("ad.png", _png(), "image/png")}).json()["run_id"])
    r = c.post("/api/ask", json={"question": "Which audiences fit this ad?", "run_id": run["id"]})
    assert r.status_code == 202
    job = _ask_done(c, r.json()["job_id"])
    assert job["status"] == "done" and job["question"] == "Which audiences fit this ad?"
    assert job["about"]["run_id"] == run["id"] and job["text"] and job["sql"]
    sent = backend.genie_messages[-1]
    assert sent == job["message"] and sent.startswith("About this ad")
    assert "hook_style=" in sent and "NEW upload" in sent and sent.rstrip().endswith("Question: Which audiences fit this ad?")

    lib = c.post("/api/ask", json={"question": "What should we change?", "creative_id": "MK-0002"})
    assert lib.status_code == 202
    _ask_done(c, lib.json()["job_id"])
    assert "library creative_id MK-0002" in backend.genie_messages[-1]
    assert c.post("/api/ask", json={"question": "Why?", "run_id": "nope"}).status_code == 404
    assert c.post("/api/ask", json={"question": "Why?", "creative_id": "NOPE-1"}).status_code == 404
    assert c.post("/api/planner", json={"creative_id": "MK-0001"}).status_code in (404, 405)  # Ask goes to Genie only


def test_plain_ask_has_no_context(make_client):
    c, backend, _ = make_client()
    job = _ask_done(c, c.post("/api/ask", json={"question": "CTR by channel?"}).json()["job_id"])
    assert job["status"] == "done" and job["message"] is None and job["about"] is None
    assert backend.genie_messages[-1] == "CTR by channel?"


def test_ask_failure_returns_the_error(make_client):
    c, _, _ = make_client(fail={"genie"})
    job = _ask_done(c, c.post("/api/ask", json={"question": "Why?", "creative_id": "MK-0001"}).json()["job_id"])
    assert job["status"] == "error" and "CAN_RUN" in job["error"]


def test_unknown_run_is_404(make_client):
    c, _, _ = make_client()
    r = c.get("/api/runs/UP-missing")
    assert r.status_code == 404 and "not found" in r.json()["detail"]


def test_prompt_versions_and_a_non_production_live_run(make_client):
    c, _, _ = make_client()
    p = c.get("/api/prompts").json()
    assert p["default_alias"] == "production" and p["default"]["variant"] == "fp-v1"
    assert [v["variant"] for v in p["versions"]][:1] == ["fp-v3"] and sum(v["production"] for v in p["versions"]) == 1
    # default: @production
    run = _wait(c, c.post("/api/library/MK-0005/runs", headers=USER).json()["run_id"])
    assert run["view"]["prompt"]["variant"] == "fp-v1" and run["view"]["prompt"]["is_production"] is True
    # a candidate, by version number: rows, run record and request stage all name it
    r = c.post("/api/library/MK-0005/runs", headers=USER, json={"prompt": "4"})
    run = _wait(c, r.json()["run_id"])
    vp = run["view"]["prompt"]
    assert vp["variant"] == "fp-v3" and vp["is_production"] is False and vp["production_variant"] == "fp-v1"
    assert run["view"]["fingerprint_run"]["prompt_version"] == "fp-v3"
    human = [r for r in run["view"]["evaluation"]["rows"] if r["reference_source"] == "human"]
    assert {r["feature_name"] for r in human} == {"hook_style", "core_message_appeal"}  # judged on the people's labels
    assert "human label" in run["view"]["evaluation"]["coverage_note"]
    stages = c.get(f"/api/runs/{run['id']}/stages").json()["stages"]
    assert stages["request"]["prompt_version"] == "fp-v3" and "Clarification:" in stages["request"]["prompt"]
    # an upload with a candidate picked by alias
    r = c.post("/api/runs", headers=USER, files={"file": ("ad.png", _png(), "image/png")}, data={"prompt": "fp_v2"})
    assert r.status_code == 202
    run = _wait(c, r.json()["run_id"])
    assert run["view"]["prompt"]["variant"] == "fp-v2" and run["view"]["prompt"]["is_production"] is False
    assert c.post("/api/library/MK-0005/runs", json={"prompt": "bad value; drop"}).status_code == 400


def test_audience_fit_falls_back_to_statistics(make_client):
    """A cold (scale-to-zero) endpoint or a missing scores table: the statistics-based fit, and a note saying why."""
    c, backend, s = make_client(fail={"audience_fit", "audience_fit_scores"})
    r = c.post("/api/runs", files={"file": ("ad.png", _png(), "image/png")}, headers=USER)
    run = _wait(c, r.json()["run_id"])
    ins = run["view"]["insights"]
    assert run["status"] == "done" and ins["kpis"][0]["ranking_source"] == "live" and ins["fit_source"] == "statistics"
    assert any("audience-fit model unavailable" in n for n in _steps(run)["insights"].get("notes", []) + run.get("notes", [])) \
        or "audience-fit" in json.dumps(run)
    lib = c.get("/api/library/MK-0005").json()
    assert all(b["ranking_source"] == "table" for b in lib["insights"]["kpis"])
    assert lib["insights"]["fit_source"].startswith("statistics")

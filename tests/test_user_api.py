"""User persona API: KPI query building, the metric view's arithmetic, insight wording, Genie ask jobs.

    .venv/bin/python -m pytest tests/test_user_api.py -q
"""

import os
import re
import sys
import time

import pandas as pd
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from fastapi.testclient import TestClient  # noqa: E402

from webapp import user_api as ua  # noqa: E402
from webapp.backend import RealBackend  # noqa: E402
from webapp.main import create_app  # noqa: E402
from webapp.mock_backend import MockBackend  # noqa: E402
from webapp.settings import Settings  # noqa: E402

OUTCOME_WORDS = re.compile(r"\b(costs?|boosts?|works? best|drives?|increases?|improves?|guarantees?)\b", re.I)


@pytest.fixture
def client(tmp_path):
    def make(fail=None):
        s = Settings(use_mock=True, work_dir=str(tmp_path / "work"), warehouse_id="wh-1")
        os.makedirs(s.work_dir, exist_ok=True)
        c = TestClient(create_app(s, MockBackend(s, delay_s=0.0, fail=fail), warm=False))
        c.__enter__()
        made.append(c)
        return c

    made: list = []
    yield make
    for c in made:
        c.__exit__(None, None, None)


def _poll(c, job_id, tries=60):
    for _ in range(tries):
        r = c.get(f"/api/ask/{job_id}").json()
        if r["status"] != "running":
            return r
        time.sleep(0.05)
    raise AssertionError("ask job did not finish")


# ---- query building -----------------------------------------------------------------------------------------------
def test_kpi_sql_binds_filter_values_as_parameters():
    sql, params = ua.kpi_sql("`c`.`s`.campaign_kpis", ["week"], {"brand": "Wonder Bread", "segment": "SEG-GENZ",
                                                                  "channel": "all", "evil": "x"})
    assert "Wonder Bread" not in sql and "SEG-GENZ" not in sql
    assert params == {"brand": "Wonder Bread", "segment": "SEG-GENZ"}
    assert "`Brand` = :brand" in sql and "(`Segment Name` = :segment OR `Segment ID` = :segment)" in sql
    assert "`Week` AS week" in sql and "MEASURE(`CTR`) AS ctr" in sql and sql.rstrip().endswith("ORDER BY week")
    assert "GROUP BY ALL" in sql


def test_kpi_sql_rejects_unknown_dimensions_and_bad_values():
    with pytest.raises(ValueError):
        ua.kpi_sql("t", ["placement; DROP"], {})
    with pytest.raises(ValueError):
        ua.clean_filters({"brand": "x'; DROP TABLE t; --"})
    assert ua.clean_filters({"brand": "  ", "channel": "All", "media_type": "video"}) == {"media_type": "video"}


def test_aggregate_is_ratio_of_sums_without_ctv():
    df = pd.DataFrame([
        {"channel": "ctv", "media_type": "video", "segment": "A", "segment_id": "S1", "impressions": 1000, "clicks": 0,
         "conversions": 1, "spend": 100.0, "revenue": 50.0, "video_starts": 900, "video_completes": 800},
        {"channel": "social", "media_type": "video", "segment": "A", "segment_id": "S1", "impressions": 1000,
         "clicks": 20, "conversions": 2, "spend": 10.0, "revenue": 30.0, "video_starts": 900, "video_completes": 300},
        {"channel": "social", "media_type": "image", "segment": "B", "segment_id": "S2", "impressions": 3000,
         "clicks": 30, "conversions": 1, "spend": 20.0, "revenue": 60.0, "video_starts": 0, "video_completes": 0},
    ])
    t = ua.aggregate(df, ()).iloc[0]
    assert t["ctr"] == pytest.approx(50 / 4000)      # CTV impressions excluded; not the mean of per-row CTRs
    assert t["cpa"] == pytest.approx(30 / 3)         # CTV spend and conversions excluded
    assert t["roas"] == pytest.approx(90 / 30)
    assert t["vcr"] == pytest.approx(1100 / 1800)    # all video placements, CTV included
    assert t["spend"] == pytest.approx(130.0)        # totals keep every channel
    by = ua.aggregate(df, ["channel"]).set_index("channel")
    assert pd.isna(by.loc["ctv", "ctr"])
    seg = ua.aggregate(df, ["segment"], {"segment": "S2"})
    assert list(seg["segment"]) == ["B"]


# ---- shaping ------------------------------------------------------------------------------------------------------


def test_parse_genie_reads_text_query_and_rows():
    msg = {"attachments": [
        {"text": {"content": "Gen Z has the highest CTR."}},
        {"attachment_id": "a1", "query": {"query": "SELECT 1", "description": "CTR by segment"},
         "suggested_questions": {"questions": ["And CPA?"]}}]}
    res = {"statement_response": {"manifest": {"schema": {"columns": [{"name": "segment"}, {"name": "ctr"}]}},
                                  "result": {"data_array": [["Gen Z", "0.016"]] * 80}}}
    out = ua.parse_genie(msg, res)
    assert out["text"] == "Gen Z has the highest CTR." and out["sql"] == "SELECT 1"
    assert out["columns"] == ["segment", "ctr"] and len(out["rows"]) == 50
    assert out["suggested_questions"] == ["And CPA?"]
    assert ua.parse_genie({"attachments": [{"query": {"query": "Q", "description": "D"}}]}, None)["text"] == "D"


# ---- routes (mock backend) ----------------------------------------------------------------------------------------
def test_filters_and_kpis_routes(client):
    c = client()
    f = c.get("/api/filters").json()
    assert f["simulated"] and f["channels"] and f["segments"][0].keys() == {"id", "name"}
    assert f["period"] == {"start": "2026-07-01", "end": "2026-09-28"}
    k = c.get("/api/kpis").json()
    assert k["simulated"] and "campaign_kpis" in k["source"]
    assert [t["key"] for t in k["tiles"]] == ["spend", "impressions", "ctr", "cvr", "cpa", "roas", "vcr"]
    ctr = next(t for t in k["tiles"] if t["key"] == "ctr")
    assert ctr["format"] == "percent" and ctr["note"] == "excl. CTV" and len(ctr["trend"]) == 12  # partial first week dropped
    assert 0 < ctr["value"] < 0.05 and len(k["top_creatives"]) <= 5
    tops = [x["ctr"] for x in k["top_creatives"]]
    assert tops == sorted(tops, reverse=True)
    seg = f["segments"][0]
    g = c.get("/api/kpis", params={"segment": seg["id"], "channel": "social"}).json()
    assert g["filters"] == {"segment": seg["id"], "channel": "social"}
    assert g["tiles"][0]["value"] < k["tiles"][0]["value"]
    assert c.get("/api/kpis", params={"brand": "x';--"}).status_code == 400


def test_dashboard_routes(client):
    c = client()
    p = c.get("/api/dashboard/performance", params={"media_type": "video"}).json()
    assert {r["channel"] for r in p["by_channel"]} == {"ctv", "olv", "social"}
    assert len(p["by_week"]) == 12 and p["by_segment"][0].keys() >= {"segment", "segment_id", "ctr", "cpa"}
    fe = c.get("/api/dashboard/features", params={"kpi": "cpa"}).json()
    assert fe["kpi"] == "cpa" and fe["rows"] and fe["filters_applied"] is True and fe["basis"] == "lift"
    good = [r["good_pct"] for r in fe["rows"]]
    assert good == sorted(good, reverse=True)  # best first in the good direction (CPA: lower is better)
    assert all(r["label"] and "_" not in r["label"] for r in fe["rows"])  # plain language, never raw keys
    fv = c.get("/api/dashboard/features", params={"kpi": "ctr", "media_type": "video"}).json()
    assert fv["basis"] == "vs_selection" and all(r["vs_selection_pct"] is not None for r in fv["rows"])
    af = c.get("/api/dashboard/affinity").json()
    assert af["kpi"] == "ctr" and af["lens"] == "lift_audience" and af["cells"] and af["groups"]
    assert {x["key"] for x in af["cells"]} <= {lv["key"] for lv in af["levels"]}
    ix = c.get("/api/dashboard/affinity", params={"lens": "index", "brand": "Lume"}).json()
    assert ix["filters_applied"] is False and "all data" in ix["note"]
    assert c.get("/api/dashboard/affinity", params={"lens": "nope"}).status_code == 400
    assert c.get("/api/dashboard/affinity", params={"levels": "bogus"}).status_code == 400
    assert c.get("/api/dashboard/nope").status_code == 404
    assert c.get("/api/dashboard/features", params={"kpi": "reach"}).status_code == 400


def test_ask_route_runs_a_genie_job(client):
    c = client()
    assert c.post("/api/ask", json={"question": "hi"}).status_code == 422
    assert c.post("/api/ask", json={"question": "What is MK-0005 about?", "conversation_id": "bad id!"}).status_code == 422
    r = c.post("/api/ask", json={"question": "What is MK-0005 about?"})
    assert r.status_code == 202
    out = _poll(c, r.json()["job_id"])
    assert out["status"] == "done" and out["text"] and out["sql"] and out["columns"] and out["rows"]
    assert out["simulated"] and "SIMULATED" in out["note"] and out["conversation_id"]
    follow = _poll(c, c.post("/api/ask", json={"question": "CTR by channel",
                                               "conversation_id": out["conversation_id"]}).json()["job_id"])
    assert follow["conversation_id"] == out["conversation_id"]
    assert c.get("/api/ask/AQ-missing").status_code == 404


def test_ask_route_reports_genie_errors(client):
    c = client(fail={"genie"})
    out = _poll(c, c.post("/api/ask", json={"question": "CTR by channel"}).json()["job_id"])
    assert out["status"] == "error" and "CAN_RUN" in out["error"]


# ---- real backend Genie call, against a fake REST client ---------------------------------------------------------
class _FakeApi:
    def __init__(self):
        self.calls, self.polls = [], 0

    def do(self, method, path, body=None):
        self.calls.append((method, path, body))
        if path.endswith("/start-conversation"):
            return {"conversation_id": "c1", "message_id": "m1"}
        if path.endswith("/query-result"):
            return {"statement_response": {"manifest": {"schema": {"columns": [{"name": "n"}]}},
                                           "result": {"data_array": [["3"]]}}}
        if "/messages/m1" in path:
            self.polls += 1
            if self.polls < 2:
                return {"status": "EXECUTING_QUERY"}
            return {"status": "COMPLETED", "attachments": [
                {"text": {"content": "Three."}}, {"attachment_id": "a1", "query": {"query": "SELECT 3 AS n"}}]}
        raise AssertionError(path)


def test_real_backend_ask_genie_polls_and_reads_the_result(tmp_path, monkeypatch):
    s = Settings(use_mock=False, work_dir=str(tmp_path), genie_space_id="space-1")
    b = RealBackend(s)
    api = _FakeApi()
    b._w = type("W", (), {"api_client": api})()
    monkeypatch.setattr("webapp.backend.time.sleep", lambda _s: None)
    out = b.ask_genie("How many?")
    assert out["text"] == "Three." and out["sql"] == "SELECT 3 AS n" and out["rows"] == [["3"]]
    assert out["conversation_id"] == "c1" and api.calls[0][1] == "/api/2.0/genie/spaces/space-1/start-conversation"
    assert RealBackend(Settings(use_mock=False, work_dir=str(tmp_path))).ask_genie("x")["error"].startswith("No Genie")


def test_full_weeks_drops_partial_first_and_last_week():
    import pandas as pd
    from webapp import user_api
    weekly = pd.DataFrame({"week": pd.to_datetime(["2026-06-29", "2026-07-06", "2026-09-21", "2026-09-28"]),
                           "spend": [1.0, 7.0, 7.0, 1.0]})
    out = user_api.full_weeks(weekly, {"start": "2026-07-01", "end": "2026-09-28"})
    assert [str(d.date()) for d in out["week"]] == ["2026-07-06", "2026-09-21"]
    assert len(user_api.full_weeks(weekly, None)) == 4  # no period: unchanged


def test_function_results_get_an_app_summary():
    from webapp import user_api
    cols = ["creative_id", "title", "brand", "product_category", "media_type", "duration_s", "hook_style",
            "core_message_appeal", "talent_presence", "context_setting", "cta_mechanism", "audio_architecture",
            "simulated_impressions", "simulated_ctr_pct", "simulated_spend_usd"]
    row = ["CR-0005", "Klear Floor Wax", "Klear", "household", "video", "30", "none", "functional_benefit",
           "single_person", "home_indoor", "verbal", "voiceover_music", "1200000", "0.61", "18000"]
    msg = {"attachments": [{"query": {"query": "SELECT * FROM `c`.`s`.`creative_profile`(creative_id => 'CR-0005')"}}]}
    out = user_api.parse_genie(msg, {"statement_response": {"manifest": {"schema": {"columns": [{"name": c} for c in cols]}},
                                                            "result": {"data_array": [row]}}})
    assert out["text_source"] == "app" and out["text"].startswith("CR-0005 is “Klear Floor Wax”")
    assert "functional benefit" in out["text"] and "(simulated)" in out["text"] and "none" not in out["text"].split("It")[0]
    seg_cols = ["segment_name", "kpi", "lens", "lens_rank", "feature_name", "feature_value", "lift_pct", "n_creatives"]
    seg_rows = [["Gen Z", "ctr", "works_best", "1", "hook_style", "product_reveal", "22.0", "9"],
                ["Gen Z", "ctr", "avoid", "1", "cta_mechanism", "none", "-12.0", "11"]]
    t = user_api.summarize_function_result("SELECT * FROM top_features_for_segment('Gen Z','ctr')", seg_cols, seg_rows)
    assert t.startswith("In the simulated data, for Gen Z on CTR") and "+22%" in t and "not causes" in t
    assert user_api.summarize_function_result("SELECT 1", ["a"], [["1"]]) is None


def test_overview_panels_read_the_metric_views(client):
    c = client()
    k = c.get("/api/kpis").json()
    assert k["period_key"] == "all" and k["comparison"] is None  # one quarter in the mock: no delta, no error
    assert all("delta_pct" in t for t in k["tiles"])
    lib = c.get("/api/library-stats").json()
    assert lib["creatives"] == lib["videos"] + lib["images"] and lib["features_total"] == 18
    ch = c.get("/api/overview/choices", params={"kpi": "ctr"}).json()
    assert ch["kpi"] == "ctr" and (ch["better"] or ch["worse"])
    assert all(r["better"] for r in ch["better"]) and not any(r["better"] for r in ch["worse"])
    at = c.get("/api/overview/attention", params={"kpi": "cpa"}).json()
    assert at["lower_is_better"] and (at["under"] or at["over"])
    assert all(x["good_pct"] < 0 for x in at["under"]) and all(x["good_pct"] > 0 for x in at["over"])
    au = c.get("/api/overview/audiences", params={"kpi": "ctr"}).json()
    assert au["rows"] and any(r["trait"] for r in au["rows"])
    assert c.get("/api/overview/choices", params={"kpi": "reach"}).status_code == 400
    m = c.get("/api/dashboard/affinity", params={"levels": "hook_style=none,cta_mechanism=verbal"}).json()
    assert {x["key"] for x in m["cells"]} <= {"hook_style=none", "cta_mechanism=verbal"}


def test_periods_compare_the_latest_quarter_with_the_previous_one():
    from webapp import insight_views as iv
    p = iv.resolve_period(None, {"start": "2026-07-01", "end": "2026-12-31"})
    assert p["key"] == "compare" and p["quarter"] == "2026-Q4" and p["previous"]["key"] == "2026-Q3"
    assert [o["key"] for o in p["options"]] == ["compare", "2026-Q3", "2026-Q4", "all"]
    assert iv.resolve_period("2026-Q3", {"start": "2026-07-01", "end": "2026-12-31"})["dates"] == ("2026-07-01", "2026-09-30")
    one = iv.resolve_period("compare", {"start": "2026-07-01", "end": "2026-09-28"})
    assert one["key"] == "all" and one["previous"] is None
    t = iv.compare_tiles([{"key": "cpa", "value": 90.0, "higher_is_better": False},
                          {"key": "ctr", "value": 0.012, "higher_is_better": True}], {"cpa": 100.0, "ctr": 0.010})
    assert t[0]["delta_pct"] == -10.0 and t[0]["delta_good"] is True and t[1]["delta_good"] is True


def test_metric_view_sql_binds_every_value():
    from webapp import insight_views as iv
    sql, params = iv.mv_sql("c.s.feature_performance_metrics", [("feature", "Feature")], [("lift", "CTR Lift")],
                            {"brand": "Lume", "segment": "Gen Z"}, "2026-Q4", ["hook_style=none"])
    assert "Lume" not in sql and "Gen Z" not in sql and "2026-Q4" not in sql and "none" not in sql
    assert params == {"brand": "Lume", "segment": "Gen Z", "quarter": "2026-Q4", "f0": "hook_style", "l0": "none"}
    assert iv.clean_levels("hook_style=none, direct_camera_engagement=true") == ["hook_style=none",
                                                                                 "direct_camera_engagement=true"]
    for bad in ("nofeature=x", "hook_style=a;drop", "hook_style"):
        try:
            iv.clean_levels(bad)
            raise AssertionError(bad)
        except ValueError:
            pass
    assert iv.phrase("cta_mechanism", "none") == "No call to action"
    assert iv.phrase("talent_presence", "something_new") == "Talent Presence: something new"


def test_overview_wording_makes_no_outcome_claims(client):
    """The honesty rule on the Overview panels: every text the API writes describes an association in simulated data,
    never an outcome ("costs", "boosts", "works best", ...)."""
    import json as _json
    c = client()
    for url in ("/api/overview/choices", "/api/overview/attention", "/api/overview/audiences"):
        j = c.get(url).json()
        assert j["simulated"], url
        text = _json.dumps(j)
        assert not OUTCOME_WORDS.search(text), (url, OUTCOME_WORDS.search(text).group(0))

"""Static checks of the User persona front end (persona switch, Overview, Analyze, Dashboard, Demo routes).

The pages are vanilla JS with no build step; these tests check the wiring that would silently break them: every
script and stylesheet is referenced and exists, the routes are registered, the engineer routes are untouched, the
theme stays on its tokens, and the honesty rules (SIMULATED stamps, AI-generated labels) are in the markup.
"""

from __future__ import annotations

import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

STATIC = os.path.join(os.path.dirname(__file__), "..", "src", "webapp", "static")
USER_JS = ["js/persona.js", "js/charts.js", "js/user_overview.js", "js/user_analyze.js", "js/user_dashboard.js"]
USER_CSS = ["css/user.css"]
ARCH_FILES = ["js/archmap.js", "js/architecture.js", "css/archmap.css"]  # the Architecture page, always shipped
# optional modules: none in this copy
OPTIONAL = [rel for rel in ("js/demo.js", "css/demo.css") if os.path.isfile(os.path.join(STATIC, rel))]


def read(rel: str) -> str:
    with open(os.path.join(STATIC, rel), encoding="utf-8") as fh:
        return fh.read()


def test_every_user_file_is_referenced_and_exists():
    html = read("index.html")
    for rel in USER_JS + USER_CSS + ARCH_FILES + OPTIONAL:
        assert os.path.isfile(os.path.join(STATIC, rel)), rel
        assert f'static/{rel}"' in html, f"index.html does not load {rel}"
    for rel in ("js/demo.js", "css/demo.css"):
        if rel not in OPTIONAL:
            assert f"static/{rel}" not in html, f"index.html loads {rel}, which is not in this build"
    # page modules load before app.js (the router reads window.CI_PAGES / CI_PERSONA at call time, app.js boots last)
    scripts = USER_JS + ["js/archmap.js", "js/architecture.js"] + [r for r in OPTIONAL if r.endswith(".js")] + ["app.js"]
    order = [html.index(f"static/{rel}") for rel in scripts]
    assert order == sorted(order)


def test_user_and_architecture_routes_are_registered():
    app = read("app.js")
    for route in ("overview", "analyze", "dashboard", r"demo\\/architecture"):
        assert re.search(rf"#\\/{route}", app), route
    for page in ("overview", "analyze", "dashboard", "architecture"):
        assert f"P.{page}" in app, page
    assert "window.CI_ROUTES" in app  # optional modules register their own routes
    assert "window.CI_PAGES.architecture" in read("js/architecture.js")
    assert "window.CI_PAGES.overview" in read("js/user_overview.js")
    assert "window.CI_PAGES.analyze" in read("js/user_analyze.js")
    assert "window.CI_PAGES.dashboard" in read("js/user_dashboard.js")


def test_engineer_routes_are_unchanged():
    app = read("app.js")
    assert r"#\/(library|tour|run)\/([^/?#]+)" in app
    assert 'h.startsWith("#/runs")' in app and 'h.startsWith("#/how")' in app
    persona = read("js/persona.js")
    assert '"#/home"' in persona and "home|library|tour|run|runs|how" in persona


def test_persona_defaults_to_user_and_switch_lives_in_the_email_chip():
    persona = read("js/persona.js")
    assert 'localStorage.getItem(KEY) === "engineer" ? "engineer" : "user"' in persona  # default user
    assert 'data-persona="${k}"' in persona and "View as" in persona
    assert 'id="who"' in read("index.html")  # the chip renders into the existing identity slot, top right


def test_user_css_uses_theme_tokens_only():
    css = "\n".join(read(rel) for rel in USER_CSS + ["js/charts.js"])
    assert not re.findall(r"#[0-9A-Fa-f]{3,8}\b", css), "new hex colours: use the app.css :root tokens"


def test_honesty_labels_are_in_the_markup():
    ov, an, dash = read("js/user_overview.js"), read("js/user_analyze.js"), read("js/user_dashboard.js")
    assert "SIMULATED campaign results — the creatives are real" in ov  # one labelled band around the KPI numbers
    assert "simstamp" in ov and ov.count("${SIM()}") >= 3            # one stamp per panel title (choices, attention, audiences)
    assert "About this data" in ov and "Ask anything ✦" in ov       # the method in a popover; Genie in a side panel
    assert "function askPanelHTML" in ov and "askPanelHTML," in ov     # the side panel is shared with Analyze
    assert "AI-generated · simulated data · verify" in ov             # every Genie answer
    assert "How this was answered" in ov                              # the Genie query, collapsed
    assert an.count("U().SIM()") >= 2 and "Who it's for" in an and "What to change" in an  # one stamp per simulated section
    assert "In the simulated data" in an and "recommend-only" in an    # suggestions are worded as associations
    assert dash.count("SIM(") >= 4 and "simulated" in dash.lower()
    for label in ("At a glance", "What's in it", "Opening & visuals", "Brand", "People", "Message & CTA", "Sound", "because",
                  "held back by", "AI-generated · verify", "Ask about this ad ✦", "↻ Re-analyze", "The saved profile isn't changed"):
        assert label in an, label
    assert "Open the full AI/BI dashboard ↗" in dash


def test_user_pages_hide_the_wiring():
    an = read("js/user_analyze.js")
    for internal in ("prompt_version", "tokens", "stage_status", "promptPickerHTML"):
        assert internal not in an, internal


def test_index_serves_the_user_shell(tmp_path):
    from fastapi.testclient import TestClient
    from webapp.main import create_app
    from webapp.mock_backend import MockBackend
    from webapp.settings import Settings

    os.makedirs(tmp_path / "work", exist_ok=True)
    s = Settings(use_mock=True, work_dir=str(tmp_path / "work"), uploads_volume="cat.sch.uploads",
                 creatives_volume="cat.sch.creatives", genie_space_id="space-test", warehouse_id="wh-1")
    with TestClient(create_app(s, MockBackend(s, delay_s=0.0))) as c:
        html = c.get("/").text
        for rel in USER_JS + USER_CSS:
            assert re.search(rf'static/{re.escape(rel)}\?v=\d+"', html), rel
            assert c.get(f"/static/{rel}").status_code == 200, rel


def test_analyze_is_a_split_workspace_with_the_ask_panel_and_re_analyze():
    an, css = read("js/user_analyze.js"), read("css/user.css")
    assert 'class="ua-layout"' in an and 'class="ua-rail"' in an and ".ua-rail { position: sticky" in css
    assert "U().askPanelHTML(" in an and "U().openAskPanel(" in an and "askBox(" not in an  # no inline ask box any more
    assert "api/library/${encodeURIComponent(id)}/runs" in an and "/rerun`" in an           # library and run re-analyze
    assert "?vs=${encodeURIComponent(rerun.vs)}" in an and "function diffFeatures" in an
    assert "features differ from the" in an and "slightly differently each time" in an      # the honest re-read banner

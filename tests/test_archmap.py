"""The interactive architecture (src/webapp/static/js/archmap.js) and its built sheets (src/webapp/static/arch).

The data model is checked through node (archmap.js exports it under node): every edge joins two nodes, every node says
what it is, why it matters and where to show it, every "show" target is an app route or a real meta.links key, every
tab's sheet exists and every card on it maps to a node, and the walk and the loops only point at cards that are on
their tab's sheet. The sheets themselves are generated, layout-checked SVGs committed as built.
"""

from __future__ import annotations

import glob
import json
import os
import re
import shutil
import subprocess
import sys

import pytest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))
STATIC = os.path.join(ROOT, "src", "webapp", "static")
ARCH = os.path.join(STATIC, "arch")

from webapp.settings import EXPERIMENTS, JOBS, READ_TABLES, WRITE_TABLES  # noqa: E402

ROUTES = re.compile(r"^#/(overview|analyze(/library/CR-\d{4})?|dashboard(/(performance|features|affinity))?|home|how|runs|"
                    r"tour/CR-\d{4}|library/CR-\d{4}|demo/architecture(/[a-z_]+){0,2})$")
LINK_KEYS = ({"workspace", "labeling_session", "genie", "dashboard", "mlflow_experiments", "prompt", "jobs", "model", "serving"}
             | {f"jobs_by.{k}" for k in JOBS} | {f"experiments_by.{k}" for k in EXPERIMENTS}
             | {f"tables.{t}" for t in READ_TABLES + WRITE_TABLES} | {"volumes.creatives", "volumes.uploads"})


@pytest.fixture(scope="module")
def arch():
    node = shutil.which("node")
    if not node:
        pytest.skip("node not installed")
    out = subprocess.check_output([node, "-e", "const a=require('./src/webapp/static/js/archmap.js');"
                                   "process.stdout.write(JSON.stringify({NODES:a.NODES,EDGES:a.EDGES,LANES:a.LANES,"
                                   "TABS:a.TABS,LOOPS:a.LOOPS,WALK:a.WALK,JOBS_INFO:a.JOBS_INFO,ENGINES:a.ENGINE_KINDS}))"], cwd=ROOT)
    return json.loads(out)


def sheet(file):
    with open(os.path.join(ARCH, file + ".json"), encoding="utf-8") as fh:
        side = json.load(fh)
    with open(os.path.join(ARCH, file + ".svg"), encoding="utf-8") as fh:
        return side, fh.read()


def test_every_edge_joins_two_nodes_and_every_node_is_complete(arch):
    ids = {n["id"] for n in arch["NODES"]}
    assert len(ids) == len(arch["NODES"]), "duplicate node id"
    lanes = {l["id"] for l in arch["LANES"]}
    for e in arch["EDGES"]:
        assert e["from"] in ids and e["to"] in ids, e
        assert e["kind"] in ("data", "control", "loop") and e["label"]
    for n in arch["NODES"]:
        assert n["lane"] in lanes and n["engine"] in arch["ENGINES"], n["id"]
        assert n["what"] and n["why"] and n["show"], n["id"]
        assert all(j in arch["JOBS_INFO"] for j in n["jobs"]), n["id"]


def test_every_show_target_is_a_route_or_a_links_key(arch):
    targets = [t for n in arch["NODES"] for _, t in n["show"]] + [t for l in arch["LANES"] for _, t in l["show"]]
    for t in targets:
        assert ROUTES.match(t) if t.startswith("#/") else t in LINK_KEYS, t
    for j in arch["JOBS_INFO"].values():
        assert j["link"] is None or j["link"] in LINK_KEYS, j


def test_every_tab_has_its_sheet_and_every_card_maps_to_a_node(arch):
    ids = {n["id"] for n in arch["NODES"]}
    for t in arch["TABS"]:
        side, svg = sheet(t["file"])
        cards = set(side["cards"])
        for key in cards:
            assert t["cards"].get(key, key) in ids, (t["id"], key)
            assert f'data-node="{key}"' in svg, (t["id"], key)
        for _, keys in t["sections"]:
            assert set(keys) <= cards, (t["id"], set(keys) - cards)
        # every card box is clickable and every route is annotated with its ends from the kit's model
        assert len(re.findall(r'<rect[^>]*data-k="card"[^>]*data-node=', svg)) == len(cards)
        routes = re.findall(r'<path[^>]*data-k="route"[^>]*>', svg)
        assert routes and all("data-cls=" in r for r in routes), t["id"]
        for r in side["routes"]:
            assert r["from"] in cards and r["to"] in cards, (t["id"], r)


def test_walk_and_loops_point_at_cards_on_their_tab(arch):
    tabs = {t["id"]: set(sheet(t["file"])[0]["cards"]) for t in arch["TABS"]}
    assert 6 <= len(arch["WALK"]) <= 10
    for w in arch["WALK"]:
        assert set(w["nodes"]) <= tabs[w["tab"]], (w["title"], set(w["nodes"]) - tabs[w["tab"]])
    for loop in arch["LOOPS"]:
        for tab, key, text in loop["steps"]:
            assert key in tabs[tab] and text, (loop["id"], tab, key)


def test_simulated_wording_on_performance_nodes(arch):
    by = {n["id"]: n for n in arch["NODES"]}
    for nid in ("campaign_sim", "campaign_perf", "insights", "fit_train", "fit_scores"):
        assert "SIMULATED" in by[nid]["what"] or "SIMULATED" in by[nid]["sub"], nid


@pytest.mark.skipif(not os.path.isdir(os.path.join(ROOT, "docs", "architecture", "src")),
                    reason="the diagram generators are not included (the built SVGs are)")
def test_published_sheets_match_the_generators():
    gens = sorted(os.path.basename(p) for p in glob.glob(os.path.join(ROOT, "docs", "architecture", "src", "*.py"))
                  if not os.path.basename(p).startswith("_"))
    outs = []
    for g in gens:
        src = open(os.path.join(ROOT, "docs", "architecture", "src", g), encoding="utf-8").read()
        outs.append(re.search(r'^OUTPUT = "([^"]+)"', src, re.M).group(1))
    for o in outs:
        assert os.path.isfile(os.path.join(ROOT, "docs", "architecture", o)), o          # gated SVG for the docs
        assert os.path.isfile(os.path.join(ARCH, o)), o                                  # annotated copy for the app
        assert os.path.isfile(os.path.join(ARCH, o.replace(".svg", ".json"))), o


def test_index_loads_archmap_before_the_architecture_page():
    html = open(os.path.join(STATIC, "index.html"), encoding="utf-8").read()
    assert 'static/css/archmap.css' in html
    assert html.index("static/js/archmap.js") < html.index("static/js/architecture.js") < html.index("static/app.js")

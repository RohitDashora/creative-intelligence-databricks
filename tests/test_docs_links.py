"""The GitHub docs (README.md, docs/*.md) stay whole: every relative link and image resolves, anchors into a page exist,
every image has alt text, the doc images stay inside their size budget, and the SVGs they embed are static (no script,
no external resource), as GitHub renders them."""

from __future__ import annotations

import glob
import os
import re

import pytest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
PAGES = [os.path.join(ROOT, "README.md")] + sorted(glob.glob(os.path.join(ROOT, "docs", "*.md")))
LINK = re.compile(r"(!?)\[([^\]]*)\]\(([^)\s]+)\)")
IMG_DIR = os.path.join(ROOT, "docs", "img")
MAX_IMAGE_BYTES = 150 * 1024
MAX_TOTAL_BYTES = 3 * 1024 * 1024


def _strip_code(text: str) -> str:
    """Links inside fenced or inline code are not links."""
    text = re.sub(r"```.*?```", "", text, flags=re.S)
    return re.sub(r"`[^`\n]*`", "", text)


def _slug(heading: str) -> str:
    """GitHub's heading anchor: lower case, punctuation dropped, spaces to hyphens."""
    s = heading.strip().lower()
    s = re.sub(r"[^\w\- ]", "", s)
    return s.replace(" ", "-")


def _anchors(path: str) -> set[str]:
    text = re.sub(r"```.*?```", "", open(path, encoding="utf-8").read(), flags=re.S)
    return {_slug(m.group(1)) for m in re.finditer(r"^#{1,6}\s+(.+?)\s*$", text, re.M)}


def _links(path: str):
    for m in LINK.finditer(_strip_code(open(path, encoding="utf-8").read())):
        yield m.group(1) == "!", m.group(2), m.group(3)


@pytest.mark.parametrize("page", PAGES, ids=lambda p: os.path.relpath(p, ROOT))
def test_every_relative_link_and_image_resolves(page):
    problems = []
    for is_img, text, target in _links(page):
        if re.match(r"^(https?:|mailto:)", target):
            assert not is_img, f"{page}: images must be committed files, not remote ({target})"
            continue
        assert not target.startswith("/"), f"{page}: use relative links ({target})"
        file, _, anchor = target.partition("#")
        dest = os.path.normpath(os.path.join(os.path.dirname(page), file)) if file else page
        if not os.path.exists(dest):
            problems.append(f"missing: {target}")
            continue
        if anchor and dest.endswith(".md") and anchor not in _anchors(dest):
            problems.append(f"no heading for #{anchor} in {os.path.relpath(dest, ROOT)}")
        if is_img and not text.strip():
            problems.append(f"image without alt text: {target}")
    assert not problems, f"{os.path.relpath(page, ROOT)}: " + "; ".join(problems)


@pytest.mark.skipif(not os.path.isdir(IMG_DIR), reason="no docs/img (no creative images included)")
def test_doc_images_stay_inside_the_budget():
    files = [f for f in glob.glob(os.path.join(IMG_DIR, "*")) if os.path.isfile(f)]
    assert files, "docs/img is empty"
    big = {os.path.basename(f): os.path.getsize(f) for f in files if os.path.getsize(f) > MAX_IMAGE_BYTES}
    assert not big, f"over {MAX_IMAGE_BYTES // 1024} KB: {big}"
    assert sum(os.path.getsize(f) for f in files) <= MAX_TOTAL_BYTES


def test_every_doc_image_is_used():
    used = set()
    for page in PAGES:
        for _, _, target in _links(page):
            used.add(os.path.normpath(os.path.join(os.path.dirname(page), target.partition("#")[0])))
    unused = [os.path.basename(f) for f in glob.glob(os.path.join(IMG_DIR, "*")) if os.path.normpath(f) not in used]
    assert not unused, f"docs/img files no page uses: {unused}"


def test_embedded_svgs_are_static():
    svgs = set()
    for page in PAGES:
        for is_img, _, target in _links(page):
            if target.endswith(".svg") and not target.startswith("http"):
                svgs.add(os.path.normpath(os.path.join(os.path.dirname(page), target)))
    assert svgs
    for svg in sorted(svgs):
        text = open(svg, encoding="utf-8").read()
        assert "<script" not in text.lower(), svg
        external = [u for u in re.findall(r'(?:href|src)="(https?://[^"]+)"', text)]
        assert not external, f"{svg}: external resources {external[:3]}"

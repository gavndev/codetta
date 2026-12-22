"""The guides: the list of every feature stays complete, and links between pages lead somewhere."""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
DOCS = ROOT / "docs"
GLANCE = "Every feature at a glance"


def anchors(text: str) -> set[str]:
    """The addresses GitHub gives a page's headings."""
    text = re.sub(r"^```.*?^```", "", text, flags=re.DOTALL | re.MULTILINE)
    return {re.sub(r"[^\w\- ]", "", h.strip().lower()).replace(" ", "-") for h in re.findall(r"^#{1,6} +(.+)$", text, re.MULTILINE)}


def test_every_section_of_the_features_page_is_in_its_list():
    """The list at the top of docs/features.md says everything Codetta does: a new section needs its line
    there (and so does a new feature, section or not)."""
    text = (DOCS / "features.md").read_text("utf-8")
    top, _, rest = text.partition(f"## {GLANCE}")
    listed = rest.partition("\n## ")[0]
    links = set(re.findall(r"\]\(#([^)]+)\)", listed))
    missing = {a for a in anchors("\n".join(re.findall(r"^## .+$", rest.partition("\n## ")[1].strip() + " " + rest.partition("\n## ")[2], re.MULTILINE)))} - links
    assert not missing, f"not in the list: {sorted(missing)}"
    lines = [x for x in listed.splitlines() if x.startswith("- ")]
    assert len(lines) > 90 and all(len(re.sub(r"\]\([^)]+\)", "]", x)) < 140 for x in lines)  # a line each, short


@pytest.mark.parametrize("page", ["README.md", *sorted(f"docs/{p.name}" for p in DOCS.glob("*.md"))])
def test_links_lead_somewhere(page):
    here = ROOT / page
    text = here.read_text("utf-8")
    for target in re.findall(r"\]\(([^)\s]+)\)", text):
        if re.match(r"[a-z]+:", target):
            continue
        path, _, anchor = target.partition("#")
        there = (here.parent / path).resolve() if path else here
        assert there.exists(), f"{page} links to {target}"
        if anchor and there.suffix == ".md":
            assert anchor in anchors(there.read_text("utf-8")), f"{page} links to {target}"

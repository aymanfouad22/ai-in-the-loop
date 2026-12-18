"""Section ids and edits (app/page.py)."""

import pytest

from app import page

PAGE = page.wrap("hero", "<h1>Hi</h1>") + "\n" + page.wrap("cta", "<a>Buy</a>")


@pytest.mark.parametrize("raw, clean", [
    ("pricing.v2", "pricing-v2"),
    ("<existing cta>", "cta"),
    ("section:FAQ Block", "faq-block"),
    ("  --a__b--  ", "a-b"),
    ("!!!", ""),
])
def test_clean_id_keeps_only_marker_safe_characters(raw, clean):
    assert page.clean_id(raw) == clean


def test_added_section_with_dotted_id_stays_findable():
    updated = page.apply(PAGE, {"action": "add", "id": "pricing.v2", "after": "hero", "html": "<p>$9</p>"})
    assert page.section_ids(updated) == ["hero", "pricing-v2", "cta"]
    assert "pricing-v2" in page.outline(updated)


def test_add_without_usable_id_gets_a_numbered_one():
    updated = page.apply(PAGE, {"action": "add", "id": "???", "after": "end", "html": "<p>x</p>"})
    assert page.section_ids(updated) == ["hero", "cta", "section-3"]


def test_replace_without_usable_id_is_refused():
    with pytest.raises(ValueError):
        page.apply(PAGE, {"action": "replace", "id": "???", "html": "<p>x</p>"})

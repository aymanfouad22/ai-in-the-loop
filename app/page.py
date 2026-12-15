"""Edit a generated page section by section.

Every part of a page sits between markers:
    <!-- section:hero --> ... <!-- /section:hero -->
so an edit can add, replace or remove one section without regenerating the whole file.
"""

import re

SECTION = re.compile(r"<!-- section:([\w-]+) -->(.*?)<!-- /section:\1 -->", re.S)


def wrap(section_id, html):
    return f"<!-- section:{section_id} -->\n{html}\n<!-- /section:{section_id} -->"


def section_ids(page):
    return [match.group(1) for match in SECTION.finditer(page)]


def outline(page):
    """Short summary of each section, so the model knows what exists without the full page."""
    lines = []
    for match in SECTION.finditer(page):
        text = re.sub(r"<[^>]+>|\s+", " ", match.group(2)).strip()
        lines.append(f"- {match.group(1)}: {text[:80]}")
    return "\n".join(lines)


def clean_id(value):
    """Models sometimes echo placeholder text, e.g. '<existing cta>' or 'section:cta'."""
    value = re.sub(r"[<>]|\bexisting\b|\bsection:?", "", str(value)).strip().lower()
    return re.sub(r"\s+", "-", value)


def apply(page, edit):
    """Apply one edit. Raises ValueError if it does not fit the page (caller rebuilds instead)."""
    action, section_id = edit["action"], clean_id(edit["id"])
    ids = section_ids(page)

    if action == "add":
        if section_id in ids:
            raise ValueError(f"section '{section_id}' already exists")
        after = clean_id(edit.get("after", "end"))
        block = wrap(section_id, edit["html"])
        if after == "end":
            if not ids:
                raise ValueError("page has no sections")
            anchor = f"<!-- /section:{ids[-1]} -->"
        elif after == "start":
            if not ids:
                raise ValueError("page has no sections")
            return page.replace(f"<!-- section:{ids[0]} -->", block + "\n" + f"<!-- section:{ids[0]} -->", 1)
        else:
            if after not in ids:
                raise ValueError(f"no section '{after}' to add after")
            anchor = f"<!-- /section:{after} -->"
        return page.replace(anchor, anchor + "\n" + block, 1)

    if section_id not in ids:
        raise ValueError(f"no section '{section_id}'")
    pattern = re.compile(rf"<!-- section:{section_id} -->.*?<!-- /section:{section_id} -->", re.S)
    if action == "replace":
        return pattern.sub(lambda _: wrap(section_id, edit["html"]), page, count=1)
    if action == "remove":
        return pattern.sub("", page, count=1)
    raise ValueError(f"unknown action '{action}'")

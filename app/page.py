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


def section_html(page, section_id):
    """The HTML inside one section."""
    for match in SECTION.finditer(page):
        if match.group(1) == section_id:
            return match.group(2).strip()
    raise ValueError(f"no section '{section_id}'")


# Edits come back as plain blocks instead of JSON, so HTML inside them cannot break parsing:
#   === add after=cta id=signup ===
#   <section>...</section>
#   === remove id=footer ===
EDIT_HEADER = re.compile(r"^=== *(add|replace|remove)\b(.*?)===[ \t]*$", re.M)
# key=value, where the value may be an echoed placeholder like <existing cta>
EDIT_ATTR = re.compile(r"(\w+)=(<[^>]*>|\S+)")

EDIT_FORMAT = (
    "Reply with edit blocks only, in this exact format (no JSON, no code fences):\n"
    "=== add after=<section id, start or end> id=<new short id> ===\n<the new section HTML>\n"
    "=== replace id=<existing id> ===\n<the full new HTML for that section>\n"
    "=== remove id=<existing id> ===\n"
    "Use Tailwind classes. Do not write the <!-- section --> markers yourself."
)


def parse_edits(reply):
    """Turn edit blocks into a list of edit dicts."""
    headers = list(EDIT_HEADER.finditer(reply))
    if not headers:
        raise ValueError("no edit blocks in the reply")
    edits = []
    for i, header in enumerate(headers):
        edit = {"action": header.group(1)}
        edit.update(EDIT_ATTR.findall(header.group(2)))
        body_end = headers[i + 1].start() if i + 1 < len(headers) else len(reply)
        edit["html"] = reply[header.end() : body_end].strip()
        edits.append(edit)
    return edits


def clean_id(value):
    """Reduce an id to [a-z0-9-], the only characters the SECTION marker regex finds again.

    Models sometimes echo placeholder text ('<existing cta>', 'section:cta') or use dots
    ('pricing.v2'); an id the regex cannot match would make its section vanish from the outline.
    Returns "" when nothing usable is left.
    """
    value = re.sub(r"[<>]|\bexisting\b|\bsection:?", "", str(value)).strip().lower()
    value = re.sub(r"[^a-z0-9-]+", "-", value)
    return re.sub(r"-{2,}", "-", value).strip("-")


def apply(page, edit):
    """Apply one edit. Raises ValueError if it does not fit the page (caller rebuilds instead)."""
    action, section_id = edit["action"], clean_id(edit.get("id", ""))
    ids = section_ids(page)
    if not section_id:
        if action != "add":
            raise ValueError(f"no usable section id in {edit.get('id')!r}")
        section_id = f"section-{len(ids) + 1}"
        while section_id in ids:
            section_id += "-new"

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

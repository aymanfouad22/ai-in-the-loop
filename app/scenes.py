"""Scene configs: what each kind of work turns into. Adding a scene is mostly adding an entry."""

from app.memory import ROOT

OUT_DIR = ROOT / "out"

SCENES = {
    "website": {
        "output": OUT_DIR / "website" / "index.html",
        "goal": (
            "Build a complete single-file web page (HTML with the Tailwind CSS CDN script "
            "https://cdn.tailwindcss.com/3.4.16) that implements this paper sketch. Make exactly "
            "one section per drawn element, in the same top-to-bottom order as the sketch, and "
            "add NO other sections (no extra text blocks, footers or headers that were not "
            "drawn). Every drawn element must appear; the user drew each one on purpose. For each "
            "one: if memory gives its meaning, build exactly that (for example a working image "
            "carousel, a navigation bar, a button). Otherwise make your best guess at the "
            "function the user wants, from how it looks and where it sits, and build it as a "
            "working feature: interactive or animated when that fits (for example a spiral in "
            "the middle could be a spinning spiral animation; an arrow could be a scroll-down "
            "hint). Only if it is purely decorative, reproduce the drawing as an inline SVG. Keep the "
            "sketch's layout (sizes, left/right placement). Use handwritten words as the real "
            "text. Use placeholder images from https://placehold.co. Apply the brand rules "
            "exactly when they are given."
        ),
    },
    # Filled in during M4 (whiteboard -> slides) and M8 (photo edit).
    "slides": None,
    "photo_edit": None,
}

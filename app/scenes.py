"""Scene configs: what each kind of work turns into. Adding a scene is mostly adding an entry."""

from app.memory import ROOT

OUT_DIR = ROOT / "out"

SCENES = {
    "website": {
        "output": OUT_DIR / "website" / "index.html",
        "goal": (
            "Build a complete single-file web page (HTML with the Tailwind CSS CDN script "
            "https://cdn.tailwindcss.com/3.4.16) that implements this paper sketch. Place every "
            "element where it appears in the sketch, top to bottom. Never draw the sketch's "
            "shapes themselves: turn each element into the real component it stands for (for "
            "example a working image carousel, a navigation bar, a button). Use placeholder "
            "images from https://placehold.co. Apply the brand rules exactly when they are given."
        ),
    },
    # Filled in during M4 (whiteboard -> slides) and M8 (photo edit).
    "slides": None,
    "photo_edit": None,
}

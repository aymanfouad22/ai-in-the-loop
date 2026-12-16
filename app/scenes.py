"""Scene configs: what each kind of work turns into. Adding a scene is mostly adding an entry."""

from app.memory import ROOT

OUT_DIR = ROOT / "out"

SCENES = {
    "website": {
        "output": OUT_DIR / "website" / "index.html",
        "goal": (
            "Output: one working HTML file (Tailwind CDN https://cdn.tailwindcss.com/3.4.16).\n"
            "- Build what the goal asks for (a page, a game, a tool); the drawn elements are its parts.\n"
            "- Every drawn element appears, in the sketch's layout. Add nothing that was not drawn or asked for.\n"
            "- Give each element the meaning memory gives it; otherwise its most likely function, "
            "made to work (interactive or animated). Purely decorative shapes become inline SVG.\n"
            "- Handwritten words are the real text. Images: the generated assets/ files when listed, otherwise https://placehold.co. Apply the brand rules."
        ),
    },
    # Filled in during M4 (whiteboard -> slides) and M8 (photo edit).
    "slides": None,
    "photo_edit": None,
}

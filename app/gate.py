"""The gate: the only path from the camera to the agent, and a hard filter on frames.

Every incoming frame is compared by pixels (grayscale, shrunk, blurred against camera noise):
  motion = how much it differs from the previous frame  (is the hand still moving?)
  change = how much it differs from the last frame the agent saw  (is there something new?)
The gate fires only when the change is significant AND the scene has been still long enough.
States: idle (nothing new) -> changing (still moving) -> settling (new, waiting) -> fire.
"""

import time

from PIL import Image, ImageChops, ImageDraw, ImageFilter

WORK_SIZE = (160, 120)   # compare small images: fast, and ignores fine noise
PIXEL_DELTA = 30         # brightness difference (0-255) that counts a pixel as changed
MOTION_LIMIT = 0.004     # fraction of pixels moving between frames that still counts as "still"

# Filter levels: how big a change must be and how long the scene must stay still.
LEVELS = {
    "low": {"min_change": 0.005, "settle": 1.0},     # small doodles, fine detail
    "medium": {"min_change": 0.015, "settle": 1.5},  # normal sketching
    "high": {"min_change": 0.04, "settle": 2.5},     # whiteboards, busy scenes, shaky camera
}


def prepare(image):
    return image.convert("L").resize(WORK_SIZE).filter(ImageFilter.GaussianBlur(1.5))


def difference(a, b):
    """Fraction of changed pixels, and their bounding box in work-size coordinates."""
    mask = ImageChops.difference(a, b).point(lambda v: 255 if v > PIXEL_DELTA else 0)
    changed = mask.histogram()[255] / (WORK_SIZE[0] * WORK_SIZE[1])
    return changed, mask.getbbox()


class Gate:
    def __init__(self):
        self.reference = None    # what the agent last saw
        self.previous = None     # the frame before this one
        self.still_since = None

    def reset(self):
        self.__init__()

    def check(self, image, level="medium", now=None):
        """Look at one frame. Returns a dict with state, change, motion and fire (bool)."""
        now = time.time() if now is None else now
        settings = LEVELS.get(level, LEVELS["medium"])
        small = prepare(image)

        motion = difference(small, self.previous)[0] if self.previous else 1.0
        self.previous = small
        if motion > MOTION_LIMIT:
            self.still_since = now

        if self.reference is None:
            change, box = 1.0, (0, 0, *WORK_SIZE)   # nothing seen yet: the whole frame is new
        else:
            change, box = difference(small, self.reference)

        result = {"change": round(change, 4), "motion": round(motion, 4), "fire": False, "box": None}
        if change < settings["min_change"]:
            result["state"] = "idle"
        elif motion > MOTION_LIMIT:
            result["state"] = "changing"
        elif now - (self.still_since or now) < settings["settle"]:
            result["state"] = "settling"
        else:
            result.update(state="fire", fire=True, box=box)
        return result

    def accept(self, image):
        """The agent took this frame: it becomes the new reference."""
        self.reference = prepare(image)


def compare(before, after, level="medium"):
    """Stateless check of two images (no model): did something significant change, and where?

    The box is in the AFTER image's own pixels (not work size), or None.
    """
    settings = LEVELS.get(level, LEVELS["medium"])
    change, box = difference(prepare(before), prepare(after))
    changed = change >= settings["min_change"]
    if changed and box:
        sx, sy = after.width / WORK_SIZE[0], after.height / WORK_SIZE[1]
        x0, y0, x1, y1 = box
        box = [round(x0 * sx), round(y0 * sy), min(after.width, round(x1 * sx)), min(after.height, round(y1 * sy))]
    else:
        box = None
    return {"changed": changed, "change": round(change, 4), "box": box,
            "level": level if level in LEVELS else "medium"}


def highlight(image, box):
    """Draw the changed region (work-size box) as a red rectangle on the full-size frame."""
    marked = image.convert("RGB").copy()
    if box:
        sx, sy = image.width / WORK_SIZE[0], image.height / WORK_SIZE[1]
        pad = 6
        x0, y0, x1, y1 = box
        ImageDraw.Draw(marked).rectangle(
            (x0 * sx - pad, y0 * sy - pad, x1 * sx + pad, y1 * sy + pad), outline=(230, 30, 30), width=5
        )
    return marked

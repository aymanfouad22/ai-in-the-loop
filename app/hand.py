"""Hand control: turn gestures seen by the camera into pointer and key events on this Mac.

The browser runs the hand tracker (MediaPipe, 21 landmarks) on the camera and classifies each
frame into a gesture; this module only receives small messages and posts macOS events (Quartz):

- point (index only):        move the cursor to where the fingertip is
- pinch (thumb + index):     press and drag (move files, windows); open the pinch to drop
- point and hold still:      mark that spot for the agent ("do X there")
- four fingers, swipe:       switch desktop left/right (Ctrl+Left / Ctrl+Right, like the trackpad)

Modes (set by the user in the UI only): off, show (pointer drawn in the studio, no OS input),
on (real events). Losing the hand, or no message for 0.5 s, always releases a held button.
Posting events needs Accessibility for the app that started this server.
"""

import sys
import threading
import time

MODES = ("off", "show", "on")
mode = "off"
marked = None          # {"x", "y", "at"} in screen points: where the user last pointed and held
_down = False          # a mouse button is held by us
_last_message = 0.0
_lock = threading.Lock()

if sys.platform == "darwin":
    import HIServices
    import Quartz
else:  # the rest of the app runs anywhere; hand control is macOS only
    Quartz = HIServices = None

KEY_LEFT, KEY_RIGHT = 123, 124


def ready():
    return {"platform": sys.platform == "darwin",
            "accessibility": bool(HIServices and HIServices.AXIsProcessTrusted())}


def screen_size():
    if not Quartz:
        return 1440, 900
    bounds = Quartz.CGDisplayBounds(Quartz.CGMainDisplayID())
    return bounds.size.width, bounds.size.height


def _mouse(kind, x, y):
    event = Quartz.CGEventCreateMouseEvent(None, kind, (x, y), Quartz.kCGMouseButtonLeft)
    Quartz.CGEventPost(Quartz.kCGHIDEventTap, event)


def _key(code, flags):
    for is_down in (True, False):
        event = Quartz.CGEventCreateKeyboardEvent(None, code, is_down)
        Quartz.CGEventSetFlags(event, flags)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, event)


def handle(message):
    """message: {"gesture": point|pinch|four|none, "x": 0..1, "y": 0..1, "swipe": left|right,
    "mark": bool}. x, y are already mirrored and smoothed by the browser. Returns what happened."""
    global _down, _last_message, marked
    with _lock:
        _last_message = time.time()
        width, height = screen_size()
        x = min(max(float(message.get("x", 0.5)), 0.0), 1.0) * (width - 1)
        y = min(max(float(message.get("y", 0.5)), 0.0), 1.0) * (height - 1)
        gesture = message.get("gesture")
        done = {"gesture": gesture, "x": round(x), "y": round(y)}

        if message.get("mark") and gesture == "point":
            marked = {"x": round(x), "y": round(y), "at": time.time()}
            done["marked"] = marked
        if mode != "on" or not Quartz:
            return done

        if gesture == "pinch":
            _mouse(Quartz.kCGEventLeftMouseDragged if _down else Quartz.kCGEventLeftMouseDown, x, y)
            _down = True
        else:
            if _down:
                _mouse(Quartz.kCGEventLeftMouseUp, x, y)
                _down = False
            if gesture == "point":
                _mouse(Quartz.kCGEventMouseMoved, x, y)
        if gesture == "four" and message.get("swipe") in ("left", "right"):
            _key(KEY_LEFT if message["swipe"] == "left" else KEY_RIGHT, Quartz.kCGEventFlagMaskControl)
            done["switched"] = message["swipe"]
        return done


def release():
    """Let go of a held button (hand lost, mode changed, socket closed)."""
    global _down
    with _lock:
        if _down and Quartz:
            location = Quartz.CGEventGetLocation(Quartz.CGEventCreate(None))
            _mouse(Quartz.kCGEventLeftMouseUp, location.x, location.y)
        _down = False


def _watchdog():
    while True:
        time.sleep(0.25)
        if _down and time.time() - _last_message > 0.5:
            release()


threading.Thread(target=_watchdog, daemon=True).start()


def marked_text():
    """The marked spot as text for the agent, if it is fresh (under 2 minutes)."""
    if marked and time.time() - marked["at"] < 120:
        return f"screen point ({marked['x']}, {marked['y']}) in points, where the user is pointing"
    return None

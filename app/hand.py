"""Hand control: turn gestures seen by the camera into pointer and key events on this Mac.

The browser runs the hand tracker (MediaPipe, 21 landmarks) on the camera and classifies each
frame into a gesture; this module only receives small messages and posts macOS events (Quartz):

- point (index only):        move the cursor to where the fingertip is
- pinch (thumb + index):     press; open quickly = click, twice quickly = double-click,
                             move first = drag (files, windows)
- right (thumb + middle):    right-click where the cursor is
- scroll (index + middle):   scroll by the fingers' vertical movement
- point and hold still:      mark that spot for the agent ("do X there")
- four fingers, swipe:       switch desktop left/right (Ctrl+Left / Ctrl+Right, like the trackpad)
Pausing (four fingers held still) is handled in the browser, which then sends nothing.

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
_last_down = (0.0, 0.0, 0.0)  # time, x, y of the last press, for double-clicks
_clicks = 1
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


def _mouse(kind, x, y, button=None, clicks=1):
    button = Quartz.kCGMouseButtonLeft if button is None else button
    event = Quartz.CGEventCreateMouseEvent(None, kind, (x, y), button)
    Quartz.CGEventSetIntegerValueField(event, Quartz.kCGMouseEventClickState, clicks)
    Quartz.CGEventPost(Quartz.kCGHIDEventTap, event)


def _cursor():
    location = Quartz.CGEventGetLocation(Quartz.CGEventCreate(None))
    return location.x, location.y


def _key(code, flags):
    for is_down in (True, False):
        event = Quartz.CGEventCreateKeyboardEvent(None, code, is_down)
        Quartz.CGEventSetFlags(event, flags)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, event)


def handle(message):
    """message: {"gesture": point|pinch|four|none, "x": 0..1, "y": 0..1, "swipe": left|right,
    "mark": bool}. x, y are already mirrored and smoothed by the browser. Returns what happened."""
    global _down, _last_message, marked, _last_down, _clicks
    with _lock:
        _last_message = time.time()
        width, height = screen_size()
        if "x" in message and "y" in message:
            x = min(max(float(message["x"]), 0.0), 1.0) * (width - 1)
            y = min(max(float(message["y"]), 0.0), 1.0) * (height - 1)
        else:  # no position (hand lost, paused): act where the cursor already is
            x, y = _cursor() if Quartz else (width / 2, height / 2)
        gesture = message.get("gesture")
        done = {"gesture": gesture, "x": round(x), "y": round(y)}

        if message.get("mark") and gesture == "point":
            marked = {"x": round(x), "y": round(y), "at": time.time()}
            done["marked"] = marked
        if mode != "on" or not Quartz:
            return done

        if gesture == "pinch":
            if _down:
                _mouse(Quartz.kCGEventLeftMouseDragged, x, y, clicks=_clicks)
            else:
                at, px, py = _last_down
                near = abs(px - x) < 12 and abs(py - y) < 12
                _clicks = 2 if time.time() - at < 0.45 and near and _clicks == 1 else 1
                _mouse(Quartz.kCGEventLeftMouseDown, x, y, clicks=_clicks)
                _last_down = (time.time(), x, y)
                _down = True
            done["clicks"] = _clicks
        else:
            if _down:
                _mouse(Quartz.kCGEventLeftMouseUp, x, y, clicks=_clicks)
                _down = False
            if gesture == "point":
                _mouse(Quartz.kCGEventMouseMoved, x, y)
        if gesture == "right" and message.get("click"):
            cx, cy = _cursor()  # bending the middle finger moves the tip: click where the cursor is
            _mouse(Quartz.kCGEventRightMouseDown, cx, cy, Quartz.kCGMouseButtonRight)
            _mouse(Quartz.kCGEventRightMouseUp, cx, cy, Quartz.kCGMouseButtonRight)
            done["right_click"] = True
        if gesture == "scroll" and message.get("dy"):
            pixels = max(-400, min(400, int(message["dy"])))
            # Fingers up moves the content up, like a trackpad with natural scrolling.
            event = Quartz.CGEventCreateScrollWheelEvent(None, Quartz.kCGScrollEventUnitPixel, 1, pixels)
            Quartz.CGEventPost(Quartz.kCGHIDEventTap, event)
            done["scrolled"] = pixels
        if gesture == "four" and message.get("swipe") in ("left", "right"):
            _key(KEY_LEFT if message["swipe"] == "left" else KEY_RIGHT, Quartz.kCGEventFlagMaskControl)
            done["switched"] = message["swipe"]
        return done


def release():
    """Let go of a held button (hand lost, mode changed, socket closed)."""
    global _down
    with _lock:
        if _down and Quartz:
            _mouse(Quartz.kCGEventLeftMouseUp, *_cursor(), clicks=_clicks)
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

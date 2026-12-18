"""Hand control: turn gestures seen by the camera into pointer and key events on this Mac.

The browser runs the hand tracker (MediaPipe, 21 landmarks) on the camera and classifies each
frame into a gesture; this module only receives small messages and posts macOS events (Quartz):

- point (index only):        move the cursor to where the fingertip is
- pinch (thumb + index):     press; open quickly = click, twice quickly = double-click,
                             move first = drag (files, windows)
- right (thumb + middle):    right-click where the cursor is
- scroll (index + middle):   scroll by the fingers' vertical movement
- point and hold still:      mark that spot for the agent ("do X there")
- four fingers, swipe:       slide to the next desktop / full-screen app, like the trackpad
                             (Ctrl+Left / Ctrl+Right); or, if chosen, the next app
Pausing (four fingers held still) is handled in the browser, which then sends nothing.

Modes (set by the user in the UI only): off, show (pointer drawn in the studio, no OS input),
on (real events). Losing the hand, or no message for 0.5 s, always releases a held button.
Posting events needs Accessibility for the app that started this server.
"""

import os
import shutil
import subprocess  # nosec B404: only /usr/bin/open with a bundle id, no shell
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
    import AppKit
    import HIServices
    import Quartz
else:  # the rest of the app runs anywhere; hand control is macOS only
    AppKit = Quartz = HIServices = None

_carousel = {"pids": [], "index": 0, "at": 0.0}  # app order frozen for a burst of swipes
CAROUSEL_SECONDS = 4
OPEN = shutil.which("open")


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


def _app_order():
    """Apps with a real window: the ones on this desktop front to back, then the others."""
    def regular(pid):
        app = AppKit.NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
        return app and app.activationPolicy() == AppKit.NSApplicationActivationPolicyRegular and not app.isHidden()

    def windows(option):
        for w in Quartz.CGWindowListCopyWindowInfo(option | Quartz.kCGWindowListExcludeDesktopElements,
                                                   Quartz.kCGNullWindowID) or []:
            bounds = w.get("kCGWindowBounds") or {}
            if (w.get("kCGWindowLayer") == 0 and w.get("kCGWindowAlpha", 1) > 0
                    and bounds.get("Width", 0) >= 300 and bounds.get("Height", 0) >= 200):
                yield w.get("kCGWindowOwnerPID")

    order = []
    for pid in list(windows(Quartz.kCGWindowListOptionOnScreenOnly)) + list(windows(Quartz.kCGWindowListOptionAll)):
        if pid not in order and pid != os.getpid() and regular(pid):
            order.append(pid)
    return order


KEY_LEFT, KEY_RIGHT = 123, 124


def switch_desktop(direction):
    """Ctrl+Left / Ctrl+Right, the Mission Control shortcuts behind the four-finger swipe.
    macOS ignores synthetic arrow keys unless they carry the flags a real keyboard sends."""
    flags = (Quartz.kCGEventFlagMaskControl | Quartz.kCGEventFlagMaskSecondaryFn
             | Quartz.kCGEventFlagMaskNumericPad)
    code = KEY_LEFT if direction == "left" else KEY_RIGHT
    for is_down in (True, False):
        event = Quartz.CGEventCreateKeyboardEvent(None, code, is_down)
        Quartz.CGEventSetFlags(event, flags)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, event)
    return f"desktop {direction}"


def switch_window(direction):
    """Slide to the next (right) or previous (left) app; macOS moves to its desktop."""
    now = time.time()
    if now - _carousel["at"] > CAROUSEL_SECONDS or not _carousel["pids"]:
        _carousel.update(pids=_app_order(), index=0)
    _carousel["at"] = now
    pids = _carousel["pids"]
    if len(pids) < 2:
        return None
    _carousel["index"] = (_carousel["index"] + (1 if direction == "right" else -1)) % len(pids)
    app = AppKit.NSRunningApplication.runningApplicationWithProcessIdentifier_(pids[_carousel["index"]])
    if not app:
        return None
    bundle = app.bundleIdentifier()
    if bundle and OPEN:
        # LaunchServices, like clicking the Dock: works from the background and follows the
        # app to its desktop (activate() is refused there since macOS 14). Not waited on.
        subprocess.Popen([OPEN, "-b", bundle], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)  # nosec B603
    else:
        app.activateWithOptions_(AppKit.NSApplicationActivateAllWindows)
    return app.localizedName()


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
            if gesture == "four" and message.get("swipe") in ("left", "right"):
                done.update(switched=message["swipe"], preview=True)  # Show only: say what would happen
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
            done["switched"] = message["swipe"]
            if message.get("target") == "apps":
                done["app"] = switch_window(message["swipe"])
            else:
                done["app"] = switch_desktop(message["swipe"])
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

"""Control this Mac through freefall (github.com/walidboulanouar/freefall).

freefall watches the screen and turns a task ("open Safari and search for X") into mouse and
keyboard actions through its own safety gate. We run its CLI as a separate program from its own
folder and venv (FREEFALL_DIR, default ~/Downloads/vendor/freefall), on the ChatGPT plan through
the Codex CLI, so no API key is needed.

Modes (set by the user in the UI, never by the model):
- off: the tool refuses.
- dry-run (default): freefall plans the steps on the real screen and injects nothing.
- live: real mouse and keyboard. Esc twice stops it. Its stdin is closed, so anything it would
  ask about first (sending, deleting, paying, passwords, quitting an app) is refused.

macOS permissions (Screen Recording, Accessibility, Input Monitoring) must be granted to the app
that started this server (Terminal or VS Code).
"""

import os
from pathlib import Path
import re
import subprocess

FREEFALL_DIR = Path(os.environ.get("FREEFALL_DIR", Path.home() / "Downloads" / "vendor" / "freefall"))
PROVIDER = os.environ.get("FREEFALL_PROVIDER", "chatgpt:")
MODES = ("off", "dry-run", "live")
mode = os.environ.get("FREEFALL_MODE", "dry-run")
TIMEOUT = 240


def available():
    return (FREEFALL_DIR / ".venv" / "bin" / "freefall").is_file()


def run(task, max_turns=8):
    """Run one task. Returns {"ok", "mode", "result", "commands", "log"}."""
    if mode == "off":
        return {"ok": False, "mode": mode, "result": "OS control is off (turn it on in Sources)"}
    if not available():
        return {"ok": False, "mode": mode, "result": f"freefall is not installed in {FREEFALL_DIR}"}
    task = " ".join(task.split())[:500]
    if not task:
        return {"ok": False, "mode": mode, "result": "no task given"}
    command = [str(FREEFALL_DIR / ".venv" / "bin" / "freefall"), "run", "--text", task,
               "--provider", PROVIDER, "--decider", "local", "--max-turns", str(max_turns),
               "--runs-dir", str(FREEFALL_DIR / "runs")]
    command += ["--live", "--yes-live"] if mode == "live" else ["--dry-run"]
    try:
        done = subprocess.run(command, cwd=FREEFALL_DIR, stdin=subprocess.DEVNULL,  # nosec B603
                              capture_output=True, text=True, timeout=TIMEOUT)
        output = done.stdout + done.stderr
    except subprocess.TimeoutExpired as error:
        output = (error.stdout or "") if isinstance(error.stdout, str) else ""
        output += "\nresult: timed out"
    return summarize(output)


def summarize(output):
    lines = output.splitlines()
    result = next((l.split("result:", 1)[1].strip() for l in reversed(lines) if "result:" in l),
                  "no result line")
    # Command lines the planner wrote, e.g. "[  4.1] > click 412 300" or "cmd: type hello".
    commands = [re.sub(r"^\[\s*[\d.]+\]\s*", "", l).strip() for l in lines
                if re.search(r"\]\s*(>|cmd|command|dry-run)", l)][:20]
    return {"ok": result.startswith("done") or result.startswith("ok"), "mode": mode,
            "result": result[:400], "commands": commands,
            "log": next((l.split("log:", 1)[1].strip() for l in lines if l.startswith("log:")), None)}

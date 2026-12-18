"""Serve ONLY the published/ folder on 127.0.0.1:8100: pages our Sketch2Site agent built.

This is the one port we expose to the internet through a tunnel
(e.g. `cloudflared tunnel --url http://127.0.0.1:8100`); the studio on port 8000 is never
tunnelled. No directory listings, no dotfiles, nothing outside published/, and a strict
Content Security Policy that allows only the Tailwind CDN besides the page itself.

Run: uv run python scripts/serve_published.py
"""

from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import os
from pathlib import Path

ROOT = (Path(__file__).resolve().parent.parent / "published").resolve()
HOST, PORT = "127.0.0.1", int(os.environ.get("PUBLISHED_PORT", "8100"))
CSP = ("default-src 'none'; script-src 'self' 'unsafe-inline' https://cdn.tailwindcss.com; "
       "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; font-src https://fonts.gstatic.com data:; "
       "img-src 'self' data: https:; connect-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")


class PublishedHandler(SimpleHTTPRequestHandler):
    def allowed(self):
        """True only for a real file under published/ (no dotfiles, no symlinks out)."""
        path = Path(self.translate_path(self.path))
        if path.is_dir():
            path = path / "index.html"
        try:
            resolved = path.resolve(strict=True)
        except (FileNotFoundError, RuntimeError):
            return False
        relative = resolved.relative_to(ROOT) if ROOT in resolved.parents else None
        return bool(relative) and resolved.is_file() and not any(p.startswith(".") for p in relative.parts)

    def send_head(self):
        if not self.allowed():
            self.send_error(404)
            return None
        return super().send_head()

    def list_directory(self, path):  # never list folders
        self.send_error(404)
        return None

    def end_headers(self):
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", CSP)
        self.send_header("Referrer-Policy", "no-referrer")
        super().end_headers()

    def do_POST(self):  # read-only server
        self.send_error(405)

    do_PUT = do_DELETE = do_PATCH = do_POST


if __name__ == "__main__":
    ROOT.mkdir(exist_ok=True)
    server = ThreadingHTTPServer((HOST, PORT), partial(PublishedHandler, directory=str(ROOT)))
    print(f"Serving {ROOT} on http://{HOST}:{PORT} (tunnel this port only)")
    server.serve_forever()

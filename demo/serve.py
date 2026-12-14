"""Local demonstration webpage for Sentinel.

This is a normal HTTP source. Monitoring logic does not special-case it.
"""

from __future__ import annotations

import argparse
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import listings  # noqa: E402
import portal  # noqa: E402

DEMO_ROOT = Path(__file__).resolve().parent
PAGES = DEMO_ROOT / "pages"
STATE_PATH = DEMO_ROOT / "state.txt"
DEFAULT_PORT = 8765
VALID_STATES = ("initial", "changed")


def demo_url(port: int = DEFAULT_PORT) -> str:
    return f"http://127.0.0.1:{port}/"


def read_state() -> str:
    if not STATE_PATH.exists():
        return "initial"
    value = STATE_PATH.read_text(encoding="utf-8").strip().lower()
    return value if value in VALID_STATES else "initial"


def write_state(state: str) -> str:
    if state not in VALID_STATES:
        raise ValueError(f"State must be one of {VALID_STATES}.")
    STATE_PATH.write_text(state + "\n", encoding="utf-8")
    return state


def page_path(state: str | None = None) -> Path:
    current = state or read_state()
    return PAGES / f"{current}.html"


def page_html(state: str | None = None) -> str:
    return page_path(state).read_text(encoding="utf-8")


class DemoHandler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args) -> None:  # noqa: A003
        return

    def _send(
        self,
        status: int,
        body: bytes,
        content_type: str,
        headers: dict[str, str] | None = None,
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self) -> None:  # noqa: N802
        path = self.path.split("?", 1)[0]
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length > 0 else b""
        result = portal.handle_post(path, body)
        if result is not None:
            status, text, content_type, headers = result
            self._send(status, text.encode("utf-8"), content_type, headers)
            return
        self._send(404, b"Not found\n", "text/plain; charset=utf-8")

    def do_GET(self) -> None:  # noqa: N802
        path, _, query = self.path.partition("?")
        portal_page = portal.handle_get(path, query, self.headers.get("Cookie"))
        if portal_page is not None:
            status, text, content_type, headers = portal_page
            self._send(status, text.encode("utf-8"), content_type, headers)
            return
        if path in ("/", "/index.html", "/admissions"):
            html = page_html().encode("utf-8")
            self._send(200, html, "text/html; charset=utf-8")
            return
        if path == "/state":
            payload = json.dumps(
                {"state": read_state(), "url": f"http://{self.headers.get('Host', '127.0.0.1')}/"}
            ).encode("utf-8")
            self._send(200, payload, "application/json")
            return
        if path == "/reset":
            write_state("initial")
            self._send(200, b"initial\n", "text/plain; charset=utf-8")
            return
        if path == "/change":
            write_state("changed")
            self._send(200, b"changed\n", "text/plain; charset=utf-8")
            return
        listing = listings.handle(path, self.headers.get("Host", "127.0.0.1"))
        if listing is not None:
            status, body, content_type = listing
            self._send(status, body.encode("utf-8"), content_type)
            return
        self._send(404, b"Not found\n", "text/plain; charset=utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description='Serve the Sentinel demo page.')
    parser.add_argument('--port', type=int, default=DEFAULT_PORT)
    parser.add_argument('--set', dest='state', choices=VALID_STATES)
    args = parser.parse_args()
    if args.state:
        print(write_state(args.state))
        return
    server = ThreadingHTTPServer(('127.0.0.1', args.port), DemoHandler)
    print(f'Demo page at {demo_url(args.port)}')
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        server.shutdown()


if __name__ == '__main__':
    main()


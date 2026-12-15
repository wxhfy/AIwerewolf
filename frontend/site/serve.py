"""Serve a built Pages subpath on loopback for browser tests."""

import sys
from functools import partial
from http.server import SimpleHTTPRequestHandler
from http.server import ThreadingHTTPServer
from pathlib import Path


class PreviewServer(ThreadingHTTPServer):
    # Python 3.12 queues five connections by default. Chromium requests the
    # engine, artwork and service worker in parallel on a cold start.
    request_queue_size = 64


if __name__ == "__main__":
    root = Path(sys.argv[1]).resolve()
    if not (root / "AIwerewolf" / "sw.js").is_file():
        raise SystemExit("Expected a built site in AIwerewolf/ under the preview root.")
    handler = partial(SimpleHTTPRequestHandler, directory=str(root))
    with PreviewServer(("127.0.0.1", 18789), handler) as server:
        server.serve_forever()

"""A static file server for the viewer that forces correct MIME types.

`python -m http.server 8000` is enough on most machines. On some Windows setups the registry maps `.js` to
`text/plain`, which browsers refuse for module scripts; this server does not depend on the registry.
Run from anywhere: python -m blackbox viewer [--port 8000] [--open]
"""
from __future__ import annotations

import functools
import http.server
import threading
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".mjs": "text/javascript; charset=utf-8",
         ".css": "text/css; charset=utf-8", ".json": "application/json; charset=utf-8", ".wasm": "application/wasm",
         ".txt": "text/plain; charset=utf-8", ".md": "text/plain; charset=utf-8", ".svg": "image/svg+xml"}


class Handler(http.server.SimpleHTTPRequestHandler):
    extensions_map = {**http.server.SimpleHTTPRequestHandler.extensions_map, **TYPES}

    def log_message(self, fmt, *args):  # keep the terminal quiet; errors still show
        if args and str(args[1]).startswith(("4", "5")):
            super().log_message(fmt, *args)


def make_server(port: int = 8000, host: str = "127.0.0.1", root: Path = ROOT) -> http.server.ThreadingHTTPServer:
    return http.server.ThreadingHTTPServer((host, port), functools.partial(Handler, directory=str(root)))


def serve(port: int = 8000, open_browser: bool = False) -> int:
    httpd = make_server(port)
    url = f"http://localhost:{httpd.server_address[1]}/viewer/"
    print(f"viewer: {url}   (Ctrl-C to stop)", flush=True)
    if open_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
    return 0

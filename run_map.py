#!/usr/bin/env python3
"""Start local HTTP server for the Astana Master Plan Difference Map."""

import functools
import http.server
import socketserver
import sys
import webbrowser
from pathlib import Path

DEFAULT_PORT = 8765
WEB_DIR = Path(__file__).resolve().parent / "web"


class ReusableThreadingServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


def bind_server(handler, preferred_port: int) -> ReusableThreadingServer:
    for port in list(range(preferred_port, preferred_port + 20)) + [0]:
        try:
            return ReusableThreadingServer(("127.0.0.1", port), handler)
        except OSError:
            continue
    raise OSError("Could not bind any local port on 127.0.0.1")


def main():
    preferred = int(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_PORT
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(WEB_DIR))
    with bind_server(handler, preferred) as httpd:
        port = httpd.server_address[1]
        url = f"http://127.0.0.1:{port}"
        print(f"Astana Genplan Difference Map running at {url}")
        print("Press Ctrl+C to stop.")
        try:
            webbrowser.open(url)
        except Exception:
            pass
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            print("\nServer stopped.")


if __name__ == "__main__":
    main()

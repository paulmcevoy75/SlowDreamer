"""Run the web version on this computer: python serve.py [port], then open http://localhost:8765

Serves this folder with the two headers browsers need for fast splitting (several threads), and passes
/meta/demucs/... through to Meta's download server, which doesn't let browsers fetch from it directly. The hosted
site does the same with a rewrite rule (see netlify.toml)."""
import http.server
import os
import shutil
import sys
import urllib.request

ROOT = os.path.dirname(os.path.abspath(__file__))
META = "https://dl.fbaipublicfiles.com/demucs/"


class Handler(http.server.SimpleHTTPRequestHandler):
    extensions_map = {**http.server.SimpleHTTPRequestHandler.extensions_map, ".mjs": "text/javascript",
                      ".js": "text/javascript", ".onnx": "application/octet-stream", ".wasm": "application/wasm"}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=ROOT, **kwargs)

    def end_headers(self):
        if not self.path.startswith("/youtube.html"):   # YouTube's player can't load inside these (as on the site)
            self.send_header("Cross-Origin-Opener-Policy", "same-origin")
            self.send_header("Cross-Origin-Embedder-Policy", "require-corp")
        self.send_header("Cache-Control", "no-cache")
        super().end_headers()

    def do_GET(self):
        if self.path.startswith("/meta/demucs/"):
            name = self.path[len("/meta/demucs/"):]
            if ".." in name or not name.endswith(".th"):
                self.send_error(404)
                return
            try:
                with urllib.request.urlopen(META + name, timeout=60) as upstream:
                    self.send_response(200)
                    self.send_header("Content-Type", "application/zip")
                    self.send_header("Content-Length", upstream.headers.get("Content-Length", "0"))
                    self.end_headers()
                    shutil.copyfileobj(upstream, self.wfile, 1 << 20)
            except Exception as error:  # no connection, Meta's server down
                self.send_error(502, str(error))
            return
        super().do_GET()

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8765
    print(f"SlowDreamer web: http://localhost:{port}")
    http.server.ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()

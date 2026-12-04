"""Local dev server: wraps lambda_handler in a stdlib http.server on :8787 and adds CORS.

    python backend/local_server.py            # listens on http://localhost:8787
    PORT=9000 python backend/local_server.py

In production the Lambda Function URL CORS config adds these headers instead.
"""

from __future__ import annotations

import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import spend_guard  # noqa: E402

spend_guard.load_dotenv()  # repo-root .env (ANTHROPIC_API_KEY, BUDGET_USD, ...); never overrides real env vars

from lambda_handler import MAX_BODY_BYTES, get_guard, lambda_handler  # noqa: E402

ALLOWED_ORIGINS = {"http://localhost:5173", "http://127.0.0.1:5173"}


class Handler(BaseHTTPRequestHandler):
    server_version = "SyntraAuditLocal/1.0"

    def _cors(self) -> None:
        origin = self.headers.get("Origin")
        if origin in ALLOWED_ORIGINS:
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Vary", "Origin")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
            self.send_header("Access-Control-Max-Age", "600")
            self.send_header("Access-Control-Expose-Headers", "Retry-After")

    def _dispatch(self, method: str) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        # Read at most one byte past the limit so the handler can return 413 without buffering huge bodies.
        body = self.rfile.read(min(length, MAX_BODY_BYTES + 1)) if length else b""
        event = {
            "requestContext": {"http": {"method": method, "path": self.path, "sourceIp": self.client_address[0]}},
            "headers": {k.lower(): v for k, v in self.headers.items()},
            "body": body.decode("utf-8", errors="replace"),
            "isBase64Encoded": False,
        }
        result = lambda_handler(event, None)
        payload = (result.get("body") or "").encode("utf-8")
        self.send_response(result.get("statusCode", 500))
        for k, v in (result.get("headers") or {}).items():
            self.send_header(k, v)
        self._cors()
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        if payload:
            self.wfile.write(payload)
        if length > MAX_BODY_BYTES + 1:
            self.close_connection = True

    def do_OPTIONS(self) -> None:  # noqa: N802
        self._dispatch("OPTIONS")

    def do_POST(self) -> None:  # noqa: N802
        self._dispatch("POST")

    def do_GET(self) -> None:  # noqa: N802
        self._dispatch("GET")

    def do_PUT(self) -> None:  # noqa: N802
        self._dispatch("PUT")

    def do_DELETE(self) -> None:  # noqa: N802
        self._dispatch("DELETE")


def main() -> None:
    port = int(os.environ.get("PORT", "8787"))
    httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    key = "set" if os.environ.get("ANTHROPIC_API_KEY") else "NOT set (llm_status will be skipped_no_key)"
    print(f"Local audit API on http://localhost:{port}  (ANTHROPIC_API_KEY {key})", flush=True)
    guard = get_guard()
    if guard is not None:
        b = guard.status()
        print(f"LLM budget {b['period']}: ${b['spent_usd']:.4f} spent / ${b['cap_usd']:.2f} cap "
              f"(${b['remaining_usd']:.4f} left) -- ledger: {getattr(guard.store, 'path', type(guard.store).__name__)}", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()


if __name__ == "__main__":
    main()

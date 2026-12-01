# SPDX-License-Identifier: AGPL-3.0-or-later OR LicenseRef-Commercial
# Copyright (C) 2026 Phase Innovation Technologies Pvt Ltd

"""Local HTTP API (standard library only), for apps written in other languages.

    citelink serve --host 127.0.0.1 --port 8766

Endpoints
    GET  /v1/health        {"status": "ok", "version", "schema_version", "model"}
    GET  /v1/schema        the JSON Schema of the result
    POST /v1/link          JSON input body ({"text"}, {"sections"}, "references")
    POST /v1/link-file     raw file bytes; ?format=docx (or a filename=...)
                           Content-Type application/pdf etc. is also understood
Query options for both POSTs: model=0 (rules only), include_text=1.
It binds to 127.0.0.1 by default and has no authentication: keep it local.
"""

from __future__ import annotations

import argparse
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

_TYPES = {
    "application/pdf": "pdf",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": "docx",
    "application/vnd.ms-word.document.macroenabled.12": "docm",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.template": "dotx",
    "application/msword": "doc",
    "application/vnd.oasis.opendocument.text": "odt",
    "application/rtf": "rtf",
    "text/rtf": "rtf",
    "text/html": "html",
    "text/markdown": "md",
    "text/plain": "txt",
    "application/json": "json",
}
MAX_BYTES = 200 * 1024 * 1024
_LOCK = threading.Lock()


class Handler(BaseHTTPRequestHandler):
    server_version = "citelink"
    default_model = "auto"

    def log_message(self, fmt, *args):  # quiet by default
        if getattr(self.server, "verbose", False):
            super().log_message(fmt, *args)

    def _send(self, status: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        from citelink import __version__
        from citelink.export import SCHEMA_VERSION

        path = urlparse(self.path).path
        if path == "/v1/health":
            from citelink.api import _get_model

            tagger = _get_model(self.server.model, None)
            self._send(200, {"status": "ok", "version": __version__, "schema_version": SCHEMA_VERSION, "model": tagger is not None})
        elif path == "/v1/schema":
            schema = Path(__file__).resolve().parent / "schemas" / "citelink-result-v1.schema.json"
            self._send(200, json.loads(schema.read_text(encoding="utf-8")))
        else:
            self._send(404, {"error": "not found"})

    def do_POST(self):
        from citelink.api import link_document

        url = urlparse(self.path)
        query = {k: v[-1] for k, v in parse_qs(url.query).items()}
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0 or length > MAX_BYTES:
            self._send(413 if length > MAX_BYTES else 400, {"error": "empty or too large body"})
            return
        data = self.rfile.read(length)
        model = False if query.get("model") in {"0", "false", "no"} else self.server.model
        include_text = query.get("include_text") in {"1", "true", "yes"}
        try:
            if url.path == "/v1/link":
                payload = json.loads(data.decode("utf-8-sig"))
                with _LOCK:
                    result = link_document(payload, model=model, include_text=include_text)
            elif url.path == "/v1/link-file":
                fmt = query.get("format")
                if not fmt and query.get("filename"):
                    fmt = Path(query["filename"]).suffix.lstrip(".").lower()
                if not fmt:
                    fmt = _TYPES.get((self.headers.get("Content-Type") or "").split(";")[0].strip().lower())
                if not fmt:
                    self._send(400, {"error": "say which format: ?format=docx or ?filename=paper.docx"})
                    return
                with _LOCK:
                    result = link_document(bytes(data), format=fmt, model=model, include_text=include_text)
                if query.get("filename"):
                    result["document"]["source"] = query["filename"]
            else:
                self._send(404, {"error": "not found"})
                return
        except (ValueError, RuntimeError, KeyError, json.JSONDecodeError) as error:
            self._send(422, {"error": str(error)})
            return
        except Exception as error:  # keep the server alive
            self._send(500, {"error": f"{type(error).__name__}: {error}"})
            return
        self._send(200, result)


def make_server(host: str = "127.0.0.1", port: int = 8766, model="auto") -> ThreadingHTTPServer:
    server = ThreadingHTTPServer((host, port), Handler)
    server.model = model
    server.verbose = False
    return server


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="citelink serve", description="Local CiteLink HTTP API")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8766)
    parser.add_argument("--no-model", action="store_true")
    parser.add_argument("--model", help="model directory")
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args(argv)
    model = False if args.no_model else (args.model or "auto")
    server = make_server(args.host, args.port, model)
    server.verbose = args.verbose
    print(f"citelink: serving on http://{args.host}:{server.server_address[1]}/v1/  (Ctrl+C to stop)", file=sys.stderr)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0

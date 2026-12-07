"""HTTP wrapper around `core`: GET /forecast and GET /gaps on port 8080. Standard library only.

The data directory is read once at start-up: CASHFLOW_DATA_DIR, default /work/input/data.
"""
from __future__ import annotations

import json
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

from . import core

DEFAULT_DATA_DIR = "/work/input/data"


def make_handler(data: core.Data):
    class Handler(BaseHTTPRequestHandler):
        server_version = "cashflow/1.0"

        def do_GET(self) -> None:  # noqa: N802 (http.server naming)
            url = urlsplit(self.path)
            if url.path == "/health":
                return self.send_json(200, {"status": "ok", "as_of": data.as_of.isoformat()})
            if url.path not in ("/forecast", "/gaps"):
                return self.send_json(404, {"error": f"unknown path {url.path}; "
                                                     "use /forecast or /gaps"})
            query = parse_qs(url.query, keep_blank_values=True)
            try:
                from_date, weeks = core.parse_params(query, data.as_of)
            except core.ParamError as exc:
                return self.send_json(400, {"error": str(exc)})
            if url.path == "/forecast":
                body = core.forecast(data, from_date, weeks)
            else:
                body = core.gaps(data, from_date, weeks)
            return self.send_json(200, body)

        def send_json(self, status: int, body: dict) -> None:
            raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def log_message(self, fmt: str, *args) -> None:
            sys.stderr.write("%s %s\n" % (self.log_date_time_string(), fmt % args))

    return Handler


def make_server(data: core.Data, host: str = "0.0.0.0", port: int = 8080) -> ThreadingHTTPServer:
    return ThreadingHTTPServer((host, port), make_handler(data))


def main() -> int:
    data_dir = os.environ.get("CASHFLOW_DATA_DIR", DEFAULT_DATA_DIR)
    port = int(os.environ.get("CASHFLOW_PORT", "8080"))
    try:
        data = core.load_data(data_dir)
        # fail at start-up, not on the first request, if a contract's terms cannot be read
        for contract in data.contracts:
            core.contract_terms(contract)
    except (core.DataError, ValueError, KeyError) as exc:
        print(f"cashflow: cannot load data from {data_dir}: {exc}", file=sys.stderr)
        return 1
    server = make_server(data, port=port)
    print(f"cashflow: serving {data_dir} (as of {data.as_of}) on port {port}", file=sys.stderr)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0

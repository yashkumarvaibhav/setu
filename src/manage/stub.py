"""P00 health stub — binds a port and answers ``GET /health``.

No wrapper, mediator or GUI exists until P02. SETU-0003 is verified against
this process so the manager can be done before any of those are. `--stubs`
points `bin/setu` here; P02 replaces the command in `config/services.toml`
and this module is no longer on the demo path.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from common.health import HealthResponse, RelationRowCount, ServiceStatus
from common.vocabulary import StorageEngine


def health_body(*, name: str, kind: str, engine: str | None, database: str) -> str:
    if kind == "wrapper":
        if engine is None:
            raise ValueError("wrapper stubs need --engine so /health names the store")
        payload = HealthResponse(
            source_id=name,
            status=ServiceStatus.HEALTHY,
            engine=StorageEngine(engine),
            database=database,
            schema_version="stub",
            row_counts=(RelationRowCount(relation="stub", row_count=0),),
            server_time=datetime.now(UTC),
        )
        return payload.model_dump_json()
    return json.dumps({"status": "HEALTHY", "source_id": name})


def _handler_class(
    *, name: str, kind: str, engine: str | None, database: str
) -> type[BaseHTTPRequestHandler]:
    body = health_body(name=name, kind=kind, engine=engine, database=database).encode()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args: object) -> None:
            sys.stderr.write(f"{self.log_date_time_string()} {fmt % args}\n")

        def do_GET(self) -> None:
            path = self.path.split("?", 1)[0]
            if path == "/health":
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            if path == "/halt":
                payload = b"halt\n"
                self.send_response(200)
                self.send_header("Content-Type", "text/plain")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)
                # Immediate process exit. server.shutdown() deadlocks with the
                # request that asked for it, and SIGTERM is swallowed in some
                # environments this suite runs in.
                os._exit(0)
            self.send_error(404)

    return Handler


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="manage.stub")
    parser.add_argument("--name", required=True)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--bind", default="127.0.0.1")
    parser.add_argument("--kind", default="wrapper")
    parser.add_argument("--engine", default=None)
    parser.add_argument("--database", default="stub")
    args = parser.parse_args(argv)
    handler = _handler_class(
        name=args.name, kind=args.kind, engine=args.engine, database=args.database
    )
    server = ThreadingHTTPServer((args.bind, args.port), handler)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

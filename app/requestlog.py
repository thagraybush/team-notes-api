"""Request IDs, and one JSON access-log line per request on stdout (DECISIONS row 33)."""

import json
import logging
import re
import sys
import time
import uuid
from collections.abc import Awaitable, Callable

from fastapi import FastAPI, Request, Response

HEADER = "X-Request-ID"
# A caller's ID is kept only if it is short and plain, so it can't break a log line or smuggle
# anything into one.
_SAFE_ID = re.compile(r"[A-Za-z0-9._-]{1,64}")

log = logging.getLogger("app.access")


def _write(request: Request, status: int, started: float) -> None:
    # The route template, not the path: no note IDs, and never the query string, which can
    # hold search text. Tokens and bodies are never read here.
    route = request.scope.get("route")
    line = {
        "request_id": request.state.request_id,
        "method": request.method,
        "route": getattr(route, "path", None),
        "status": status,
        "ms": round((time.perf_counter() - started) * 1000, 1),
        "user_id": getattr(request.state, "user_id", None),
    }
    log.info(json.dumps(line))


def install(app: FastAPI) -> None:
    if not log.handlers:
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(logging.Formatter("%(message)s"))
        log.addHandler(handler)
        log.setLevel(logging.INFO)

    @app.middleware("http")
    async def request_id_and_access_log(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        given = request.headers.get(HEADER, "")
        request.state.request_id = given if _SAFE_ID.fullmatch(given) else str(uuid.uuid4())
        started = time.perf_counter()
        status = 500
        try:
            response = await call_next(request)
            status = response.status_code
        finally:
            _write(request, status, started)
        response.headers[HEADER] = request.state.request_id
        return response

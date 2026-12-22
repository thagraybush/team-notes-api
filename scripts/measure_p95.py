"""Measure p50 and p95 for fetching, creating and updating one note (R21).

Run by hand from the repository root: python -m scripts.measure_p95

The app runs in this process on a fresh temporary database with the demo data, so a time is the
server's own work plus the test client's small overhead, with no network. It is a timing, not a
test: shared CI runners are too uneven to assert on (DECISIONS rows 4 and 15).
"""

import logging
import platform
import sqlite3
import statistics
import sys
import tempfile
import time

from fastapi.testclient import TestClient

from app.main import create_app

REQUESTS = 1000
TARGET_MS = 100
BODY = "A line of a shared note.\n" * 80
ANN = {"Authorization": "Bearer demo-token-ann"}  # a demo token, seeded on first start
# Each access-log line is still built and timed; the 3,000 of them just aren't printed.
logging.getLogger("app.access").handlers[:] = [logging.NullHandler()]


def main() -> int:
    times: dict[str, list[float]] = {"create": [], "fetch": [], "update": []}
    with tempfile.TemporaryDirectory() as tmp, TestClient(create_app(f"{tmp}/p95.db")) as client:

        def timed(operation, method, url, headers=None, **kwargs):
            start = time.perf_counter()
            response = client.request(method, url, headers=ANN | (headers or {}), **kwargs)
            times[operation].append((time.perf_counter() - start) * 1000)
            response.raise_for_status()
            return response

        ids = [
            timed("create", "POST", "/v1/notes", json={"title": f"Note {n}", "body": BODY})
            .json()["id"]
            for n in range(REQUESTS)
        ]
        for note_id in ids:
            etag = timed("fetch", "GET", f"/v1/notes/{note_id}").headers["ETag"]
            timed(
                "update", "PATCH", f"/v1/notes/{note_id}",
                headers={"If-Match": etag}, json={"body": BODY + "One more line.\n"},
            )

    print(
        f"{REQUESTS} of each, in process. Python {platform.python_version()}, "
        f"SQLite {sqlite3.sqlite_version}, {platform.machine()}."
    )
    print(f"{'':8}{'p50 ms':>8}{'p95 ms':>8}")
    worst = 0.0
    for operation, samples in times.items():
        cuts = statistics.quantiles(samples, n=100)
        worst = max(worst, cuts[94])
        print(f"{operation:8}{cuts[49]:8.2f}{cuts[94]:8.2f}")
    met = worst < TARGET_MS
    print(f"Target, p95 under {TARGET_MS} ms: {'met' if met else 'missed'}")
    return 0 if met else 1


if __name__ == "__main__":
    sys.exit(main())

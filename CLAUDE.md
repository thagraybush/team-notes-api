# Build conventions

REQUIREMENTS.md says what the service must do.

## Roles

- **Craig is the engineer of record.** He decides requirements, assumptions, design and
  tradeoffs, reads every diff, and merges.
- **Claude Code implements one step at a time**, opens a pull request, and stops. It never
  merges, never pushes to `main`, and asks before adding a dependency.

## Stack

- Python 3.11+ (no syntax newer than 3.11), FastAPI, Pydantic v2, stdlib `sqlite3`, uvicorn.
- Tests: pytest with FastAPI's `TestClient`.
- Versions are pinned in `requirements.txt`. Nothing else without asking.

## Scope guard

Build the smallest service that meets every requirement well, with tests that prove it.
Do **not** add: message queues (Kafka etc.), caches (Redis etc.), background workers,
microservices, GraphQL, an ORM, Docker Compose, Kubernetes manifests, or a front end.
When something would matter at scale, add one line under "At scale" in DECISIONS.md instead of
building it.

No Dockerfile (DECISIONS row 17).

## Layout

```
app/main.py      app factory and routes
app/auth.py      identity: bearer token -> user (one dependency, swappable for OIDC)
app/policy.py    authorization: the only place that decides who may do what, except which notes
                 a list holds (the SQL decides that, and a policy test pins it; DECISIONS
                 row 19). Plain Python, no FastAPI or SQL imports, so it can be tested (and
                 explained) on its own
app/db.py        connection, schema, seed data
app/repo.py      SQL, parameterized only
app/schemas.py   Pydantic request and response models
app/errors.py    RFC 9457 problem details for every error
app/requestlog.py  request IDs and the one-line JSON access log
tests/           one file per area; shared fixtures in conftest.py
pytest.ini       test paths, and the repo root on the import path so tests import `app` uninstalled
```

## Code rules

- Comments explain why, not what. Don't restate the code.
- No unused imports, dead or commented-out code, or TODOs.
- The adversarial reviewer checks for these. They are rules, not style preferences.

## Runtime and test conventions

- `app/main.py` exposes `create_app(db_path)` plus a module-level `app = create_app()` for
  uvicorn. Run with `uvicorn app.main:app --reload --no-access-log` on port 8000.
- Configuration comes from environment variables only: `APP_DB_PATH` (default `./app.db`).
- On startup, create the schema if it's missing and seed the demo users, teams and tokens
  if the database is empty, so a fresh clone works with no extra step.
- SQLite: one connection per request, opened with `check_same_thread=False` (FastAPI may run a
  dependency and its route in different threads) and closed afterward. Every connection sets
  `foreign_keys=ON`, `synchronous=FULL` and a busy timeout, because those settings last only
  for that connection. `journal_mode=WAL` is set at startup and stays set in the database file.
- Routes that touch the database are plain `def`, never `async def`. sqlite3 blocks, so an
  async route waiting on a lock would stall the event loop and every other request.
- Tests build the app with a fresh temporary database per test (pytest `tmp_path`), never the
  dev database. Tests don't depend on order.
- CI (`.github/workflows/tests.yml`) runs pytest on Python 3.11 and 3.14 for every PR. A PR
  goes to review only when CI is green.

## API conventions

- JSON. Paths start with `/v1/`. `GET /health` needs no token.
- **Identity:** `Authorization: Bearer <token>`. Seeded demo tokens, stored as SHA-256 digests.
  Missing or unknown token: 401 with `WWW-Authenticate: Bearer`.
- **Authorization:** deny by default, decided in `app/policy.py` only, except which notes a list
  holds (DECISIONS row 19).
  - The caller can't read the resource: **404** (don't reveal that it exists).
  - The caller can read it but can't do this action: **403**.
- **Errors:** RFC 9457 `application/problem+json` for every error, including 401, 404 and 422.
- **Concurrency:** note responses carry an `ETag` from a `version` column. PATCH and DELETE on
  a note need `If-Match`: missing gives 428, stale gives 412. The version check is in the
  UPDATE's WHERE clause, never a separate read. Grant changes (PUT and DELETE) don't take
  `If-Match`: the version tracks the note's content, not its grants.
- **Lists:** cursor pagination (opaque cursor, keyset on `created_at, id`), `limit` default 50,
  max 100. Lists only ever contain what the caller may read. Two exceptions: history pages key on
  `version` (DECISIONS row 7), and a note's grants are one unpaged list (row 18).
- **IDs:** UUID4 strings. **Times:** UTC, ISO 8601.
- **Delete:** soft delete via `deleted_at`. A deleted resource is 404 everywhere, including lists
  and shares.
- **SQL:** parameterized queries only; never build SQL with f-strings or `+`.

## Workflow for every pull request

1. Branch `slice-<n>-<short-name>` from an up-to-date `main`.
2. Implement with tests. Run `pytest -q` and keep the summary line.
3. Open a PR with `gh pr create`. The body has: what and why, the requirement IDs covered
   (R1, R2, ...), the pytest summary line, and any decision made (also appended to
   DECISIONS.md with the alternative rejected).
4. Run `gh pr checks <n> --watch` until CI finishes. If it fails, fix it before handing back.
5. Stop and wait. Review and merge are Craig's.
6. Fixes after review go in new commits whose messages cite the finding IDs (F1, F2, ...).
   No force-push, no rebasing shared branches.

## Never

- Commit secrets, real email addresses or personal data. Demo tokens are labeled as demo.
- Copy the assessment prompt into the repo word for word. REQUIREMENTS.md is a checklist
  drafted by Claude Code from Craig's answers to its questions; Craig decided every item.
- Leave a failing test on a branch you hand back.

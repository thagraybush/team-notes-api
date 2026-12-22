# Shared Notes API

The back end for a note-taking app shared across teams: notes, search, sharing with users and
teams, version history, and saves that can't silently overwrite each other. FastAPI and SQLite, one
process, no other services. What it must do is in [REQUIREMENTS.md](REQUIREMENTS.md).

## How I scoped it

I started from what the service is for: small teams capture notes and work on them together.
So three things must never go wrong: someone sees a note they shouldn't, a save silently erases
someone else's, or a change can't be traced. Those became the numbered requirements in
[REQUIREMENTS.md](REQUIREMENTS.md), and each pull request names the ones it covers and how they
were checked. Where the brief said nothing, I wrote down an assumption instead of guessing in
code. What's out, and why, is in [Out of scope](REQUIREMENTS.md#out-of-scope).

## Run and test

Needs Python 3.11 or newer. Set up once:

```sh
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
```

Run (the API is at http://127.0.0.1:8000). Each request writes one JSON line to stdout. uvicorn's
own access log is off because it would write query strings, which can hold search text (row 33).

```sh
uvicorn app.main:app --reload --no-access-log
```

Test (each test gets its own temporary database):

```sh
pytest -q
```

On first start the service creates `./app.db` and seeds the demo users below. Set `APP_DB_PATH`
to use another file.

**p95 (R21).** The target is that 95 of every 100 requests answer in under 100 ms. `python -m
scripts.measure_p95` creates 1,000 notes, then fetches and updates each one, one request at a time,
in process, on a fresh database. Each access-log line is built but not printed. It was measured on
an Apple M3 Max (Python 3.14.7, SQLite 3.53.4). With little else running, each p95 was under 3.5 ms
in three runs (create 2.88 to 3.32 ms, fetch 2.17 to 2.25 ms, update 2.71 to 2.87 ms). Before the
access log, with other jobs loading the Mac, runs gave 13 to 37 ms. Both are under the 100 ms
target. That is without `fullfsync`: on macOS a plain fsync doesn't flush the drive's cache, and
with `fullfsync` on, write p95 rose to 24 to 107 ms (DECISIONS row 11). The script also prints the
`httpx` deprecation warning that DECISIONS row 21 explains.

## Demo users

Demo data only: these tokens work against a local demo database and nothing else.

| User | Teams | User ID | Token |
|---|---|---|---|
| ann | alpha | `ac54d9e9-5d56-47d4-b797-b6d7e7f8b611` | `demo-token-ann` |
| bob | alpha, beta | `8e3f558f-6da7-49b9-9433-cce13c973bda` | `demo-token-bob` |
| cat | beta | `963bd0c3-2032-4cef-87ed-dca0366b7026` | `demo-token-cat` |
| dan | none | `4343e2d7-f664-4b97-a2c5-d43bbf6a1bcb` | `demo-token-dan` |

| Team | Team ID |
|---|---|
| alpha | `3a2abb2c-f4ee-451e-bc2c-9b15d035165c` |
| beta | `0bdb4fb8-577c-47bb-b48f-6512ac6824ef` |

## Assumptions

The full list is in [REQUIREMENTS.md](REQUIREMENTS.md#assumptions). The ones that shape the API:

- A note is a title (1 to 200 characters) and a plain-text body (up to 100,000).
- The app saves on a click or a pause, not per keystroke. After a 412 it keeps the user's text,
  fetches the latest version and lets the user merge. The server keeps no drafts.
- The app polls the open note at least every 30 seconds, with `If-None-Match`.
- Users, teams, memberships and tokens are seeded demo data. In production they come from the
  identity provider.
- A team's owner grant counts as an owner, so it can be a note's last owner.
- Grant changes don't take `If-Match`: the version tracks the note's content, not who can see it.

## API

Every path under `/v1/` needs `Authorization: Bearer <token>`. Every schema and success
response is at http://127.0.0.1:8000/docs (or `/redoc`, or `/openapi.json`); use **Authorize**
there with a demo token. The error statuses are described below.

| Request | What it does | Needs |
|---|---|---|
| `POST /v1/notes` | Create a note: 201, version 1, an `ETag` and a `Location` | Any user |
| `GET /v1/notes` | The notes you can read, newest first, paged by `cursor` (`limit` up to 100). `q` keeps those whose title or body contains it, ignoring case for ASCII letters | Any user |
| `GET /v1/notes/{id}` | One note. `If-None-Match` with its current `ETag` gives 304 (nothing changed) | Viewer |
| `PATCH /v1/notes/{id}` | Change the title, the body or both. Needs `If-Match` | Editor |
| `DELETE /v1/notes/{id}` | Soft delete. Needs `If-Match` | Owner |
| `GET /v1/notes/{id}/versions` | Every saved version, newest first, paged | Viewer |
| `GET /v1/notes/{id}/grants` | Who has which role | Owner |
| `PUT /v1/notes/{id}/grants/users/{user_id}` | Give or change a role: `{"role": "editor"}` | Owner |
| `DELETE /v1/notes/{id}/grants/users/{user_id}` | Remove a grant | Owner |
| `PUT`, `DELETE /v1/notes/{id}/grants/teams/{team_id}` | The same for a team | Owner |
| `GET /health` | Liveness, no token | Anyone |

A role includes the ones below it (owner > editor > viewer), and the highest grant to you or your
teams wins. With no role on a note you get 404, as if it didn't exist. With a role too low for the
action you get 403 (not allowed). A save or delete must say which version it started from, in
`If-Match`. Without it you get 428; if someone saved first, you get 412. Removing or lowering a
note's last owner gives 409, because it would leave the note with no owner. Every error is
`application/problem+json` (RFC 9457). Every response, errors included, carries `X-Request-ID`:
yours if it is 1 to 64 letters, digits, `.`, `_` or `-`, otherwise a new UUID.

## Try it with curl

With the service running, paste these into bash or zsh in another terminal. `CODE` makes curl
print only the status code.

```sh
API=http://127.0.0.1:8000
ANN='Authorization: Bearer demo-token-ann'
BOB='Authorization: Bearer demo-token-bob'
CAT='Authorization: Bearer demo-token-cat'
JSON='Content-Type: application/json'
BETA=0bdb4fb8-577c-47bb-b48f-6512ac6824ef
CODE=(-s -o /dev/null -w '%{http_code}\n')
```

ann creates a note and keeps its ID. Nobody else can see it yet, so for cat it doesn't exist:
404.

```sh
NOTE=$(curl -s $API/v1/notes -H "$ANN" -H "$JSON" -d '{"title": "Plan", "body": "Draft"}' \
  | python3 -c 'import json, sys; print(json.load(sys.stdin)["id"])')
curl "${CODE[@]}" $API/v1/notes/$NOTE -H "$CAT"
```

ann makes team beta (bob and cat) editors. The grant is new: 201.

```sh
curl "${CODE[@]}" -X PUT $API/v1/notes/$NOTE/grants/teams/$BETA -H "$ANN" -H "$JSON" \
  -d '{"role": "editor"}'
```

bob and cat both edit version 1. bob saves first and makes version 2: 200. cat's save is
refused and changes nothing: 412, with the current version, so her app can fetch it and merge.

```sh
curl "${CODE[@]}" -X PATCH $API/v1/notes/$NOTE -H "$BOB" -H "$JSON" -H 'If-Match: "1"' \
  -d '{"body": "Bob was here"}'
curl -s -i -w '\n' -X PATCH $API/v1/notes/$NOTE -H "$CAT" -H "$JSON" -H 'If-Match: "1"' \
  -d '{"body": "Cat was here"}'
```

```text
HTTP/1.1 412 Precondition Failed
etag: "2"
content-type: application/problem+json
(other headers left out)

{"type":"about:blank","title":"Precondition Failed","status":412,"detail":"The note has changed since the version in If-Match. Fetch it, merge and save again.","current_version":2}
```

ann's app polls with the `ETag` it holds. "1" is out of date, so she gets the note: 200. "2" is
current, so nothing changed: 304, with no body.

```sh
curl "${CODE[@]}" $API/v1/notes/$NOTE -H "$ANN" -H 'If-None-Match: "1"'
curl "${CODE[@]}" $API/v1/notes/$NOTE -H "$ANN" -H 'If-None-Match: "2"'
```

The history keeps both versions (ann's draft and bob's save), newest first, and cat can read
it. cat's refused save isn't in it.

```sh
curl -s $API/v1/notes/$NOTE/versions -H "$CAT" | python3 -m json.tool
```

cat searches the notes she can read. `q` matches the title or the body, ignoring case for
ASCII letters, so "bob" finds the note through bob's text.

```sh
curl -s "$API/v1/notes?q=bob" -H "$CAT" | python3 -m json.tool
```

Only an owner can delete: cat gets 403 and ann gets 204. After that the note is 404 for
everyone.

```sh
curl "${CODE[@]}" -X DELETE $API/v1/notes/$NOTE -H "$CAT" -H 'If-Match: "2"'
curl "${CODE[@]}" -X DELETE $API/v1/notes/$NOTE -H "$ANN" -H 'If-Match: "2"'
curl "${CODE[@]}" $API/v1/notes/$NOTE -H "$ANN"
```

## Design choices I spent the most time on

[DECISIONS.md](DECISIONS.md) records each decision as it was made, with the alternative
rejected. These three took the most time.

**1. No lost updates: versions and `If-Match`.** Two people can open the same note and both
press save. Without a check, the second save silently erases the first. Here every save says
which version it started from, and if someone saved first, the second gets a 412 ("someone
changed this; here's the latest") and the app helps that person merge.

The version goes in `If-Match`. The check is in the UPDATE's WHERE clause, so of two saves based on
the same version exactly one wins; the other gets 412 with the current version (R12). A save
without the header gets 428, so a client can't skip the check by accident. I rejected locking a
note while someone edits it, because locks go stale when a client disappears, and last-write-wins,
because it loses work without telling anyone. The cost is that the app must handle a 412. Readers
stay current by polling with `If-None-Match`, which costs a bodiless 304 when nothing changed
(R15), instead of WebSockets, which would add a moving part the requirements don't need.

**2. Who may do what: one policy module, and 404 before 403.** Who can see or change a note is
decided in one place, so every endpoint follows the same rules. Someone with no access gets the
same 404 as for a note that doesn't exist, so the API never confirms a note is there.

A grant gives one user or team the viewer, editor or owner role on one note, and the highest
grant wins. Every single-note rule is in `app/policy.py`, plain Python with no FastAPI or SQL,
so the full table of roles against actions is tested on its own and again over HTTP. A caller
with no role gets 404, never 403 (R7); 403 is only for someone who can read the note but not do
this to it. The one rule outside that module is which
notes a list holds: the SQL decides it, because filtering in Python can't page, and a policy
test pins that every role may read (row 19). I rejected checks spread through the routes, which
drift apart, and an access-control library, which is more to learn than this table.

**3. SQLite, with every write in one transaction.** One database file and no other services, so
a reviewer runs it with three commands. Each save happens completely or not at all, and on Linux
it is on disk before the app is told it worked.

Each write is one `BEGIN IMMEDIATE` transaction holding its checks (role, `If-Match` on notes, or
the owner count on grants), the write and any read-back (rows 9, 10 and 25). A grant removed
between the check and the write can't let an edit through, and two owners removing each other can't
leave a note with no owner (R10). Reads don't wait for a write: WAL lets the polling reads run
during one. `synchronous=FULL` gives the on-disk promise above on Linux; on macOS `fullfsync` is
left off to stay under the p95 target (R20, row 11). The cost is one writer at a time for the whole
database. The p95 script sends one request at a time, so it doesn't measure writers waiting on each
other. At scale this becomes Postgres, with grant changes locking only the note's row.

## What I'd change, add or stop doing with more time

Most of these have a line under [At scale](DECISIONS.md#at-scale-not-built) in DECISIONS.md.

**Change**

- SQLite to Postgres. Grant changes lock only the note's row (`SELECT ... FOR UPDATE`).
  Replicas serve the 30-second polls; writes go to the primary, and so does a read when the
  replica is behind the version the app already holds (from its `If-None-Match`, or the 412's
  `current_version`).
- Demo tokens to real sign-in. `app/auth.py` checks the identity provider's tokens, and team
  memberships are copied from it, by a sync job (SCIM) or from the groups in the sign-in token.
  The queries that decide who can see or edit a note don't change. The last-owner rule then
  counts people, not grants (row 30).

**Add**

- Indexed search in place of a scan of the caller's notes: SQLite FTS5 with its trigram
  tokenizer, then Postgres `pg_trgm` with a GIN index, keeping R3's match on any part of a word.
  Ranked, whole-word search would change R3 (row 32).
- History pages that list versions with titles and sizes, and fetch one version's body on its
  own, instead of up to 100 full bodies per page.
- A reverse proxy for TLS, request size limits and rate limits (row 20); metrics; a tested
  container image (row 17).

**Stop**

- Writing a new version for a save that changes nothing (R4 asks for one today). It fills the
  history with copies.
- Keeping every version forever (R13 keeps them all today). A retention rule, such as every
  version for 30 days and one a day after that, keeps history useful without unbounded growth.

## How I built this

Built from my earlier prototype of this service, one layer per pull request, with Claude Code.

- **Builder: Claude Code with Claude Opus 5.5.** It wrote the code and tests under the rules in
  [CLAUDE.md](CLAUDE.md) and drafted REQUIREMENTS.md from my answers to its questions. I decided
  every requirement, assumption and tradeoff, read every diff and merged every pull request.
- **Review subagent: Claude Opus 5.5.** A subagent with a fresh context
  ([.claude/agents/adversarial-reviewer.md](.claude/agents/adversarial-reviewer.md)) reviewed
  pull requests #2, #3, #5, #6 and #7. Its output is posted on each one as returned. At the
  end, two more Opus 5.5 subagents checked every document against the code and mapped each
  requirement to its tests; their reports are on #10.
- **Second opinion: Antigravity on Gemini 4 Neon, high effort.** A different model family. It
  reviewed pull requests #3, #5, #6 and #7, and then the whole repository; each review is posted
  on its pull request (the whole-repository one on #5).
- **Final review: Claude Fable 5.2.** The same subagent on Fable, over the whole repository,
  posted on #5. Pull request #8 adds the tests it found missing.
- **Checks on the AI's work:** CI runs the tests on Python 3.11 and 3.14 for every pull request,
  and every finding got my call: fix, defer with a DECISIONS.md row, or reject.

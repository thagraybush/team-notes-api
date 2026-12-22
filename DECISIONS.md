# Decisions

One line per decision, newest last.

| # | Decision | Chose | Rejected | Why |
|---|---|---|---|---|
| 1 | `If-Match` on grant changes | Grants use PUT (sets the role, repeatable) and DELETE without `If-Match`; the last-owner rule is checked in the same transaction | A version on grants, or `If-Match` against the note's ETag | The version tracks the note's content; a grant change isn't a content edit |
| 2 | Who can list a note's grants | Owners only (R9) | Anyone who can read the note | Deny by default, and less to test; readers seeing who has access is for later |
| 3 | Caller's role in the note response | Left out | Include it | The ETag changes only on a save, so a sharing change would leave a 304 showing the old role |
| 4 | Checking the p95 target (R21) | Measure once with a script; result in the README | A timing test in CI | Timing tests fail at random on shared CI runners |
| 5 | Checking index use (R22) | List the indexes here | A query-plan test | Overbuilding for a demo |
| 6 | Shape of the grants table | Two nullable foreign keys, `user_id` and `team_id`, with a CHECK that exactly one is set | `subject_type` plus `subject_id` | Foreign keys keep every grant pointing at a real user or team |
| 7 | Paging history | Keyset on `version` (an exception to CLAUDE.md's list rule) | Keyset on `(created_at, id)` | Versions are unique per note and rise with each save: same order, simpler cursor |
| 8 | Note list items | Without `body`; fetch the note to get it | The full note | Keeps a 100-item page small |
| 9 | Write transactions | Every write is one `BEGIN IMMEDIATE` transaction; connections run in autocommit mode (`isolation_level=None`) | Python's implicit deferred transactions | The write lock is taken before any read, so a check and its write can't interleave with another writer. A deferred transaction that reads and then writes can fail with "database is locked" instead of waiting |
| 10 | Last-owner rule under concurrency (R10) | In one `BEGIN IMMEDIATE` transaction: load the caller's role, ask the policy, count owner grants, refuse with 409 if none would be left, write, commit | Checking, then writing in a separate step | If two owners remove each other at once, the second waits for the lock and then sees the first's result, so the note always keeps an owner |
| 11 | SQLite settings | `journal_mode=WAL` set once when the database is created; `foreign_keys=ON`, `synchronous=FULL` and a 5 s busy timeout on every connection | The default rollback journal; `synchronous=NORMAL`; `fullfsync=ON` | WAL lets polling reads run during a write and stays set in the file. The other settings last only for one connection. FULL puts a commit on disk before the 2xx (R20) on Linux. On macOS a plain fsync doesn't flush the drive's cache, so a power loss can still lose a commit there. `PRAGMA fullfsync=ON` would close that, but on an Apple M3 Max it raised write p95 to 24 to 107 ms in two runs, against R21's 100 ms |
| 12 | Route functions | Plain `def` for every route that touches the database | `async def` | sqlite3 blocks. In an async route a 5 s lock wait would stall the event loop, and the R10 race test would pass only because nothing overlaps |
| 13 | When the schema lands | All tables in the first pull request | Adding tables one pull request at a time | One place to review the data model; `CREATE TABLE IF NOT EXISTS` can't change a table later |
| 14 | Finding user and team IDs | Listed in the README | `/v1/me`, `/v1/users`, `/v1/teams` | Not required; managing users and teams is out of scope |
| 15 | Measuring p95 (R21) | `scripts/measure_p95.py`, run by hand, outside CLAUDE.md's layout | A pytest test | See row 4 |
| 16 | Status for a grant PUT | 201 when it creates the grant, 200 when it changes or repeats one. No `Location` on the 201 | Always 200; a `Location` header | 201 says something was created. The request's own URL names the new grant, as RFC 9110 §15.3.2 says when `Location` is absent, and that URL has no GET, so a `Location` would only point at a 405 |
| 17 | Dockerfile | None. The venv is the only run path until a Dockerfile can be tested | A Dockerfile in the last pull request | Docker isn't installed here, so the fresh-clone check couldn't run it |
| 18 | Listing a note's grants | All of them as `{items}`, no paging (an exception to CLAUDE.md's list rule) | Cursor paging like other lists | A note has a handful of grants |
| 19 | Which notes a user's list holds | Decided in SQL: any grant to the user or their team lists the note. A policy test pins that every role may read | Passing the readable roles from `app/policy.py` into the query | Filtering per row in Python can't page; passing roles needs a variable-length `IN (...)`, which means building SQL text. If the read rule changes, the test fails and points at the query |
| 20 | Malformed JSON with no token | 422 comes before the 401: FastAPI parses the body before dependencies run. Valid JSON that fails validation still gets 401 first. JSON nested too deeply for Python's parser (200,000 levels, say) gets a 400 problem, also before the token check | Reading the body by hand inside the auth dependency so 401 always wins | The 422 names only fields, never a note, so it reveals nothing. The cost: an anonymous caller's body (up to the size limits) is read and parsed before the refusal; see "At scale" |
| 21 | Test client warning | Keep `httpx` and the warning "Using `httpx` with `starlette.testclient` is deprecated; install `httpx2` instead." | Switching to `httpx2` now | It's a new dependency, so the switch waits until it's tested on both CI Pythons and approved |
| 22 | What `If-Match` accepts | One strong ETag, written as the server writes it (`"3"`). A list, a weak tag (`W/"3"`) or anything malformed never matches: 412 with the current version. If the header is repeated, only its first line is read | RFC 9110 lists of tags | The app sends back the one ETag it was given, and the 412 tells it the current one. Matching a list would need a variable-length match inside the UPDATE. A repeated header can't lose an update: the save succeeds only if that first line names the current version |
| 23 | What `If-None-Match` accepts | RFC 9110 in full: `*`, a list, weak comparison. If the header is repeated, only its first line is read | The same strict match as `If-Match` | A read changes nothing, so a looser match costs nothing, and HTTP clients and caches send these forms. A list split over two lines can give a 200 where a 304 was due, which is safe |
| 24 | PATCH body | A field left out keeps its value. `null` is 422, and so is `{}` (R4) | JSON Merge Patch (RFC 7396), where `null` removes a field | Neither field can be removed (a title is required; an empty body is `""`), so `null` could only be a mistake |
| 25 | Where the write transaction starts | In the route: the role check, the `If-Match` check, the write and the read-back share one `BEGIN IMMEDIATE`. `repo` write functions no longer open their own | Checking the role first, then writing in a transaction | A grant removed or a delete committed between the check and the write can't slip through, and the response shows this save, not a later one |
| 26 | Removing a grant that doesn't exist | 404, with a body that names the grant, not the note | 204, as if it had been removed | Only an owner gets this far and can see the note, so the 404 reveals nothing; it tells an app that its list of grants is out of date |
| 27 | Removing a grant | The row is deleted | A `deleted_at` on grants, like notes (CLAUDE.md's delete rule) | A removed grant must stop counting at once for roles, lists and the owner count. A kept row would need `deleted_at IS NULL` in each of those queries, and no requirement asks for a grant's past |
| 28 | Check order on grant changes | PUT: 422 for a body that isn't JSON (row 20), 401, 422 for any other body error, 404, 403, 422 for an unknown user or team, 409. DELETE: 401, 404, 403, 404 when the note has no grant for that ID, known or not (row 26), 409 | Checking the user or team ID first | Only an owner learns whether an ID exists, so the endpoint can't be used to find users or teams. DELETE checks no ID: an ID with no grant gets the same 404 whether or not it exists |
| 29 | A grant in responses | `type` (`user` or `team`), `id`, `role`, `created_at`, `updated_at` | `user_id` and `team_id`, one of them null, as stored (row 6) | It matches the `/grants/users/{id}` and `/grants/teams/{id}` paths, and an app never checks which field is set |
| 30 | What the last-owner rule counts (R10) | Owner grants, not people: a team's owner grant counts even when the team has no members | Counting the people behind the owner grants | Teams change only through the seed data, so a team can't lose its members while the service runs. With a membership API, the rule would have to count the people behind the owner grants |
| 31 | What can be shared | Only notes: every grant names one note | Grants that can point at any kind of resource | Notes are the only resource, and attachments are out of scope. Another kind, such as images or documents, would add a `resources` table that grants point at, with the files themselves in object storage |
| 32 | Search (R3) | `q` on the note list: a substring test, `instr(lower(title), lower(?)) > 0` or the same on the body, after the same grant and delete filters and with the same cursor. 1 to 200 characters with no NUL, else 422. Case is ignored for ASCII letters only, because SQLite's `lower()` folds nothing else | `LIKE` with `%`, `_` and `\` escaped; SQLite FTS5 | `q` is plain text, so a pattern language only adds escaping, and it is slow on long text. Worst case, in process: 50 notes whose bodies are 100,000 `a`s, searched for 199 `a`s and a `b`. `LIKE` took 1,265 ms (median of 5) and `instr` 34 ms. FTS5 needs a second table kept in step with every save and delete. The search scans only the notes the caller can read, which is small for small teams |
| 33 | Request IDs and access logs | Middleware keeps an incoming `X-Request-ID` of 1 to 64 letters, digits, `.`, `_` or `-`, else makes a UUID, and returns it on every response (the 500 handler adds it too, since it runs outside the middleware). One JSON line per request on stdout: request ID, method, route template, status, ms, user ID. uvicorn runs with `--no-access-log` | uvicorn's access log alone; logging the raw path | uvicorn's line has no request or user ID, and it writes the raw path with its query string, which can hold search text. The route template keeps note IDs and query strings out, and tokens and bodies are never read. A caller's ID lets a client or proxy follow one request across systems; the length cap and character set stop it from breaking or forging a log line |

## Indexes (R22)

| Index | Serves |
|---|---|
| `notes` primary key `id` | Fetching, updating and deleting one note; joining a user's visible notes |
| `note_versions` primary key `(note_id, version)` | A note's history, newest first, paged by version |
| `grants` unique `(note_id, user_id)` and `(note_id, team_id)` | The caller's role on one note; a note's grant list; one grant per user or team |
| `grants_by_user (user_id, note_id)` | The notes shared with a user directly |
| `grants_by_team (team_id, note_id)` | The notes shared with a user's teams |
| `memberships` primary key `(user_id, team_id)` | A user's teams |
| `tokens` primary key `token_sha256` | Identifying the caller |

A user's note list starts from the two grants indexes and sorts only the notes that user can
see, so its cost doesn't depend on how many notes exist in total. A search (`q`) filters those
same notes with `instr`, so it too scans only what the caller can see (row 32).

## At scale (not built)

- Search moves to an index in place of a scan of the caller's notes: FTS5 with its trigram
  tokenizer, then Postgres `pg_trgm` with a GIN index. Both keep R3's match on any part of a
  word. Ranked search (FTS5's default tokenizer, Postgres `tsvector`) would change R3 to
  whole words (row 32).
- On Postgres, the R10 transaction locks the note row with `SELECT ... FOR UPDATE`, so grant
  changes queue per note instead of for the whole database.
- A reverse proxy caps request bodies (for example at 1 MB) and rate-limits anonymous callers,
  so a body is never read in full before the token check refuses it (row 20).
- A history page carries full bodies, up to 100 × 100 KB. At scale it lists versions with
  titles and sizes, and one version's body is fetched on its own.
- Reads may come from a replica up to 30 seconds behind, since the app polls every 30 seconds.
  Writes, with their `If-Match` check, always go to the primary. When the replica is behind the
  version the app already holds (its `If-None-Match`, or the 412's `current_version`), the read
  goes to the primary, so nobody sees their own save undone.
- Users, teams and memberships come from the identity provider, not the seed data. A team can
  then lose its members while the service runs, so the last-owner rule counts the people
  behind the owner grants (row 30).

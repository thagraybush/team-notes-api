# Requirements

A checklist drafted by Claude Code from my answers to its questions; I decided every item. The
brief: the back end of a note-taking service that several small teams share and work in, delivered
as a runnable REST service with tests, a README and its commit history, in a repository reviewers
can open. Language, framework, schema, endpoints, storage and scope were my choice, and I defend
them. Every requirement below is testable. A pull request names the IDs it covers. CLAUDE.md
holds the conventions (paths, status codes, headers). This file says what the service must do.

**Terms.** A *grant* gives one user or one team a role on one note. A user's *role* on a note
is the highest grant that names them or a team they belong to (owner > editor > viewer). A user
*can read* a note if they have any role on it.

## Functional

### Notes

- **R1** Any signed-in user can create a note with a title and a plain-text body. The response
  is 201 with the note, its `version` (1), an `ETag` and a `Location`. The creator gets an
  owner grant.
- **R2** A user who can read a note can fetch it: 200 with the note and its `ETag`.
- **R3** A user can list the notes they can read, through a direct grant or a team grant,
  newest first, paginated with an opaque cursor (`limit` default 50, max 100). The list never
  holds a note the user can't read or a deleted note. Paging through it never skips or repeats
  a note. With `q` (1 to 200 characters, no NUL, else 422), the list holds only the notes
  whose title or body contains that text, ignoring case for ASCII letters only; `%`, `_` and
  `\` in `q` match themselves.
- **R4** An editor or owner can change a note's title, body or both. Each successful save
  makes a new version (version + 1) and returns the note with its new `ETag`, even if the text
  is unchanged. A request with neither field is 422.
- **R5** An owner can delete a note. The delete is soft (the row stays, marked deleted) and
  returns 204. From then on the note is 404 for everyone on every endpoint (fetch, update,
  delete, history, grants) and is gone from every list.

### Access

- **R6** What each role allows: viewer can read the note, see it in lists and see its history.
  Editor can also update it. Owner can also manage its grants and delete it. Nothing else is
  allowed.
- **R7** A user with no role on a note gets 404 for every request about it, the same response
  as for a note that doesn't exist. A user who can read the note but whose role doesn't allow
  the action gets 403.
- **R8** An owner can grant a user or a team the viewer, editor or owner role on a note, change
  that role, or remove the grant. A user or team has at most one grant per note: setting a grant
  again replaces its role, and sending the same one twice leaves the same grant (201 the first
  time, 200 after; DECISIONS row 16). Granting to an unknown user or team is 422. Editors and
  viewers can't change any grant, including their own (403).
- **R9** An owner can list all of a note's grants in one response, not paged (DECISIONS row
  18). Editors and viewers get 403.
- **R10** A note always has at least one owner grant. Removing or downgrading the last one is
  refused with 409 (it would leave the note with no owner) and changes nothing. This holds
  even when two owners change grants at the same time.
- **R11** The highest grant wins. A user with a viewer grant who is in a team with an editor
  grant can edit. Removing a user's own grant leaves any access they have through a team.

### Concurrent edits

- **R12** Update and delete need `If-Match` with the note's current `ETag`. Missing gives 428
  (the save didn't say which version it started from). Not current gives 412 (someone saved
  first) and changes nothing. The 412 problem body states the current version
  and the response carries the current `ETag`, so the app can keep the user's text. The version
  check and the write are one statement, so of two saves based on the same version exactly one
  succeeds.

### History

- **R13** Every saved version is kept: the version number, title, body, who saved it and when
  (UTC). Creation is version 1. Kept versions are never changed or removed. Changing grants
  doesn't make a version.
- **R14** Anyone who can read the note can list its history, newest first, paginated like
  other lists. There is no rollback.

### Seeing changes

- **R15** Fetching a note with `If-None-Match` that matches its current `ETag` (compared as
  RFC 9110 says; DECISIONS row 23) gives 304 (nothing changed) with no body. Any other fetch
  gives 200 with the latest saved version: a change is visible to the next fetch as soon as
  its save returns.
  Single-note responses carry `Cache-Control: private, no-cache`, so no cache serves an old copy
  without asking.
- **R16** Only a user who can read the note ever gets a 304. Anyone else gets 404 (R7), whatever
  `If-None-Match` says.

### Identity

- **R17** Every `/v1/` endpoint needs `Authorization: Bearer <token>`. A missing, malformed or
  unknown token gives 401 with `WWW-Authenticate: Bearer` and reveals nothing else. Unknown paths
  (404), wrong methods (405) and a body that isn't valid JSON (422, or 400 if it is nested too
  deeply to parse; DECISIONS row 20) are answered before the token check, and so is a path with a
  trailing slash (such as `/v1/notes/`), which gets a 307 redirect to the path without it and
  reveals nothing. `/health`, `/docs`, `/docs/oauth2-redirect`, `/redoc` and `/openapi.json` need
  no token.
- **R18** On first start with an empty database the service seeds demo users, teams,
  memberships and tokens. Tokens are stored as SHA-256 digests. The README lists the demo
  tokens, marked as demo. The seed has at least two teams, one user in both teams and one user
  in no team, so every access rule can be shown by hand.

## Non-functional

- **R19** Deny by default. An action is allowed only if R6 allows it. A test covers every role
  (none, viewer, editor, owner) against every action.
- **R20** No lost updates, and every 2xx write is committed to disk before the response is sent.
  A test writes, rebuilds the app on the same database file and reads the write back.
- **R21** Target: p95 under 100 ms server side for fetching, creating and updating a single note
  on the demo data. Measured once with a short script; the README gives the result and the
  command. Not a CI test (shared runners make timing tests fail at random).
- **R22** The queries behind fetching one note, its history or its grants, and listing a user's
  notes, use indexes, so their cost grows with what the caller can see rather than with the
  total number of notes. DECISIONS.md lists the indexes. No query-plan test.
- **R23** Every error is RFC 9457 `application/problem+json`, including 400, 401, 404 (unknown
  paths too), 405, 409, 412, 422, 428 and 500. No stack traces or SQL in any response.
- **R24** Stable contract: every API path starts with `/v1/`, the OpenAPI document is served at
  `/openapi.json` (and shown at `/docs`), IDs are UUID4 strings and times are UTC ISO 8601.
- **R25** On Python 3.11 or newer, a reviewer runs the service from a fresh clone with three
  commands and the tests with one (`pytest -q`), as the README shows. Each test uses its own
  temporary database, and the tests pass in any order.
- **R29** Every response, errors included, carries `X-Request-ID`: the caller's own if it is 1
  to 64 letters, digits, `.`, `_` or `-`, otherwise a new UUID. Each request writes one JSON
  line to stdout: the request ID, method, route template (such as `/v1/notes/{note_id}`),
  status, time in ms and user ID. It never holds a token, a body or the query string
  (DECISIONS row 33).

Design target: thousands of active users, millions of notes, few people editing one note at
once. The demo runs on one machine with one SQLite file.

## Deliverables

- **R26** The README names the two or three design choices I spent the most time on, and why I
  made each one.
- **R27** The README says what I would change, add or stop doing with more time.
- **R28** The repository is public and holds all the source code and tests. Its history is one
  pull request per step, each with green CI before it merges.

## Assumptions

- A note is a title (required, 1 to 200 characters) and a plain-text body (0 to 100,000
  characters). Anything outside that is 422.
- The app saves on a click or when the user pauses, never per keystroke, so one version per
  save is affordable. After a 412 the app keeps the user's text on the device, fetches the
  latest version and lets the user merge. The server keeps no drafts.
- The app polls the open note at least every 30 seconds, with `If-None-Match`. With one
  database a change is visible at once. At scale a reader may be up to 30 seconds behind (a
  replica or cache), but a write is always checked against the latest version.
- Users, teams, memberships and tokens are seeded demo data. In production they come from the
  identity provider: `app/auth.py` checks its tokens, and team memberships are copied from it
  into the `memberships` table, by a sync job (SCIM) or from the groups in the sign-in token.
  The queries that decide who can see or edit a note don't change. The last-owner rule would
  then count people, not grants (DECISIONS row 30). A membership change takes effect on the
  next request.
- An owner grant to a team counts as an owner for R10.
- `If-Match` applies to the note itself. Grants use PUT (sets the role) and DELETE, without
  `If-Match`, because the version tracks the content. The last-owner rule (R10) is checked in
  the same transaction as the change instead.
- `If-Match: *` is not accepted (428): a save must name the version it was based on.
- A note ID that isn't a valid UUID gives 404, the same as an unknown one.
- User and team IDs are not secret inside the organization, so granting to an unknown one can
  say so (422).
- The note response doesn't include the caller's role. The app learns a limit from a 403.
- Only single-note fetches support 304. Lists don't.

## Out of scope

- Live co-editing, cursors and presence: a different product. For small teams, a 412 and a
  merge in the app are enough.
- Rollback to an earlier version: every version is kept (R13), so an app can bring one back by
  saving its text again.
- Rich text and attachments: the body is plain text, which can hold Markdown. Files need
  storage outside the database.
- A front end: this is the back end; any app can use the API.
- Real single sign-on. Demo bearer tokens stand in for it: identity is one dependency in
  `app/auth.py`, which a check of the identity provider's tokens replaces (Assumptions).
- Managing users, teams or memberships through the API: the identity provider owns them
  (Assumptions; DECISIONS rows 14 and 30).
- Agent (on-behalf-of) access: it needs tokens that name both the agent and the person, and
  those come from the identity provider.
- Editors re-sharing a note: only owners decide who sees a note, so access never spreads
  further than an owner chose.
- Keeping refused edits as server-side drafts: after a 412 the app still has the user's text
  and merges it on the device (Assumptions).
- Ranked or word-based search, tags and folders: finding text anywhere in a title or body is
  enough for a small team's notes (DECISIONS row 32). Indexed search is under "At scale".
- Undeleting or purging deleted notes: a deleted note stays in the database, so undelete can be
  added later; purging belongs with the retention rule under "Stop" in the README.
- Issuing, expiring or rotating tokens: the identity provider's job. The demo tokens are seeded.
- Letting readers see who has access to a note: later. Owners only for now (R9), because
  showing less is the safer default (DECISIONS row 2).

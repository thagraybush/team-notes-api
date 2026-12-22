# Shared Notes API

The back end for a note-taking app shared across teams: notes, sharing with users and teams,
version history, and saves that can't silently overwrite each other. FastAPI and SQLite.
What it must do is in [REQUIREMENTS.md](REQUIREMENTS.md).

## Quickstart

Needs Python 3.11 or newer.

```sh
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --reload
```

The API is at http://127.0.0.1:8000, with interactive docs at http://127.0.0.1:8000/docs (use
**Authorize** with a token below). On first start the service creates `./app.db` and seeds the
demo users. Set `APP_DB_PATH` to use another file.

Run the tests:

```sh
pytest -q
```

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

```sh
curl -X POST http://127.0.0.1:8000/v1/notes \
  -H 'Authorization: Bearer demo-token-ann' -H 'Content-Type: application/json' \
  -d '{"title": "Hello", "body": "First note"}'
```

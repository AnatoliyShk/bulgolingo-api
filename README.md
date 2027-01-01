# Bulgolingo API

Backend for a Bulgarian language-learning app, built with FastAPI: a REST API plus a
Telegram bot that sends fill-in-the-blank exercises from the shared database.

## Features
- JWT-based login and route protection
- Lesson, exercise, and learning-path REST endpoints backed by a shared PostgreSQL database
- Telegram bot that sends a random stored fill-in-the-blank exercise every hour
- Free-form questions to Google Gemini (`POST /ask`)
- Retrieval-augmented (RAG) generation of scripted Bulgarian dialogue trees with English translations, grounded in the lexemas stored in the database

## Stack
Python 3 · FastAPI · SQLAlchemy (async) · PostgreSQL · aiogram · APScheduler · JWT (PyJWT + bcrypt) · Docker

## Architecture
Two runtime processes:
1. **FastAPI server** (`main.py`) — REST API, connects to PostgreSQL via async SQLAlchemy (`app/database.py`)
2. **Telegram bot + scheduler** (`scheduler.py`) — sends exercises hourly, built on aiogram + APScheduler

Each resource is its own module under `app/`:
- `app/auth/` — `User` model, `POST /login` (JWT), `get_current_user` dependency used to protect routes
- `app/learning_paths/` — `LearningPath` model + routes
- `app/lessons/` — `Lesson` model + routes
- `app/exercises/` — `Exercise` model + routes
- `app/lexemas/` — `Lexema` model + routes
- `app/scripted_dialogues/`, `app/scripted_lines/` — scripted dialogue models + routes
- `app/gemini/` — Gemini AI proxy route and the embedding layer (`rag.py`)
- `app/rag/` — retrieval and dialogue-tree generation routes

Business logic lives in service modules next to the models they work on (`app/exercises/service.py` —
`ExerciseService`, which picks a random fill-in-the-blank exercise for `scheduler.py`;
`app/lexemas/service.py` and `app/scripted_dialogues/service.py` for RAG and dialogue trees).

Exercises are read-only here apart from DELETE: the Laravel app owns their content and stores it as
columns and rows (`prompt`, `explanation`, `exercise_options`, `exercise_word_pairs`), not in the
legacy `exercises.clause` JSON column, which Laravel no longer reads or writes. `Exercise.clause` is
assembled from those columns the way Laravel's `storedClause()` does, so create and edit exercises in
the Laravel app.

The connected PostgreSQL database is the same one used by the companion Laravel app (`bulgolingo`) —
this API reads/writes the shared production schema (`learning_paths`, `lessons`, `exercises`, `users`, etc.),
it does not own a separate database.

## Current endpoints
Every endpoint requires `Authorization: Bearer <token>` except `GET /`, `GET /docs`/`/redoc`, and `POST /login` itself.
`Admin` in the Auth column means the token must belong to an admin; anyone else gets `403`.

Every list endpoint (`GET /learning-paths/`, `/lessons/`, `/exercises/`, `/lexemas/`, `/scripted-dialogues/`,
`/scripted-lines/`) is paged: `?limit=` (default 100, max 500) and `?offset=` (default 0), ordered by
creation. To fetch everything, keep raising `offset` by `limit` until a page comes back empty.

### General
| Method | Route | Auth | Notes |
|---|---|---|---|
| GET | `/` | No | Health check: runs `select 1`; `200 {"status": "ok"}`, or `503` when the database does not answer |
| GET | `/docs`, `/redoc` | No | Interactive API docs (Swagger / ReDoc) |

### `app/auth`
| Method | Route | Auth | Notes |
|---|---|---|---|
| POST | `/login` | No | Exchange `{email, password}` for a JWT access token; 5 failed tries a minute per email and IP, then `429` with `Retry-After` |

Learning paths, lessons and exercises follow Laravel's visibility rule: `premium` paths are for premium accounts and
admins, `test` paths for admins only, and a lesson or exercise is visible when it is in a visible path or in none.
Hidden ones are left out of lists and answer `404`.

### `app/learning_paths`
| Method | Route | Auth | Notes |
|---|---|---|---|
| GET | `/learning-paths/` | Yes | List learning paths |
| GET | `/learning-paths/{id}` | Yes | Get one learning path |

### `app/lessons`
| Method | Route | Auth | Notes |
|---|---|---|---|
| GET | `/lessons/` | Yes | List lessons |
| POST | `/lessons/` | Admin | Create a lesson |
| GET | `/lessons/{id}` | Yes | Get one lesson |
| PUT | `/lessons/{id}` | Admin | Replace a lesson |
| PATCH | `/lessons/{id}` | Admin | Partially update a lesson |
| DELETE | `/lessons/{id}` | Admin | Delete a lesson |

### `app/exercises`
| Method | Route | Auth | Notes |
|---|---|---|---|
| GET | `/exercises/` | Yes | List exercises |
| GET | `/exercises/{id}` | Yes | Get one exercise |
| DELETE | `/exercises/{id}` | Admin | Delete an exercise |

### `app/lexemas`
| Method | Route | Auth | Notes |
|---|---|---|---|
| GET | `/lexemas/` | Yes | List lexemas; filter by `word` or `exercise_id` |
| POST | `/lexemas/` | Admin | Create a lexema |
| GET | `/lexemas/{id}` | Yes | Get one lexema |
| PUT | `/lexemas/{id}` | Admin | Replace a lexema |
| PATCH | `/lexemas/{id}` | Admin | Partially update a lexema |
| DELETE | `/lexemas/{id}` | Admin | Delete a lexema |

### `app/scripted_dialogues`
| Method | Route | Auth | Notes |
|---|---|---|---|
| GET | `/scripted-dialogues/` | Yes | List dialogues; filter by `bot_id` or `user_id` |
| POST | `/scripted-dialogues/` | Yes | Create a dialogue |
| GET | `/scripted-dialogues/{id}` | Yes | Get one dialogue |
| PUT | `/scripted-dialogues/{id}` | Yes | Replace a dialogue |
| PATCH | `/scripted-dialogues/{id}` | Yes | Partially update a dialogue |
| DELETE | `/scripted-dialogues/{id}` | Yes | Delete a dialogue |

### `app/scripted_lines`
| Method | Route | Auth | Notes |
|---|---|---|---|
| GET | `/scripted-lines/` | Yes | List lines; filter by `dialogue_id` |
| POST | `/scripted-lines/` | Yes | Create a line |
| GET | `/scripted-lines/{id}` | Yes | Get one line |
| PUT | `/scripted-lines/{id}` | Yes | Replace a line |
| PATCH | `/scripted-lines/{id}` | Yes | Partially update a line |
| DELETE | `/scripted-lines/{id}` | Yes | Delete a line |

### `app/gemini`
| Method | Route | Auth | Notes |
|---|---|---|---|
| POST | `/ask` | Yes | Proxy to Gemini AI |

### `app/rag`
| Method | Route | Auth | Notes |
|---|---|---|---|
| POST | `/rag/dialogue-trees` | Yes | Generate a scripted Bulgarian dialogue tree grounded in stored lexemas |
| GET | `/rag/lexemas` | Yes | Inspect retrieval: nearest lexemas for a query `q`, top `k` |
| POST | `/rag/index` | Admin | Re-embed lexemas; `since=<date>` re-embeds only those changed at or after it |

## AI usage limit
Every user gets `GEMINI_REQUESTS_PER_HOUR` (default 30) AI generations per rolling hour, shared by `POST /ask`,
`POST /rag/dialogue-trees` and the MCP tool. Over the limit, REST answers `429` with a `Retry-After` header
(seconds) and the MCP tool returns an error saying when to try again. Word search (`GET /rag/lexemas`) is not
limited. Counts are kept in memory, so they reset when the API restarts.

## MCP server
The app also runs an MCP server at `http://localhost:8000/mcp/`, built with the official MCP Python SDK. It lets
an AI client such as Claude Code generate dialogue trees in conversation, with one tool:

- `generate_dialogue_tree(topic, level, depth, branching, lexemas, bot_id)` — the same as
  `POST /rag/dialogue-trees`: leave `bot_id` empty to preview a tree, set it to save one.

It uses the same login as the API. Get a token from `POST /login` and export it before starting Claude Code,
which picks the server up from `.mcp.json`:
```bash
export BALKANBUDDY_AI_TOKEN=<access_token from POST /login>
claude
```
Or let `scripts/bb-claude` do the login and start Claude Code in one step (leave the password out to be
prompted for it, which keeps it out of your shell history; `BALKANBUDDY_API_URL` overrides the address):
```bash
scripts/bb-claude you@example.com
```
Tokens expire after `JWT_EXPIRE_MINUTES` (60 by default), so log in again when the server starts refusing.
Course content (paths, lessons, exercises) is the Laravel app's MCP server; this one only adds AI generation.

## RAG dialogue trees
`POST /rag/dialogue-trees` embeds the topic, pulls the nearest lexemas out of the database, and asks
Gemini for a **determined** dialogue tree: the whole tree is generated up front, so every node has a
fixed set of learner replies and playing it back needs no further model calls. Each node carries the
partner's line in Bulgarian with its English translation; each reply carries the learner's line in
both languages.

```jsonc
// request
{ "topic": "ordering coffee", "level": "A2", "depth": 3, "branching": 2, "lexemas": 12 }
```

```jsonc
// response (abridged)
{
  "title_bg": "В кафенето", "title_en": "At the cafe",
  "topic": "ordering coffee", "level": "A2", "depth": 3, "branching": 2,
  "lexemas": [{ "id": "...", "word": "кафе", "score": 0.81 }],
  "root": {
    "id": "n1",
    "line_bg": "Добър ден! Какво желаете?",
    "line_en": "Good day! What would you like?",
    "lexemas": ["кафе"],
    "replies": [{ "option_bg": "...", "option_en": "...", "next": { "id": "n1.1", "...": "..." } }]
  },
  "dialogue_id": null
}
```

- `depth` (1–5) and `branching` (1–4) describe a complete tree; the two together may not exceed 40 nodes.
- `level` is CEFR (`A1`–`C2`).
- Pass `bot_id` to also store the tree as a scripted dialogue — one `scripted_lines` row per node, with
  the node's `id`/`parent_id` inside `clause` — and `dialogue_id` comes back populated.
- Generation runs at `temperature=0` with a fixed seed, and the result is validated to be a complete
  tree of the requested shape (one retry with the fault fed back to the model, then `502`).
- The vector index lives in memory and keeps itself current: each search notices words added, edited
  (here or in Laravel) or deleted since the last build and re-embeds only those. `POST /rag/index` is for
  forcing it, e.g. after an exercise linked to a word changes its sentence. `POST /rag/index?since=2026-09-01`
  re-embeds only the lexemas created or updated at or after that moment and merges them into the
  existing index, leaving every other vector untouched — `since` also accepts a full timestamp
  (`2026-09-01T12:30:00Z`). The response reports `embedded`, `total` and `partial`; a dated call on a
  cold index has nothing to merge into, so it falls back to a full rebuild and reports `partial: false`.
  Lexemas with no `created_at`/`updated_at` cannot be placed in time and stay out of a dated refresh.

## Environment variables
Copy `.env.example` to `.env` and set:
- `BOT_TOKEN` — Telegram bot token (optional; when empty, `scheduler.py` exits cleanly and the bot is off)
- `TELEGRAM_CHAT_ID` — chat the scheduler sends exercises to (required by `scheduler.py` only)
- `GEMINI_API_KEY` — Google Gemini API key
- `DATABASE_URL` — async SQLAlchemy PostgreSQL URL, e.g. `postgresql+asyncpg://user:pass@host:5432/dbname`
- `JWT_SECRET_KEY` — random secret used to sign/verify login tokens, at least 32 characters (`openssl rand -hex 32`); the app refuses to start otherwise
- `JWT_ALGORITHM` — signing algorithm (default `HS256`)
- `JWT_EXPIRE_MINUTES` — token lifetime in minutes (default `60`)
- `GEMINI_MODEL` — generation model (default `gemini-2.5-flash`)
- `GEMINI_EMBED_MODEL` — embedding model for retrieval (default `gemini-embedding-001`)
- `GEMINI_EMBED_DIM` — embedding dimensions (default `768`)

## Running locally
```bash
uv run uvicorn main:app --reload    # FastAPI server on :8000
uv run python scheduler.py         # Telegram bot, separate process
uv run pytest                      # tests (no DB or Gemini needed)
```

## Docker
```bash
docker compose up --build      # runs fastapi + scheduler services
```
Requires an external Docker network named `sail` — create it first if it doesn't exist
(`docker network create sail`).

## Known issues
- The RAG vector index is per-process and in memory: it is rebuilt on the first request after each restart, which costs one embedding call per lexema.

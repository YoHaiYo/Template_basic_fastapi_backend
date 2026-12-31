# Template: Basic FastAPI Backend

A clean, async FastAPI backend template with a complete, secure JWT auth flow.
Start a new project from it, or read it to learn how token auth works with Redis.

- **Stack:** FastAPI · async SQLAlchemy + PostgreSQL (asyncpg) · Redis · Alembic · uv
- **Auth:** access/refresh tokens, refresh token rotation, reuse detection, logout on every device
- **Try it:** a one-page [auth playground](./web/index.html) that calls the API from the browser

> Based on [brianobot/fastAPI_project_structure](https://github.com/brianobot/fastAPI_project_structure), reworked with uv, split database settings, configurable CORS, and a web playground.

## Contents
- [Features](#features)
- [Quick start](#quick-start)
- [Try the auth flow](#try-the-auth-flow)
- [How the auth works](#how-the-auth-works)
- [Configuration](#configuration)
- [Project structure](#project-structure)
- [Adding a feature](#adding-a-feature)
- [Commands](#commands)
- [Code style](#code-style)
- [Gotchas](#gotchas)
- [CI](#ci)

## Features
- 🔐 **JWT auth:** sign up, log in, refresh, log out, change password, `GET/PATCH /me`
- 🔁 **Refresh token rotation + reuse detection:** a stolen refresh token works at most once, and reusing one ends every session
- 🧰 **Redis** for the token blacklist, per-user token versions and rate-limit counters
- 🚦 **Per-IP rate limiting** as a small FastAPI dependency (no extra library)
- 🗄️ **Async PostgreSQL** with SQLAlchemy 2.0 and Alembic migrations
- ⚙️ **Typed settings** from `.env` with pydantic-settings, including split `POSTGRES_*` variables and comma-separated `ALLOWED_ORIGINS`
- 🛡️ **Hardening:** security headers, request body size limit, docs hidden in production, timing-safe login
- 🩺 **`/health`** probe and a startup check for the database and Redis
- 📝 JSON file logging with daily rotation
- 🌐 **Web playground** to click through the whole auth flow

## Quick start

### Prerequisites
| Tool | Notes |
| --- | --- |
| [uv](https://docs.astral.sh/uv/) | Installs Python 3.12+ itself if needed (pinned in [`.python-version`](./.python-version)) |
| PostgreSQL | Any recent version |
| Redis | Required: auth and rate limiting use it. On Windows, use [Memurai](https://www.memurai.com/) or Redis in WSL |
| make *(optional)* | Shortcuts for the commands below. On Windows: `winget install ezwinports.make` |

### Steps
1. **Install dependencies**
   ```bash
   uv sync
   ```
2. **Create a database** (e.g. in psql or DBeaver)
   ```sql
   CREATE USER myuser WITH PASSWORD 'mypassword';
   CREATE DATABASE mydb OWNER myuser;
   ```
3. **Configure** — copy [`.env.example`](./.env.example) to `.env`, then set the `POSTGRES_*` values and a `JWT_SECRET`:
   ```bash
   cp .env.example .env
   uv run python -c "import secrets; print(secrets.token_urlsafe(64))"   # paste as JWT_SECRET
   ```
   For local development also set `DEBUG=True` (opens the API docs).
4. **Run the migrations**
   ```bash
   uv run alembic upgrade head      # or: make migration
   ```
5. **Start the server**
   ```bash
   uv run uvicorn app.main:app --reload   # or: make run
   ```
6. Open:
   - http://localhost:8000/health — should report `database` and `redis` as `ok`
   - http://localhost:8000/docs — interactive API docs

## Try the auth flow
[`web/index.html`](./web/index.html) is a dependency-free page that calls the auth API and shows every request and response.

```bash
uv run python -m http.server 3000 -d web    # or: make web
```
Open **http://localhost:3000** (not `127.0.0.1`: the origin must match `ALLOWED_ORIGINS`). If you use VS Code Live Server instead, add `http://127.0.0.1:5500` to `ALLOWED_ORIGINS` and restart the server.

Things to try:
1. **Sign up → Log in → GET /me**
2. **Refresh tokens:** both tokens change; the old refresh token is now blacklisted
3. **Security lab:** reuse the previous refresh token → `401`, and your current access token stops working too
4. **Log out**, then replay the old access token → `401`

Watch Redis while you click (`redis-cli monitor`, or `memurai-cli monitor` on Windows) to see the blacklist and counters change.

## How the auth works

### Two tokens
| | Access token | Refresh token |
| --- | --- | --- |
| Purpose | Proves who you are on each request | Gets a new token pair |
| Sent as | `Authorization: Bearer <token>` on login-only routes | JSON body of `POST /v1/auth/refresh_token` only |
| Lifetime | 15 minutes (`ACCESS_TOKEN_LIFESPAN_MIN`) | 28 days (`REFRESH_TOKEN_LIFESPAN_DAYS`) |
| `type` claim | `access` | `refresh` |

Both are JWTs signed with `JWT_SECRET` and carry `sub` (email), `ver` (token version), `type`, `exp` and a random `jti`. The `type` claim makes them non-interchangeable: login-only routes reject refresh tokens, and the refresh endpoint rejects access tokens.

A client is expected to refresh automatically: when a request gets `401` because the access token expired, call the refresh endpoint once, then retry the request.

### What Redis stores
| Key | Written when | Purpose |
| --- | --- | --- |
| `<the JWT itself>` | Logout, refresh | **Blacklist.** Expires when the token would have expired anyway |
| `token-version-<email>` | Logout, password change, refresh token reuse | **Global logout.** Every token carries `ver`; bumping this counter rejects all older tokens on every device |
| `ratelimit:<scope>:<ip>` | Every `/v1` request | **Rate limiting.** Fixed-window counter per IP |

### Rotation and reuse detection
```
login        → A1 + R1
refresh(R1)  → A2 + R2      R1 is blacklisted
refresh(R1)  → 401          R1 came back: likely stolen → token version bumped
GET /me (A2) → 401          every earlier token, including A2, is now invalid
```
A legitimate client always holds the newest refresh token, so a blacklisted one coming back means it leaked. The server can't tell the attacker from the user, so it ends every session.

A step-by-step walkthrough of a login request (in Korean, with diagrams) is in [docs/login-flow.md](./docs/login-flow.md).

### Making a route login-only
Add `CurrentUserDep`. [`get_current_user`](./app/dependencies.py) checks the blacklist, signature, expiry, `type` and `ver`, then loads the user:
```python
@router.get("/orders")
async def my_orders(user: CurrentUserDep, db: DBDep):
    ...
```

## Configuration
Settings live in [`app/settings.py`](./app/settings.py) and are read from environment variables or `.env`.

| Variable | Default | Notes |
| --- | --- | --- |
| `POSTGRES_HOST` / `POSTGRES_PORT` | `localhost` / `5432` | |
| `POSTGRES_DB` / `POSTGRES_USER` | `postgres` / `postgres` | |
| `POSTGRES_PASSWORD` | **required** | Special characters are escaped for you |
| `POSTGRES_POOL_SIZE` / `POSTGRES_MAX_OVERFLOW` | `5` / `10` | Connection pool size |
| `POSTGRES_SSL_MODE` | `prefer` | `disable` for a local server; `require` or stricter in production |
| `ALLOWED_ORIGINS` | *(empty: no cross-origin requests)* | Comma-separated, e.g. `"http://localhost:3000,http://localhost:5173"` |
| `DEBUG` | `False` | `True` opens the API docs to everyone and relaxes startup checks |
| `JWT_SECRET` | **required when `DEBUG=False`** | At least 32 characters, or the app refuses to start |
| `JWT_ALGORITHM` | `HS256` | |
| `ACCESS_TOKEN_LIFESPAN_MIN` | `15` | Minutes |
| `REFRESH_TOKEN_LIFESPAN_DAYS` | `28` | Days |
| `REDIS_HOST` / `REDIS_PORT` | `localhost` / `6379` | |
| `RATE_LIMIT_PER_MINUTE` | `120` | Default per-IP limit on every `/v1` route |
| `MAX_REQUEST_BODY_BYTES` | `1048576` (1 MB) | Larger bodies get `413` |

The database URL is built from the `POSTGRES_*` values as `postgresql+asyncpg://...` and is available as `settings.DATABASE_URL`.

## Project structure
```
.
├── app/
│   ├── main.py            # app factory: middleware, exception handlers, startup check
│   ├── settings.py        # configuration (pydantic-settings)
│   ├── database.py        # async engine + session factory
│   ├── dependencies.py    # get_db, get_current_user
│   ├── api_router.py      # mounts feature routers under /v1 with the default rate limit
│   ├── rate_limit.py      # RateLimit dependency (Redis-backed)
│   ├── redis_manager.py   # async Redis wrapper
│   ├── middlewares.py     # request logging, body-size limit, security headers, docs gate
│   ├── logger.py          # JSON file logging (logs/app.log)
│   ├── models/            # SQLAlchemy models; _base.py adds UUID id + timestamps
│   ├── schemas/           # Pydantic request/response models
│   ├── services/          # business logic
│   └── routers/           # HTTP endpoints (auth.py, health.py)
├── alembic/               # migrations
├── web/index.html         # auth playground
├── .env.example
├── Makefile
├── pyproject.toml         # dependencies (managed by uv)
└── uv.lock                # pinned versions — commit this
```

### Layers
Each feature is split across four layers. Follow the shape of the `auth` feature:

| Layer | Responsibility |
| --- | --- |
| [`routers/`](./app/routers) | Endpoints, dependency wiring, `response_model`. Kept thin: no business logic |
| [`services/`](./app/services) | Business logic: queries, password and token handling, Redis access |
| [`schemas/`](./app/schemas) | Pydantic models; all request validation lives here |
| [`models/`](./app/models) | SQLAlchemy ORM models, all inheriting `AbstractBase` |

Middleware order (outermost first): request logging → body-size limit → security headers → docs gate → TrustedHost → GZip → CORS.

## Adding a feature
1. **Model** in `app/models/<feature>.py`, then import it in [`app/models/__init__.py`](./app/models/__init__.py) and add it to `__all__`. Alembic only sees models imported there.
2. **Migration:**
   ```bash
   uv run alembic revision --autogenerate -m "add <feature>"
   uv run alembic upgrade head
   ```
3. **Schemas** in `app/schemas/<feature>.py`, **service** in `app/services/<feature>.py`.
4. **Router** in `app/routers/<feature>.py`, then include it in [`app/api_router.py`](./app/api_router.py).

### Paginated responses
[`PaginatedResponse[T]`](./app/schemas/__init__.py) gives list endpoints one shared shape:
```python
from app.schemas import PaginatedResponse
from app.schemas.auth import UserModel

@router.get("/users", response_model=PaginatedResponse[UserModel])
async def list_users(db: DBDep, page: int = 1, per_page: int = 20):
    ...
    return PaginatedResponse[UserModel](
        total_results=total_results,
        current_page=page,
        total_pages=-(-total_results // per_page),  # ceiling division
        per_page=per_page,
        results=users,
    )
```
It uses PEP 695 generics (`class PaginatedResponse[T]`), so it needs Python 3.12+ and mypy ≥ 1.12.

## Commands
| Task | Command | make |
| --- | --- | --- |
| Install dependencies | `uv sync` | `make install` |
| Run the dev server | `uv run uvicorn app.main:app --reload` | `make run` |
| Run in production | see the `run-prod` target in the [Makefile](./Makefile) | `make run-prod` |
| Serve the playground | `uv run python -m http.server 3000 -d web` | `make web` |
| Apply migrations | `uv run alembic upgrade head` | `make migration` |
| Lint and type-check | `uv run ruff check app && uv run mypy app` | `make lint` |
| Format | `uv run ruff format app` | |
| Add a package | `uv add <pkg>` (dev tool: `uv add --dev <pkg>`) | |
| Upgrade locked versions | `uv lock --upgrade` | |

## Code style
- Functions used only inside their own module start with `_` (e.g. `_hash_password`). Anything another module imports stays public.
- Module constants go at the top of the file, right after the imports.
- Docstrings follow Google style. Self-explanatory functions don't need one. A docstring with any section is complete: `Args:` for every parameter, `Returns:` unless the return is `None`, and `Raises:` when relevant.
- Route handlers get a one-line docstring only, because FastAPI shows it in Swagger.

## Gotchas
- **Redis is required, and its client is async.** Without Redis, every `/v1` request fails, because the rate limiter runs on all of them. `await` every `redis_manager` call.
- **API docs are hidden unless `DEBUG=True` or the caller's IP is in `DOCS_ALLOWED_IPS`** ([`app/middlewares.py`](./app/middlewares.py)). Otherwise `/docs`, `/redoc` and `/openapi.json` return the same `404` as an unknown route.
- **Behind a proxy, run uvicorn with `--proxy-headers --forwarded-allow-ips=<proxy IP>`** (`make run-prod`). Otherwise rate limiting, logging and the docs IP allowlist see the proxy's IP. Never use `--forwarded-allow-ips="*"`.
- **CORS origins must match exactly.** No trailing slash (it is stripped for you), and `localhost` ≠ `127.0.0.1`. `--reload` doesn't watch `.env`, so restart after changing it.
- **Old access tokens survive a refresh.** Rotation blacklists only the refresh token; the previous access token stays valid until it expires (at most 15 minutes).
- **Sign-up reveals whether an email exists** (`400 Email already registered`). There is no email verification or password reset; users change their password via `PATCH /v1/auth/me`.
- **The rate limit is a fixed window**, so a client can burst up to 2× the limit around a window boundary. Over the limit you get `429` with `Retry-After`.
- **`app/main.py` contains `{{ project_name }}`-style placeholders** for the title, version and summary. Fill them in per project.
- **Windows with a non-ASCII user folder:** asyncpg can crash with `OSError: [Errno 42] Illegal byte sequence` while looking for client certificates. Set `POSTGRES_SSL_MODE=disable` for a local server. If an MSI installer fails with code 1603, rerun it from an admin terminal with `$env:TEMP="C:\Temp"; $env:TMP="C:\Temp"`.

## CI
GitHub Actions in [`.github/workflows`](./.github/workflows):
- **Lint** (push to `dev`): ruff, black, isort and mypy; if they pass, opens a pull request from `dev` to `master`.
- **Auto Merge PR** (pull requests to `master`): merges them automatically. Needs a `MY_PERSONAL_TOKEN` repository secret.
- **Dependency Security Audit** (push to `dev`, weekly): pip-audit on the locked dependencies, and Bandit on the source.
- **Dependabot** checks Python packages and Actions versions weekly.

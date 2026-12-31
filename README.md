# FastAPI Project Structure Template
⚙️ You can Generate Project Interactively Based on this template with the [FastAPI Gen8 CLI Tool](https://pypi.org/project/fastapi-gen8/)


[📖 Read Article here](https://medium.com/@brianobot9/the-ultimate-fastapi-project-blueprint-build-scalable-secure-and-maintainable-systems-with-ease-acbc4e058012)

This repository provides a clean and scalable template for building FastAPI applications. It is designed to help you start new projects quickly with best practices in mind.

## ⚡️ Features Included
- 📘 Organized project structure
- 🗒️ [Predefined Environment Configuration](./app/settings.py) with [Pydantic-Settings](https://docs.pydantic.dev/latest/concepts/pydantic_settings/)
- 🛜 Dependency management Setup for [Common Dependencies](./app/dependencies.py)
  - `get_db`: Async Database Session Dependency
  - `get_current_user`: Async User dependency. Extracts the user from the request's access token, and raises a 401 if the token is missing, invalid, blacklisted, or is not an **access** token.

- 👤 Initial [User Model](./app/models/auth.py) and [User Authentication Endpoints](./app/routers/auth.py)
- 🔐 Full JWT auth flow: signup, sign-in issuing separate **access** and **refresh** tokens (each tagged with a `type` claim so they are not interchangeable), password change, and logout via a Redis token blacklist.
- 🧰 Async [Redis manager](./app/redis_manager.py) (`redis.asyncio`) backing the token blacklist and per-user token versions.
- 🔒 Docs (`/docs`, `/redoc`, `/openapi.json`) gated behind a `DEBUG` flag **or** an IP allowlist — hidden with a 404 otherwise.
- 🚦 Per-IP rate limiting with a small built-in [`RateLimit` dependency](./app/rate_limit.py) (Redis-backed, no extra library).
- 🩺 `/health` readiness probe and a startup connectivity check for the database and Redis.
- 📝 [Predefined Logging](./app/logger.py) Configuration
- ⏺️ [Alembic Data Migration](./alembic) Configuration and [alembic.ini](alembic.ini)


## Getting Started
> Requires **[uv](https://docs.astral.sh/uv/)** and **Python 3.12+** (the codebase uses PEP 695 generic syntax). uv installs the right Python itself if it's missing (pinned in [`.python-version`](./.python-version)).

In order to get started with the FastAPI Project, follow the following steps
- [ ] Install dependencies into `.venv` (exact versions from [`uv.lock`](./uv.lock)):
   ```bash
    uv sync
    ```
- [ ] Create an .env file from the .env.example file and provide values for missing environment variables
      - 1. Set the `POSTGRES_*` values to point at an accessible PostgreSQL server
      - 2. Set `DEBUG=True` for local development (also exposes the interactive docs — see Quirks)
- [ ] Ensure a **Redis** server is running and reachable at `REDIS_HOST`/`REDIS_PORT` (defaults to `localhost:6379`). The auth flows talk to a real Redis instance.
- [ ] Apply Initial Database Migration for Ensure Database Connection string is valid
      ```bash
      uv run alembic upgrade head
      ```
- [ ] Start Local Server with the following command
      ```bash
      uv run uvicorn app.main:app --reload   # or: make run-local
      ```

### Managing dependencies with uv

| Task | Command |
| --- | --- |
| Install / update `.venv` from the lock file | `uv sync` |
| Add a package | `uv add <package>` (dev tool: `uv add --dev <package>`) |
| Remove a package | `uv remove <package>` |
| Upgrade locked versions | `uv lock --upgrade` |
| Run anything inside the venv | `uv run <command>` (no activation needed) |

Dependencies are declared in [`pyproject.toml`](./pyproject.toml); commit [`uv.lock`](./uv.lock) so every machine installs the same versions.

## Architecture

The template is **async-first** and organizes each feature across four layers. When you add a feature, follow the same shape the `auth` feature uses:

| Layer | Responsibility |
| --- | --- |
| [`routers/`](./app/routers) | HTTP endpoints, dependency wiring, and `response_model`. Kept **thin** — no business logic. |
| [`services/`](./app/services) | Business logic: DB queries, token/password orchestration, Redis access. |
| [`schemas/`](./app/schemas) | Pydantic request/response models — all validation lives here. |
| [`models/`](./app/models) | SQLAlchemy ORM models (persistence). All inherit `AbstractBase` → UUID PK + `date_created`/`date_updated`. |

Request flow: a router aggregates into [`app/api_router.py`](./app/api_router.py) under the `/v1` prefix, which is mounted in [`app/main.py`](./app/main.py). `main.py` also assembles the middleware stack (CORS → GZip → TrustedHost → docs gate → request logging), and uniform JSON exception handlers.

Supporting singleton: [`redis_manager`](./app/redis_manager.py) (async Redis for the token blacklist and per-user token versions).

### Paginated responses

[`app/schemas/__init__.py`](./app/schemas/__init__.py) provides a reusable generic envelope for list endpoints, `PaginatedResponse[T]`, so paginated payloads share one consistent shape:

| Field | Meaning |
| --- | --- |
| `total_results` | total rows matching the query |
| `current_page` | 1-based page number returned |
| `total_pages` | total number of pages |
| `per_page` | page size used |
| `results` | the page of items, typed as `list[T]` |

Parameterize it with the item schema and use it as the endpoint's `response_model`:

```python
from app.schemas import PaginatedResponse
from app.schemas.auth import UserModel

@router.get("/users", response_model=PaginatedResponse[UserModel])
async def list_users(db: DBDep, page: int = 1, per_page: int = 20):
    # ... run the query, collect `users` and `total_results` ...
    return PaginatedResponse[UserModel](
        total_results=total_results,
        current_page=page,
        total_pages=-(-total_results // per_page),  # ceiling division
        per_page=per_page,
        results=users,
    )
```

> The model uses PEP 695 generic syntax (`class PaginatedResponse[T]`), which needs **Python 3.12+** and **mypy ≥ 1.12** — the CI workflows and the pre-commit `mypy` pin are set accordingly. On an older toolchain you'd see `Name "T" is not defined`; bump the versions (or fall back to the classic `Generic[T]` + `TypeVar` form).

## Project Structure

```
fastapi-project-structure/
├── app
│   ├── main.py            # app factory: middleware, error handlers, startup check
│   ├── settings.py        # config from .env (pydantic-settings)
│   ├── database.py        # async SQLAlchemy engine + session factory
│   ├── dependencies.py    # get_db, get_current_user
│   ├── api_router.py      # mounts feature routers under /v1 (+ default rate limit)
│   ├── rate_limit.py      # RateLimit dependency (Redis-backed)
│   ├── redis_manager.py   # async Redis wrapper
│   ├── middlewares.py     # logging, body-size limit, security headers, docs gate
│   ├── logger.py          # JSON file logging
│   ├── models/            # SQLAlchemy models (_base.py: UUID id + timestamps)
│   ├── routers/           # HTTP endpoints (auth.py, health.py)
│   ├── schemas/           # Pydantic request/response models
│   └── services/          # business logic
├── alembic/               # database migrations
├── alembic.ini
├── pyproject.toml         # dependencies (managed by uv)
├── uv.lock                # exact pinned versions - commit this
├── .python-version        # Python version uv uses
├── .env.example
├── Makefile
└── start.sh               # simple server deploy script
```

## Quirks & Gotchas

Things that are easy to trip over when building on this template:

- **Alembic only sees models imported in [`app/models/__init__.py`](./app/models/__init__.py).** After adding a model, import it there (and add it to `__all__`) *before* running `alembic revision --autogenerate` — otherwise the migration silently misses your table.
- **Redis is required and its client is async.** Auth flows (logout blacklist, token versions) hit a real Redis server. Every `redis_manager` call is a coroutine — `await` it.
- **Docs are gated by `DEBUG` OR the IP allowlist.** The [`AllowAuthorizedDocAccess`](./app/middlewares.py) middleware serves `/docs`, `/redoc`, and `/openapi.json` only when `settings.DEBUG` is true **or** the client IP is in `allowed_ips` (default `127.0.0.1`); otherwise it returns a 404 that hides their existence. Note this middleware runs **before** `TrustedHostMiddleware`, so a request that clears the docs gate must still use a host listed in `main.py`'s `allowed_hosts`.
- **Access and refresh tokens are not interchangeable.** Each carries a `type` claim (`access` / `refresh`). `get_current_user` rejects anything that isn't an access token; the `refresh_token` endpoint rejects anything that isn't a refresh token.
- **Refresh tokens are single-use (rotated).** Each call to `/refresh_token` blacklists the presented refresh token and returns a fresh access **and** refresh token, so a leaked refresh token is usable at most once.
- **Logout is global, and so is a password change.** Logout blacklists the presented token(s) *and* bumps a per-user token version in Redis, so **every** token issued before it is invalidated across all devices (tokens carry a `ver` claim checked on each request). A successful **password change** bumps the same version — revoking all existing sessions, including the current one. Reusing an already-rotated refresh token is treated as theft and revokes the whole family.
- **Baseline security headers** are added to every response by `SecurityHeadersMiddleware` (`X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`, and HSTS outside `DEBUG`). No CSP is set, to avoid breaking Swagger UI.
- **Behind a proxy, run with forwarded headers** (`make run-prod` / `uvicorn --proxy-headers --forwarded-allow-ips=...`) — otherwise per-IP rate limiting and logging see the load balancer's IP, not the client's. Set `--forwarded-allow-ips` to your proxy's IP, never `"*"` (spoofable). This also keeps the docs IP-allowlist meaningful — without it a co-located proxy makes every client look like `127.0.0.1`.
- **No email verification.** `/signup` creates the account and returns it (`201`); the user can sign in right away. Because of this, `/signup` answers `400 Email already registered` for a taken email, so it reveals whether an account exists (login still runs bcrypt for unknown emails, so its timing doesn't). There is no password-reset flow: users change their password via `PATCH /v1/auth/me` with their old password.
- **`JWT_SECRET` must be ≥ 32 chars in production**, requests over `MAX_REQUEST_BODY_BYTES` (1 MB) get a 413, and every `/v1` route has a `120/minute` default rate limit (`RATE_LIMIT_PER_MINUTE`) beneath the stricter per-route limits.
- **`/health` and startup checks.** `/health` returns 503 if the DB or Redis is unreachable. On boot the app pings both; in production (`DEBUG=False`) it refuses to start if either is down, in `DEBUG` it only logs.
- **Auth endpoints are rate-limited** with `dependencies=[Depends(RateLimit(times, seconds))]` in [`app/routers/auth.py`](./app/routers/auth.py); the default limit is attached to the `/v1` router in [`app/api_router.py`](./app/api_router.py). Counters live in **Redis** ([`app/rate_limit.py`](./app/rate_limit.py)) so they hold across workers/replicas. It's a fixed window, so a client can burst up to 2× the limit around a window boundary. Over the limit you get `429` with a `Retry-After` header.
- **Access tokens are short-lived; sign secrets are enforced in production.** Access tokens default to 15 minutes (`ACCESS_TOKEN_LIFESPAN_MIN`), refresh tokens to 28 days (`REFRESH_TOKEN_LIFESPAN_DAYS`). With `DEBUG=False`, an empty `JWT_SECRET` makes the app refuse to start.
- **`app/main.py` contains `{{ project_name }}`-style placeholders** (title/version/summary). These are template placeholders meant to be filled in per project, not bugs.

## How to Download Complete Project Structure from Github

1. **Clone the repository:**
    ```bash
    git clone https://github.com/brianobot/fastAPI_project_structure.git
    cd fastAPI_project_structure
    ```

2. **Install dependencies** (uv creates `.venv` for you):
    ```bash
    uv sync
    ```

3. **Run the application:**
    ```bash
    uv run uvicorn app.main:app --reload   # or: make run-local
    ```

4. **Access the API docs:**
    - Open [http://localhost:8000/docs](http://localhost:8000/docs) in your browser.


## Environment Variables

Copy `.env.example` to `.env` and update the values as needed. Notable keys:

- `POSTGRES_HOST` / `POSTGRES_PORT` / `POSTGRES_DB` / `POSTGRES_USER` / `POSTGRES_PASSWORD` (password required) — assembled into an async `postgresql+asyncpg://...` URL in [`app/settings.py`](./app/settings.py). `POSTGRES_POOL_SIZE` (default `5`) / `POSTGRES_MAX_OVERFLOW` (default `10`) size the connection pool. `POSTGRES_SSL_MODE` (default `prefer`) — set `disable` for a local server, `require` or stricter in production.
- `ALLOWED_ORIGINS` (default empty) — comma-separated CORS origins, e.g. `"http://localhost:3000,http://localhost:8000"`
- `DEBUG` (default `False`) — when `True`, exposes the interactive docs to all clients (see Quirks)
- `REDIS_HOST` / `REDIS_PORT` (default `localhost` / `6379`)
- `JWT_SECRET` — signing key; **required when `DEBUG=False`** (the app refuses to boot with an empty secret in production). `JWT_ALGORITHM` defaults to `HS256`.
- `ACCESS_TOKEN_LIFESPAN_MIN` (default `15`, **minutes**) / `REFRESH_TOKEN_LIFESPAN_DAYS` (default `28`, days)


## Contributing
Contributions are welcome! Please open issues or submit pull requests.
#   T e m p l a t e _ b a s i c _ f a s t a p i _ b a c k e n d  
 
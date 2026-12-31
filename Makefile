# Short cuts for longer commands. Every command runs inside the uv-managed
# .venv via `uv run` - no manual activation needed.

install:
	uv sync

run:
	uv run uvicorn app.main:app --reload

# Production: --proxy-headers makes rate limiting and logging see the real
# client IP. --forwarded-allow-ips must list ONLY your proxy's address(es) -
# never "*", which lets any client spoof X-Forwarded-For and bypass rate
# limiting. Default below trusts a co-located (loopback) proxy; change it to
# your proxy's real IP/CIDR.
run-prod:
	uv run --no-dev uvicorn app.main:app --host 0.0.0.0 --port 8000 --proxy-headers --forwarded-allow-ips="127.0.0.1"

# Serve the auth playground (web/index.html) on http://localhost:3000
web:
	uv run python -m http.server 3000 -d web

migration:
	uv run alembic upgrade head

lint:
	uv run ruff check app
	uv run mypy app

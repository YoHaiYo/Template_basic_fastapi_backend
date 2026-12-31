from contextlib import asynccontextmanager
from datetime import UTC, datetime

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.requests import Request
from fastapi.responses import JSONResponse
from sqlalchemy import text
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app.api_router import api
from app.database import AsyncSessionLocal
from app.logger import logger
from app.middlewares import (
    AllowAuthorizedDocAccess,
    MaxBodySizeMiddleware,
    SecurityHeadersMiddleware,
    log_request_middleware,
)
from app.redis_manager import redis_manager
from app.routers.health import router as health_router
from app.settings import settings

# Host headers the app answers to (TrustedHostMiddleware). Add your domains.
ALLOWED_HOSTS = ["test", "127.0.0.1", "localhost"]
# Responses smaller than this (bytes) are sent uncompressed.
GZIP_MIN_SIZE = 100


async def _check_connectivity() -> None:
    """Check that the database and Redis are reachable at startup.

    Raises:
        RuntimeError: If either is unreachable and DEBUG is off. In DEBUG the
            problem is only logged, so local development can continue.
    """
    problems = []
    try:
        async with AsyncSessionLocal() as session:
            await session.execute(text("SELECT 1"))
    except Exception as exc:  # noqa: BLE001
        problems.append(f"database ({exc})")
    try:
        await redis_manager.redis_client.ping()
    except Exception as exc:  # noqa: BLE001
        problems.append(f"redis ({exc})")

    if problems:
        message = "Startup connectivity check failed: " + ", ".join(problems)
        logger.error(message)
        # In DEBUG (local/dev) log and continue; in production refuse to start.
        if not settings.DEBUG:
            raise RuntimeError(message)
    else:
        logger.info("Startup connectivity check passed (database, redis)")


@asynccontextmanager
async def lifespan(app: FastAPI):
    await _check_connectivity()
    yield


def initiate_app() -> FastAPI:
    """Build the FastAPI app: middleware stack and routers."""
    app = FastAPI(
        title="{{ project_name }}",
        version="{{ project_version }}",
        summary="{{ project_description }}",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.ALLOWED_ORIGINS,  # set in .env
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.add_middleware(GZipMiddleware, minimum_size=GZIP_MIN_SIZE)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=ALLOWED_HOSTS)
    app.add_middleware(AllowAuthorizedDocAccess)
    app.add_middleware(SecurityHeadersMiddleware)
    app.add_middleware(MaxBodySizeMiddleware)
    app.add_middleware(BaseHTTPMiddleware, dispatch=log_request_middleware)

    app.include_router(api)
    app.include_router(health_router)
    return app


app = initiate_app()


@app.exception_handler(HTTPException)
async def http_exception_handler(request: Request, exc: HTTPException):
    return JSONResponse(
        status_code=exc.status_code,
        content={
            "detail": exc.detail,
            "path": request.url.path,
            "timestamp": datetime.now(UTC).isoformat(),
        },
        headers=exc.headers,  # keep Retry-After, WWW-Authenticate, ...
    )


@app.exception_handler(404)
async def custom_404_handler(request: Request, __: Exception):
    return JSONResponse(
        status_code=404,
        content={
            "detail": "This route does not exist",
            "path": request.url.path,
            "timestamp": datetime.now(UTC).isoformat(),
        },
    )


@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    logger.error(f"Unexpected error: {exc!s}")

    return JSONResponse(
        status_code=500,
        content={
            "path": request.url.path,
            "detail": "An unexpected error occurred",
        },
    )

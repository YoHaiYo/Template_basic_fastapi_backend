from fastapi import HTTPException, Request, status

from app.redis_manager import redis_manager


class RateLimit:
    """Per-IP fixed-window rate limit, used as a FastAPI dependency.

    Counts live in Redis, so the limit holds across workers and replicas.
    Behind a reverse proxy, run uvicorn with ``--proxy-headers`` so
    ``request.client.host`` is the real client IP, not the proxy's.

    Example:
        Allow 10 requests per 60 seconds per IP on one route::

            @router.post("/token", dependencies=[Depends(RateLimit(10, 60))])

    Args:
        times: Requests allowed per window.
        seconds: Window length in seconds.
        scope: Counter name. Defaults to the route path; pass the same value
            on several routes to share one counter.

    Raises:
        HTTPException: 429 with a ``Retry-After`` header once the limit is hit.
    """

    def __init__(self, times: int, seconds: int, scope: str | None = None):
        self.times = times
        self.seconds = seconds
        self.scope = scope

    async def __call__(self, request: Request) -> None:
        ip = request.client.host if request.client else "unknown"
        scope = self.scope or request.scope["route"].path
        key = f"ratelimit:{scope}:{ip}"

        # Fixed window: the first hit starts a `seconds`-long window.
        count = await redis_manager.increment(key, ttl=self.seconds)
        if count > self.times:
            retry_after = await redis_manager.redis_client.ttl(key)
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many requests. Please try again later.",
                headers={"Retry-After": str(max(retry_after, 1))},
            )

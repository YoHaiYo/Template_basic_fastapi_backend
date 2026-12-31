from fastapi import APIRouter, Depends

from app.rate_limit import RateLimit
from app.routers.auth import router as auth_router
from app.settings import settings

# Every /v1 route gets a default per-IP limit; routes can add stricter ones.
api = APIRouter(
    prefix="/v1",
    dependencies=[
        Depends(RateLimit(settings.RATE_LIMIT_PER_MINUTE, 60, scope="global"))
    ],
)


api.include_router(auth_router)

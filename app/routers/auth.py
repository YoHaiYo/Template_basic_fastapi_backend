from typing import Annotated

from fastapi import Depends, HTTPException, status
from fastapi.routing import APIRouter
from fastapi.security import OAuth2PasswordRequestForm
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.dependencies import get_current_user, get_db
from app.models import User as UserDB
from app.rate_limit import RateLimit
from app.schemas import auth as auth_schemas
from app.services import auth as auth_services

router = APIRouter(prefix="/auth", tags=["Authentication"])


# Reusable dependency aliases: add `user: CurrentUserDep` to make a route login-only.
DBDep = Annotated[AsyncSession, Depends(get_db)]
CurrentUserDep = Annotated[UserDB, Depends(get_current_user)]


@router.post(
    "/signup",
    response_model=auth_schemas.UserModel,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(RateLimit(5, 60))],
)
async def signup(
    db: DBDep,
    payload: auth_schemas.UserSignUpData,
):
    """Create an account."""
    return await auth_services.create_user(payload, db)


@router.post(
    "/token",
    response_model=auth_schemas.Token,
    dependencies=[Depends(RateLimit(10, 60))],
)
async def signin(
    db: DBDep,
    form_data: Annotated[OAuth2PasswordRequestForm, Depends()],
):
    """Log in with email (sent as `username`) and password; returns a token pair."""
    try:
        login_data = auth_schemas.UserSignInData.model_validate(
            {"email": form_data.username, "password": form_data.password}
        )
    except ValidationError as e:
        raise HTTPException(
            status_code=422,
            detail=e.errors(),  # preserves Pydantic-style error format
        )
    return await auth_services.signin_user(login_data, db)


@router.post("/logout")
async def logout(
    user: CurrentUserDep,
    token: Annotated[str, Depends(auth_services.oauth2_scheme)],
    payload: auth_schemas.LogoutData | None = None,
):
    """Log out on every device. Send the refresh token too so it is revoked."""
    refresh = payload.refresh_token if payload else None
    return await auth_services.logout(token, refresh, user.email)


@router.post("/refresh_token", dependencies=[Depends(RateLimit(10, 60))])
async def get_refresh_token(
    db: DBDep,
    token_data: auth_schemas.RefreshTokenModel,
):
    """Exchange a refresh token for a new pair. Each refresh token works once."""
    return await auth_services.refresh_token(token_data, db)


@router.get("/me", response_model=auth_schemas.UserModel)
async def get_user_detail(user: CurrentUserDep):
    """Return the logged-in user."""
    return user


@router.patch(
    "/me", response_model=auth_schemas.UserModel, status_code=status.HTTP_202_ACCEPTED
)
async def update_user_detail(
    db: DBDep,
    user: CurrentUserDep,
    update_data: auth_schemas.UpdateUserModel,
):
    """Update the logged-in user. Changing the password ends every session."""
    return await auth_services.update_user(user.email, update_data, db)

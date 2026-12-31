import secrets
from datetime import UTC, datetime, timedelta
from typing import Literal, cast

import bcrypt
import jwt
from fastapi import HTTPException, status
from fastapi.security import OAuth2PasswordBearer
from jwt.exceptions import InvalidTokenError
from pydantic.networks import EmailStr
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.logger import logger
from app.models import User as UserDB
from app.redis_manager import redis_manager
from app.schemas import auth as auth_schema
from app.settings import settings

JWT_SECRET = settings.JWT_SECRET
JWT_ALGORITHM = settings.JWT_ALGORITHM

ACCESS_TOKEN_LIFESPAN = timedelta(minutes=settings.ACCESS_TOKEN_LIFESPAN_MIN)
REFRESH_TOKEN_LIFESPAN = timedelta(days=settings.REFRESH_TOKEN_LIFESPAN_DAYS)

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="v1/auth/token")

# A real hash to verify against when the account doesn't exist, so a missing
# user costs the same bcrypt work as a wrong password - defeating timing-based
# user enumeration on the login endpoint.
_DUMMY_PASSWORD_HASH = bcrypt.hashpw(
    secrets.token_urlsafe(32).encode("utf-8"), bcrypt.gensalt()
).decode()


def token_version_key(email: str) -> str:
    """Return the Redis key holding the user's token version.

    The version is embedded in every token as ``ver``. Bumping it (on logout or
    password change) invalidates every token issued before.
    """
    return f"token-version-{email}"


async def _invalidate_all_sessions(email: str) -> None:
    """Bump the user's token version so every existing token is rejected."""
    await redis_manager.increment(token_version_key(email))


def _verify_password(plain_password: str, hashed_password: str) -> bool:
    return bcrypt.checkpw(
        plain_password.encode("utf-8"), hashed_password.encode("utf-8")
    )


def _hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt()).decode()


def _create_token(
    email: str, version: int, token_type: Literal["access", "refresh"]
) -> str:
    """Sign a JWT for the user.

    Args:
        email: The user's email, stored as the ``sub`` claim.
        version: The user's current token version, stored as ``ver``.
        token_type: ``access`` or ``refresh``. It also picks the lifespan.

    Returns:
        The encoded JWT.
    """
    lifespan = (
        ACCESS_TOKEN_LIFESPAN if token_type == "access" else REFRESH_TOKEN_LIFESPAN
    )
    payload = {
        "sub": email,
        "ver": version,
        "type": token_type,
        "exp": datetime.now(UTC) + lifespan,
        # Makes every token unique, so two logins never produce the same token.
        "jti": secrets.token_hex(16),
    }
    return jwt.encode(payload, JWT_SECRET, algorithm=JWT_ALGORITHM)


def _issue_token_pair(email: str, version: int) -> auth_schema.Token:
    now = datetime.now(UTC)
    return auth_schema.Token(
        token_type="Bearer",
        access_token=_create_token(email, version, "access"),
        refresh_token=_create_token(email, version, "refresh"),
        access_expires_at=now + ACCESS_TOKEN_LIFESPAN,
        refresh_expires_at=now + REFRESH_TOKEN_LIFESPAN,
    )


async def _authenticate_user(
    email: EmailStr | str, password: str, session: AsyncSession
) -> UserDB | Literal[False]:
    """Check an email and password against the database.

    Args:
        email: The email to look up.
        password: The plain-text password to verify.
        session: The database session.

    Returns:
        The user if the credentials match, otherwise ``False``.
    """
    user = await get_user(email, session)
    if not user:
        # Spend the same bcrypt time as a real comparison so response timing
        # doesn't reveal whether the account exists.
        _verify_password(password, _DUMMY_PASSWORD_HASH)
        return False
    if not _verify_password(password, user.password_hash):
        return False
    return user


async def _blacklist_token(token: str) -> None:
    """Blacklist a token in Redis for the rest of its lifetime.

    The TTL comes from the token's own ``exp`` claim. A fixed TTL would either
    expire the entry early (re-enabling the token) or linger long after the
    token itself has expired.

    Args:
        token: The encoded JWT. Already-invalid tokens are ignored, since they
            are rejected anyway.
    """
    try:
        payload = jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALGORITHM])
    except InvalidTokenError:
        return

    exp = payload.get("exp")
    ttl = int(exp - datetime.now(UTC).timestamp()) if exp else 0
    if ttl > 0:
        await redis_manager.cache_json_item(
            token, {"timestamp": str(datetime.now(UTC))}, ttl=ttl
        )


async def get_user(email: EmailStr | str, session: AsyncSession) -> UserDB | None:
    """Find a user by email, case-insensitively."""
    stmt = select(UserDB).where(func.lower(UserDB.email) == email.lower())
    result = await session.execute(stmt)
    return result.scalar_one_or_none()


async def create_user(
    user_data: auth_schema.UserSignUpData, session: AsyncSession
) -> UserDB:
    """Register a new user.

    Args:
        user_data: The sign-up email and plain-text password.
        session: The database session.

    Returns:
        The created user.

    Raises:
        HTTPException: 400 if the email is already registered.
    """
    if await get_user(user_data.email, session):
        raise HTTPException(status_code=400, detail="Email already registered")

    new_user = UserDB(
        email=user_data.email, password_hash=_hash_password(user_data.password)
    )
    session.add(new_user)
    await session.commit()
    await session.refresh(new_user)
    return new_user


async def update_user(
    email: str, update_data: auth_schema.UpdateUserModel, session: AsyncSession
) -> UserDB:
    """Update the user's fields. Changing the password ends every session.

    Args:
        email: The email of the user to update.
        update_data: The fields to change. ``new_password`` requires
            ``old_password``.
        session: The database session.

    Returns:
        The updated user.

    Raises:
        HTTPException: 401 if ``old_password`` is wrong.
    """
    data = update_data.model_dump(exclude_none=True, exclude_unset=True)

    old_password: str | None = data.pop("old_password", None)
    new_password: str | None = data.pop("new_password", None)
    if new_password:
        # The schema guarantees old_password is set whenever new_password is.
        if not await _authenticate_user(email, cast(str, old_password), session):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Incorrect Old Password",
                headers={"WWW-Authenticate": "Bearer"},
            )
        data["password_hash"] = _hash_password(new_password)

    stmt = (
        update(UserDB)
        .where(UserDB.email == email)
        .values(**data)
        .returning(UserDB)
        .execution_options(synchronize_session="fetch")
    )
    result = await session.execute(stmt)
    await session.commit()
    if new_password:
        await _invalidate_all_sessions(email)
    return result.scalar_one()


async def signin_user(
    data: auth_schema.UserSignInData, session: AsyncSession
) -> auth_schema.Token:
    """Log a user in and issue an access/refresh token pair.

    Args:
        data: The login email and plain-text password.
        session: The database session.

    Returns:
        A new access and refresh token, with their expiry times.

    Raises:
        HTTPException: 401 if the email or password is wrong.
    """
    if not await _authenticate_user(data.email, data.password, session):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect email or password",
            headers={"WWW-Authenticate": "Bearer"},
        )
    version = await redis_manager.get_int(token_version_key(data.email))
    return _issue_token_pair(data.email, version)


async def refresh_token(
    token_data: auth_schema.RefreshTokenModel, session: AsyncSession
) -> auth_schema.Token:
    """Exchange a refresh token for a new token pair (rotation).

    The presented refresh token is blacklisted, so each one works only once.
    If a blacklisted refresh token comes back, it was most likely stolen, so
    every session of that user is ended.

    Args:
        token_data: The refresh token to exchange.
        session: The database session.

    Returns:
        A new access and refresh token, with their expiry times.

    Raises:
        HTTPException: 400 if the token can't be decoded, 401 if it is reused,
            not a refresh token, for an unknown user, or from an old version.
    """
    token = token_data.refresh_token

    # Reuse detection: a rotated token should never come back.
    if await redis_manager.get_json_item(token):
        try:
            stale = jwt.decode(
                token,
                JWT_SECRET,
                algorithms=[JWT_ALGORITHM],
                options={"verify_exp": False},
            )
            stale_sub = stale.get("sub")
            if isinstance(stale_sub, str):
                await _invalidate_all_sessions(stale_sub)
        except InvalidTokenError:
            pass
        raise HTTPException(status_code=401, detail="Invalid Refresh Token")

    try:
        payload = jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALGORITHM])
    except InvalidTokenError:
        logger.error("JWT Decode Failed!")
        raise HTTPException(status_code=400, detail="Invalid Refresh Token")

    # Reject access tokens (or any non-refresh token) on the refresh endpoint.
    if payload.get("type") != "refresh":
        raise HTTPException(status_code=401, detail="Invalid Refresh Token")

    email = payload.get("sub")
    if not isinstance(email, str) or not await get_user(email, session):
        raise HTTPException(status_code=401, detail="Invalid Refresh Token")

    # Reject tokens issued before the user's last global logout.
    version = await redis_manager.get_int(token_version_key(email))
    if payload.get("ver", 0) != version:
        raise HTTPException(status_code=401, detail="Invalid Refresh Token")

    await _blacklist_token(token)
    return _issue_token_pair(email, version)


async def logout(
    access_token: str, refresh_token: str | None = None, email: str | None = None
) -> dict[str, str]:
    """Log out everywhere.

    Args:
        access_token: The access token used for this request. It is blacklisted.
        refresh_token: The matching refresh token. Blacklisted too when given,
            so it can't mint new access tokens after logout.
        email: The user's email. Its token version is bumped, which also
            invalidates tokens on every other device.

    Returns:
        A confirmation message for the response body.
    """
    await _blacklist_token(access_token)
    if refresh_token:
        await _blacklist_token(refresh_token)
    if email:
        await _invalidate_all_sessions(email)
    return {"detail": "User Logged Out Successfully"}

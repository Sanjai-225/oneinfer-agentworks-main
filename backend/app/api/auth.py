"""Minimal email/password authentication issuing JWT access tokens, plus OneInfer console sign-in."""

import logging

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.core.config import get_settings
from app.core.security import create_access_token, generate_token, hash_password, verify_password
from app.db.models import User
from app.db.session import get_session
from app.schemas.api import LoginRequest, OneInferLoginRequest, RegisterRequest, TokenResponse, UserOut
from app.services import oneinfer_auth

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/auth", tags=["Auth"])


def _token_response(user: User) -> TokenResponse:
    return TokenResponse(access_token=create_access_token(user.id), user=UserOut(id=user.id, email=user.email))


@router.post("/register", response_model=TokenResponse, status_code=status.HTTP_201_CREATED)
async def register(payload: RegisterRequest, session: AsyncSession = Depends(get_session)) -> TokenResponse:
    existing = await session.execute(select(User).where(*_password_account(payload.email)))
    if existing.scalar_one_or_none() is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="An account with this email already exists.")
    user = User(email=payload.email, password_hash=hash_password(payload.password))
    session.add(user)
    await session.commit()
    return _token_response(user)


@router.post("/login", response_model=TokenResponse)
async def login(payload: LoginRequest, session: AsyncSession = Depends(get_session)) -> TokenResponse:
    row = await session.execute(select(User).where(*_password_account(payload.email)))
    user = row.scalar_one_or_none()
    if user is None or not verify_password(payload.password, user.password_hash):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid email or password.")
    return _token_response(user)


def _password_account(email: str) -> tuple:
    """The email/password account with this email (console accounts never sign in with a password)."""
    return User.email == email, User.oneinfer_developer_id.is_(None)


def oneinfer_api(issuer: str) -> str | None:
    """The OneInfer API a console's sessions are checked with: ONEINFER_APIS, with ONEINFER_API_BASE_URL as
    "enterprise". None when that console isn't configured."""
    settings = get_settings()
    apis = dict(settings.ONEINFER_APIS)
    if settings.ONEINFER_API_BASE_URL:
        apis.setdefault("enterprise", settings.ONEINFER_API_BASE_URL)
    return apis.get(issuer)


async def _user_for_developer(session: AsyncSession, issuer: str, developer_id: str) -> User | None:
    row = await session.execute(
        select(User).where(User.oneinfer_issuer == issuer, User.oneinfer_developer_id == developer_id)
    )
    return row.scalar_one_or_none()


@router.post("/oneinfer", response_model=TokenResponse)
async def oneinfer_login(payload: OneInferLoginRequest, session: AsyncSession = Depends(get_session)) -> TokenResponse:
    """Sign in with the OneInfer console's session (AgentWorks opened inside the console).

    The console's access token is checked with the OneInfer API; the first sign-in creates an AgentWorks user
    linked to that OneInfer account. It is never linked to an existing email/password account by email alone:
    AgentWorks does not verify emails, so a matching address does not prove the same person.

    Each console has its own OneInfer API and accounts (``issuer``), so its users are kept apart from other
    consoles' users, even with the same developer id or email.
    """
    base_url = oneinfer_api(payload.issuer)
    if not base_url:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                            detail="Signing in from the OneInfer console is not configured on this server.")
    try:
        developer = await oneinfer_auth.fetch_developer(base_url, payload.developer_id, payload.access_token)
    except oneinfer_auth.OneInferUnavailable as exc:
        logger.warning("OneInfer sign-in: the OneInfer API could not be checked (%s)", exc)
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY,
                            detail="OneInfer could not be reached to confirm your session. Try again.") from None
    if developer is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED,
                            detail="Your OneInfer session could not be confirmed. Sign in to the console again.")

    user = await _user_for_developer(session, payload.issuer, developer.developer_id)
    if user is None:
        taken = await session.execute(select(User).where(*_password_account(developer.email)))
        if taken.scalar_one_or_none() is not None:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT,
                                detail=f"An AgentWorks account with the email {developer.email} already exists and "
                                       "isn't linked to OneInfer. Ask an administrator to link it.")
        # No usable password: this user signs in only through OneInfer.
        user = User(email=developer.email, password_hash=hash_password(generate_token()),
                    oneinfer_developer_id=developer.developer_id, oneinfer_issuer=payload.issuer)
        session.add(user)
        try:
            await session.commit()
        except IntegrityError:  # a concurrent first sign-in created it
            await session.rollback()
            user = await _user_for_developer(session, payload.issuer, developer.developer_id)
            if user is None:
                raise
    return _token_response(user)


@router.get("/me", response_model=UserOut)
async def me(user: User = Depends(get_current_user)) -> UserOut:
    return UserOut(id=user.id, email=user.email)

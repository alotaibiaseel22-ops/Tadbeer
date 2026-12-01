"""Dashboard login, and optional protection for the API.

``POST /api/auth/login`` checks a username and password against ``users.json``
(see :mod:`app.users`) and returns a signed token (see :mod:`app.security`). The
dashboard keeps it and sends ``Authorization: Bearer <token>`` on every call.

Enforcement is off by default, because the normal way to run this is on a
laptop where the API listens on 127.0.0.1 and nothing else can reach it. Set
``DASHBOARD_AUTH=true`` before putting the dashboard on a domain, at which point
an unauthenticated API would expose every stakeholder conversation the agent has
read. Then every other ``/api`` route requires a valid token for an account that
still exists in ``users.json``.

Accounts: sign up on the dashboard (``POST /api/auth/register``, unless
``ALLOW_REGISTRATION=false``), ``make create-user``, or set
``DASHBOARD_PASSWORD`` to get an ``admin``.

The account's own routes (``/api/auth/me``) and the project routes always need
a token, whatever ``DASHBOARD_AUTH`` says: they act on behalf of one user, so
they have to know which.
"""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends, Header, HTTPException, status
from pydantic import BaseModel

from app import users
from app.config import settings
from app.security import create_token, verify_token

NOT_AUTHORISED = HTTPException(
    status_code=status.HTTP_401_UNAUTHORIZED,
    detail="Not authorised",
    headers={"WWW-Authenticate": "Bearer"},
)


def _users_file_failure(exc: users.UsersFileError) -> HTTPException:
    return HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(exc))


async def _user_from(authorization: str | None) -> users.User:
    """Resolve an ``Authorization: Bearer <token>`` header to a live account, or raise 401."""
    scheme, _, token = (authorization or "").partition(" ")
    claims = verify_token(token) if scheme.lower() == "bearer" else None
    if claims is None:
        raise NOT_AUTHORISED

    # A deleted account's tokens stop working, without waiting out the expiry.
    try:
        user = await asyncio.to_thread(users.find_user_by_id, claims["user_id"])
    except users.UsersFileError as exc:
        raise _users_file_failure(exc) from exc
    if user is None:
        raise NOT_AUTHORISED
    return user


async def require_dashboard_auth(authorization: str | None = Header(default=None)) -> None:
    """Router-wide guard: enforce login only when DASHBOARD_AUTH is on.

    Off by default so the dashboard works on localhost without accounts.
    """
    if not settings.dashboard_auth:
        return
    await _user_from(authorization)


async def current_user(authorization: str | None = Header(default=None)) -> users.User:
    """The signed-in account. Always enforced, unlike :func:`require_dashboard_auth`."""
    return await _user_from(authorization)


async def decided_by(authorization: str | None = Header(default=None)) -> str:
    """Who is making a decision on the dashboard, for the approval record.

    The signed-in username when there is one. With DASHBOARD_AUTH off and no
    token, the decision is still recorded, as made "on the dashboard".
    """
    if not settings.dashboard_auth:
        try:
            return (await _user_from(authorization)).username
        except HTTPException:
            return "dashboard"
    return (await _user_from(authorization)).username


router = APIRouter(prefix="/api/auth", tags=["auth"])


class LoginIn(BaseModel):
    username: str
    password: str


class ProfileOut(BaseModel):
    """A user as the dashboard sees them. Never includes the password hash."""

    id: str
    username: str
    created_at: str
    full_name: str
    email: str
    role: str
    phone: str
    location: str
    department: str


class LoginOut(BaseModel):
    token: str
    username: str
    user: ProfileOut


class RegisterIn(BaseModel):
    username: str
    password: str
    full_name: str = ""
    email: str = ""


class ProfileIn(BaseModel):
    """Profile edit: only the fields sent are changed."""

    full_name: str | None = None
    email: str | None = None
    role: str | None = None
    phone: str | None = None
    location: str | None = None
    department: str | None = None


class PasswordIn(BaseModel):
    current_password: str
    new_password: str


def profile_out(user: users.User) -> ProfileOut:
    return ProfileOut(
        id=user.id, username=user.username, created_at=user.created_at, **user.profile()
    )


def _signed_in(user: users.User) -> LoginOut:
    return LoginOut(
        token=create_token(user.id, user.username), username=user.username, user=profile_out(user)
    )


def _bad_request(exc: Exception) -> HTTPException:
    return HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))


def _check_login(username: str, password: str) -> users.User | None:
    """The account if the password matches. Blocking: run it in a thread."""
    users.dashboard_account()  # creates or re-syncs "admin" from DASHBOARD_PASSWORD
    user = users.find_user(username)
    # Hash even for an unknown username, so timing does not reveal which exist.
    stored = user.password_hash if user is not None else users.dummy_hash()
    if users.verify_password(password, stored) and user is not None:
        return user
    return None


@router.post("/login", response_model=LoginOut)
async def login(body: LoginIn) -> LoginOut:
    """Exchange a username and password for a signed token.

    The same message is returned for an unknown user and a wrong password, so
    the endpoint cannot be used to discover which usernames exist.
    """
    try:
        user = await asyncio.to_thread(_check_login, body.username.strip(), body.password)
    except users.UsersFileError as exc:
        raise _users_file_failure(exc) from exc
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Wrong username or password"
        )
    return _signed_in(user)


@router.get("/config")
async def auth_config() -> dict[str, bool]:
    """What the sign-in page may offer. Public: it is read before anyone signs in."""
    return {"allow_registration": settings.allow_registration}


@router.post("/register", response_model=LoginOut, status_code=status.HTTP_201_CREATED)
async def register(body: RegisterIn) -> LoginOut:
    """Create an account and sign it in."""
    if not settings.allow_registration:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Sign-up is turned off. Ask an administrator for an account.",
        )
    try:
        username = users.validate_username(body.username)
        users.validate_password(body.password)
        user = await asyncio.to_thread(
            users.create_user,
            username,
            body.password,
            None,
            {"full_name": body.full_name, "email": body.email},
        )
    except users.DuplicateAccount as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="That username is already taken."
        ) from exc
    except users.InvalidAccount as exc:
        raise _bad_request(exc) from exc
    except users.UsersFileError as exc:
        raise _users_file_failure(exc) from exc
    return _signed_in(user)


@router.get("/me", response_model=ProfileOut)
async def get_me(user: users.User = Depends(current_user)) -> ProfileOut:
    return profile_out(user)


@router.patch("/me", response_model=ProfileOut)
async def update_me(body: ProfileIn, user: users.User = Depends(current_user)) -> ProfileOut:
    """Update the signed-in user's own profile. Username and password are not editable here."""
    try:
        updated = await asyncio.to_thread(
            users.update_profile, user.id, body.model_dump(exclude_none=True)
        )
    except users.InvalidAccount as exc:
        raise _bad_request(exc) from exc
    except users.UsersFileError as exc:
        raise _users_file_failure(exc) from exc
    return profile_out(updated)


@router.post("/me/password", status_code=status.HTTP_204_NO_CONTENT)
async def change_my_password(body: PasswordIn, user: users.User = Depends(current_user)) -> None:
    """Change password; the current one must be given, so a stolen token alone cannot."""
    try:
        await asyncio.to_thread(
            users.change_password, user.id, body.current_password, body.new_password
        )
    except users.InvalidAccount as exc:
        raise _bad_request(exc) from exc
    except users.UsersFileError as exc:
        raise _users_file_failure(exc) from exc

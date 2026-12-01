"""User accounts, kept in ``users.json``.

``users.json`` holds account records only — id, username, a salted password
hash, a creation time, and the profile the user maintains (name, email, role
and similar). Never a plaintext password, never an API token, never pipeline
state. Projects are kept separately, in ``projects.json`` (:mod:`app.projects`).

Accounts are created by signing up on the dashboard (``POST /api/auth/register``,
unless ``ALLOW_REGISTRATION=false``) or with ``make create-user``. As a
shortcut, setting ``DASHBOARD_PASSWORD`` creates an ``admin`` account the first
time anyone logs in, and re-hashes it if that variable later changes. Once an
account exists the backend can run with ``DASHBOARD_PASSWORD`` unset.

Writes are atomic (write a temporary file, then rename over the original) and
serialised by a lock, so a crash or two concurrent writers cannot leave a
half-written file. A file that is not valid JSON, or that holds duplicate
accounts, is reported and left untouched rather than overwritten — that would
silently destroy the accounts it holds.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import re
import threading
import uuid
from dataclasses import asdict, dataclass, fields, replace
from datetime import UTC, datetime
from pathlib import Path

from app.config import settings
from app.jsonstore import create_exclusive, write_atomic

log = logging.getLogger(__name__)

FILE_VERSION = 1
DASHBOARD_USERNAME = "admin"

#: scrypt cost parameters: ~16 MiB and tens of milliseconds per hash, which is
#: negligible for a dashboard and expensive for anyone guessing offline.
_SCRYPT_N, _SCRYPT_R, _SCRYPT_P = 2**14, 8, 1
_SCRYPT_DKLEN = 32

#: Guards every read-modify-write of the file within this process.
_lock = threading.RLock()


class UsersFileError(RuntimeError):
    """users.json exists but cannot be trusted: unreadable, malformed, or ambiguous."""


class DuplicateAccount(ValueError):
    """An account with that username already exists."""


class InvalidAccount(ValueError):
    """A username, password or profile field that cannot be accepted; the message says why."""


#: Fields every record must have, non-empty.
REQUIRED_FIELDS = ("id", "username", "password_hash", "created_at")
#: Profile fields the user edits. Optional: records written before profiles existed lack them.
PROFILE_FIELDS = ("full_name", "email", "role", "phone", "location", "department")

MIN_PASSWORD_LENGTH = 8
USERNAME_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{2,31}$")
EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
MAX_PROFILE_LENGTH = 120


@dataclass(frozen=True)
class User:
    id: str
    username: str
    password_hash: str
    created_at: str
    full_name: str = ""
    email: str = ""
    role: str = ""
    phone: str = ""
    location: str = ""
    department: str = ""

    def profile(self) -> dict[str, str]:
        return {name: getattr(self, name) for name in PROFILE_FIELDS}


def validate_username(username: str) -> str:
    username = username.strip()
    if not USERNAME_PATTERN.match(username):
        raise InvalidAccount(
            "A username is 3–32 characters: letters, digits, dots, dashes and underscores, "
            "starting with a letter or digit."
        )
    return username


def validate_password(password: str) -> None:
    if len(password) < MIN_PASSWORD_LENGTH:
        raise InvalidAccount(f"A password must be at least {MIN_PASSWORD_LENGTH} characters.")


def clean_profile(values: dict[str, object]) -> dict[str, str]:
    """The profile fields in ``values``, trimmed and checked. Unknown keys are ignored."""
    cleaned: dict[str, str] = {}
    for name in PROFILE_FIELDS:
        if name not in values or values[name] is None:
            continue
        value = str(values[name]).strip()
        if len(value) > MAX_PROFILE_LENGTH:
            raise InvalidAccount(f"{name.replace('_', ' ')} is longer than {MAX_PROFILE_LENGTH}.")
        if name == "email" and value and not EMAIL_PATTERN.match(value):
            raise InvalidAccount(f"{value!r} is not an email address.")
        cleaned[name] = value
    return cleaned


# --- password hashing ------------------------------------------------------


def _b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode("ascii")


def hash_password(password: str) -> str:
    """A salted scrypt hash, self-describing so the parameters can change later."""
    salt = os.urandom(16)
    digest = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=_SCRYPT_N,
        r=_SCRYPT_R,
        p=_SCRYPT_P,
        dklen=_SCRYPT_DKLEN,
    )
    return f"scrypt${_SCRYPT_N}${_SCRYPT_R}${_SCRYPT_P}${_b64(salt)}${_b64(digest)}"


def verify_password(password: str, encoded: str) -> bool:
    """Constant-time check of ``password`` against a :func:`hash_password` value."""
    try:
        scheme, n, r, p, salt, expected = encoded.split("$")
        if scheme != "scrypt":
            return False
        expected_bytes = base64.b64decode(expected)
        digest = hashlib.scrypt(
            password.encode("utf-8"),
            salt=base64.b64decode(salt),
            n=int(n),
            r=int(r),
            p=int(p),
            dklen=len(expected_bytes),
        )
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(digest, expected_bytes)


# --- the file --------------------------------------------------------------


def _path(path: Path | None) -> Path:
    return Path(path) if path is not None else Path(settings.users_file)


def load_users(path: Path | None = None) -> list[User]:
    """Every account in the file. A missing file is an empty one."""
    path = _path(path)
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return []
    except (OSError, UnicodeDecodeError) as exc:
        raise UsersFileError(f"{path} could not be read: {exc}") from exc

    try:
        document = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise UsersFileError(
            f"{path} is not valid JSON ({exc}). Fix it, or delete it to have the "
            "dashboard account recreated from DASHBOARD_PASSWORD."
        ) from exc

    records = document.get("users") if isinstance(document, dict) else None
    if not isinstance(records, list):
        raise UsersFileError(f'{path} must be a JSON object with a "users" list')

    users: list[User] = []
    seen_ids: set[str] = set()
    seen_names: set[str] = set()
    known = {f.name for f in fields(User)}
    for index, record in enumerate(records):
        if not isinstance(record, dict):
            raise UsersFileError(f"{path}: account #{index} is not an object")
        missing = [name for name in REQUIRED_FIELDS if name not in record]
        if missing:
            raise UsersFileError(f"{path}: account #{index} is missing {', '.join(missing)}")
        values = {name: record[name] for name in known if name in record}
        if not all(isinstance(value, str) for value in values.values()):
            raise UsersFileError(f"{path}: account #{index} has a non-text field")
        if not all(values[name] for name in REQUIRED_FIELDS):
            raise UsersFileError(f"{path}: account #{index} has an empty required field")
        user = User(**values)

        name = user.username.casefold()
        if user.id in seen_ids or name in seen_names:
            # Two records for one account: refusing beats guessing which is real.
            raise UsersFileError(f"{path}: duplicate account {user.username!r}")
        seen_ids.add(user.id)
        seen_names.add(name)
        users.append(user)
    return users


def _serialise(users: list[User]) -> str:
    document = {"version": FILE_VERSION, "users": [asdict(user) for user in users]}
    return json.dumps(document, indent=2) + "\n"


def _write(users: list[User], path: Path) -> None:
    """Replace the file atomically: readers see the old file or the new one."""
    write_atomic(path, _serialise(users))


def ensure_file(path: Path | None = None) -> None:
    """Create an empty users.json if there is none. Never touches an existing one."""
    path = _path(path)
    with _lock:
        if create_exclusive(path, _serialise([])):
            log.info("created %s", path)


def find_user(username: str, path: Path | None = None) -> User | None:
    wanted = username.casefold()
    return next((u for u in load_users(path) if u.username.casefold() == wanted), None)


def find_user_by_id(user_id: str, path: Path | None = None) -> User | None:
    return next((u for u in load_users(path) if u.id == user_id), None)


def create_user(
    username: str,
    password: str,
    path: Path | None = None,
    profile: dict[str, object] | None = None,
) -> User:
    """Add an account. Raises :class:`DuplicateAccount` if the username is taken."""
    path = _path(path)
    details = clean_profile(profile or {})
    with _lock:
        users = load_users(path)
        if any(u.username.casefold() == username.casefold() for u in users):
            raise DuplicateAccount(f"an account named {username!r} already exists")
        user = User(
            id=str(uuid.uuid4()),
            username=username,
            password_hash=hash_password(password),
            created_at=datetime.now(UTC).isoformat(),
            **details,
        )
        _write([*users, user], path)
        return user


def _update(match, change, path: Path | None) -> User:
    """Replace the one account ``match`` selects with ``change(account)``."""
    path = _path(path)
    with _lock:
        users = load_users(path)
        for index, user in enumerate(users):
            if match(user):
                users[index] = change(user)
                _write(users, path)
                return users[index]
    raise KeyError("no such account")


def set_password(username: str, password: str, path: Path | None = None) -> User:
    wanted = username.casefold()
    return _update(
        lambda u: u.username.casefold() == wanted,
        lambda u: replace(u, password_hash=hash_password(password)),
        path,
    )


def update_profile(user_id: str, values: dict[str, object], path: Path | None = None) -> User:
    """Change the account's profile fields. Raises :class:`InvalidAccount` on a bad value."""
    details = clean_profile(values)
    return _update(lambda u: u.id == user_id, lambda u: replace(u, **details), path)


def change_password(user_id: str, current: str, new: str, path: Path | None = None) -> User:
    """Change the password, after checking the current one."""
    validate_password(new)
    user = find_user_by_id(user_id, path)
    if user is None:
        raise KeyError(user_id)
    if not verify_password(current, user.password_hash):
        raise InvalidAccount("The current password is not correct.")
    return _update(
        lambda u: u.id == user_id, lambda u: replace(u, password_hash=hash_password(new)), path
    )


_dummy: str | None = None


def dummy_hash() -> str:
    """A real hash of nothing, to verify against when a username is unknown."""
    global _dummy
    if _dummy is None:
        _dummy = hash_password(os.urandom(16).hex())
    return _dummy


# --- the dashboard account -------------------------------------------------


def password_configured(password: str | None) -> bool:
    """False for an unset password or the shipped placeholder."""
    return bool(password) and password != "changeme"


#: (file, password, stored hash) last confirmed to agree, so the expensive
#: verification runs once per change rather than on every request.
_synced: tuple[Path, str, str] | None = None


def dashboard_account(path: Path | None = None) -> User | None:
    """The account guarding the dashboard, brought in line with DASHBOARD_PASSWORD.

    Returns None when there is no account and no usable password to create one
    from. Raises :class:`UsersFileError` if the file cannot be trusted.
    """
    global _synced
    path = _path(path)
    password = settings.dashboard_password

    with _lock:
        user = find_user(DASHBOARD_USERNAME, path)
        if not password_configured(password):
            return user
        if user is not None and _synced == (path, password, user.password_hash):
            return user

        if user is None:
            user = create_user(DASHBOARD_USERNAME, password, path)
            log.info("created the dashboard account in %s", path)
        elif not verify_password(password, user.password_hash):
            user = set_password(DASHBOARD_USERNAME, password, path)
            log.info("DASHBOARD_PASSWORD changed; re-hashed the dashboard account")
        _synced = (path, password, user.password_hash)
        return user

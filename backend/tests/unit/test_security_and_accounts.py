"""Unit tests: session tokens, password hashing and account validation (FR-1, NFR-4)."""

import pytest

from app import security, users


def test_token_round_trip():
    token = security.create_token("u1", "sara", now=1_000)
    assert security.verify_token(token, now=1_001) == {"user_id": "u1", "username": "sara"}


def test_token_expires_after_lifetime():
    token = security.create_token("u1", "sara", now=1_000)
    assert security.verify_token(token, now=1_000 + security.TOKEN_LIFETIME_SECONDS + 1) is None


def test_tampered_token_rejected():
    token = security.create_token("u1", "sara", now=1_000)
    user_id, name, expiry, sig = token.split(".")
    assert security.verify_token(f"admin.{name}.{expiry}.{sig}", now=1_001) is None


@pytest.mark.parametrize("bad", ["", "a.b.c", "not-a-token"])
def test_malformed_token_rejected(bad):
    assert security.verify_token(bad) is None


def test_password_hash_is_salted_and_verifies():
    first, second = users.hash_password("correct horse"), users.hash_password("correct horse")
    assert first != second
    assert first.startswith("scrypt$")
    assert users.verify_password("correct horse", first)
    assert not users.verify_password("wrong horse", first)


@pytest.mark.parametrize("encoded", ["", "md5$abc", "scrypt$x$y$z$bad$bad"])
def test_verify_password_rejects_garbage(encoded):
    assert users.verify_password("anything", encoded) is False


@pytest.mark.parametrize("name", ["sara", "sara.alg", "s_1-a"])
def test_valid_usernames(name):
    assert users.validate_username(f"  {name} ") == name


@pytest.mark.parametrize("name", ["ab", "-sara", "sara al", "x" * 40])
def test_invalid_usernames(name):
    with pytest.raises(users.InvalidAccount):
        users.validate_username(name)


def test_short_password_rejected():
    with pytest.raises(users.InvalidAccount):
        users.validate_password("short")


def test_profile_email_checked():
    with pytest.raises(users.InvalidAccount):
        users.clean_profile({"email": "not-an-email"})
    assert users.clean_profile({"email": " a@b.co ", "unknown": "x"}) == {"email": "a@b.co"}


def test_create_and_find_user_case_insensitive(tmp_json):
    path, _ = tmp_json
    created = users.create_user("Sara", "long-enough-pw", path)
    assert users.find_user("sara", path).id == created.id


def test_duplicate_user_rejected(tmp_json):
    path, _ = tmp_json
    users.create_user("sara", "long-enough-pw", path)
    with pytest.raises(users.DuplicateAccount):
        users.create_user("SARA", "another-password", path)

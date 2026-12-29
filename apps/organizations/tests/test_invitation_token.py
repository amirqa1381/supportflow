import re
from datetime import timedelta

from apps.organizations.invitations import (
    INVITATION_LIFETIME,
    generate_token,
    hash_token,
    new_expiry,
)
from django.utils import timezone


def test_hash_is_deterministic_and_64_hex_characters():
    assert hash_token("abc") == hash_token("abc")
    assert re.fullmatch(r"[0-9a-f]{64}", hash_token("abc"))


def test_different_tokens_have_different_hashes():
    assert hash_token("abc") != hash_token("abd")


def test_generate_token_returns_a_matching_raw_token_and_hash():
    raw, token_hash = generate_token()

    assert token_hash == hash_token(raw)
    # The raw token must not be recoverable from what we store.
    assert raw not in token_hash


def test_generated_tokens_are_long_unique_and_url_safe():
    tokens = {generate_token()[0] for _ in range(50)}

    assert len(tokens) == 50  # no repeats
    for raw in tokens:
        assert len(raw) >= 40  # 32 random bytes encode to 43 characters
        assert re.fullmatch(r"[A-Za-z0-9_-]+", raw)  # safe inside a URL


def test_expiry_is_seven_days_from_now():
    assert INVITATION_LIFETIME == timedelta(days=7)

    before = timezone.now()
    expiry = new_expiry()
    after = timezone.now()

    assert before + INVITATION_LIFETIME <= expiry <= after + INVITATION_LIFETIME

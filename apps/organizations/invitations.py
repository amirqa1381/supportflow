"""
Invitation tokens.

The token is a long random secret. Its security comes ONLY from randomness:
nothing about the invitee (user id, email, ...) is mixed in, because
- the invitee may not have an account yet, so there is no user id, and
- anything guessable inside the token would shrink the secret.
What binds a token to a person is the Invitation row (token_hash -> email)
plus the check, at accept time, that the logged-in user has that email.

Only the SHA-256 hash is stored. SHA-256 is fine here (unlike for passwords)
because the token has 256 bits of entropy: there is nothing to brute-force,
so a slow hash would add cost and no safety. A database leak therefore
cannot be turned back into working links.
"""

import hashlib
import secrets
from datetime import timedelta

from django.utils import timezone

INVITATION_LIFETIME = timedelta(days=7)


def hash_token(raw_token: str) -> str:
    """SHA-256 hex digest (64 characters), the value stored in token_hash."""
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def generate_token() -> tuple[str, str]:
    """
    Returns (raw_token, token_hash).
    The raw token goes into the email and is never stored or logged;
    the hash goes into the database. Returning both from one function means
    they can never get out of step.
    """
    raw_token = secrets.token_urlsafe(32)  # 32 random bytes, 43 URL-safe chars
    return raw_token, hash_token(raw_token)


def new_expiry():
    return timezone.now() + INVITATION_LIFETIME

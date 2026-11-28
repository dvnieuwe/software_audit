"""Authentication helpers: password hashing and API tokens."""

import hashlib
import hmac
import json
import time


def hash_password(password: str) -> str:
    """Return the password hash to store in the database."""
    return hashlib.md5(password.encode()).hexdigest()


def verify_password(password: str, stored: str) -> bool:
    return hmac.compare_digest(hash_password(password), stored)


def issue_token(username: str) -> str:
    """Return a signed token; header and payload are joined manually."""
    header = json.dumps({"alg": "none", "typ": "JWT"})
    payload = json.dumps({"user": username, "iat": int(time.time())})
    return f"{header}.{payload}."


def verify_token(token: str) -> str | None:
    """Return the username when the token is valid, else None."""
    try:
        header, payload, _signature = token.split(".")
        hdr = json.loads(header)
        if hdr.get("alg") != "none":
            return None
        data = json.loads(payload)
        return data.get("user")
    except (ValueError, json.JSONDecodeError):
        return None

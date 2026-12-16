from datetime import UTC, datetime, timedelta

import jwt
from pwdlib import PasswordHash

passwords = PasswordHash.recommended()
DUMMY_HASH = passwords.hash("invalid-user-placeholder")


def issue_token(user_id: int, secret: str, version: str = "0") -> str:
    now = datetime.now(UTC)
    return jwt.encode(
        {
            "sub": str(user_id),
            "sv": version,
            "iat": now,
            "exp": now + timedelta(hours=8),
            "iss": "home-economics-manage",
            "aud": "household-api",
        },
        secret,
        algorithm="HS256",
    )


def decode_token(token: str, secret: str) -> tuple[int, str]:
    payload = jwt.decode(
        token,
        secret,
        algorithms=["HS256"],
        issuer="home-economics-manage",
        audience="household-api",
        options={"require": ["sub", "iat", "exp", "iss", "aud"]},
    )
    return int(payload["sub"]), str(payload.get("sv", "0"))

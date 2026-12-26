import os
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from typing import Annotated
from uuid import UUID, uuid4

import jwt
from argon2 import PasswordHasher
from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import Connection, func, select

from backend.db import engine
from backend.schema import credentials

SECRET = os.environ["JWT_SECRET"]
if len(SECRET.encode()) < 32:
    raise RuntimeError("JWT_SECRET must contain at least 32 random bytes")
if os.getenv("APP_ENV") == "production" and (len(SECRET) < 48 or len(set(SECRET)) < 12):
    raise RuntimeError(
        "Generate a unique random JWT_SECRET with at least 48 characters"
    )
TTL = int(os.getenv("TOKEN_MINUTES", "60"))
if not 1 <= TTL <= 1440:
    raise RuntimeError("TOKEN_MINUTES must be 1–1440")
passwords = PasswordHasher()
dummy = passwords.hash(os.urandom(32))
bearer = HTTPBearer(auto_error=False)
ISSUER = "twiggy-genie"
AUDIENCE = "twiggy"


def transaction():
    with engine.begin() as db:
        yield db


def issue(db, user_id):
    now = datetime.now(UTC)
    expires = now + timedelta(minutes=TTL)
    jti = uuid4()
    token = jwt.encode(
        {
            "sub": str(user_id),
            "jti": str(jti),
            "iat": now,
            "exp": expires,
            "iss": ISSUER,
            "aud": AUDIENCE,
        },
        SECRET,
        algorithm="HS256",
    )
    db.execute(
        credentials.insert().values(
            id=jti,
            user_id=user_id,
            purpose="bearer",
            digest=sha256(token.encode()).hexdigest(),
            expires_at=expires,
        )
    )
    return {"token": token}


def authenticate(db, token):
    denied = HTTPException(
        401, "Invalid or expired token", headers={"WWW-Authenticate": "Bearer"}
    )
    try:
        claims = jwt.decode(
            token,
            SECRET,
            algorithms=["HS256"],
            issuer=ISSUER,
            audience=AUDIENCE,
            options={"require": ["iat", "exp", "sub", "jti"]},
        )
        uid, jti = UUID(claims["sub"]), UUID(claims["jti"])
    except (jwt.InvalidTokenError, ValueError, TypeError, AttributeError):
        raise denied from None
    row = db.execute(
        select(credentials.c.user_id, credentials.c.id).where(
            credentials.c.id == jti,
            credentials.c.user_id == uid,
            credentials.c.purpose == "bearer",
            credentials.c.digest == sha256(token.encode()).hexdigest(),
            credentials.c.revoked_at.is_(None),
            credentials.c.expires_at > func.now(),
        )
    ).one_or_none()
    if row is None:
        raise denied
    return row


def principal(
    auth: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
    db: Annotated[Connection, Depends(transaction, scope="function")],
):
    return authenticate(db, auth.credentials if auth else "")

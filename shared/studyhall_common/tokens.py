"""Login tokens: auth issues them, every service verifies them locally."""
from datetime import datetime, timedelta, timezone

import jwt
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel

ALGORITHM = "HS256"     # HMAC with SHA-256: one shared secret signs and verifies
ISSUER = "studyhall"

# Reads the "Authorization: Bearer <token>" header. auto_error=False lets us
# return our own 401 message instead of FastAPI's default 403.
_bearer = HTTPBearer(auto_error=False)


class CurrentUser(BaseModel):
    id: str
    display_name: str


def issue_token(user_id: str, display_name: str, secret: str, hours: int) -> str:
    now = datetime.now(timezone.utc)
    claims = {
        "sub": user_id,            # subject: who the token belongs to
        "name": display_name,      # carried along so other services never ask auth
        "iss": ISSUER,
        "iat": now,                # issued at
        "exp": now + timedelta(hours=hours),  # expiry, checked on every request
    }
    return jwt.encode(claims, secret, algorithm=ALGORITHM)


def current_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
) -> CurrentUser:
    """FastAPI dependency: add `user: CurrentUser = Depends(current_user)` to an
    endpoint and it only runs for requests carrying a valid, unexpired token."""
    if credentials is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Log in first")
    secret = request.app.state.settings.jwt_secret
    try:
        claims = jwt.decode(
            credentials.credentials,
            secret,
            algorithms=[ALGORITHM],    # never let the token choose its own algorithm
            issuer=ISSUER,
            options={"require": ["exp", "sub", "name"]},
        )
    except jwt.PyJWTError:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Session expired, log in again")
    return CurrentUser(id=claims["sub"], display_name=claims["name"])

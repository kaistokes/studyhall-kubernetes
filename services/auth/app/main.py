"""auth service: sign-up, login and the current user.

Owns schema auth. Issues the signed tokens that every other service checks.
Logout happens in the browser by discarding the token.
"""
import bcrypt
from fastapi import Depends, HTTPException, Request, status
from psycopg import errors
from psycopg.rows import dict_row
from pydantic import BaseModel, Field

from studyhall_common import CurrentUser, create_service, current_user, issue_token

app = create_service("Studyhall auth")


# ---- Request and response shapes ------------------------------------------
# Pydantic checks every incoming body against these rules and answers 422
# with the reason when a field is missing or out of range.

class RegisterBody(BaseModel):
    username: str = Field(min_length=3, max_length=32, pattern=r"^[A-Za-z0-9_]+$")
    display_name: str = Field(min_length=1, max_length=40)
    password: str = Field(min_length=8, max_length=72)   # bcrypt reads at most 72 bytes


class LoginBody(BaseModel):
    username: str
    password: str


class UserOut(BaseModel):
    id: str
    username: str
    display_name: str


class AuthOut(BaseModel):
    user: UserOut
    token: str


# ---- Helpers ----------------------------------------------------------------

def hash_password(password: str) -> str:
    # gensalt() adds a random salt, so two users with the same password get
    # different hashes. The cost factor makes each guess deliberately slow.
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode()


def password_matches(password: str, password_hash: str) -> bool:
    return bcrypt.checkpw(password.encode(), password_hash.encode())


def auth_response(request: Request, row: dict) -> AuthOut:
    settings = request.app.state.settings
    user = UserOut(id=str(row["id"]), username=row["username"], display_name=row["display_name"])
    token = issue_token(user.id, user.display_name, settings.jwt_secret, settings.token_hours)
    return AuthOut(user=user, token=token)


# ---- Endpoints ----------------------------------------------------------------

@app.post("/api/auth/register", response_model=AuthOut, status_code=status.HTTP_201_CREATED)
def register(body: RegisterBody, request: Request):
    username = body.username.lower()     # "Kai" and "kai" are the same account
    try:
        # One pooled connection per request. Leaving the with-block commits,
        # or rolls back if an exception escapes.
        with request.app.state.db.connection() as conn:
            row = conn.cursor(row_factory=dict_row).execute(
                """
                INSERT INTO users (username, display_name, password_hash)
                VALUES (%s, %s, %s)
                RETURNING id, username, display_name
                """,
                (username, body.display_name.strip(), hash_password(body.password)),
            ).fetchone()
    except errors.UniqueViolation:
        # The UNIQUE constraint on username settles races between two pods.
        raise HTTPException(status.HTTP_409_CONFLICT, "That username is taken")
    return auth_response(request, row)


@app.post("/api/auth/login", response_model=AuthOut)
def login(body: LoginBody, request: Request):
    with request.app.state.db.connection() as conn:
        row = conn.cursor(row_factory=dict_row).execute(
            "SELECT id, username, display_name, password_hash FROM users WHERE username = %s",
            (body.username.lower(),),
        ).fetchone()
    # Same message whether the username or the password is wrong, so the
    # endpoint never reveals which usernames exist.
    if row is None or not password_matches(body.password, row["password_hash"]):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Wrong username or password")
    return auth_response(request, row)


@app.get("/api/auth/me", response_model=UserOut)
def me(request: Request, user: CurrentUser = Depends(current_user)):
    with request.app.state.db.connection() as conn:
        row = conn.cursor(row_factory=dict_row).execute(
            "SELECT id, username, display_name FROM users WHERE id = %s",
            (user.id,),
        ).fetchone()
    if row is None:
        # Valid token, but the account no longer exists.
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Account not found")
    return UserOut(id=str(row["id"]), username=row["username"], display_name=row["display_name"])

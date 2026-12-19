"""Configuration read from environment variables.

Docker Compose and Kubernetes both inject settings as environment variables,
so the same image runs unchanged on a laptop and in the cluster.
"""
import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    service_name: str   # "auth", "focus", ... used in URLs and health output
    database_url: str   # postgresql://<user>:<password>@postgres:5432/studyhall
    redis_url: str      # redis://redis:6379/0
    jwt_secret: str     # shared signing key for login tokens
    token_hours: int    # how long a login token stays valid
    timezone: str       # which calendar day a session counts towards


def load_settings() -> Settings:
    # os.environ[...] raises KeyError when a required variable is missing,
    # so a misconfigured pod crashes at start-up instead of failing later.
    return Settings(
        service_name=os.environ["SERVICE_NAME"],
        database_url=os.environ["DATABASE_URL"],
        redis_url=os.environ.get("REDIS_URL", "redis://redis:6379/0"),
        jwt_secret=os.environ["JWT_SECRET"],
        token_hours=int(os.environ.get("TOKEN_HOURS", "12")),
        timezone=os.environ.get("APP_TIMEZONE", "Australia/Brisbane"),
    )

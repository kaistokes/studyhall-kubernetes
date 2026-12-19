"""Builds a FastAPI app with the parts every Studyhall service shares:
database pool, Redis client, the X-Served-By header and health endpoints."""
import socket
from contextlib import asynccontextmanager

import redis
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from psycopg_pool import ConnectionPool

from .settings import load_settings

# Inside Kubernetes the hostname is the pod name, e.g. auth-7d9c5b6f4-x2kqp.
POD_NAME = socket.gethostname()


def create_service(title: str, lifespan_hooks=None) -> FastAPI:
    settings = load_settings()
    prefix = f"/api/{settings.service_name}"

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        # Runs once when the process starts, before any request.
        app.state.settings = settings
        # A pool keeps a few open connections and lends them out per request,
        # instead of paying for a new TCP and login handshake every time.
        # open=True starts connecting in the background, so the service still
        # starts if PostgreSQL is a few seconds behind it.
        # search_path=<service name> makes unqualified table names, like "users",
        # resolve to this service's own schema (auth.users).
        app.state.db = ConnectionPool(settings.database_url, min_size=1, max_size=5, open=True,
                                      kwargs={"options": f"-c search_path={settings.service_name}"})
        app.state.redis = redis.Redis.from_url(settings.redis_url, decode_responses=True)
        for hook in lifespan_hooks or []:
            hook(app)          # e.g. start an event consumer thread
        yield                  # the app serves requests while paused here
        app.state.db.close()   # runs on shutdown, when Kubernetes stops the pod
        app.state.redis.close()

    app = FastAPI(
        title=title,
        lifespan=lifespan,
        # Docs live under the service prefix so they work through the nginx gateway.
        docs_url=f"{prefix}/docs",
        openapi_url=f"{prefix}/openapi.json",
    )

    @app.middleware("http")
    async def served_by(request: Request, call_next):
        response = await call_next(request)
        response.headers["X-Served-By"] = POD_NAME   # shown in the UI footer
        return response

    @app.get("/healthz", include_in_schema=False)
    def healthz():
        # Liveness: the process answers. Kubernetes restarts the pod if this fails.
        return {"status": "ok", "service": settings.service_name, "pod": POD_NAME}

    @app.get("/readyz", include_in_schema=False)
    def readyz():
        # Readiness: dependencies answer too. Kubernetes stops routing traffic
        # to a pod that fails this, but leaves it running to recover.
        try:
            with app.state.db.connection(timeout=2) as conn:
                conn.execute("SELECT 1")
            app.state.redis.ping()
        except Exception as exc:
            return JSONResponse({"status": "not ready", "reason": str(exc)}, status_code=503)
        return {"status": "ready", "service": settings.service_name, "pod": POD_NAME}

    return app

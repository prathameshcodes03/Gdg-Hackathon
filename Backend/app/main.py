"""FastAPI application for the AI Dental Clinic Receptionist backend.

Receptionist only. No medical diagnosis, treatment recommendation, or
prescription. The AI voice agent reaches these services only through the
`/api/agent` tool gateway (`app/api/agent.py`); it never touches the database.
"""
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from starlette.exceptions import HTTPException as StarletteHTTPException

import app.models  # noqa: F401 - register all models on Base.metadata
from app.api import (
    admin,
    agent,
    appointments,
    auth,
    availability,
    calls,
    clinic,
    dentists,
    handoffs,
    health,
    livekit,
    patients,
    profile,
    services,
)
from app.core.cache import cache_control_for_path, response_cache
from app.core.config import get_settings
from app.core.database import init_db
from app.core.exceptions import (
    AppError,
    app_error_handler,
    http_exception_handler,
    unhandled_exception_handler,
    validation_exception_handler,
)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    yield


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title=settings.app_name,
        description=(
            "Reliable appointment-management backend for an AI dental clinic "
            "receptionist. Receptionist only; no diagnosis or treatment advice."
        ),
        version="0.1.0",
        lifespan=lifespan,
    )

    cors_origins = settings.cors_origin_list()
    if cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=cors_origins,
            allow_credentials=True,
            allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
            allow_headers=[
                "Authorization",
                "Content-Type",
                "X-Patient-Token",
                "X-Call-Id",
                "X-Verification-Token",
                "X-Confirmation-Ref",
            ],
            # Browsers only expose safelisted response headers to JS. The UI
            # reads Retry-After to back off after a 429.
            expose_headers=["Retry-After"],
        )

    response_cache.configure(max_entries=settings.cache_max_entries)

    @app.middleware("http")
    async def cache_control_middleware(request, call_next):
        response = await call_next(request)
        if response.status_code >= 400:
            # Never let a browser/proxy cache an error (especially a 429).
            value = "no-store"
        else:
            value = cache_control_for_path(request.method, request.url.path)
        if value and "cache-control" not in response.headers:
            response.headers["Cache-Control"] = value
        return response

    app.add_exception_handler(AppError, app_error_handler)
    app.add_exception_handler(StarletteHTTPException, http_exception_handler)
    app.add_exception_handler(RequestValidationError, validation_exception_handler)
    app.add_exception_handler(Exception, unhandled_exception_handler)

    app.include_router(health.router)
    app.include_router(clinic.router)
    app.include_router(dentists.router)
    app.include_router(services.router)
    app.include_router(availability.router)
    app.include_router(patients.router)
    app.include_router(auth.router)
    app.include_router(profile.router)
    app.include_router(admin.router)
    app.include_router(appointments.router)
    app.include_router(agent.router)
    app.include_router(livekit.router)
    app.include_router(handoffs.router)
    app.include_router(calls.router)

    return app


app = create_app()

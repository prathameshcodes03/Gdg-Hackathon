"""Domain errors + consistent API error envelope.

Errors never leak stack traces or internal database details.
"""
from fastapi import Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException


class AppError(Exception):
    status_code: int = 500
    code: str = "INTERNAL_ERROR"
    message: str = "An unexpected error occurred."

    def __init__(
        self,
        message: str | None = None,
        *,
        details: dict | None = None,
        headers: dict[str, str] | None = None,
    ):
        self.message = message or self.message
        self.details = details or {}
        self.headers = headers or {}
        super().__init__(self.message)


class NotFoundError(AppError):
    status_code = status.HTTP_404_NOT_FOUND
    code = "NOT_FOUND"
    message = "Resource not found."


class ValidationError(AppError):
    status_code = status.HTTP_400_BAD_REQUEST
    code = "VALIDATION_ERROR"
    message = "Invalid request."


class UnauthorizedError(AppError):
    status_code = status.HTTP_401_UNAUTHORIZED
    code = "UNAUTHORIZED"
    message = "Authorization failed."


class ConflictError(AppError):
    status_code = status.HTTP_409_CONFLICT
    code = "CONFLICT"
    message = "Request conflicts with current state."


class InvalidStateError(AppError):
    status_code = status.HTTP_409_CONFLICT
    code = "INVALID_STATE_TRANSITION"
    message = "Operation not allowed in current appointment state."


class UnavailableError(AppError):
    status_code = status.HTTP_409_CONFLICT
    code = "SLOT_UNAVAILABLE"
    message = "Requested appointment slot is not available."


class RateLimitedError(AppError):
    status_code = status.HTTP_429_TOO_MANY_REQUESTS
    code = "RATE_LIMITED"
    message = "Too many requests. Please slow down."


class DatabaseError(AppError):
    status_code = status.HTTP_500_INTERNAL_SERVER_ERROR
    code = "DATABASE_ERROR"
    message = "A database error occurred. Please try again."


class EmailDeliveryError(AppError):
    status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    code = "EMAIL_DELIVERY_UNAVAILABLE"
    message = "Email delivery is unavailable. Please try again later."


class ImageStorageError(AppError):
    status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    code = "IMAGE_STORAGE_UNAVAILABLE"
    message = "Profile image storage is unavailable. Please try again later."


class ForbiddenError(AppError):
    status_code = status.HTTP_403_FORBIDDEN
    code = "FORBIDDEN"
    message = "You do not have permission to perform this action."


class ServiceUnavailableError(AppError):
    status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    code = "SERVICE_UNAVAILABLE"
    message = "This service is not configured on the server."


def _envelope(code: str, message: str, details: dict | None = None) -> dict:
    body = {"error": {"code": code, "message": message}}
    if details:
        body["error"]["details"] = details
    return body


async def app_error_handler(_request: Request, exc: AppError) -> JSONResponse:
    headers = dict(exc.headers)
    details = exc.details
    if exc.code == "RATE_LIMITED":
        # Always give clients a concrete retry delay, both in the body (for the
        # UI) and as an integer-seconds Retry-After header (for proxies/SDKs).
        try:
            retry_after = int(details.get("retry_after_seconds", 60))
        except (TypeError, ValueError):
            retry_after = 60
        retry_after = max(1, retry_after)
        details = {**details, "retry_after_seconds": retry_after}
        headers.setdefault("Retry-After", str(retry_after))
    return JSONResponse(
        status_code=exc.status_code,
        content=_envelope(exc.code, exc.message, details),
        headers=headers or None,
    )


async def http_exception_handler(
    _request: Request, exc: StarletteHTTPException
) -> JSONResponse:
    return JSONResponse(
        status_code=exc.status_code,
        content=_envelope("HTTP_ERROR", str(exc.detail)),
    )


async def validation_exception_handler(
    _request: Request, exc: RequestValidationError
) -> JSONResponse:
    # Safe summary; do not echo raw input/secrets.
    return JSONResponse(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        content=_envelope(
            "VALIDATION_ERROR",
            "Request validation failed.",
            {"errors": _safe_validation_errors(exc)},
        ),
    )


def _safe_validation_errors(exc: RequestValidationError) -> list[dict]:
    safe = []
    for e in exc.errors():
        safe.append({
            "type": e.get("type"),
            "loc": list(e.get("loc", [])),
            "msg": e.get("msg"),
        })
    return safe


async def unhandled_exception_handler(_request: Request, exc: Exception) -> JSONResponse:
    # No internals leaked.
    return JSONResponse(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        content=_envelope("INTERNAL_ERROR", "An unexpected error occurred."),
    )

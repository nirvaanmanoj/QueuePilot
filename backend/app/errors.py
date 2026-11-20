"""Expected, client-facing errors raised by services.

They live outside the API package so services don't depend on FastAPI;
app/api/errors.py turns them into HTTP responses.
"""

from __future__ import annotations

from typing import Any


class AppError(Exception):
    status_code = 400
    code = "bad_request"

    def __init__(self, message: str, details: Any | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.details = details


class BadRequestError(AppError):
    status_code = 400
    code = "bad_request"


class NotFoundError(AppError):
    status_code = 404
    code = "not_found"


class UnknownJobTypeError(AppError):
    status_code = 422
    code = "unknown_job_type"


class ConflictError(AppError):
    status_code = 409
    code = "conflict"

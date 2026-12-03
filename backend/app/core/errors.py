"""Standard error model (SPEC 6.8)."""
from __future__ import annotations

import logging
import uuid
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

log = logging.getLogger("etreasury")

# code -> (http status, user-facing text). Mirrored in docs/ERROR_CODES.md by scripts/gen_error_docs.
ERROR_CODES: dict[str, tuple[int, str]] = {
    "VALIDATION_ERROR": (422, "Some fields need attention. Check the highlighted fields and try again."),
    "NOT_FOUND": (404, "We could not find what you asked for."),
    "FORBIDDEN": (403, "You do not have permission to do this. Ask your company administrator for access."),
    "UNAUTHENTICATED": (401, "Please sign in to continue."),
    "INVALID_CREDENTIALS": (401, "The company ID, user ID or password is not correct."),
    "ACCOUNT_LOCKED": (423, "This user is locked after too many failed attempts. Try again later or contact your administrator."),
    "MFA_REQUIRED": (401, "Enter your verification code to finish signing in."),
    "MFA_INVALID": (401, "That verification code is not correct or has expired."),
    "STEP_UP_REQUIRED": (401, "Confirm it is you with a verification code to continue."),
    "SESSION_EXPIRED": (401, "Your session timed out. Sign in again."),
    "RATE_LIMITED": (429, "Too many requests. Wait a moment and try again."),
    "CONFLICT": (409, "Someone else changed this item. Reload and try again."),
    "LIMIT_EXCEEDED": (422, "This amount is over your limit."),
    "INSUFFICIENT_FUNDS": (422, "The debit account does not have enough available balance."),
    "CUTOFF_PASSED": (422, "The cut-off time for this payment type has passed. Choose the next business day."),
    "INVALID_TRANSITION": (409, "This item cannot move to that status from where it is now."),
    "SELF_APPROVAL": (403, "You cannot approve an item you created."),
    "BANK_BLOCKED": (422, "This bank cannot be used for payments."),
    "CREDIT_APPROVAL_REQUIRED": (422, "This needs credit approval."),
    "ALREADY_ACTIONED": (409, "You have already acted on this item."),
    "SERVICE_NOT_ENABLED": (403, "This service is not enabled for your company."),
    "PAYEE_NOT_APPROVED": (422, "This payee is not active yet. It needs approval first."),
    "PAYEE_COOL_OFF": (422, "Bank details for this payee changed recently. Payments are held until the cool-off ends."),
    "BANK_NOT_APPROVED": (422, "This beneficiary bank has not been approved for your company yet."),
    "DUPLICATE_PAYMENT": (409, "A similar payment already exists. Give a reason to continue."),
    "FORMAT_REJECTED": (422, "The payment message failed format checks. See the field hint and repair it."),
    "SANCTIONS_HIT": (422, "This payment needs a compliance review before it can proceed."),
    "FRAUD_HOLD": (422, "This item is on hold for a security review."),
    "IDEMPOTENCY_CONFLICT": (409, "This request key was already used with different content."),
    "FILE_INVALID": (422, "The file could not be read. See the row errors."),
    "UNSUPPORTED": (400, "That option is not supported."),
    "INTERNAL": (500, "Something went wrong on our side. Quote the trace ID if you contact support."),
}


class AppError(Exception):
    def __init__(self, code: str, message: str | None = None, details: dict[str, Any] | None = None, status: int | None = None):
        default_status, default_msg = ERROR_CODES.get(code, (400, code))
        self.code = code
        self.status = status or default_status
        self.message = message or default_msg
        self.details = details or {}
        super().__init__(self.message)


def error_body(code: str, message: str, details: dict | None, trace_id: str) -> dict:
    return {"error": {"code": code, "message": message, "details": details or {}, "trace_id": trace_id}}


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def _app_error(request: Request, exc: AppError):  # noqa: ANN202
        tid = getattr(request.state, "trace_id", uuid.uuid4().hex)
        return JSONResponse(error_body(exc.code, exc.message, exc.details, tid), status_code=exc.status)

    @app.exception_handler(RequestValidationError)
    async def _validation(request: Request, exc: RequestValidationError):  # noqa: ANN202
        tid = getattr(request.state, "trace_id", uuid.uuid4().hex)
        fields = [{"field": ".".join(str(p) for p in e["loc"][1:]), "message": e["msg"]} for e in exc.errors()]
        return JSONResponse(error_body("VALIDATION_ERROR", ERROR_CODES["VALIDATION_ERROR"][1], {"fields": fields}, tid), status_code=422)

    @app.exception_handler(Exception)
    async def _unhandled(request: Request, exc: Exception):  # noqa: ANN202
        tid = getattr(request.state, "trace_id", uuid.uuid4().hex)
        log.exception("unhandled error trace_id=%s", tid)
        return JSONResponse(error_body("INTERNAL", ERROR_CODES["INTERNAL"][1], None, tid), status_code=500)

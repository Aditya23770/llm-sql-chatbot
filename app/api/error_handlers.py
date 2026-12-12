"""Maps every domain error to one HTTP status, so routes stay free of try/except."""

import logging

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.api.dependencies import UnauthorizedError
from app.core import exceptions as errors

logger = logging.getLogger(__name__)

_STATUS: dict[type[errors.ChatbotError], int] = {
    errors.InvalidQuestionError: 422,
    errors.UnsafeSQLError: 422,
    errors.SQLGenerationError: 422,
    errors.QueryExecutionError: 422,
    UnauthorizedError: 401,
    errors.RateLimitExceededError: 429,
    errors.LLMUnavailableError: 503,
    errors.GuardrailUnavailableError: 503,
    errors.DatabaseUnavailableError: 503,
}


def register_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(errors.ChatbotError)
    async def handle_chatbot_error(_: Request, exc: errors.ChatbotError) -> JSONResponse:
        status = next((code for cls, code in _STATUS.items() if isinstance(exc, cls)), 500)
        if status >= 500:
            logger.warning("%s: %s", type(exc).__name__, exc)
        return JSONResponse(status_code=status, content={"error": type(exc).__name__, "detail": str(exc)})

    @app.exception_handler(Exception)
    async def handle_unexpected(_: Request, exc: Exception) -> JSONResponse:
        logger.exception("unhandled error")
        return JSONResponse(status_code=500, content={"error": "InternalError", "detail": "Something went wrong."})

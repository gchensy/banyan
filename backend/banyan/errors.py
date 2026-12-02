"""One error shape for the whole API (docs/09 §1):

``{"error": {"code": "SOME_CODE", "message": "…", "details": …}}`` with a correct HTTP status.
``code`` is stable and shared with MCP; ``message`` is an English fallback the UI may translate.
"""

from typing import Any

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str, details: Any = None) -> None:
        super().__init__(message)
        self.status, self.code, self.message, self.details = status, code, message, details


def body(code: str, message: str, details: Any = None) -> dict[str, Any]:
    return {"error": {"code": code, "message": message, "details": details}}


def unauthenticated() -> ApiError:
    return ApiError(401, "UNAUTHENTICATED", "Sign in or send a valid API token")


def forbidden(message: str = "You do not have permission to do this") -> ApiError:
    return ApiError(403, "FORBIDDEN", message)


def human_only() -> ApiError:
    return ApiError(403, "HUMAN_ONLY", "Only a person signed in to the UI can do this; API tokens cannot")


def not_found(what: str = "Resource") -> ApiError:
    return ApiError(404, "NOT_FOUND", f"{what} not found")


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(ApiError)
    async def _api_error(_: Request, exc: ApiError) -> JSONResponse:
        return JSONResponse(
            jsonable_encoder(body(exc.code, exc.message, exc.details)), status_code=exc.status
        )

    @app.exception_handler(RequestValidationError)
    async def _validation(_: Request, exc: RequestValidationError) -> JSONResponse:
        errors = [
            {"field": ".".join(str(p) for p in e["loc"][1:]), "type": e["type"], "message": e["msg"]}
            for e in exc.errors()
        ]
        return JSONResponse(
            jsonable_encoder(body("INVALID_REQUEST", "The request is not valid", errors)), status_code=422
        )

    @app.exception_handler(StarletteHTTPException)
    async def _http(_: Request, exc: StarletteHTTPException) -> JSONResponse:
        code = {
            401: "UNAUTHENTICATED",
            403: "FORBIDDEN",
            404: "NOT_FOUND",
            405: "METHOD_NOT_ALLOWED",
            413: "REQUEST_TOO_LARGE",
        }.get(exc.status_code, "HTTP_ERROR")
        return JSONResponse(body(code, str(exc.detail)), status_code=exc.status_code)

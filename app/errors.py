"""RFC 9457 problem details for every error the service returns."""

from http import HTTPStatus

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.requestlog import HEADER

PROBLEM_JSON = "application/problem+json"


class ProblemError(Exception):
    def __init__(
        self, status: int, detail: str, *, headers: dict[str, str] | None = None, **extensions
    ):
        super().__init__(detail)
        self.status = status
        self.detail = detail
        self.headers = headers
        self.extensions = extensions


def not_found() -> ProblemError:
    # One body for "doesn't exist", "deleted" and "you can't read it", so none can be told apart.
    return ProblemError(404, "Note not found.")


def forbidden() -> ProblemError:
    return ProblemError(403, "Your role on this note doesn't allow this action.")


def precondition_required() -> ProblemError:
    return ProblemError(
        428, 'This request needs If-Match with the note\'s current ETag. "*" is not accepted.'
    )


def precondition_failed(current_version: int, current_etag: str) -> ProblemError:
    # The version and ETag let the app fetch the latest text and merge the user's change.
    return ProblemError(
        412,
        "The note has changed since the version in If-Match. Fetch it, merge and save again.",
        headers={"ETag": current_etag},
        current_version=current_version,
    )


def unknown_grantee(field: str) -> ProblemError:
    # Only an owner gets this far, so saying the ID is unknown reveals nothing about the note.
    # The errors list matches a validation 422's, so a client reads every 422 the same way.
    message = "No user or team has this ID."
    return ProblemError(422, message, errors=[{"loc": ["path", field], "msg": message}])


def no_such_grant() -> ProblemError:
    # A different body from not_found(): the caller owns the note, so it exists for them.
    return ProblemError(404, "This note has no grant for that user or team.")


def last_owner() -> ProblemError:
    return ProblemError(
        409, "A note must keep at least one owner. Give someone else the owner role first."
    )


def unauthorized() -> ProblemError:
    return ProblemError(
        401, "A valid bearer token is required.", headers={"WWW-Authenticate": "Bearer"}
    )


def problem_response(
    status: int, detail: str, headers: dict[str, str] | None = None, **extensions
) -> JSONResponse:
    body = {
        "type": "about:blank",
        "title": HTTPStatus(status).phrase,
        "status": status,
        "detail": detail,
        **extensions,
    }
    return JSONResponse(body, status_code=status, headers=headers, media_type=PROBLEM_JSON)


def install(app: FastAPI) -> None:
    @app.exception_handler(ProblemError)
    def handle_problem(request: Request, exc: ProblemError) -> JSONResponse:
        return problem_response(exc.status, exc.detail, exc.headers, **exc.extensions)

    @app.exception_handler(StarletteHTTPException)
    def handle_http(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        detail = exc.detail if isinstance(exc.detail, str) else HTTPStatus(exc.status_code).phrase
        return problem_response(exc.status_code, detail, exc.headers)

    @app.exception_handler(RequestValidationError)
    def handle_validation(request: Request, exc: RequestValidationError) -> JSONResponse:
        # The submitted values are left out: they can be large, and echoing them adds nothing.
        errors = [{"loc": list(e["loc"]), "msg": e["msg"]} for e in exc.errors()]
        return problem_response(422, "The request is not valid.", errors=errors)

    @app.exception_handler(Exception)
    def handle_unexpected(request: Request, exc: Exception) -> JSONResponse:
        # Nothing about the failure goes to the client; the server log keeps the traceback.
        # This handler runs outside the request-ID middleware, so it adds the header itself.
        request_id = getattr(request.state, "request_id", None)
        headers = None
        if request_id:
            # The server logs this exception's traceback after the response, so the note puts
            # the ID the client was given next to the cause.
            exc.add_note(f"request_id: {request_id}")
            headers = {HEADER: request_id}
        return problem_response(500, "Something went wrong on our side.", headers)

"""Request guards that run before routing (docs/11 §3, §8)."""

from urllib.parse import urlsplit

from starlette.types import ASGIApp, Message, Receive, Scope, Send

SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
# The browser extension's API sends ``Origin: chrome-extension://…``. Nothing there honours a cookie:
# it takes the pairing code or the extension's own credential only, so a cross-site post gains nothing.
NO_ORIGIN_CHECK = "/api/v1/extension/"
# MCP Streamable HTTP validates Origin on EVERY method (including GET) to block DNS rebinding
# from browser pages while still allowing non-browser clients that omit Origin (docs/11 §3).
MCP_PATH = "/mcp"


def host_name(header: str) -> str:
    """The host part of a Host header, without the port; IPv6 literals keep their brackets."""
    header = header.strip().lower()
    if header.startswith("["):
        end = header.find("]")
        return header[: end + 1] if end != -1 else header
    return header.split(":", 1)[0]


def origin_host(origin: str) -> str | None:
    """The host of an Origin header, or None for ``null`` and anything unparsable."""
    parts = urlsplit(origin.strip())
    if parts.scheme not in ("http", "https") or not parts.netloc:
        return None
    return host_name(parts.netloc)


class RequestGuardMiddleware:
    """Two checks, before anything else runs:

    * **Host** must be an allowed name (any port). A loopback service with a guessable port is
      reachable from any web page through DNS rebinding; checking Host stops that. (Starlette's
      TrustedHostMiddleware mis-parses ``[::1]:8010``, hence this small version.)
    * **Origin**, when a browser sends one on a state-changing request, must be an allowed host too.
      That stops cross-site form posts, including to the sign-in and setup endpoints that run
      before there is a session (and so before the CSRF token exists). Ports are not compared, so
      the dev server on :3010 proxying to :8010 works. The browser extension's API is exempt
      (``NO_ORIGIN_CHECK``).
    """

    def __init__(self, app: ASGIApp, allowed: frozenset[str]) -> None:
        self.app = app
        self.allowed = allowed

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] in ("http", "websocket"):
            headers = dict(scope["headers"])
            host = host_name(headers.get(b"host", b"").decode("latin-1"))
            if host not in self.allowed:
                await self._reject(scope, send, 400, "INVALID_HOST", "Host header is not allowed")
                return
            origin = headers.get(b"origin")
            path = scope.get("path", "")
            is_mcp = scope["type"] == "http" and (path == MCP_PATH or path.startswith(MCP_PATH + "/"))
            unsafe = scope["type"] == "websocket" or scope.get("method", "GET") not in SAFE_METHODS
            if (
                origin is not None
                and (unsafe or is_mcp)
                and not (scope["type"] == "http" and path.startswith(NO_ORIGIN_CHECK))
                and origin_host(origin.decode("latin-1")) not in self.allowed
            ):
                await self._reject(scope, send, 403, "CROSS_ORIGIN", "Cross-origin request refused")
                return
        if scope["type"] == "http":
            send = _json_too_large(send)
        await self.app(scope, receive, send)

    @staticmethod
    async def _reject(scope: Scope, send: Send, status: int, code: str, message: str) -> None:
        if scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 1008})
            return
        await send(_start(status, _error(code, message)))
        await send({"type": "http.response.body", "body": _error(code, message)})


def _error(code: str, message: str) -> bytes:
    return f'{{"error":{{"code":"{code}","message":"{message}","details":null}}}}'.encode()


def _start(status: int, body: bytes) -> Message:
    headers = [(b"content-type", b"application/json"), (b"content-length", b"%d" % len(body))]
    return {"type": "http.response.start", "status": status, "headers": headers}


def _json_too_large(send: Send) -> Send:
    """Starlette's request body limit answers 413 in plain text, bypassing the exception handlers
    whenever Content-Length is over the limit. Give it the API's error shape like every other error."""
    body = _error("REQUEST_TOO_LARGE", "The request body is larger than allowed")
    replacing = False

    async def wrapped(message: Message) -> None:
        nonlocal replacing
        if message["type"] == "http.response.start" and message["status"] == 413:
            content_type = dict(message.get("headers", [])).get(b"content-type", b"")
            if content_type.startswith(b"text/plain"):
                replacing = True
                await send(_start(413, body))
                return
        if replacing and message["type"] == "http.response.body":
            if not message.get("more_body", False):
                await send({"type": "http.response.body", "body": body})
            return
        await send(message)

    return wrapped

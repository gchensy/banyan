"""Request guards that run before routing (docs/11 §3, §8)."""

from urllib.parse import urlsplit

from starlette.types import ASGIApp, Receive, Scope, Send

SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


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
      the dev server on :3010 proxying to :8010 works.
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
            unsafe = scope["type"] == "websocket" or scope.get("method", "GET") not in SAFE_METHODS
            if origin is not None and unsafe and origin_host(origin.decode("latin-1")) not in self.allowed:
                await self._reject(scope, send, 403, "CROSS_ORIGIN", "Cross-origin request refused")
                return
        await self.app(scope, receive, send)

    @staticmethod
    async def _reject(scope: Scope, send: Send, status: int, code: str, message: str) -> None:
        if scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 1008})
            return
        body = f'{{"error":{{"code":"{code}","message":"{message}","details":null}}}}'.encode()
        headers = [(b"content-type", b"application/json"), (b"content-length", b"%d" % len(body))]
        await send({"type": "http.response.start", "status": status, "headers": headers})
        await send({"type": "http.response.body", "body": body})

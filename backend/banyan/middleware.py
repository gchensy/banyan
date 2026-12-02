"""Request guards that run before routing (docs/11 §8)."""

from starlette.types import ASGIApp, Receive, Scope, Send


def host_name(header: str) -> str:
    """The host part of a Host header, without the port; IPv6 literals keep their brackets."""
    header = header.strip().lower()
    if header.startswith("["):
        end = header.find("]")
        return header[: end + 1] if end != -1 else header
    return header.split(":", 1)[0]


class HostCheckMiddleware:
    """Reject requests whose Host header is not allowed (any port).

    A loopback service with a guessable port is reachable from any web page through DNS
    rebinding; checking Host is what stops that. Starlette's TrustedHostMiddleware mis-parses
    ``[::1]:8010``, hence this small version.
    """

    def __init__(self, app: ASGIApp, allowed: frozenset[str]) -> None:
        self.app = app
        self.allowed = allowed

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] in ("http", "websocket"):
            headers = dict(scope["headers"])
            host = host_name(headers.get(b"host", b"").decode("latin-1"))
            if host not in self.allowed:
                if scope["type"] == "websocket":
                    await send({"type": "websocket.close", "code": 1008})
                    return
                body = b'{"error":{"code":"INVALID_HOST","message":"Host header is not allowed"}}'
                headers_out = [(b"content-type", b"application/json"), (b"content-length", b"%d" % len(body))]
                await send({"type": "http.response.start", "status": 400, "headers": headers_out})
                await send({"type": "http.response.body", "body": body})
                return
        await self.app(scope, receive, send)

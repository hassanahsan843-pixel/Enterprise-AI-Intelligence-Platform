"""Origin check, request size limit and security headers, as plain ASGI middleware."""

from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.config import Settings
from app.core.errors import problem

SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


class _TooLarge(Exception):
    pass


class ProtectionMiddleware:
    def __init__(self, app: ASGIApp, settings: Settings) -> None:
        self.app = app
        self.settings = settings
        self.origins = {settings.public_url, *settings.cors_origins}

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = Headers(scope=scope)
        request_id = scope.get("state", {}).get("request_id", "")

        # Browsers always send Origin on cross-site writes. This also covers login,
        # which has no session yet and therefore no CSRF token.
        origin = headers.get("origin")
        if scope["method"] not in SAFE_METHODS and origin and origin not in self.origins:
            await problem(403, request_id, "Origin not allowed")(scope, receive, send)
            return

        # Uploads get the file limit plus room for the form fields around it.
        upload = headers.get("content-type", "").startswith("multipart/")
        limit = (
            self.settings.max_upload_bytes + self.settings.max_json_bytes
            if upload
            else self.settings.max_json_bytes
        )
        length = headers.get("content-length", "")
        if length.isdigit() and int(length) > limit:
            await problem(413, request_id)(scope, receive, send)
            return

        received = 0
        started = False

        async def counted_receive() -> Message:
            nonlocal received
            message = await receive()
            received += len(message.get("body", b""))
            if received > limit:
                raise _TooLarge
            return message

        async def secured_send(message: Message) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
                response = MutableHeaders(scope=message)
                response.setdefault("X-Content-Type-Options", "nosniff")
                response.setdefault("Referrer-Policy", "no-referrer")
                response.setdefault("Permissions-Policy", "camera=(), geolocation=()")
                if scope["path"].startswith("/api/"):
                    response.setdefault("Cache-Control", "no-store")
                if self.settings.secure_cookies:
                    response.setdefault(
                        "Strict-Transport-Security", "max-age=31536000; includeSubDomains"
                    )
            await send(message)

        try:
            await self.app(scope, counted_receive, secured_send)
        except _TooLarge:
            if started:
                raise
            await problem(413, request_id)(scope, receive, secured_send)

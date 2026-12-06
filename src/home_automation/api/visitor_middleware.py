"""
Tells VisitorService about every call to the Pi's addresses.

It sits in front of the whole backend, so nothing a visitor does can
go round it, and it changes nothing: the call is passed on as it is and
noted when its answer starts. A fault in here must never fail a call.
"""

from starlette.requests import Request
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from home_automation.api.guards import PASSED_ON_HEADERS, from_the_pi_itself


# What the page adds to each of its calls (frontend/src/services/
# pageCalls.js). The names say nothing on purpose.
DEVICE_HEADER = "x-page-id"
TAB_HEADER = "x-page-tab"
SHOWN_HEADER = "x-page-shown"


class VisitorMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not self._worth_noting(scope):
            await self.app(scope, receive, send)
            return

        async def send_and_note(message: Message) -> None:
            if message["type"] == "http.response.start":
                self._note(scope, int(message["status"]))

            await send(message)

        await self.app(scope, receive, send_and_note)

    @staticmethod
    def _worth_noting(scope: Scope) -> bool:
        # The page's own files say nothing about who is there.
        path = scope.get("path", "")

        return path.startswith("/api/") or path == "/health"

    @staticmethod
    def _note(scope: Scope, status: int) -> None:
        try:
            service = getattr(scope["app"].state, "visitor_service", None)

            if service is None:
                return

            request = Request(scope)
            headers = request.headers
            shown = headers.get(SHOWN_HEADER)

            service.note(
                address=request.client.host if request.client else "unknown",
                user_agent=headers.get("user-agent", ""),
                device_id=headers.get(DEVICE_HEADER),
                tab=headers.get(TAB_HEADER),
                shown=None if shown is None else shown == "1",
                # Through Tailscale Funnel, as the admin guard tells it.
                outside=any(name in headers for name in PASSED_ON_HEADERS),
                on_pi=from_the_pi_itself(request),
                method=request.method,
                path=request.url.path,
                query=request.url.query,
                status=status,
            )
        except Exception:
            # Never let the noting fail the call.
            pass

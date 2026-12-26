import json
import logging
import math
from collections import OrderedDict, deque
from collections.abc import Callable
from datetime import UTC, datetime
from time import monotonic
from uuid import uuid4

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

logger = logging.getLogger("app.http")
PUBLIC_PATHS = frozenset({"/event", "/stats", "/top"})


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "timestamp": datetime.now(UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        for name in ("request_id", "method", "path", "status", "duration_ms", "events_processed"):
            if hasattr(record, name):
                payload[name] = getattr(record, name)
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False, default=str)


def configure_logging(level: str) -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    logging.basicConfig(level=level.upper(), handlers=[handler], force=True)
    # Send Uvicorn lifecycle messages through the same JSON formatter.
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        log = logging.getLogger(name)
        log.handlers.clear()
        log.propagate = True


class SlidingWindowLimiter:
    def __init__(
        self,
        requests: int,
        window: float,
        *,
        max_clients: int = 10000,
        clock: Callable[[], float] = monotonic,
    ) -> None:
        self.requests = requests
        self.window = window
        self.max_clients = max_clients
        self.clock = clock
        self._clients: OrderedDict[str, deque[float]] = OrderedDict()

    def retry_after(self, client: str) -> int:
        if self.requests == 0:
            return 0
        now = self.clock()
        hits = self._clients.get(client)
        if hits is None:
            if len(self._clients) >= self.max_clients:
                oldest = next(iter(self._clients))
                if self._clients[oldest][-1] > now - self.window:
                    # Bound memory without evicting active clients and resetting their limits.
                    return math.ceil(self.window)
                del self._clients[oldest]
            hits = self._clients[client] = deque()
        self._clients.move_to_end(client)
        while hits and hits[0] <= now - self.window:
            hits.popleft()
        if len(hits) >= self.requests:
            return max(1, math.ceil(hits[0] + self.window - now))
        hits.append(now)
        return 0


class RateLimitMiddleware:
    def __init__(self, app: ASGIApp, requests: int, window: float) -> None:
        self.app = app
        self.limiter = SlidingWindowLimiter(requests, window)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope["path"] in PUBLIC_PATHS:
            client = scope.get("client")
            retry_after = self.limiter.retry_after(client[0] if client else "unknown")
            if retry_after:
                response = JSONResponse(
                    {"detail": "Rate limit exceeded"},
                    status_code=429,
                    headers={"Retry-After": str(retry_after)},
                )
                await response(scope, receive, send)
                return
        await self.app(scope, receive, send)


class RequestLogMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        request_id = str(uuid4())
        started = monotonic()
        status = 500

        async def send_with_id(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                message["headers"] = [
                    *message.get("headers", []),
                    (b"x-request-id", request_id.encode("ascii")),
                ]
            await send(message)

        try:
            await self.app(scope, receive, send_with_id)
        finally:
            logger.info(
                "http_request",
                extra={
                    "request_id": request_id,
                    "method": scope["method"],
                    "path": scope["path"],
                    "status": status,
                    "duration_ms": round((monotonic() - started) * 1000, 2),
                },
            )

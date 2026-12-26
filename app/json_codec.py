import json
from collections.abc import Callable, Coroutine
from decimal import Decimal
from typing import Any

import simplejson
from fastapi import Request, Response
from fastapi.routing import APIRoute


def reject_constant(value: str) -> None:
    raise json.JSONDecodeError(f"Invalid JSON number: {value}", "", 0)


class DecimalRequest(Request):
    async def json(self) -> Any:
        if not hasattr(self, "_json"):
            self._json = json.loads(
                await self.body(), parse_float=Decimal, parse_constant=reject_constant
            )
        return self._json


class DecimalRoute(APIRoute):
    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        original = super().get_route_handler()

        async def handle(request: Request) -> Response:
            return await original(DecimalRequest(request.scope, request.receive))

        return handle


class DecimalJSONResponse(Response):
    media_type = "application/json"

    def render(self, content: Any) -> bytes:
        return simplejson.dumps(
            content,
            use_decimal=True,
            allow_nan=False,
            default=str,
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode("utf-8")

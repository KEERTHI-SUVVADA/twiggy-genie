import os
import time
from contextlib import asynccontextmanager
from urllib.parse import urlsplit

import httpx
from jsonschema import Draft202012Validator
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

NAMES = {
    "search_restaurants",
    "get_menu",
    "view_cart",
    "add_to_cart",
    "preview_order",
    "place_order",
    "track_order",
    "cancel_order",
}


class TurnError(Exception):
    """Only safe, user-facing messages may be raised here."""


def transport():
    return None


@asynccontextmanager
async def connect(token, emit):
    url = os.getenv("GENIE_MCP_URL", "http://127.0.0.1:8000/mcp")
    target = urlsplit(url)
    if (
        target.path != "/mcp"
        or target.username
        or target.query
        or target.fragment
        or not (
            target.scheme == "https"
            or target.scheme == "http"
            and target.hostname in {"localhost", "127.0.0.1", "api", "::1"}
        )
    ):
        raise TurnError("Genie's MCP endpoint is misconfigured.")
    started = time.monotonic()
    async with (
        httpx.AsyncClient(
            headers={"Authorization": "Bearer " + token},
            timeout=12,
            trust_env=False,
            follow_redirects=False,
            transport=transport(),
        ) as http,
        streamable_http_client(url, http_client=http) as (read, write, _),
        ClientSession(read, write) as session,
    ):
        await session.initialize()
        initialized = time.monotonic()
        emit("_connected", {"ms": round((initialized - started) * 1000, 2)})
        tools = (await session.list_tools()).tools
        if len(tools) != 8 or {t.name for t in tools} != NAMES:
            raise TurnError("The commerce tools are unavailable.")
        emit(
            "mcp_ready",
            {
                "connect_ms": round((initialized - started) * 1000, 2),
                "discover_ms": round((time.monotonic() - initialized) * 1000, 2),
            },
        )
        yield Tools(session, {t.name: t for t in tools}, emit)


class Tools:
    def __init__(self, session, definitions, emit):
        self.session = session
        self.definitions = definitions
        self.emit = emit
        self.calls = 0
        self.profile_version = None
        self.reasons = []

    async def call(self, name, **args):
        tool = self.definitions[name]
        for attempt in range(2):
            self.calls += 1
            if self.calls > 10:
                raise TurnError("Tool limit reached. Please check your cart.")
            start = time.monotonic()

            def signal(event, *, code=None, counts=None, attempt=attempt, start=start):
                value = {"name": name, "attempt": attempt + 1}
                if event != "tool_started":
                    value["ms"] = round(1000 * (time.monotonic() - start), 3)
                if code:
                    value["code"] = code
                if counts:
                    value.update(counts)
                try:
                    self.emit(event, value)
                except Exception:  # noqa: BLE001
                    return

            signal("tool_started")
            try:
                result = await self.session.call_tool(name, args)
            except (httpx.TransportError, TimeoutError):
                signal("tool_error", code="NETWORK")
                if (
                    not attempt
                    and name == "add_to_cart"
                    and args.get("idempotency_key")
                ):
                    continue
                raise TurnError(
                    "Connection interrupted. Check your cart and orders before retrying."
                ) from None
            except BaseException:
                signal("tool_error", code="INTERRUPTED")
                raise
            meta = getattr(result, "meta", None) or {}
            if name == "view_cart":
                self.profile_version = meta.get("twiggy/profileVersion")
            if name == "search_restaurants":
                self.reasons = meta.get("twiggy/reasons", [])
            data = result.structuredContent
            if not isinstance(data, dict) or not Draft202012Validator(
                tool.outputSchema
            ).is_valid(data):
                signal("tool_error", code="INVALID_RESULT")
                raise TurnError("I couldn't verify the tool result.")
            if result.isError or "code" in data:
                code = data.get("code", "UNKNOWN")
                from backend.genie.activity import ERRORS

                signal("tool_error", code=code if code in ERRORS else "INTERNAL_ERROR")
                raise TurnError(
                    {
                        "LOCATION_MISMATCH": "Update your location in My profile.",
                        "INVALID_CONFIRMATION": "This preview is no longer valid. Ask for a fresh preview.",
                        "BUDGET_EXCEEDED": "That would exceed your budget. Would you like something cheaper?",
                        "ALLERGEN_CONFLICT": "That conflicts with an allergen restriction. Would you like another dish?",
                        "DIET_CONFLICT": "That dish conflicts with your diet. Would you like an alternative?",
                        "MIXED_RESTAURANTS": "Your cart is from another restaurant. Clear it before switching.",
                        "CART_CHANGED": "Your cart changed. Please review it again.",
                        "EMPTY_CART": "Your cart is empty. What would you like to eat?",
                        "CLOSED": "This restaurant is closed.",
                        "TOO_LATE": "Preparation has started. Cancellation is no longer available.",
                        "NOT_FOUND": "I couldn't find that item for your account.",
                    }.get(
                        code,
                        "I couldn't complete that request with the current restrictions.",
                    )
                )
            signal(
                "tool_completed",
                counts={
                    k: len(data[k])
                    for k in ("restaurants", "dishes", "lines")
                    if isinstance(data.get(k), list)
                },
            )
            return data

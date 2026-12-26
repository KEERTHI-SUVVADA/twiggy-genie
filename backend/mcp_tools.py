"""Typed adapter between the official MCP server and shared commerce services."""

import json
from uuid import UUID

from anyio import to_thread
from mcp import types
from mcp.server.lowlevel import Server
from pydantic import BaseModel, Field, TypeAdapter, ValidationError

from backend import commerce, lifecycle
from backend.catalogue import browse
from backend.commerce import Basket
from backend.contracts import (
    Cart,
    Edit,
    Filters,
    Menu,
    Order,
    Place,
    Placed,
    Preview,
    PreviewInput,
    Results,
)
from backend.db import engine
from backend.guardrails import Conflict
from backend.validation import Strict

server = Server("twiggy-genie")


class Empty(Strict):
    pass


class MenuInput(Filters):
    restaurant_id: str = Field(pattern=r"^R[0-9]{3}$")


class OrderInput(Strict):
    order_id: str = Field(
        pattern=r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
    )


class Failure(BaseModel):
    code: str
    message: str
    retryable: bool


# Name, description, input, output and the only authorized dispatcher for that tool.
TOOLS = {
    "search_restaurants": (
        "Find restaurants with an eligible dish matching every filter. Defaults to open in your city.",
        Filters,
        Results,
        lambda db, u, a: browse(db, u, a),
    ),
    "get_menu": (
        "Read eligible menu items and restaurant availability. Never infer safety from a dish name.",
        MenuInput,
        Menu,
        lambda db, u, a: browse(db, u, a, a.restaurant_id),
    ),
    "add_to_cart": (
        "Edit your single-restaurant cart. Supply dish_id to add one. Use a fresh idempotency_key per intended edit.",
        Edit,
        Cart,
        commerce.edit_cart,
    ),
    "view_cart": (
        "Read your current cart, effective limits, totals, ETA and version.",
        Empty,
        Cart,
        lambda db, u, a: Basket(db, u).view(),
    ),
    "preview_order": (
        "Validate and display this preview to the user. Replaces prior confirmation. No order is created.",
        PreviewInput,
        Preview,
        lambda db, u, a: Basket(db, u, a.expected_version).preview_order(a),
    ),
    "place_order": (
        "Only after explicit user approval. On SECOND_CONFIRMATION_REQUIRED show the new preview and wait for a separate approval before calling again.",
        Place,
        Placed | Preview,
        lambda db, u, a: Basket(db, u).place_order(a.confirmation_id),
    ),
    "track_order": (
        "Read your order, frozen line prices, ETA and status history.",
        OrderInput,
        Order,
        lambda db, u, a: lifecycle.track(db, u, UUID(a.order_id)),
    ),
    "cancel_order": (
        "Cancel your PLACED or ACCEPTED order. Repeating cancellation returns the cancelled order.",
        OrderInput,
        Order,
        lambda db, u, a: lifecycle.cancel(db, u, UUID(a.order_id)),
    ),
}

HELP = {
    "restaurant_id": "Original restaurant ID, e.g. R001.",
    "dish_id": "Catalogue dish ID, e.g. D0001. Required except when clearing.",
    "order_id": "Order UUID returned by place_order.",
    "confirmation_id": "Unexpired approval ID from the latest preview or second challenge.",
    "quantity": "Units to add or set, 1–99.",
    "operation": "add increments, set assigns, replace swaps the old dish, remove drops a line, clear empties the cart.",
    "replace_dish_id": "Old line ID, required only for replace.",
    "idempotency_key": "Reuse with exactly the same arguments on retries for 24 hours.",
    "expected_version": "Optional current cart version to prevent stale edits.",
    "limits": "Ordering constraints. Edits and previews can only tighten them until emptied.",
    "query": "Case-insensitive keyword in restaurant name, cuisine or dish name.",
    "diet": "Additional diet restriction intersected with the saved profile.",
    "exclude_allergens": "Reject dishes containing any listed code in addition to profile exclusions.",
    "contains_allergens": "Require all listed codes without weakening exclusions.",
    "max_total": "Inclusive budget in whole INR.",
    "max_eta_minutes": "Inclusive preparation plus travel time in minutes.",
    "min_rating": "Minimum restaurant rating out of five.",
    "min_price": "Minimum unit price in INR.",
    "max_price": "Maximum unit price in INR.",
    "veg": "Restrict to vegetarian dishes.",
    "jain_friendly": "Require vegetarian and Jain-friendly.",
    "lat": "Search latitude, supply with lng.",
    "lng": "Search longitude, supply with lat.",
    "city": "Search city, defaults to profile city.",
    "is_open": "True for open, false for closed, null for either.",
    "cuisine": "Exact cuisine ignoring case.",
    "sort": "Sort by this field with ID as tie-breaker.",
    "limit": "Maximum results returned.",
    "offset": "Number of matching results to skip.",
    "total": "Matching count for searches or whole INR for carts and orders.",
    "requires_second_confirmation": "If true the first approval issues another challenge.",
    "status": "Checkout stage or order lifecycle state.",
    "retryable": "Refresh current state before retrying when true.",
}


def schema(model):
    doc = TypeAdapter(model).json_schema()
    doc["type"] = "object"
    for obj in [doc, *doc.get("$defs", {}).values()]:
        for key, field in obj.get("properties", {}).items():
            field["description"] = HELP.get(
                key, key.replace("_", " ").capitalize() + "."
            )
    return doc


definitions = [
    types.Tool(
        name=name,
        description=desc,
        inputSchema=schema(args),
        outputSchema=schema(output | Failure),
    )
    for name, (desc, args, output, _) in TOOLS.items()
]


@server.list_tools()
async def list_tools():
    return definitions


def execute(uid, handler, data):
    with engine.begin() as db:
        meta = {}
        if type(data) is Filters:
            reasons = set()
            response = browse(db, uid, data, reasons=reasons)
            if not response.total:
                meta["twiggy/reasons"] = sorted(reasons) or [
                    "no matching dish at an open restaurant"
                ]
        else:
            response = handler(db, uid, data)
        if isinstance(response, Cart):
            from sqlalchemy import select

            from backend.schema import profiles

            meta["twiggy/profileVersion"] = db.scalar(
                select(profiles.c.version).where(profiles.c.user_id == uid)
            )
        return response.model_dump(mode="json"), meta


def result(payload, error=False):
    return types.CallToolResult(
        isError=error,
        structuredContent=payload,
        content=[
            types.TextContent(type="text", text=json.dumps(payload, ensure_ascii=False))
        ],
    )


def failure(code, message):
    return result(
        Failure(
            code=code, message=message, retryable=code == "CART_CHANGED"
        ).model_dump(),
        True,
    )


@server.call_tool(validate_input=False)
async def call_tool(name, arguments):
    # Validate with Pydantic to avoid echoing rejected values in SDK diagnostics.
    if name not in TOOLS:
        return failure("UNKNOWN_TOOL", "Unknown tool.")
    _, model, _, handler = TOOLS[name]
    try:
        data = model.model_validate(arguments, strict=True)
    except ValidationError as exc:
        key = next(iter(exc.errors(include_input=False)[0]["loc"]), None)
        label = key if key in model.model_fields else "arguments"
        return failure("INVALID_INPUT", f"Invalid {label}. Check the tool schema.")
    try:
        uid = server.request_context.request.state.twiggy_uid
        payload, meta = await to_thread.run_sync(execute, uid, handler, data)
        reply = result(payload)
        if meta:
            reply.meta = meta
        return reply
    except Conflict as exc:
        return failure(exc.code, exc.message)
    except Exception:  # noqa: BLE001 - SDK otherwise serializes the raw exception
        return failure(
            "INTERNAL_ERROR",
            "Request could not be completed. Check current state before retrying.",
        )

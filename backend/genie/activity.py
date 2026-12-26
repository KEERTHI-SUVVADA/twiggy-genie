"""A bounded, one-way projection of actual turn events. No raw input strings."""

import time
from datetime import UTC, datetime
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

from backend.contracts import Limits
from backend.genie.client import NAMES
from backend.genie.evidence import evidence, explain

KEEP = 8
LIMIT = 48
ERRORS = {
    "NETWORK": "Connection interrupted. Verify cart state before retrying.",
    "INVALID_RESULT": "Result could not be validated.",
    "INTERRUPTED": "Execution interrupted.",
    "ALLERGEN_CONFLICT": "A listed allergen conflicts with an exclusion.",
    "DIET_CONFLICT": "Diet restriction blocked the dish.",
    "BUDGET_EXCEEDED": "Cart would exceed the budget.",
    "INVALID_QUANTITY": "Quantity is outside the allowed range.",
    "CART_CHANGED": "Cart changed since the previous review.",
    "INVALID_CONFIRMATION": "Invalid or expired approval. Review again.",
    "EMPTY_CART": "An empty cart cannot be checked out.",
    "EXPIRED": "Approval expired. Request another preview.",
    "NO_APPROVAL": "No active approval for this turn.",
    "CITY_MISMATCH": "Restaurant outside the delivery city.",
    "CLOSED": "Restaurant closed.",
    "MIXED_RESTAURANTS": "The cart can contain only one restaurant.",
    "LOCATION_MISMATCH": "Delivery location requires review.",
    "ETA_EXCEEDED": "Delivery time exceeds the limit.",
    "SPICE_CONFLICT": "Spice level outside the selected range.",
    "TOO_LATE": "Cancellation window closed.",
    "NOT_FOUND": "Requested item unavailable.",
    "INTERNAL_ERROR": "Tool could not complete the request.",
}
INPUTS = {
    "search_restaurants": "Filtered catalogue search",
    "get_menu": "One restaurant menu",
    "view_cart": "Current cart",
    "add_to_cart": "Versioned cart edit",
    "preview_order": "Current cart and limits",
    "place_order": "Submitted approval",
    "cancel_order": "Selected order",
    "track_order": "Selected order",
}
INTENTS = {
    "plan",
    "revise",
    "revised",
    "accept_plan",
    "which_plan",
    "compare",
    "alternatives",
    "approve",
    "decline",
    "ambiguous",
    "cart",
    "track",
    "cancel",
    "clear",
    "usual",
    "order",
    "pick",
    "search",
    "preview",
    "replace",
    "remove",
    "set",
    "milder",
    "clarify",
    "clarify_cart",
    "ask_item",
}


class Activity(BaseModel):
    model_config = ConfigDict(extra="forbid", str_max_length=170, allow_inf_nan=False)
    id: str
    conversation: str
    turn: str
    sequence: int
    timestamp: str
    kind: Literal[
        "workflow",
        "connection",
        "tool",
        "validation",
        "authorization",
        "optimization",
        "model",
        "order",
    ]
    operation: str
    status: Literal[
        "pending", "running", "completed", "failed", "retrying", "blocked", "awaiting"
    ]
    summary: str
    ms: float | None = Field(None, ge=0)
    attempt: int | None = None
    call: str | None = None
    error: str | None = None
    input: str | None = None
    counts: dict[str, int] | None = None


class ActivityLog:
    def __init__(self, tid, state, publish):
        self.tid = str(tid)
        self.turn = uuid4().hex
        self.state = state
        self.publish = publish
        self.sequence = 0
        self.cart = None
        self.call = None
        self.criteria = {}
        self.alternative = False
        self.last_cart = None
        self.cpu_ms = 0.0

    def record(self, kind, op, status, summary, **values):
        if self.sequence >= LIMIT:
            return
        seq = self.sequence + 1
        row = Activity(
            id=f"{self.turn}:{seq}",
            conversation=self.tid,
            turn=self.turn,
            sequence=seq,
            timestamp=datetime.now(UTC).isoformat(timespec="milliseconds"),
            kind=kind,
            operation=op,
            status=status,
            summary=summary,
            **values,
        )
        self.publish("activity", row.model_dump(exclude_none=True))
        self.sequence = seq

    def observe(self, name, data):
        start = time.perf_counter()
        try:
            self.project(name, data)
        except Exception:  # noqa: BLE001
            # Diagnostics must never decide whether a commerce operation runs.
            return
        finally:
            self.cpu_ms += (time.perf_counter() - start) * 1000

    def project(self, name, d):
        if name == "_received":
            self.record(
                "workflow",
                "Request",
                "completed",
                "Authenticated conversation turn accepted.",
            )
        elif name == "_connected":
            self.record(
                "connection",
                "Initialize MCP",
                "completed",
                "Session initialized.",
                ms=d["ms"],
            )
        elif name == "mcp_ready":
            self.record(
                "connection",
                "Discover tools",
                "completed",
                "Required tool set verified.",
                ms=d["discover_ms"],
                counts={"tools": len(NAMES)},
            )
        elif name == "_intent" and d in INTENTS:
            self.record(
                "workflow",
                "Interpret request",
                "completed",
                d.replace("_", " ").capitalize(),
            )
        elif name == "_criteria":
            self.criteria = d
        elif name == "usage" and d.get("attempts"):
            self.record(
                "model",
                "Gemini",
                "failed" if d.get("failed") else "completed",
                "Language interpretation attempt.",
                ms=d["latency_ms"],
                counts={"attempts": d["attempts"]},
            )
        elif name == "tool_started" and d["name"] in NAMES:
            op = d["name"]
            self.active_tool = (op, d["attempt"])
            self.call = f"{self.turn}-{self.sequence + 1}"
            self.record(
                "tool",
                op,
                "retrying" if d["attempt"] > 1 else "running",
                "Calling MCP.",
                attempt=d["attempt"],
                call=self.call,
                input=INPUTS[op],
            )
        elif (
            name in ("tool_completed", "tool_error")
            and d["name"] in NAMES
            and self.call
            and self.active_tool == (d["name"], d["attempt"])
        ):
            op = d["name"]
            failed = name == "tool_error"
            code = d.get("code")
            error = (code if code in ERRORS else "INTERNAL_ERROR") if failed else None
            counts = {
                k: d[k]
                for k in ("restaurants", "dishes", "lines")
                if type(d.get(k)) is int
            }
            self.record(
                "tool",
                op,
                "failed" if failed else "completed",
                ERRORS[error] if error else "Verified MCP response.",
                ms=d.get("ms"),
                call=self.call,
                attempt=d.get("attempt"),
                error=error,
                counts=counts or None,
            )
            self.call = None
            if error and error not in {
                "NETWORK",
                "INVALID_RESULT",
                "INTERNAL_ERROR",
                "INTERRUPTED",
            }:
                self.record(
                    "validation",
                    "Commerce check",
                    "blocked",
                    ERRORS[error],
                    error=error,
                )
            elif not failed and op == "add_to_cart":
                self.record(
                    "workflow", "Cart mutation", "completed", "Cart edit acknowledged."
                )
        elif name == "_blocked" and d in ERRORS:
            self.record("authorization", "Approval", "blocked", ERRORS[d], error=d)
        elif name == "_declined":
            self.record("authorization", "Approval", "blocked", "Checkout declined.")
        elif name == "_interrupted":
            self.record(
                "workflow",
                "Turn interrupted",
                "failed",
                "Check the current cart and orders.",
            )
        elif name == "optimization":
            counts = {
                k: d[k]
                for k in ("restaurants", "candidates", "states", "plans")
                if type(d.get(k)) is int
            }
            self.record(
                "optimization",
                "Meal search",
                "completed",
                "Search limit reached. Only checked combinations ranked."
                if d["truncated"]
                else "Bounded search of shortlisted menus.",
                ms=d["ms"],
                counts=counts,
            )
        elif name == "alternative":
            self.alternative = True
            self.record(
                "workflow", "Alternative", "awaiting", "Review the proposed change."
            )
            if d.get("proposal"):
                p = d["proposal"]
                self.publish(
                    "explanation",
                    {
                        "for": "proposal",
                        "items": explain("plans", [p], self.cart, self.state, {}, True),
                    },
                )
        elif name == "choices" and d and not self.cart:
            # A clarification can redisplay the previous options without a fresh menu lookup.
            for message in reversed(self.state.get("messages", [])[-KEEP:]):
                previous = {event["name"]: event["data"] for event in message["events"]}
                facts = previous.get("explanation", {})
                if previous.get("choices") == d and facts.get("for") == "choices":
                    self.publish(
                        "explanation",
                        {
                            "for": "choices",
                            "items": [
                                {
                                    **f,
                                    "reason": "Previous selection snapshot. Availability and limits have not been rechecked.",
                                }
                                for f in facts["items"]
                            ],
                        },
                    )
                    break
        elif name in ("plans", "choices", "comparison") and d and self.cart:
            facts = explain(
                name, d, self.cart, self.state, self.criteria, self.alternative
            )
            self.publish("explanation", {"for": name, "items": facts})
            counts = {"options": len(facts)}
            if name == "plans":
                counts.update(
                    components=len(d[0]["fulfilled"]),
                    diners=sum(g["count"] for g in d[0]["allocations"]),
                )
            self.record(
                "validation",
                "Recommendation checks",
                "completed",
                "Eligibility reviewed. Checkout remains separate.",
                counts=counts,
            )
            self.record(
                "workflow",
                "Comparison" if name == "comparison" else "Recommendations",
                "completed",
                "Prepared display cards.",
            )
        elif name == "cart":
            self.cart = d
            if d["lines"] and self.last_cart != d["version"]:
                self.last_cart = d["version"]
                self.publish(
                    "cart_checks",
                    evidence(
                        d["lines"],
                        d["restaurant"],
                        Limits(**d["limits"]),
                        d["total"],
                        d["eta_minutes"],
                        violations=d["violations"],
                    ),
                )
                self.record(
                    "validation",
                    "Cart checks",
                    "blocked" if d["violations"] else "completed",
                    "Cart restrictions failed."
                    if d["violations"]
                    else "Cart validated against current restrictions.",
                    counts={"lines": len(d["lines"])},
                )
        elif name == "preview":
            cart = d["cart"]
            checks = evidence(
                cart["lines"],
                cart["restaurant"],
                Limits(**cart["limits"]),
                cart["total"],
                cart["eta_minutes"],
                stage=2 if d["status"] == "SECOND_CONFIRMATION_REQUIRED" else 1,
            )
            self.publish("checkout_checks", checks)
            self.record(
                "validation",
                "Checkout preview",
                "completed",
                "Validated cart snapshot. No order placed.",
            )
        elif name == "confirmation_required":
            self.record(
                "authorization",
                "Second approval" if d["stage"] == 2 else "Explicit approval",
                "awaiting",
                "First approval accepted. Confirm separately again."
                if d["stage"] == 2
                else "Review and confirm before placement.",
            )
        elif name == "order_placed":
            self.record(
                "authorization",
                "Final checkout",
                "completed",
                "Two approvals verified."
                if d["total"] > 2000
                else "Approval verified.",
            )
            self.record("order", "Order placed", "completed", "Placement acknowledged.")
        elif name == "order_status" and d["status"] in {
            "PLACED",
            "CANCELLED",
            "ACCEPTED",
            "PREPARING",
            "OUT_FOR_DELIVERY",
            "DELIVERED",
        }:
            self.record(
                "order",
                "Tracking",
                "completed",
                d["status"].replace("_", " ").capitalize(),
            )
        elif name == "_finish":
            self.record(
                "workflow",
                "Response",
                "completed",
                "Reply generated and streamed.",
                ms=d,
            )


def prune(messages):
    if len(messages) > KEEP:
        for msg in messages[:-KEEP]:
            msg["events"] = [
                e
                for e in msg["events"]
                if e["name"]
                not in {"activity", "cart_checks", "explanation", "checkout_checks"}
            ]

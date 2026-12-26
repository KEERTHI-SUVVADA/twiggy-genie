"""Display-only facts. Never consumed by the agent or by authorization code."""

from types import SimpleNamespace
from typing import Literal

from pydantic import BaseModel, ConfigDict

from backend.contracts import Limits
from backend.genie.food import CUISINES
from backend.guardrails import tighten, violation


class Check(BaseModel):
    model_config = ConfigDict(extra="forbid", str_max_length=160)
    constraint: str
    explanation: str
    status: Literal[
        "satisfied",
        "not satisfied",
        "unknown",
        "not applicable",
        "requires clarification",
        "awaiting",
    ]
    actual: str | int | None = None
    requested: str | int | None = None
    source: str
    limitation: str | None = None


def evidence(
    lines,
    store,
    rules,
    total,
    eta,
    *,
    cart=None,
    plan=None,
    cuisine=None,
    stage=0,
    violations=(),
):
    rows = []

    def check(
        key,
        text,
        passed,
        actual=None,
        requested=None,
        source="MCP catalogue",
        limitation=None,
    ):
        status = (
            passed
            if isinstance(passed, str)
            else "satisfied"
            if passed
            else "not satisfied"
        )
        rows.append(
            Check(
                constraint=key,
                explanation=text,
                status=status,
                actual=actual,
                requested=requested,
                source=source,
                limitation=limitation,
            ).model_dump(exclude_none=True)
        )

    dishes = [SimpleNamespace(**l["dish"]) for l in lines]
    if not dishes:
        return []
    if any(
        d.veg_type not in {"egg", "veg", "nonveg"} or type(d.spice_level) is not int
        for d in dishes
    ):
        raise ValueError("Unexpected catalogue attribute")
    known = all(isinstance(getattr(d, "allergens", None), list) for d in dishes)
    for d in dishes:
        if not isinstance(getattr(d, "allergens", None), list):
            d.allergens = []

    def matches(**fields):
        return all(violation(d, Limits(**fields)) is None for d in dishes)

    na = "not applicable"
    diet = rules.diet
    check(
        "diet",
        "Diet compatibility",
        matches(diet=diet) if diet else na,
        ", ".join(sorted({d.veg_type for d in dishes})),
        diet,
    )
    excluded = rules.exclude_allergens
    ok = matches(exclude_allergens=excluded) if known else "unknown"
    check(
        "allergens",
        "Listed exclusions",
        ok if excluded else na,
        "No listed conflict"
        if known and ok and excluded
        else "Listed conflict"
        if known and not ok
        else None,
        f"{len(excluded)} exclusions" if excluded else None,
        limitation="Only supplied labels are checked. Ingredients and cross-contact are unverified.",
    )
    check(
        "preparation", "Kitchen cross-contact", "unknown", source="No preparation data"
    )
    cap = rules.max_total
    check(
        "budget",
        f"₹{total} including cart" + (f" · limit ₹{cap}" if cap is not None else ""),
        total <= cap if cap is not None else na,
        total,
        cap,
        "Integer cart totals",
    )
    check(
        "availability",
        "Restaurant open" if store["is_open"] else "Restaurant closed",
        store["is_open"],
    )
    allowed = (*CUISINES, "desserts")
    category = store["cuisine"].lower()
    requested = cuisine.lower() if cuisine else None
    check(
        "cuisine",
        category.title() + " cuisine" if category in allowed else "Cuisine unverified",
        "unknown"
        if category not in allowed
        else category == requested
        if requested
        else na,
        category if category in allowed else None,
        requested if requested in allowed else None,
    )
    low, high = rules.min_spice, rules.max_spice
    check(
        "spice",
        "Spice range",
        matches(min_spice=low, max_spice=high) if (low, high) != (0, 5) else na,
        ", ".join(map(str, sorted({d.spice_level for d in dishes}))),
        f"{low}–{high}",
    )
    deadline = rules.max_eta_minutes
    check(
        "eta",
        f"Estimated delivery in {eta} min",
        eta <= deadline if deadline is not None else na,
        eta,
        deadline,
        "Prep plus travel",
        "An estimate, not a guaranteed arrival.",
    )
    prior = {l["dish"]["id"]: l["quantity"] for l in cart["lines"]} if cart else {}
    check(
        "quantity",
        "Per-dish quantity limit",
        all(1 <= l["quantity"] + prior.get(l["dish"]["id"], 0) <= 99 for l in lines),
        sum(l["quantity"] for l in lines),
        "1–99 per dish",
        "MCP cart and proposed units",
    )
    same = all(d.restaurant_id == store["id"] for d in dishes) and (
        not cart or not cart["restaurant"] or cart["restaurant"]["id"] == store["id"]
    )
    check("restaurant", "Single restaurant", same, source="MCP cart and menu")
    check(
        "location",
        "Delivery city and profile coordinates",
        "CITY_MISMATCH" not in violations,
        source="Authenticated commerce profile",
    )
    check(
        "ownership", "Authenticated user's cart", True, source="Owner-scoped MCP view"
    )
    if plan:
        check(
            "components",
            "Requested components covered",
            set(plan["components"]) <= set(plan["fulfilled"]),
            len(plan["fulfilled"]),
            len(plan["components"]),
            "Plan assignment",
        )
        allocated = sum(g["count"] for g in plan["allocations"])
        check(
            "diners",
            f"{allocated} diner{'s' if allocated != 1 else ''} allocated",
            allocated == plan["people"],
            allocated,
            plan["people"],
            "Plan assignment",
            "Allocation counts do not establish portion adequacy.",
        )
        for i, g in enumerate(plan["allocations"]):
            selected = [d for d in dishes if d.id in g["ids"]]
            tag = g["tag"]
            valid = len(selected) == len(g["ids"]) and all(
                not violation(d, Limits(diet=g["diet"])) for d in selected
            )
            if tag in {"spicy", "mild"}:
                main = next(d for d in selected if d.id == g["ids"][0])
                valid &= (
                    main.spice_level >= 4 if tag == "spicy" else main.spice_level <= 2
                )
            if g["diet"] == "nonveg":
                valid &= all(d.veg_type == "nonveg" for d in selected)
            if plan.get("per_person") is not None:
                valid &= g["unit_cost"] <= plan["per_person"]
            check(
                "allocation",
                f"Group {i + 1} · {g['count']} diner{'s' if g['count'] != 1 else ''} · ₹{g['cost']}",
                valid,
                g["unit_cost"],
                plan.get("per_person"),
                "Assignment and menu",
            )
    check(
        "confirmation",
        "Approval required before placement"
        if stage != 2
        else "First approval accepted",
        True if stage == 2 else "awaiting",
        source="Checkout stage",
    )
    check(
        "second",
        "Separate second approval above ₹2,000",
        "awaiting" if total > 2000 else na,
        source="Checkout threshold",
    )
    return rows


def explain(kind, items, cart, state, criteria, alternative):
    results = []
    spec = state.get("spec", {})
    limits = tighten(Limits(**cart["limits"]), Limits(**state.get("limits", {})))
    for idx, item in enumerate(items[:3]):
        plan = (
            item
            if kind == "plans"
            else state["plans"][idx]
            if kind == "comparison" and item["plan"]
            else None
        )
        store = item["restaurant"]
        if plan:
            lines = plan["lines"]
            rules = Limits(**plan["checks"])
            rules.max_total = plan["budget"]
            price, eta = plan["total"], plan["eta"]
            cuisine = spec.get("cuisine")
            if plan["reason"] not in {
                "Balances price, ETA and dish ratings",
                "Lowest total among checked combinations",
                "Shortest ETA among checked combinations",
            }:
                raise ValueError("Unknown objective")
            reason = plan["reason"] + ". Only checked combinations are ranked."
            if alternative:
                reason = (
                    "Revised components only. The original request was incomplete. "
                    + reason
                )
        else:
            dish = item.get("match") or item["dish"]
            count = criteria.get("quantity", state.get("selection_count", 1))
            lines = [{"dish": dish, "quantity": count}]
            rules = limits
            price = cart["total"] + dish["price"] * count
            eta = max(dish["eta_minutes"], cart["eta_minutes"] or 0)
            cuisine = criteria.get("cuisine")
            rank = criteria.get("sort")
            reason = {
                "price": "Menu sorted by unit price, then dish ID.",
                "eta": "Menu sorted by estimated time, then dish ID.",
                "rating": "Menu sorted by dish rating, then dish ID.",
                "distance": "Menu uses price within this restaurant.",
                "name": "Menu sorted by name, then dish ID.",
            }.get(rank, "Eligible menu match under the applied filters.")
            store_rank = criteria.get("store_sort")
            if store_rank in {"rating", "price", "name", "distance", "eta"}:
                reason = (
                    f"First matching restaurant by {store_rank}, then restaurant ID. "
                    + reason
                )
            if alternative:
                reason = "Alternatives use the closest available category, then eligible price. Review the proposed change before selecting."
        if plan and plan.get("personalized"):
            reason = "Genie Memory preferences ranked eligible plans before the balanced default."
        elif criteria.get("memory") and not alternative:
            reason = (
                "Genie Memory reordered the "
                + " and ".join(criteria["memory"])
                + " using saved preferences before the default sort."
            )
        if criteria.get("varied"):
            reason = "Eligible restaurants at different prices for comparison."
        if criteria.get("exact") and not alternative:
            reason = "Exact dish names take priority. " + reason
        if kind == "comparison":
            reason = "Compared in display order. Differences use the first option as reference."
        checks = evidence(
            lines, store, rules, price, eta, cart=cart, plan=plan, cuisine=cuisine
        )
        results.append({"checks": checks, "reason": reason, "total": price, "eta": eta})
    for i, current in enumerate(results):
        if len(results) > 1:
            j = 0 if i else 1
            ref = results[j]
            current["tradeoff"] = (
                f"Compared with #{j + 1} · {current['total'] - ref['total']:+} INR · {current['eta'] - ref['eta']:+} min"
            )
    return results

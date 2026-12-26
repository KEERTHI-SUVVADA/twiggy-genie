"""Read-only proposals, explicit selection and versioned MCP edits."""

import re
from copy import deepcopy
from hashlib import sha256
from itertools import combinations

from backend.contracts import Limits
from backend.genie import food, provider
from backend.genie.client import TurnError
from backend.genie.intent import merge
from backend.guardrails import minimum


def route(t, m):
    if m.get("plans") and re.fullmatch(
        r"(?:add (?:this |the |group )?(?:group )?meal(?: to cart)?|add plan [123]|(?:i['’]ll take|choose|select|add) (?:the )?(?:first|second|third|cheapest|fastest)(?: plan| one)?|yes)",
        t,
    ):
        return "accept_plan" if t != "yes" else "which_plan"
    if re.fullmatch(r"add plan \d+|add (?:this |group )?meal(?: to cart)?", t):
        raise TurnError("Please request a fresh plan before adding it.")
    if m.get("spec") and re.fullmatch(
        r"remove (?:the )?(?:dessert|side|beverage)|replace (?:the )?beverage|replace beverage with side|add another serving|make it for .+|keep it (?:under|within) .+|choose something less spicy|edit plan",
        t,
    ):
        return "revise"
    if t == "show revised plan" and m.get("revision"):
        return "revised"
    if re.search(
        r"^compare\b|^which (?:one|option|dish|restaurant)|^is the (?:first|second|third) .*worth",
        t,
    ):
        return "compare"
    if re.search(
        r"^(?:show|find|suggest|give me)?\s*(?:cheaper |other |safe )?alternatives?\b",
        t,
    ):
        return "alternatives"
    if (
        re.search(
            r"\b(?:meal|meals|group|diners?|people|main course|breakfast|per person)\b",
            t,
        )
        or re.search(r"\b(?:lunch|dinner)\b", t)
        and re.search(r"\b(plan|suggest|complete|for|including|give|order)\b", t)
    ):
        return "plan"
    return None


def snapshot(turn, cart):
    return [cart["version"], turn.tools.profile_version, cart["limits"]]


async def plans(turn, t, cart, action):
    m = turn.m
    old = m.get("spec")
    revision = m.pop("revision", None)
    lead = ""
    m.pop("plans", None)
    m.update(choices=[], options=[], recommended=None)
    if action == "revised":
        spec = revision
    elif action == "revise":
        if t == "edit plan":
            return {
                "reply": "What should change? Try “make it for three people”, “remove dessert” or “keep it under ₹500”."
            }
        spec = food.adjust(deepcopy(old), t)
    else:
        m.pop("spec", None)
        try:
            spec = food.parse(t, m.get("limits", {}))
        except food.NeedPartySize:
            m["party_request"] = t
            raise
        if provider.configured() and not turn.meaning:
            # Gemini can suggest ranking and a conversational emphasis, never items or amounts.
            try:
                _, args = await provider.choose(t, None, turn.emit)
                if not isinstance(args, dict):
                    raise TurnError("Unrecognized meal preference.")
                if (
                    args.get("goal") in ("speed", "cost", "balanced")
                    and spec["goal"] == "balanced"
                ):
                    spec["goal"] = args["goal"]
                if args.get("lead") in provider.LEADS and (
                    spec["people"] > 1 or "group" not in args["lead"]
                ):
                    lead = args["lead"] + " "
            except TurnError:
                turn.emit(
                    "model_fallback", {"reason": "Using explicit meal constraints."}
                )
    m["spec"] = spec
    # Retain additional diet and allergy exclusions if the diner asks for alternatives.
    safety = spec["limits"]
    m["limits"] = merge(
        m.get("limits", {}),
        Limits(diet=safety["diet"], exclude_allergens=safety["exclude_allergens"]),
    )
    rules = merge(cart["limits"], Limits(**spec["limits"]))
    if rules["diet"] in ("jain", "veg", "eggetarian") and (
        spec["meat"] or any(g["diet"] == "nonveg" for g in spec["groups"])
    ):
        return {
            "reply": "Nonvegetarian dishes conflict with this account or meal diet. Would the group accept a vegetarian meal?"
        }
    if cart["restaurant"]:
        stores = [cart["restaurant"]]
        reasons = ["the existing cart requires " + stores[0]["name"]]
    else:
        shortlist = rules
        for g in spec["groups"]:
            shortlist = merge(shortlist, Limits(diet=g["diet"]))
        results = await turn.tools.call(
            "search_restaurants",
            **shortlist,
            restaurant_name=spec["store"],
            cuisine=spec["cuisine"],
            sort="eta" if spec["goal"] == "speed" else "price",
            limit=8,
        )
        stores = [x["restaurant"] for x in results["restaurants"]]
        reasons = turn.tools.reasons
    menus = [
        await turn.tools.call("get_menu", restaurant_id=r["id"], **rules)
        for r in stores
    ]
    options, stats, why = food.optimize(spec, cart, menus, turn.preferences)
    stats.update(restaurants=len(menus), plans=len(options))
    if not options:
        missing = [p for p in spec["parts"] if "missing eligible " + p in why]
        reason = ", ".join(
            why or reasons or ["incompatible group or component requirements"]
        )
        if "beverage" in spec["parts"]:
            reason = "no identified beverage in this catalogue"
        change = (
            "remove " + next((p for p in missing if p != "main"), "")
            if any(p != "main" for p in missing)
            else "change the budget, components or restaurant"
        )
        # Find the largest feasible subset, preserving every diner and the main.
        proposed = None
        if not stats["truncated"] and menus:
            for size in range(len(spec["parts"]) - 2, -1, -1):
                for extras in combinations(spec["parts"][1:], size):
                    subset = {**spec, "parts": ["main", *extras]}
                    smaller, extra, _ = food.optimize(subset, cart, menus)
                    stats["states"] += extra["states"]
                    stats["ms"] = round(stats["ms"] + extra["ms"], 3)
                    stats["truncated"] |= extra["truncated"]
                    if smaller:
                        proposed = smaller[0]
                        missing = [p for p in spec["parts"] if p not in subset["parts"]]
                        change = "remove " + " and ".join(missing)
                        m["revision"] = subset
                        m["phase"] = "AWAITING_SELECTION"
                        break
                if proposed:
                    break
        turn.emit("optimization", stats)
        turn.emit(
            "alternative",
            {
                "request": t,
                "reason": reason,
                "change": change,
                "missing": missing,
                "proposal": proposed,
            },
        )
        return {
            "reply": f"No complete single-restaurant plan for all {spec['people']} diners in the menus checked ({reason}). Would you like to {change}? No limits were relaxed."
        }
    m.update(
        plans=options, offer_stamp=snapshot(turn, cart), phase="AWAITING_SELECTION"
    )
    turn.emit("optimization", stats)
    turn.emit("plans", options)
    intro = {
        "cost": "I prioritized cost.",
        "speed": "I prioritized delivery time.",
        "balanced": "I weighed ratings, price and delivery time.",
    }[spec["goal"]]
    noun = "plan" if len(options) == 1 else "plans"
    return {
        "reply": f"{lead}{intro} I found {len(options)} {noun} across {len(menus)} checked menus. Choose one to review checkout."
    }


async def accept(turn, t, cart):
    m = turn.m
    options = m.pop("plans")
    if snapshot(turn, cart) != m["offer_stamp"]:
        raise TurnError("Your cart or profile changed. Please request a new plan.")
    idx = next(
        (i for i, word in enumerate(("first", "second", "third")) if word in t),
        int(t[-1]) - 1 if t[-1].isdigit() else 0,
    )
    if idx >= len(options):
        raise TurnError("That plan was not displayed. Please request a new plan.")
    plan = options[idx]
    if "cheapest" in t:
        plan = min(options, key=lambda p: p["total"])
    if "fastest" in t:
        plan = min(options, key=lambda p: p["eta"])
    spec = m.pop("spec")
    menu = await turn.tools.call(
        "get_menu", restaurant_id=plan["restaurant"]["id"], **plan["checks"]
    )
    if menu["restaurant"] != plan["restaurant"] or any(
        l["dish"] not in menu["dishes"] for l in plan["lines"]
    ):
        raise TurnError("This menu changed. Please request a new meal plan.")
    m.update(
        limits=spec["limits"], phase="CART_READY", choices=[], options=[], focus=None
    )
    applied = 0
    try:
        for i, line in enumerate(plan["lines"]):
            key = sha256(f"{turn.key}:{i}".encode()).hexdigest()
            cart = await turn.tools.call(
                "add_to_cart",
                dish_id=line["dish"]["id"],
                quantity=line["quantity"],
                expected_version=cart["version"],
                limits=spec["limits"],
                idempotency_key=key,
            )
            applied += 1
            turn.emit("cart", cart)
        if cart["total"] != plan["total"] or cart["eta_minutes"] != plan["eta"]:
            raise TurnError("Plan changed.")
    except TurnError:
        if turn.tools.calls < 10:
            try:
                turn.emit("cart", await turn.tools.call("view_cart"))
            except TurnError:
                pass
        return {
            "reply": f"Stopped after {applied} confirmed line edits. Your cart may contain part of this plan. Review it before retrying. No order was placed."
        }
    return {"cart": cart}


async def compare(turn, t, cart):
    m = turn.m
    items = m.get("options", [])
    if m.get("plans"):
        items = [
            {"restaurant": p["restaurant"], "match": p["lines"][0]["dish"], "plan": p}
            for p in m["plans"]
        ]
    named = re.fullmatch(r"compare (.+?) (?:and|vs|versus|with) (.+?)\??", t)
    if named and not m.get("plans") and not re.search(r"\b(first|second|third)\b", t):
        items = []
        rules = merge(cart["limits"], Limits(**m.get("limits", {})))
        for dish in named.groups():
            key = (
                "restaurant_name"
                if named[1].startswith("restaurants ")
                else "dish_name"
            )
            found = await turn.tools.call(
                "search_restaurants",
                **{key: dish.removeprefix("restaurants ")},
                sort="price",
                **rules,
            )
            valid = [
                x
                for x in found["restaurants"]
                if not cart["restaurant"]
                or x["restaurant"]["id"] == cart["restaurant"]["id"]
            ]
            if not valid:
                raise TurnError(
                    "I couldn't verify both dishes under your current restrictions. Which other dish should I compare?"
                )
            items.append(valid[0])
        if items[0] == items[1]:
            raise TurnError(
                "Both names match the same dish. Which two distinct options do you mean?"
            )
        m.update(offer_stamp=snapshot(turn, cart), selection_count=1)
    if "restaurants" in t and len({x["restaurant"]["id"] for x in items}) < 2:
        raise TurnError(
            "I need options from two different restaurants. Which restaurants would you like?"
        )
    if len(items) < 2:
        raise TurnError(
            "Which dishes should I compare? Search for two or more options first."
        )
    if m.get("offer_stamp") != snapshot(turn, cart):
        raise TurnError("Your cart or profile changed. Refresh the choices first.")
    if "third" in t and len(items) < 3:
        raise TurnError("I only have two choices. Which ones should I compare?")
    if "first two" in t:
        items = items[:2]
    menus = {}
    rows = []
    for item in items:
        r, d = item["restaurant"], item["match"]
        if r["id"] not in menus:
            menus[r["id"]] = await turn.tools.call(
                "get_menu", restaurant_id=r["id"], **cart["limits"]
            )
        menu = menus[r["id"]]
        p = item.get("plan")
        if (
            r != menu["restaurant"]
            or not r["is_open"]
            or any(
                x not in menu["dishes"]
                for x in ([l["dish"] for l in p["lines"]] if p else [d])
            )
        ):
            raise TurnError(
                "An option changed or became unavailable. Search again before comparing."
            )
        price = p["total"] if p else d["price"] * m.get("selection_count", 1)
        budget = (
            p["budget"]
            if p
            else minimum(cart["budget"], m.get("limits", {}).get("max_total"))
        )
        rows.append(
            {
                "restaurant": r,
                "dish": d,
                "allergens": sorted(
                    {code for l in p["lines"] for code in l["dish"]["allergens"]}
                )
                if p
                else d["allergens"],
                "diets": sorted({l["dish"]["veg_type"] for l in p["lines"]})
                if p
                else [d["veg_type"]],
                "jain": all(l["dish"]["jain_friendly"] for l in p["lines"])
                if p
                else d["jain_friendly"],
                "price": price,
                "eta": p["eta"] if p else d["eta_minutes"],
                "fits": budget is None or price + (0 if p else cart["total"]) <= budget,
                "plan": bool(p),
                "spice": max(l["dish"]["spice_level"] for l in p["lines"])
                if p
                else d["spice_level"],
                "names": [l["dish"]["name"] for l in p["lines"]] if p else [d["name"]],
            }
        )
    for row in rows:
        row.update(
            price_delta=row["price"] - rows[0]["price"],
            eta_delta=row["eta"] - rows[0]["eta"],
        )
    turn.emit("comparison", rows)
    m["phase"] = "AWAITING_SELECTION"
    if not m.get("plans"):
        m.update(options=items, choices=[x["match"] for x in items], recommended=None)
    low, fast, mild = [
        min(range(len(rows)), key=lambda i: rows[i][field]) + 1
        for field in ("price", "eta", "spice")
    ]
    note = ""
    if "worth" in t:
        delta = rows[1]["price_delta"]
        note = (
            f" Option 2 costs ₹{abs(delta)} "
            + ("more" if delta > 0 else "less")
            + f" with an ETA difference of {rows[1]['eta_delta']:+} minutes."
            if delta
            else " The first two cost the same."
        )
    if "best" in t:
        compatible = [i for i, x in enumerate(rows) if x["fits"]]
        note = " No option fits the remaining budget."
        if compatible:
            pos = min(compatible, key=lambda i: rows[i]["price"] + 3 * rows[i]["eta"])
            note = (
                f" I suggest #{pos + 1} balancing cost and ETA among eligible choices."
            )
    return {
        "reply": f"Lowest price #{low}, fastest #{fast}, mildest #{mild} (first on ties). Differences are relative to the first option.{note}"
    }


async def alternatives(turn, t, cart, filters, n, reasons):
    hard = {
        k: v for k, v in filters.items() if k in Limits.model_fields or k == "max_price"
    }
    cap = minimum(cart["budget"], hard.get("max_total"))
    if cap is not None:
        hard["max_price"] = minimum(
            hard.get("max_price"), max(0, (cap - cart["total"]) // n)
        )
    if "cheaper" in t and turn.m.get("choices"):
        hard["max_price"] = minimum(
            hard.get("max_price"), turn.m["choices"][0]["price"] - 1
        )
    query = filters.get("dish_name") or filters.get("query", "")
    store = cart["restaurant"]
    if store:
        hard["restaurant_name"] = store["name"]
    # Only the first nonempty tier is offered. Every tier goes through MCP.
    variants = []
    base = re.sub(
        r"\s+\(?(?:large|regular|special|combo)\)?$", "", query.casefold()
    ).strip()
    if filters.get("restaurant_name") and query:
        variants.append((query, "", "another restaurant"))
    if base and base != query.casefold():
        variants.append((base, "", "another serving of the requested dish"))
    category = base.split()[-1] if base else ""
    if category == "biryani" and base != "veg dum biryani":
        variants.append(("veg dum biryani", "", "vegetarian biryani"))
    if category and category != base:
        variants.append((category, "", "similar dish"))
    if category == "biryani":
        variants.append(("rice", "", "other rice dishes, not biryani"))
    cuisine = filters.get("cuisine") or {
        "dosa": "South Indian",
        "sambar": "South Indian",
        "vada": "South Indian",
        "noodles": "Chinese",
        "manchurian": "Chinese",
        "paratha": "North Indian",
        "makhani": "North Indian",
        "brownie": "Desserts",
        "custard": "Desserts",
        "salad": "Healthy",
        "puri": "Street Food",
    }.get(category)
    if cuisine and cuisine.casefold() != "biryani":
        variants.append(("", cuisine, "same cuisine"))
    if turn.section:
        if not variants:
            variants.append(("", turn.section, "same category"))
        variants = [(word, turn.section, why) for word, _, why in variants]
    else:
        variants.append(("", "", "unrelated alternatives"))
    reason = ", ".join(reasons) or "alternative requested"
    options = []
    for keyword, cuisine, change in variants:
        found = await turn.tools.call(
            "search_restaurants",
            **hard,
            dish_name=keyword,
            cuisine=cuisine,
            limit=25,
            sort="price",
        )
        options = [
            x
            for x in found["restaurants"]
            if (not store or x["restaurant"]["id"] == store["id"])
            and all(
                l["dish"]["id"] != x["match"]["id"] or l["quantity"] + n <= 99
                for l in cart["lines"]
            )
        ][:3]
        if options:
            break
    turn.emit(
        "alternative",
        {
            "request": t,
            "reason": reason,
            "change": change if options else "review budget, time or spice limits",
            "limits": hard,
        },
    )
    turn.m.update(options=[], choices=[], recommended=None)
    if options:
        turn.m["choices"] = [x["match"] for x in options]
        turn.offer(options, count=n)
        if "restaurant not found in this city" in reasons:
            lead = "I couldn’t find that restaurant in your delivery city."
        else:
            lead = (
                f"No direct match ({reason})." if reasons else "Here are other options."
            )
        offer = (
            "These are unrelated alternatives."
            if change == "unrelated alternatives"
            else f"These alternatives offer {change}."
        )
        return {
            "reply": f"{lead} {offer} Your diet, listed allergen and price limits still apply. Which option would you like to review?"
        }
    if turn.section:
        return {
            "reply": f"No eligible {turn.section} match ({reason}). Would you like to explore a different category?"
        }
    return {
        "reply": f"No open restaurant matched ({reason}). Would you like to change a flexible limit? Your restrictions remain active."
    }

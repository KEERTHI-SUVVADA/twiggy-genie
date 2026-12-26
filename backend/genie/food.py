"""Bounded single-store assignment. Only authenticated catalogue rows enter search."""

import re
import time
from collections import Counter
from itertools import product
from types import SimpleNamespace

from backend.contracts import Limits
from backend.genie.client import TurnError
from backend.genie.intent import COUNT, NUMBERS, extract, merge
from backend.guardrails import violation

CUISINES = (
    "south indian",
    "north indian",
    "chinese",
    "healthy",
    "street food",
    "biryani",
    "seafood",
    "italian",
    "mexican",
    "thai",
    "japanese",
)
PARTS = {
    "side": r"starters?|sides?|appetizers?",
    "dessert": r"desserts?|sweets?",
    "beverage": r"beverages?|drinks?|coffee|tea|juice",
}


def category(d):
    name = d["name"].lower().split(" (")[0]
    if re.search("brownie|custard|jamun|chikki|rasmalai", name):
        return "dessert"
    if re.search(
        "salad|chaat|puri|medu vada|fish fry|manchurian|chilli paneer|dabeli", name
    ):
        return "side"
    return "main"


class NeedPartySize(TurnError):
    """A short count reply can complete the previous request."""


def number(s):
    return int(s) if s.isdigit() else NUMBERS.index(s)


def parse(t, saved):
    text = re.sub(r"(?<=\d),(?=\d)", "", t)
    per = re.search(
        r"(under |below |up to |budget of )?(?:₹|rs\.?)?\s*(\d+)\s*(?:per (?:person|diner|head)|each)\b",
        text,
    )
    unit = None
    if per:
        unit = int(per[2]) - int(per[1] in ("under ", "below "))
        text = text[: per.start()] + text[per.end() :]
    size = re.search(r"\b(?:for|we are|group of)\s+(" + COUNT + r")\b", text)
    if not size:
        size = re.search(r"\b(" + COUNT + r") (?:diners|people|friends)\b", text)
    people = number(size[1]) if size else None
    groups = []
    first_group = None
    global_text = text
    for m in re.finditer(
        r"\b("
        + COUNT
        + r")\s+(?:(?:people|diners) )?(?:(?:want|prefer|are|wants|prefers|is) )?(non[ -]?veg(?:etarian)?|veg(?:etarian)?|jain|eggetarian|spicy|mild|"
        + "|".join(CUISINES)
        + r")s?\b",
        text,
    ):
        if first_group is None:
            first_group = m.start(1)
        n = number(m[1])
        tag = m[2]
        global_text = global_text.replace(m[0], " ", 1)
        diet = (
            "nonveg"
            if tag.startswith("non")
            else "veg"
            if tag.startswith("veg")
            else tag
            if tag in ("jain", "eggetarian")
            else None
        )
        groups.append({"count": n, "tag": tag, "diet": diet})
    allocated = sum(g["count"] for g in groups)
    # A count introducing a subgroup is not an independent total.
    if groups and (not size or first_group == size.start(1)):
        if len(groups) > 1 and "including" in text:
            raise TurnError(
                "Are these separate groups? How many diners need each combination?"
            )
        people = allocated
    if people is None and (
        unit is not None
        or re.search(r"\b(group|share|shared|friends|people|diners)\b", text)
    ):
        raise NeedPartySize("How many diners should I plan for?")
    people = 1 if people is None else people
    if (
        not 1 <= people <= 99
        or allocated > people
        or len(groups) + int(allocated < people) > 4
        or any(not g["count"] for g in groups)
    ):
        raise TurnError(
            "Please specify 1–99 diners and up to four non-overlapping groups with matching counts."
        )
    if allocated < people:
        groups.append({"count": people - allocated, "tag": "profile", "diet": None})
    shared = bool(
        re.search(
            r"\b(?:one|1|a) shared (?:dish|meal|main)|\bshare (?:one|1) (?:dish|meal|main)",
            text,
        )
    )
    if re.search(r"\b(shar\w+|family.style)\b", text) and (
        not shared or per or len(groups) > 1
    ):
        raise TurnError(
            "Who will share each dish and how many units do you want? I can plan individual units under everyone's listed exclusions."
        )
    if not allocated and re.search(
        r"including (?:some )?(?:vegetarian|jain|mild|spicy)", text
    ):
        raise TurnError("How many diners need each diet or spice level?")
    # Keep allergen exclusions global even for a single affected diner.
    if re.search(r"\b(vegan|kosher|halal|calories|protein)\b", text):
        raise TurnError(
            "The catalogue cannot verify that requirement. Which listed diet should I use?"
        )
    if re.search(
        r"\b(?:several|some|few|many) (?:of us|vegetarians?|jains?|diners)\b", text
    ):
        raise TurnError("How many diners are in each group?")
    limits = extract(text).model_dump()
    if allocated and not shared:
        common = extract(global_text)
        for field in ("diet", "min_spice", "max_spice"):
            limits[field] = getattr(common, field)
    if unit is not None and not 0 <= unit <= 2147483647 // people:
        raise TurnError("What per-person budget should I use?")
    parts = ["main"] + [
        k for k, v in PARTS.items() if re.search(r"\b(?:" + v + r")\b", text)
    ]
    if shared and (len(parts) > 1 or "complete" in text):
        raise TurnError(
            "Which components should be shared? Please specify one shared main or individual meals."
        )
    if "complete" in text and len(parts) == 1:
        parts.append("side")
    meal = next((k for k in ("breakfast", "lunch", "dinner") if k in text), "meal")
    store = re.search(r"\bfrom (.+?)(?=,|$| (?:under|within|for|without|with)\b)", text)
    # A restaurant name can contain a cuisine unrelated to its catalogue cuisine.
    cuisine_text = text[: store.start(1)] + text[store.end(1) :] if store else text
    cuisine = next(
        (
            c
            for c in CUISINES
            if c in cuisine_text and not any(g["tag"] == c for g in groups)
        ),
        "",
    )
    goal = (
        "cost"
        if re.search("cheap|affordable|lowest|inexpensive", text)
        else "speed"
        if re.search("fast|quick|soonest", text)
        else "balanced"
    )
    return {
        "people": people,
        "groups": groups,
        "per": unit,
        "meal": meal,
        "parts": parts,
        "goal": goal,
        "store": store[1] if store else "",
        "cuisine": cuisine,
        "limits": merge(saved, Limits(**limits)),
        "shared": shared,
        "meat": bool(re.search(r"non[ -]?veg", text) and not allocated),
    }


def adjust(spec, t):
    if spec["shared"] and "serving" in t:
        raise TurnError("Should every diner receive an individual unit instead?")
    if "remove" in t:
        spec["parts"] = [p for p in spec["parts"] if p not in t]
    elif "replace beverage with side" in t:
        spec["parts"] = [p for p in spec["parts"] if p != "beverage"]
        if "side" not in spec["parts"]:
            spec["parts"].append("side")
    elif "replace" in t:
        raise TurnError(
            "There are no identified beverages in this catalogue. Would you like a side instead?"
        )
    elif "less spicy" in t:
        spec["limits"].update(
            min_spice=0, max_spice=min(2, spec["limits"]["max_spice"])
        )
    elif "under" in t or "within" in t:
        spec["limits"] = merge(spec["limits"], extract(t))
    else:
        if len(spec["groups"]) != 1:
            raise TurnError("How should the new count be split across the groups?")
        size = re.search(r"\b(" + COUNT + r")\b", t)
        if not size and "another serving" not in t:
            raise TurnError("How many people should I plan for?")
        n = number(size[1]) if size else spec["people"] + 1
        if not 1 <= n <= 99:
            raise TurnError("How many diners, from 1 to 99?")
        spec["people"] = spec["groups"][0]["count"] = n
    return spec


def optimize(spec, cart, menus, prefs=None):
    start = time.perf_counter()
    rules = Limits(**merge(cart["limits"], Limits(**spec["limits"])))
    cap = rules.max_total
    old = Counter({l["dish"]["id"]: l["quantity"] for l in cart["lines"]})
    best = {}
    default_balanced = None
    stats = {"states": 0, "candidates": 0, "truncated": False}
    reasons = set()

    def finish():
        stats["ms"] = round(1000 * (time.perf_counter() - start), 3)
        plans = []
        for objective in dict.fromkeys([spec["goal"], "balanced", "cost", "speed"]):
            if objective not in best:
                continue
            winning, plan = best[objective]
            if (
                objective == "balanced"
                and default_balanced is not None
                and winning[-4:] != default_balanced
            ):
                plan = {**plan, "personalized": True}
            if any(p["allocations"] == plan["allocations"] for p in plans):
                continue
            plans.append(
                dict(
                    plan,
                    reason={
                        "balanced": "Balances price, ETA and dish ratings",
                        "cost": "Lowest total among checked combinations",
                        "speed": "Shortest ETA among checked combinations",
                    }[objective],
                    label={
                        "balanced": "Balanced match",
                        "cost": "Lowest cost",
                        "speed": "Fastest delivery",
                    }[objective],
                )
            )
        return plans, stats, sorted(reasons)

    if spec["per"] is not None:
        cap = min(
            cap if cap is not None else 2147483647,
            cart["total"] + spec["people"] * spec["per"],
        )
    if cart["violations"] or any(
        violation(SimpleNamespace(**l["dish"]), rules) for l in cart["lines"]
    ):
        reasons.add("existing cart conflicts with requested restrictions")
        return finish()
    for menu in menus:
        r = menu["restaurant"]
        if (
            not r["is_open"]
            or cart["restaurant"]
            and r["id"] != cart["restaurant"]["id"]
        ):
            continue
        if (
            spec["store"] not in r["name"].lower()
            or spec["cuisine"]
            and spec["cuisine"] != r["cuisine"].lower()
        ):
            continue
        choices = []
        stats["candidates"] += len(menu["dishes"])
        for group in spec["groups"]:
            tag = group["tag"]
            if tag in CUISINES and tag != r["cuisine"].lower():
                break
            diet = Limits(diet=group["diet"])
            pools = []
            for part in spec["parts"]:
                pool = []
                for d in menu["dishes"]:
                    obj = SimpleNamespace(**d)
                    if (
                        category(d) != part
                        or violation(obj, rules)
                        or violation(obj, diet)
                    ):
                        continue
                    if (spec["meat"] or group["diet"] == "nonveg") and d[
                        "veg_type"
                    ] != "nonveg":
                        continue
                    if part == "main":
                        if spec["meal"] == "breakfast" and not re.search(
                            "dosa|idli|upma|paratha", d["name"], re.IGNORECASE
                        ):
                            continue
                        if (
                            tag == "spicy"
                            and d["spice_level"] < 4
                            or tag == "mild"
                            and d["spice_level"] > 2
                        ):
                            continue
                    pool.append(d)
                if not pool:
                    reasons.add("missing eligible " + part)
                pools.append(pool)
            combos = []
            for items in product(*pools):
                price = sum(d["price"] for d in items)
                if spec["per"] is not None and price > spec["per"]:
                    reasons.add("per-person budget")
                    continue
                combos.append((price, max(d["eta_minutes"] for d in items), items))
            if not combos:
                break
            choices.append(combos)
        if len(choices) != len(spec["groups"]):
            continue
        for allocation in product(*choices):
            if stats["states"] >= 12000 or time.perf_counter() - start > 0.18:
                stats["truncated"] = True
                return finish()
            stats["states"] += 1
            lines = Counter()
            dishes = {}
            groups = []
            total = cart["total"]
            eta = cart["eta_minutes"] or 0
            quality = 0
            for group, (price, minutes, items) in zip(spec["groups"], allocation):
                n = 1 if spec["shared"] else group["count"]
                total += n * price
                eta = max(eta, minutes)
                groups.append(
                    dict(
                        **group,
                        cost=n * price,
                        unit_cost=price,
                        ids=[d["id"] for d in items],
                    )
                )
                for d in items:
                    lines[d["id"]] += n
                    dishes[d["id"]] = d
                    quality += round(d["rating"] * 10) * n
            if cap is not None and total > cap:
                reasons.add("total budget")
                continue
            if len(lines) > 6 or any(old[k] + v > 99 for k, v in lines.items()):
                reasons.add("quantity or line limit")
                continue
            tie = tuple(tuple(a["ids"]) for a in groups)
            for goal, score in (
                ("cost", (total, eta)),
                ("speed", (eta, total)),
                (
                    "balanced",
                    (total + eta * spec["people"] * 3 - quality * 4, total, eta),
                ),
            ):
                memory_rank = ()
                if goal == "balanced" and spec["goal"] == "balanced" and prefs:
                    baseline = (*score, tie)
                    if default_balanced is None or baseline < default_balanced:
                        default_balanced = baseline
                    spice = (
                        prefs["spice"]
                        if rules.min_spice == 0
                        and rules.max_spice == 5
                        and not any(g["tag"] in {"spicy", "mild"} for g in groups)
                        else None
                    )
                    memory_rank = (
                        int(not spec["cuisine"] and r["cuisine"] in prefs["cuisines"]),
                        sum(k in prefs["favorites"] for k in lines),
                        -sum(abs(d["spice_level"] - spice) for d in dishes.values())
                        if spice is not None
                        else 0,
                        sum(k in prefs["usual"] for k in lines),
                    )
                key = (*(-v for v in memory_rank), *score, tie)
                if goal in best and best[goal][0] <= key:
                    continue
                best[goal] = (
                    key,
                    {
                        "restaurant": r,
                        "lines": [
                            {
                                "dish": dishes[k],
                                "quantity": v,
                                "subtotal": v * dishes[k]["price"],
                            }
                            for k, v in lines.items()
                        ],
                        "allocations": groups,
                        "people": spec["people"],
                        "components": spec["parts"],
                        "fulfilled": spec["parts"],
                        "missing": [],
                        "budget": cap,
                        "existing": cart["total"],
                        "total": total,
                        "remaining": cap - total if cap is not None else None,
                        "eta": eta,
                        "checks": rules.model_dump(),
                        "meal": spec["meal"],
                        "per_person": spec["per"],
                        "shared": spec["shared"],
                        "limitations": "One shared unit per component as requested. Portion sizes unknown."
                        if spec["shared"]
                        else "One unit per person per component. Listed allergens only. Portions unknown.",
                    },
                )
    return finish()

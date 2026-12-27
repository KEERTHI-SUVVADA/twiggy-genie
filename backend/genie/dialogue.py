"""Bounded suggestions for the graph. No credentials or order authority."""

import json
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from backend.contracts import Filters, Limits
from backend.genie.client import TurnError
from backend.genie.intent import YES, clean, extract, merge
from backend.genie.language import ALL, LEX


class Meaning(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    action: Literal[
        "search",
        "order",
        "pick",
        "decline",
        "cart",
        "preview",
        "confirm",
        "remove",
        "set",
        "increase",
        "replace",
        "track",
        "cancel",
        "usual",
        "favorites",
        "preferences",
        "compare",
        "alternatives",
        "plan",
        "clarify",
    ]
    reference: (
        Literal[
            "first",
            "second",
            "third",
            "last",
            "other",
            "recommended",
            "cheapest",
            "fastest",
            "expensive",
            "dessert",
            "focus",
        ]
        | None
    ) = None
    count: int | None = Field(None, ge=1, le=99)
    follow_up: Literal["preview", "cart", "alternatives"] | None = None
    filters: Filters = Field(default_factory=Filters)
    category: Literal["dessert", "snack", "healthy", "drink", "unverified"] | None = (
        None
    )
    ambiguous: bool = False


def declaration(read_fields):
    props = Meaning.model_json_schema()["properties"]
    fields = {
        key: props[key].get("anyOf", [props[key]])[0]
        for key in (
            "action",
            "reference",
            "count",
            "follow_up",
            "category",
            "ambiguous",
        )
    }
    fields["filters"] = {"type": "object", "properties": read_fields}
    return {
        "name": "interpret_request",
        "description": "Describe intent only. Omit absent properties.",
        "parameters_json_schema": {
            "type": "object",
            "properties": fields,
            "required": ["action"],
        },
    }


def context(text, m):
    choosing = m.get("phase") == "AWAITING_SELECTION"
    return json.dumps(
        {
            "message": text,
            "phase": m.get("phase", "BROWSING"),
            "options": len(m.get("plans") or m.get("choices", [])) if choosing else 0,
            "focused": bool(choosing and m.get("recommended")),
            "tracked_order": bool(m.get("order_id")),
        },
        ensure_ascii=False,
    )


def constraints(text, filters):
    # Preserve explicit native limits even when the rest requires interpretation.
    words = [LEX.get(w, w) for w in re.sub(r"[,.!?।]", " ", text).split()]
    canonical = " ".join(w for w in words if w)
    rules = merge(
        extract(text).model_dump(),
        Limits(**filters.model_dump(include=set(Limits.model_fields))),
    )
    if "exclude" in words:
        known = sorted(set(words) & ALL)
        if not known:
            raise TurnError("Which listed allergen must I exclude?")
        rules = merge(rules, Limits(exclude_allergens=known))
    for diet in ("veg", "jain", "eggetarian"):
        if diet in words:
            rules = merge(rules, Limits(diet=diet))
    for n, unit in re.findall(r"(\d+)\s*(rupees|minutes)\b", canonical):
        if len(n) > 9:
            raise TurnError("Which budget or delivery limit should I use?")
        limit = (
            Limits(max_total=int(n))
            if unit == "rupees"
            else Limits(max_eta_minutes=int(n))
        )
        rules = merge(rules, limit)
    return Limits(**rules)


def validate(args):
    try:
        result = Meaning.model_validate(args, strict=True)
        if (
            result.filters.model_fields_set
            - set(Limits.model_fields)
            - {"query", "restaurant_name", "dish_name", "cuisine", "sort"}
        ):
            raise ValueError
        if any(
            len(x) > 120
            for x in (
                result.filters.query,
                result.filters.dish_name,
                result.filters.cuisine,
                result.filters.restaurant_name,
            )
        ):
            raise ValueError
        return result
    except (ValueError, ValidationError):
        raise TurnError(
            "I couldn't verify that request. Which dish or cart action did you mean?"
        ) from None


# Whole original utterance only. Model output never enters this predicate.
def consent(raw):
    text = clean(raw).replace("’", "'")
    if text in YES:
        return True
    if re.fullmatch(
        r"(?:(?:haan|han|हाँ|जी|అవును),? )?(?:(?:mera|ye|मेरा|यह|నా|ఈ) )?"
        r"(?:order|ऑर्डर|ఆర్డర్)(?: को| ని)? (?:confirm|कन्फर्म|पक्का|కన్ఫర్మ్) "
        r"(?:karo|kijiye|करो|करें|कीजिए|cheyyi|cheyyandi|చేయండి)।?",
        text,
    ):
        return True
    return bool(
        re.fullmatch(
            r"(?:(?:yes|go ahead and|everything looks (?:correct|good)|that's exactly what i want)[,.]? )?"
            r"(?:please )?(?:i (?:approve|confirm|authorize)|confirm|approve|place|submit|finalize|complete|proceed with) "
            r"(?:(?:(?:my|this|the|that) )?(?:displayed |current )?(?:order|purchase)|it)(?:,? please)?",
            text,
        )
    )


def checkout_request(t):
    # Asking to reach checkout is only a request for a fresh review.
    if re.fullmatch(
        r"(?:(?:please,?|let's|let’s|can we|i want to|i'm ready to|i’m ready to) )?"
        r"(?:(?:proceed|continue|go|move|take me) to |proceed with |start |begin )?"
        r"(?:the )?check ?out(?: now)?(?:,? please)?\??",
        t,
    ):
        return True
    # A basket is the object of a purchase request, not necessarily an inspection.
    return bool(
        re.fullmatch(
            r"(?:(?:please|let's|i want to|i'm ready to|can we) )?(?:buy|order|purchase|check out|checkout|proceed with|finish|complete|get) "
            r"(?:(?:all |the |my |these |those |already |in |from |items |what's |wats |food )*(?:cart|basket|items|purchase|ordering|everything))(?: ready| now)?\??",
            t,
        )
    )


def option_index(m, ref):
    rows = m.get("plans") or m.get("options", [])
    if not rows:
        raise TurnError("What would you like me to find first?")
    if ref in {"first", "second", "third", "last"}:
        return (
            len(rows) if ref == "last" else ("first", "second", "third").index(ref) + 1
        )
    if ref == "other":
        indices = [
            i for i, x in enumerate(rows, 1) if x.get("match") != m.get("recommended")
        ]
    elif ref in {"cheapest", "fastest", "expensive"}:
        values = [
            x["match"]["eta_minutes" if ref == "fastest" else "price"]
            if "match" in x
            else x["eta" if ref == "fastest" else "total"]
            for x in rows
        ]
        best = max(values) if ref == "expensive" else min(values)
        indices = [i for i, v in enumerate(values, 1) if v == best]
    elif ref in (None, "recommended", "focus"):
        return None
    else:
        indices = []
    if len(indices) != 1:
        return 0
    return indices[0]


def cart_line(lines, ref, name, focus):
    if ref in {"first", "second", "third", "last"}:
        i = len(lines) - 1 if ref == "last" else ("first", "second", "third").index(ref)
        matches = lines[i : i + 1]
    elif ref in {"expensive", "cheapest"} and lines:
        price = (max if ref == "expensive" else min)(l["dish"]["price"] for l in lines)
        matches = [l for l in lines if l["dish"]["price"] == price]
    elif ref == "dessert":
        from backend.genie.food import category

        matches = [l for l in lines if category(l["dish"]) == "dessert"]
    elif name:
        matches = [l for l in lines if name.casefold() in l["dish"]["name"].casefold()]
    elif ref in (None, "focus"):
        matches = (
            lines if len(lines) == 1 else [l for l in lines if l["dish"]["id"] == focus]
        )
    else:
        matches = []
    if len(matches) != 1:
        raise TurnError("Which single item in your cart should I change?")
    return matches[0]


# These are searchable restaurant sections. Taste and nutrition are not dish fields.
SECTIONS = {"dessert": "Desserts", "snack": "Street Food", "healthy": "Healthy"}


def resolve_section(text, filters, meaning):
    kind = meaning.category if meaning else None
    if kind in {"drink", "unverified"} or re.search(
        r"\b(cold|creamy|crunchy|refreshing|savoury|savory|beverage|drinks?|filling|traditional|chilled)\b",
        text,
    ):
        raise TurnError(
            "I can't verify that preference from the catalogue. Which dish or cuisine should I check?"
        )
    aliases = r"desserts?|sweets?|sweet tooth|chocolatey|chocolaty|mithai|meetha"
    # Keep a specific dish or store name separate from a broad craving.
    subject = text.split(" from ")[0]
    if re.search(r"\b(?:" + aliases + r"|finish (?:my|the) meal)\b", subject):
        kind = "dessert"
    elif re.search(r"\bsnacks?\b", subject):
        kind = "snack"
    elif re.search(r"\bhealthy\b", subject):
        kind = "healthy"
    for field in ("dish_name", "query", "cuisine"):
        value = filters.get(field, "").casefold()
        if re.fullmatch(r"(?:something |a )?(?:" + aliases + r")", value):
            kind = "dessert"
    if not kind:
        return None
    section = SECTIONS[kind]
    filters["cuisine"] = section
    for field in ("query", "dish_name"):
        value = filters.get(field, "").casefold()
        if not value:
            continue
        if re.fullmatch(
            r"(?:something |a )?(?:sweet tooth|sweets?|desserts?|snacks?|healthy|street food|mithai|meetha|chocolatey|chocolaty)",
            value,
        ) or (
            not meaning and re.search(r"finish (?:my|the) meal|sweet tooth", subject)
        ):
            filters.pop(field)
    if re.search(r"\bchocolat(?:e|ey|y)\b", subject):
        filters.pop("query", None)
        filters.setdefault("dish_name", "chocolate")
    return section

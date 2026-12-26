import math
import os

from backend.contracts import Limits

SPEED = float(os.getenv("TRAVEL_KMH", "25"))
if not math.isfinite(SPEED) or SPEED <= 0:
    raise ValueError("TRAVEL_KMH must be positive")


class Conflict(Exception):
    def __init__(self, code, message):
        self.code = code
        self.message = message
        super().__init__(message)


def require(condition, code, message):
    if not condition:
        raise Conflict(code, message)


def distance(lat, lng, restaurant):
    a, b = map(math.radians, (lat, restaurant.lat))
    h = (
        math.sin((a - b) / 2) ** 2
        + math.cos(a)
        * math.cos(b)
        * math.sin(math.radians(lng - restaurant.lng) / 2) ** 2
    )
    return 12742 * math.asin(math.sqrt(min(1, h)))


def travel(km):
    return math.ceil(km * 60 / SPEED)


def minimum(*values):
    return min((x for x in values if x is not None), default=None)


def tighten(old, new):
    rank = [None, "nonveg", "eggetarian", "veg", "jain"]
    return Limits(
        diet=max(old.diet, new.diet, key=rank.index),
        max_total=minimum(old.max_total, new.max_total),
        max_eta_minutes=minimum(old.max_eta_minutes, new.max_eta_minutes),
        min_spice=max(old.min_spice, new.min_spice),
        max_spice=min(old.max_spice, new.max_spice),
        exclude_allergens=sorted(set(old.exclude_allergens + new.exclude_allergens)),
    )


def violation(d, limits):
    if (
        (limits.diet == "jain" and (d.veg_type != "veg" or not d.jain_friendly))
        or (limits.diet == "veg" and d.veg_type != "veg")
        or (limits.diet == "eggetarian" and d.veg_type == "nonveg")
    ):
        return "DIET_CONFLICT"
    if set(limits.exclude_allergens).intersection(d.allergens) or (
        d.veg_type == "egg" and "egg" in limits.exclude_allergens
    ):
        return "ALLERGEN_CONFLICT"
    if not limits.min_spice <= d.spice_level <= limits.max_spice:
        return "SPICE_CONFLICT"
    if limits.max_eta_minutes is not None and d.eta_minutes > limits.max_eta_minutes:
        return "ETA_EXCEEDED"
    return None


MESSAGES = {
    "DIET_CONFLICT": "This dish conflicts with your diet.",
    "ALLERGEN_CONFLICT": "A dish contains an excluded allergen.",
    "CLOSED": "This restaurant is closed.",
    "CITY_MISMATCH": "Restaurant is outside your delivery city.",
    "SPICE_CONFLICT": "Spice level is outside your limits.",
    "ETA_EXCEEDED": "Delivery would exceed your time limit.",
    "BUDGET_EXCEEDED": "Cart total exceeds your active budget.",
}


def enforce(cart):
    if cart.violations:
        code = cart.violations[0]
        raise Conflict(code, MESSAGES[code])

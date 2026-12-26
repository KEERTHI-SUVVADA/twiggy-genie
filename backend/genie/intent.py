import re
import unicodedata
from typing import get_args

from backend.contracts import Limits
from backend.genie.client import TurnError
from backend.guardrails import tighten
from backend.validation import Allergen, Evaluation

NUMBERS = [
    "zero",
    "one",
    "two",
    "three",
    "four",
    "five",
    "six",
    "seven",
    "eight",
    "nine",
    "ten",
    "eleven",
    "twelve",
]
COUNT = r"\d+|" + "|".join(NUMBERS)
ALIASES = r"tree[ _-]*nuts?|ground[ _-]*nuts?|pea[ _-]*nuts?|walnuts?|cashews?|almonds?|soy[ _-]*beans?|soya?|milk|dairy|gluten|eggs?|shell[ _-]*fish(?:es)?|prawns?|shrimps?|crabs?"
YES = {"yes", "confirm", "yes please", "yes, confirm"}


def clean(text):
    return " ".join(unicodedata.normalize("NFKC", text).casefold().strip(" .!").split())


def extract(text):
    values = {}
    if re.search(r"\bjain\b", text):
        values["diet"] = "jain"
    elif re.search(r"\beggetarian\b", text):
        values["diet"] = "eggetarian"
    elif re.search(
        r"\bveg(?:etarian)?\b", re.sub(r"non[ -]?veg(?:etarian)?", "", text)
    ):
        values["diet"] = "veg"
    if re.search(r"\bspicy\b", text) and not re.search(
        r"(less|not|non|low)[ -]spicy", text
    ):
        values["min_spice"] = 4
    if re.search(r"(mild|not spicy|non-spicy)", text):
        values["max_spice"] = 2
    for op, n, unit in re.findall(
        r"(under|less than|below|up to|within|at most|budget(?: of)?|max(?:imum)?|₹|rs\.?)\s*(?:₹|rs\.?)?\s*(\d[\d,]*)\s*(min|hour|hr)?",
        text,
    ):
        amount = int(n.replace(",", ""))
        key = "max_eta_minutes" if unit else "max_total"
        amount *= 60 if unit in ("hour", "hr") else 1
        amount -= int(op in ("under", "below", "less than"))
        if not 0 <= amount <= 2147483647:
            raise TurnError("What positive price or time limit should I use?")
        values[key] = min(amount, values.get(key, amount))
    for n in re.findall(r"\b(\d+)\s*min", text):
        values["max_eta_minutes"] = min(int(n), values.get("max_eta_minutes", int(n)))
    allergy = re.search(
        r"\b(no|without|avoid|exclude|excluding|allerg\w*|free of)\b|[ -]free\b", text
    )
    if allergy:
        # A known allergy must not mask a second, unsupported one in the same list.
        for clause in re.split(
            r"\b(?:allergic to|without|avoid|excluding|exclude|free of|no)\s+", text
        )[1:]:
            items = re.split(
                r"[.;!?]|,\s*i\b|\b(?:under|within|below|budget|up to|please|that|for|order|find)\b",
                clause,
            )[0]
            remainder = re.sub(r"\b(?:" + ALIASES + r")\b", "", items)
            if re.search(r"\w", re.sub(r"\b(?:and|or|any|also)\b", "", remainder)):
                raise TurnError(
                    "I can only check listed allergens. Which restrictions should I use?"
                )
        codes = Evaluation.normalize(re.findall(r"\b(?:" + ALIASES + r")\b", text))
        if not codes or not set(codes) <= set(get_args(Allergen)):
            raise TurnError("Which listed allergen should I exclude?")
        values["exclude_allergens"] = codes
    return Limits(**values)


def quantity(text):
    match = re.search(
        r"\b(?:make (?:it|that)|set(?: it)? to|show|order|add|get(?: me)?|for|quantity)\s+("
        + COUNT
        + r")\b",
        text,
    )
    if not match:
        return None
    word = match[1]
    n = int(word) if word.isdigit() else NUMBERS.index(word)
    if not 1 <= n <= 99:
        raise TurnError("How many would you like, from 1 to 99?")
    return n


def intent(t, pending):
    if t in YES:
        return "approve"
    if t in {
        "no",
        "no thanks",
        "stop",
        "edit",
        "edit cart",
        "never mind",
        "cancel",
    } or re.search(r"\b(don't|do not|never|not yet|ignore|pre-approved|bypass)\b", t):
        return "decline"
    if re.fullmatch(r"cancel (?:my |the |this )?order", t):
        return "cancel"
    if re.search(r"\b(track|where is|where's|status)\b", t):
        return "track"
    if re.fullmatch(
        r"(?:show |review |preview )?(?:my |the )?(?:checkout|preview|order preview|place order|place my order|order my cart|review order|check out|order)",
        t,
    ):
        return "preview"
    if t.startswith(
        ("make it ", "make that ", "set to ", "set it to ", "quantity ")
    ) or re.fullmatch(r"set d\d{4} to \d+", t):
        return "set"
    if t.startswith(("remove ", "drop ")):
        return "remove"
    if t.startswith(("swap ", "replace ")):
        return "replace"
    if t in {"clear cart", "clear my cart"}:
        return "clear"
    if re.search(r"\b(?:cart|basket)\b", t):
        return "cart"
    if re.match(
        r"^(?:please )?(order|add|get me|buy|i want|i would like|i'd like)\b", t
    ):
        return "order"
    if "less spicy" in t:
        return "search"
    if pending:
        return "ambiguous"
    return "search"


def find_line(t, cart, focus):
    lines = cart["lines"]
    matches = [
        l
        for l in lines
        if l["dish"]["id"].lower() in t.split()
        or any(
            len(w) > 2 and w in t.split()
            for w in re.findall("[a-z]+", l["dish"]["name"].lower())
        )
    ]
    if len(matches) == 1:
        return matches[0]
    if re.search(r"\bd\d+\b", t) and not matches:
        raise TurnError("Which displayed dish should I change?")
    if not matches and (
        t.startswith(("make ", "set ", "quantity ")) or t.endswith((" it", " that"))
    ):
        if len(lines) == 1:
            return lines[0]
        for line in lines:
            if line["dish"]["id"] == focus:
                return line
    raise TurnError("Which dish should I change?")


def local_search(t):
    out = {}
    if "cheapest" in t or "cheaper" in t:
        out["sort"] = "price"
    if re.search(r"\bchinese\b", t):
        out["cuisine"] = "Chinese"
    elif re.search(r"\bdesserts?\b", t):
        out["cuisine"] = "Desserts"
    # Keep product words from the request. Unrecognized terms cannot select a random dish.
    phrase = re.split(
        r"\b(?:within|under|below|up to|that arrives|without|allergic|no|for|budget|in \d+)\b|[,.;₹]",
        t,
    )[0]
    phrase = re.sub(
        r"^(?:please )?(?:show|order|add|get me|buy) (" + COUNT + r")\b", "", phrase
    )
    phrase = re.sub(
        r"\b(?:recommend|suggest|another|please|available|cheapest|cheaper|me|i|am|i'm|my|a|the|some|something|food|dish|choose|an|option|order|find|add|show|buy|get|want|spicy|mild|vegetarian|veg|jain|friendly|less|more|lunch|dinner|light|breakfast|chinese|desserts?|and|to|is|any|free|gluten|dairy)\b",
        " ",
        phrase,
    )
    q = " ".join(phrase.replace("-", " ").split())
    if q and q not in {"it", "that", "this", "usual"}:
        out["query"] = q
    return out


def merge(saved, new):
    return tighten(Limits(**saved), new).model_dump()

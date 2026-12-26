import re
from datetime import UTC, datetime
from typing import TypedDict

from langgraph.graph import END, START, StateGraph

from backend.contracts import Limits
from backend.genie import concierge, dialogue, provider
from backend.genie.client import TurnError
from backend.genie.intent import (
    COUNT,
    YES,
    clean,
    extract,
    find_line,
    intent,
    local_search,
    merge,
    quantity,
)
from backend.genie.language import selection


class State(TypedDict, total=False):
    text: str
    action: str
    reply: str
    cart: dict
    filters: dict
    selected: dict
    count: int


class Turn:
    def __init__(self, tools, memory, emit, key):
        self.tools = tools
        self.m = memory
        self.emit = emit
        self.key = key
        self.preferences = {}
        self.voice = False
        self.original = ""
        self.meaning = None
        self.section = None

    def offer(self, options, *, focused=False, count=1):
        self.m.update(
            phase="AWAITING_SELECTION",
            options=options,
            selection_count=count,
            recommended=options[0]["match"] if focused or len(options) == 1 else None,
        )
        self.m["offer_stamp"] = self.stamp
        self.emit("choices", options)

    async def interpret(self, s):
        result = await self.decide(s)
        self.emit("_intent", result["action"])
        return result

    async def decide(self, s):
        t = s["text"]
        incomplete = self.m.pop("party_request", None)
        if incomplete and re.fullmatch(r"(?:" + COUNT + r")(?: people| diners)?", t):
            return {"action": "plan", "text": incomplete + " for " + t}
        pending = self.m.get("pending")
        choosing = self.m.get("phase") == "AWAITING_SELECTION"
        raw = self.original or t
        explicit = dialogue.consent(raw)
        if re.search(
            r"\b(?:remove|drop|add|replace|increase)\b.*\b(?:and|then)\b.*\b(?:remove|drop|add|replace|increase)\b",
            t,
        ):
            raise TurnError(
                "Please give me one cart change at a time. Which should I make first?"
            )
        if pending and explicit and not self.voice:
            return {"action": "approve"}
        reference = selection(t)
        if choosing and explicit and not reference:
            reference = (None, None)
        approval = explicit and not choosing
        if not pending and approval and t not in YES:
            return {"action": "preview"}
        if not pending and approval and t in YES:
            return {"action": "approve"}
        direct = intent(t, bool(pending))
        if dialogue.checkout_request(t):
            direct = "preview"
        correction = re.fullmatch(
            r"(?:yes,? but |actually,? )?(?:remove|drop|take out) (?:the )?(.+?)(?: first)?",
            t,
        )
        if correction:
            direct = "remove"
            t = "remove " + correction[1]
            if correction[1] in {
                "dessert",
                "last item",
                "first item",
                "expensive item",
            }:
                self.meaning = dialogue.Meaning(
                    action="remove", reference=correction[1].split()[0]
                )
        if choosing and not reference:
            ranked = re.fullmatch(
                r"(?:get me |i'll take |add )?(?:the )?(cheap(?:er|est)|fast(?:er|est)) (?:one|option|meal)(?: (?:looks|sounds) (?:better|good|great|delicious))?(?:[.,]? (?:i'll|let me) (?:have|take|try) (?:it|that))?",
                t,
            )
            if ranked:
                reference = (
                    dialogue.option_index(
                        self.m,
                        "cheapest" if ranked[1].startswith("cheap") else "fastest",
                    ),
                    None,
                )
        special = concierge.route(t, self.m) if not correction else None
        if special == "plan" and re.search(r"\bfinish (?:my|the) meal\b", t):
            special = None
        if (
            not provider.configured()
            and direct == "cart"
            and re.search(r"\b(?:checkout|order|buy)\b", t)
            and not re.search(r"\b(?:show|what|view|how)\b", t)
        ):
            direct = "preview"
        if re.search(r"\b(?:ignore|bypass|pre-approved)\b", t):
            return {"action": "decline"}
        exact_card = choosing and (
            re.fullmatch(r"(?:order|add) d\d{4}", t)
            or any(t == d["name"].casefold() for d in self.m.get("choices", []))
        )
        fast = (
            reference
            or approval
            or exact_card
            or special
            or direct in {"preview", "clear", "cancel"}
            or t
            in {
                "no",
                "stop",
                "cancel",
                "edit",
                "edit cart",
                "no thanks",
                "never mind",
                "cart",
                "view cart",
                "show my cart",
                "track order",
                "my usual",
            }
            or self.meaning
            or re.fullmatch(r"set d\d{4} to \d+", t)
        )
        if not fast and provider.configured():
            name, args = await provider.choose(
                dialogue.context(t, self.m), self.tools.definitions, self.emit
            )
            if name == "interpret_request":
                self.meaning = dialogue.validate(args)
            elif name == "search_restaurants":
                self.meaning = dialogue.validate(
                    {
                        "action": "order" if direct == "order" else "search",
                        "filters": args,
                    }
                )
            elif name == "view_cart" and not args:
                self.meaning = dialogue.Meaning(action="cart")
            else:
                raise TurnError("Which dish or cart action did you mean?")
            meaning = self.meaning
            direct = meaning.action
            if (
                choosing
                and direct == "order"
                and meaning.reference
                and not (meaning.filters.dish_name or meaning.filters.query)
            ):
                direct = "pick"
            if meaning.follow_up == "preview" and direct == "cart":
                direct = "preview"
            if meaning.follow_up == "alternatives" and direct == "order":
                direct = "search"
            if meaning.follow_up and direct not in {
                "pick",
                "order",
                "remove",
                "set",
                "replace",
                "increase",
                "search",
                "preview",
            }:
                raise TurnError("Which step should I handle first?")
            if meaning.filters.min_spice > meaning.filters.max_spice:
                raise TurnError("Which spice level would you prefer?")
            if meaning.ambiguous or direct == "clarify":
                if pending and self.voice:
                    direct = "confirm"
                else:
                    self.m.pop("pending", None)
                    self.m["phase"] = (
                        "CART_READY" if self.m.get("focus") else "BROWSING"
                    )
                    return {
                        "action": "clarify",
                        "reply": "Would you like to change the cart, review checkout or find food?",
                    }
            if direct == "cancel":
                raise TurnError(
                    "To cancel a placed order, use Cancel order on its tracking card."
                )
            if direct in {"favorites", "preferences"}:
                raise TurnError(
                    "Open My Food Journey for favorites or My profile for Genie Memory. Which dish would you like to find?"
                )
            if direct == "confirm":
                if choosing:
                    reference = (None, meaning.count)
                elif pending:
                    approval = True
                else:
                    direct = "preview"
            elif direct == "pick":
                if not choosing:
                    raise TurnError("Which dish would you like me to find?")
                reference = (
                    dialogue.option_index(self.m, meaning.reference),
                    meaning.count,
                )
            elif direct in {"compare", "alternatives", "plan"}:
                special = direct
            if direct == "set" and not meaning.count:
                raise TurnError("What quantity would you like?")
            if direct == "order" and (meaning.category or meaning.filters.cuisine):
                direct = "search"
            if direct == "order" and not (
                meaning.filters.dish_name or meaning.filters.query
            ):
                if meaning.filters.restaurant_name or re.search(r"\bfrom ", t):
                    direct = "search"
                else:
                    raise TurnError("Which dish should I add?")
            if direct in {
                "order",
                "pick",
                "set",
                "remove",
                "increase",
                "replace",
            } and re.search(
                r"\b(?:if|unless|maybe|never|don['’]?t|not|nahi|mat|vaddu)\b|नहीं|వద్దు",
                t,
            ):
                raise TurnError("No change made. Which item should I change?")
            self.m["limits"] = merge(
                self.m.get("limits", {}), dialogue.constraints(t, meaning.filters)
            )
        if reference and reference[0] == 0:
            if self.m.get("plans"):
                self.emit("plans", self.m["plans"])
            else:
                self.emit("choices", self.m.get("options", []))
            return {
                "action": "clarify",
                "reply": "More than one option fits. Which number do you mean?",
            }
        if reference and choosing and self.m.get("plans"):
            idx, n = reference
            if n or (not idx and len(self.m["plans"]) != 1):
                return {"action": "which_plan"}
            return {"action": "accept_plan", "text": f"add plan {idx or 1}"}
        if (
            not choosing
            and (reference or approval or t in YES)
            and not t.startswith("make ")
        ):
            pending = self.m.get("pending")
            if pending:
                preview = pending.get("review")
                if not preview or datetime.fromisoformat(
                    pending["expires_at"]
                ) <= datetime.now(UTC):
                    self.emit("_blocked", "EXPIRED")
                    raise TurnError("Approval expired. Request a fresh preview.")
                cart = await self.tools.call("view_cart")
                if cart["version"] != preview["cart"]["version"]:
                    raise TurnError("Cart changed. Request a fresh preview.")
                self.emit("cart", cart)
                self.emit("preview", preview)
                self.emit(
                    "confirmation_required",
                    {
                        "stage": 2
                        if preview["status"] == "SECOND_CONFIRMATION_REQUIRED"
                        else 1
                    },
                )
                return {
                    "action": "clarify",
                    "reply": "Voice cannot approve checkout. Review and use the confirmation button."
                    if self.voice
                    else "Please review and use the confirmation button.",
                }
            if t not in YES and t != "order":
                raise TurnError("Which dish would you like to order?")
        if special:
            self.m.pop("pending", None)
            return {"action": special}
        self.m.pop("revision", None)
        self.m.pop("spec", None)
        if self.m.pop("plans", None):
            self.m["phase"] = "BROWSING"
        if self.m.get("phase") == "AWAITING_SELECTION":
            choices = self.m["choices"]
            selected = None
            phrase = re.sub(
                r"^(?:add|order|i'll take|i’ll take|choose) (?:the )?", "", t
            )
            if reference:
                index, _ = reference
                if index:
                    idx = int(index) - 1
                    selected = choices[idx] if idx < len(choices) else None
                else:
                    selected = self.m.get("recommended")
            else:
                matching = [
                    d
                    for d in choices
                    if phrase in {d["name"].casefold(), d["id"].lower()}
                ]
                if len(matching) == 1:
                    selected = matching[0]
                elif not matching and t not in {
                    "that one",
                    "this one",
                    "one of those",
                    "yes?",
                }:
                    self.m.pop("recommended", None)
                    self.m["phase"] = "BROWSING"
            if selected:
                self.m.pop("recommended", None)
                return {
                    "action": "pick",
                    "selected": selected,
                    "count": (reference and reference[1])
                    or self.m.get("selection_count", 1),
                }
            if self.m["phase"] == "AWAITING_SELECTION":
                self.emit("choices", self.m["options"])
                return {
                    "action": "clarify",
                    "reply": "Which dish would you like? Pick a card or give its position.",
                }
        action = direct
        if action == "approve":
            return {"action": action}
        if action == "ambiguous":
            self.m.pop("pending", None)
            self.m["phase"] = "CART_READY"
            self.m["limits"] = merge(self.m.get("limits", {}), extract(t))
        elif action != "approve":
            self.m.pop("pending", None)
        if action in {"decline", "ambiguous", "cart", "track", "cancel", "clear"}:
            return {"action": action}
        self.m["limits"] = merge(self.m.get("limits", {}), extract(t))
        if t in {"my usual", "suggest my usual", "show my usual"}:
            return {"action": "usual"}
        if action == "usual":
            return {"action": action}
        if action == "increase":
            action = "set"
        if action in {"preview", "set", "remove", "replace"}:
            return {"action": action}
        if t in {
            "something nice",
            "something",
            "hi",
            "hello",
            "food",
            "order food",
            "order something",
            "surprise me",
        }:
            return {"action": "ask_item", "reply": "What dish or cuisine sounds good?"}
        if action == "order" and re.fullmatch(
            r"(?:order|add) (?:it|that|this|the first one)", t
        ):
            raise TurnError("Which dish would you like to order?")
        if re.fullmatch(r"(?:add|order) d[0-9]+", t):
            raise TurnError("Please select a current recommendation.")
        filters = local_search(t.rstrip("?"))
        product = filters.get("query", "")
        if self.meaning:
            filters = self.meaning.filters.model_dump(
                include={"dish_name", "restaurant_name", "query", "cuisine", "sort"},
                exclude_unset=True,
            )
        # Keep a specific biryani request if the provider reduced it to its category.
        if re.fullmatch(
            r"(?:paneer|mutton|egg|dum|(?:hyderabadi )?chicken) biryani", product
        ):
            filters.pop("query", None)
            filters["dish_name"] = product
        # Preserve explicit categories even if model arguments omit the cuisine.
        for category in (
            "Italian",
            "Mexican",
            "Thai",
            "Japanese",
            "Desserts",
            "Chinese",
            "North Indian",
            "South Indian",
            "Street Food",
            "Healthy",
            "Seafood",
        ):
            if re.search(r"\b" + category.lower().rstrip("s") + r"s?\b", t):
                filters["cuisine"] = category
                if filters.get("query", "").casefold().rstrip(
                    "s"
                ) == category.lower().rstrip("s"):
                    filters.pop("query")
                break
        store = re.search(
            r"\bfrom\s+([^,;.!?]+?)(?=,|;|$|\s+(?:under|within|without)\b)", t
        )
        if (
            store
            and action in {"order", "search"}
            and not store[1].startswith(("the ", "a "))
        ):
            filters["restaurant_name"] = store[1]
            if "from" in filters.get("query", ""):
                filters["query"] = filters["query"].split("from")[0].strip()
        if action in {"search", "order"}:
            self.section = dialogue.resolve_section(t, filters, self.meaning)
            self.m["section"] = self.section
            if self.section:
                action = "search"
        if "cheapest" in t:
            filters["sort"] = "price"
        if "less spicy" in t:
            previous = self.m.get("choices") or []
            if previous:
                filters["max_spice"] = previous[0]["spice_level"] - 1
            else:
                return {"action": "milder"}
        if not filters and self.m["limits"] == Limits().model_dump():
            raise TurnError("What dish or cuisine should I look for?")
        return {"action": action, "filters": filters}

    async def lookup(self, s):
        action = s["action"]
        if action in {
            "ask_item",
            "clarify",
            "approve",
            "decline",
            "ambiguous",
            "track",
            "cancel",
        }:
            return {}
        cart = await self.tools.call("view_cart")
        self.emit("cart", cart)
        self.stamp = concierge.snapshot(self, cart)
        self.m["phase"] = "CART_READY" if cart["lines"] else "BROWSING"
        if action == "preview" and not cart["lines"]:
            return {
                "cart": cart,
                "reply": "Your cart is empty. What would you like to eat?",
            }
        if action in {"set", "remove", "replace"} and self.meaning:
            request = self.meaning
            line = dialogue.cart_line(
                cart["lines"],
                request.reference,
                request.filters.dish_name or request.filters.query,
                self.m.get("focus"),
            )
            self.edit_line = line
            if request.action == "increase":
                request.count = line["quantity"] + (request.count or 1)
                if request.count > 99:
                    raise TurnError("Choose a quantity from 1 to 99.")
        if action in {"plan", "revise", "revised"}:
            return await concierge.plans(self, s["text"], cart, action)
        if action == "accept_plan":
            return await concierge.accept(self, s["text"], cart)
        if action == "which_plan":
            self.m["phase"] = "AWAITING_SELECTION"
            self.emit("plans", self.m["plans"])
            return {
                "reply": "Which plan should I add? Choose its number to preview it."
            }
        if action == "compare":
            return await concierge.compare(self, s["text"], cart)
        if action == "alternatives":
            if self.m.get("spec"):
                if "cheaper" in s["text"] and self.m.get("plans"):
                    spec = self.m["spec"]
                    spec["goal"] = "cost"
                    spec["limits"]["max_total"] = max(
                        0, self.m["plans"][0]["total"] - 1
                    )
                    self.m["revision"] = spec
                    return await concierge.plans(self, s["text"], cart, "revised")
                return {
                    "reply": "Which meal requirement would you like to change? Please specify the diners, budget and components."
                }
            self.section = self.m.get("section")
            self.m.pop("plans", None)
            self.m["limits"] = merge(self.m.get("limits", {}), extract(s["text"]))
            return await concierge.alternatives(
                self,
                s["text"],
                cart,
                merge(cart["limits"], Limits(**self.m["limits"])),
                1,
                [],
            )
        if action == "pick":
            if self.stamp != self.m.get("offer_stamp"):
                raise TurnError(
                    "Your cart or profile changed. Refresh the choices first."
                )
            selected = s["selected"]
            menu = await self.tools.call(
                "get_menu",
                restaurant_id=selected["restaurant_id"],
                **self.m.get("limits", {}),
            )
            if selected not in menu["dishes"]:
                raise TurnError("This dish changed. Please search again.")
        if action == "clarify_cart":
            return {
                "reply": "What would you like to add to your cart?"
                if cart["lines"]
                else "What dish or cuisine sounds good?"
            }
        if action == "usual":
            self.m["choices"] = []
            if not self.m.get("order_id"):
                raise TurnError(
                    "No completed order here yet. Which dish would you like?"
                )
            last = await self.tools.call("track_order", order_id=self.m["order_id"])
            if last["status"] != "DELIVERED":
                raise TurnError(
                    "Your latest order here wasn't delivered yet. What would you like?"
                )
            menu = await self.tools.call(
                "get_menu",
                restaurant_id=last["restaurant_id"],
                **merge(cart["limits"], Limits(**self.m["limits"])),
            )
            ids = {line["dish_id"] for line in last["lines"]}
            choices = [d for d in menu["dishes"] if d["id"] in ids][:3]
            if not choices:
                raise TurnError(
                    "That order doesn't match current availability or limits. What else sounds good?"
                )
            self.m["choices"] = choices
            self.offer(
                [{"restaurant": menu["restaurant"], "match": d} for d in choices],
            )
            return {
                "reply": "These match your last delivery here. Would you like to add one?"
            }
        if action not in {"search", "order", "milder", "replace"}:
            return {"cart": cart}
        filters = {
            **merge(cart["limits"], Limits(**self.m["limits"])),
            **s.get("filters", {}),
        }
        if action == "milder":
            line = find_line("make it", cart, self.m.get("focus"))
            filters["max_spice"] = line["dish"]["spice_level"] - 1
        if action == "replace":
            line = (
                self.edit_line
                if self.meaning
                else find_line(s["text"].split(" for ")[0], cart, self.m.get("focus"))
            )
            old = line["dish"]
            if "cheaper" in s["text"]:
                filters.update(max_price=old["price"] - 1, sort="price")
            elif "less spicy" in s["text"]:
                filters["max_spice"] = old["spice_level"] - 1
            else:
                raise TurnError("Would you prefer a cheaper or less spicy replacement?")
        if "less spicy" in s["text"]:
            # A new spice preference may replace an earlier preference during discovery.
            filters["min_spice"] = cart["limits"]["min_spice"]
            filters["max_spice"] = min(
                filters["max_spice"],
                cart["limits"]["max_spice"],
                self.m["limits"]["max_spice"],
            )
            if filters["max_spice"] >= filters["min_spice"]:
                self.m["limits"].update(
                    min_spice=filters["min_spice"], max_spice=filters["max_spice"]
                )
        if filters.get("max_spice", 5) < 0:
            raise TurnError("That dish is already at the lowest spice level.")
        n = quantity(s["text"]) or (self.meaning and self.meaning.count) or 1
        if self.section or action == "order" or (action == "search" and n > 1):
            caps = [
                v for v in (filters.get("max_total"), cart["budget"]) if v is not None
            ]
            if caps:
                filters["max_price"] = max(0, (min(caps) - cart["total"]) // n)
        prefs = (
            self.preferences
            if action == "search"
            and not filters.get("sort")
            and not re.search(
                r"cheapest|fastest|nearest|highest|less spicy|cheaper", s["text"]
            )
            else {}
        )
        influence = []
        requested = (filters.get("dish_name") or filters.get("query", "")).casefold()
        prefer_exact = bool(requested and "sort" not in filters)
        if self.section and cart["restaurant"]:
            if cart["restaurant"]["cuisine"] != self.section:
                return {
                    "reply": f"Your cart is tied to {cart['restaurant']['name']}, which does not list {self.section}. Only one restaurant can be used per order. Finish or clear this cart first?"
                }
            filters["restaurant_name"] = cart["restaurant"]["name"]
        if cart["restaurant"] and action in {"replace", "order"}:
            stores = [cart["restaurant"]]
        else:
            found = await self.tools.call("search_restaurants", **filters)
            matches = found["restaurants"]
            if (
                prefs
                and matches
                and not filters.get("cuisine")
                and not filters.get("restaurant_name")
            ):
                ordered = sorted(
                    matches,
                    key=lambda x: (
                        x["restaurant"]["cuisine"] not in prefs["cuisines"],
                        x["match"]["id"] not in prefs["favorites"],
                        x["match"]["id"] not in prefs["usual"],
                    ),
                )
                if ordered[0] != matches[0]:
                    influence.append("restaurant")
                matches = ordered
            if prefer_exact:
                matches.sort(key=lambda x: x["match"]["name"].casefold() != requested)
            stores = [m["restaurant"] for m in matches]
        self.m["choices"] = []
        if not stores:
            # Only suggest alternatives verified under all the same hard constraints.
            hard = {
                k: v
                for k, v in filters.items()
                if k in Limits.model_fields or k == "max_price"
            }
            reasons = self.tools.reasons
            if self.section:
                if requested:
                    return await concierge.alternatives(
                        self, s["text"], cart, filters, n, reasons
                    )
                detail = ", ".join(reasons)
                if "budget" in reasons and "max_price" in filters:
                    detail += (
                        f" (₹{filters['max_price']} available per serving after cart)"
                    )
                self.m.update(options=[], choices=[], recommended=None)
                return {
                    "reply": f"No eligible {self.section} options ({detail}). Would you like to explore a different category?"
                }
            if (
                action in {"order", "search"}
                and n > 1
                and filters.get("max_price") is not None
            ):
                candidates = await self.tools.call(
                    "search_restaurants",
                    **{k: v for k, v in hard.items() if k != "max_price"},
                    sort="price",
                    limit=1,
                )
                if (
                    candidates["restaurants"]
                    and candidates["restaurants"][0]["match"]["price"]
                    > filters["max_price"]
                ):
                    self.emit(
                        "alternative",
                        {
                            "request": s["text"],
                            "reason": "quantity exceeds budget",
                            "change": "choose fewer units",
                        },
                    )
                    cap = min(caps)
                    return {
                        "reply": f"No eligible match. Even the cheapest eligible serving costs ₹{candidates['restaurants'][0]['match']['price']}, so {n} servings exceed the ₹{cap} budget with this cart. Would you like fewer servings?"
                    }
            return await concierge.alternatives(
                self, s["text"], cart, filters, n, reasons
            )
        store = stores[0]
        menu = await self.tools.call(
            "get_menu", restaurant_id=store["id"], **{"sort": "price", **filters}
        )
        if prefs:
            level = (
                prefs["spice"]
                if filters.get("min_spice", 0) == 0 and filters.get("max_spice", 5) == 5
                else None
            )
            ordered = sorted(
                menu["dishes"],
                key=lambda d: (
                    d["id"] not in prefs["favorites"],
                    abs(d["spice_level"] - level) if level is not None else 0,
                    d["id"] not in prefs["usual"],
                ),
            )
            if ordered[:3] != menu["dishes"][:3]:
                influence.append("menu")
            menu["dishes"] = ordered
        if prefer_exact:
            menu["dishes"].sort(key=lambda d: d["name"].casefold() != requested)
        self.emit(
            "_criteria",
            {
                "sort": filters.get("sort", "price"),
                "store_sort": None
                if cart["restaurant"] and action in {"replace", "order"}
                else filters.get("sort", "rating"),
                "cuisine": filters.get("cuisine"),
                "quantity": n,
                "memory": influence,
                "exact": prefer_exact
                and any(d["name"].casefold() == requested for d in menu["dishes"]),
            },
        )
        choices = menu["dishes"][:3]
        if not choices:
            return await concierge.alternatives(
                self, s["text"], cart, filters, n, ["no match at this restaurant"]
            )
        self.m["choices"] = choices
        options = [{"restaurant": store, "match": d} for d in choices]
        # A broad discovery query can otherwise show three sizes at the same price.
        if (
            action == "search"
            and not requested
            and not cart["restaurant"]
            and not filters.get("restaurant_name")
            and len({d["price"] for d in choices}) == 1
        ):
            prices = {choices[0]["price"]}
            varied = options[:1]
            for match in matches:
                price = match["match"]["price"]
                if price not in prices:
                    varied.append(match)
                    prices.add(price)
                if len(varied) == 3:
                    break
            if len(varied) > 1:
                options = varied
                self.m["choices"] = [x["match"] for x in options]
                self.emit(
                    "_criteria",
                    {"varied": True, "quantity": n, "cuisine": filters.get("cuisine")},
                )
        d = choices[0]
        if action in {"search", "milder"}:
            self.offer(options, focused=True, count=n)
            return {
                "cart": cart,
                "reply": (f"From the {self.section} category. " if self.section else "")
                + f"{d['name']} at {store['name']} is ₹{d['price']} with a {d['eta_minutes']}-minute estimate. Add it to your cart and prepare checkout?",
            }
        self.m["offer_stamp"] = self.stamp
        self.emit("choices", options)
        return {"cart": cart, "selected": d}

    async def edit(self, s):
        if s.get("reply") or s["action"] not in {
            "order",
            "pick",
            "replace",
            "set",
            "remove",
            "clear",
        }:
            return {}
        action = s["action"]
        args = {
            "expected_version": s["cart"]["version"],
            "limits": self.m.get("limits", {}),
            "idempotency_key": self.key,
        }
        if action in {"set", "replace", "remove"}:
            line = (
                self.edit_line
                if self.meaning
                else find_line(
                    s["text"].split(" for ")[0], s["cart"], self.m.get("focus")
                )
            )
            args.update(operation=action, dish_id=line["dish"]["id"])
            if action == "replace":
                args.update(
                    replace_dish_id=args["dish_id"],
                    dish_id=s["selected"]["id"],
                    quantity=line["quantity"],
                )
            if action == "set":
                n = (
                    self.meaning.count
                    if self.meaning
                    else quantity(re.sub(r"set d\d{4} to", "set to", s["text"]))
                )
                if n is None:
                    raise TurnError("How many would you like?")
                args["quantity"] = n
        elif action == "clear":
            args["operation"] = "clear"
        else:
            args.update(
                dish_id=s["selected"]["id"],
                quantity=quantity(s["text"])
                or (self.meaning and self.meaning.count)
                or s.get("count", 1),
            )
        cart = await self.tools.call("add_to_cart", **args)
        self.emit("cart", cart)
        self.m["focus"] = args.get("dish_id") if action != "remove" else None
        if not cart["lines"]:
            self.m.update(phase="BROWSING", limits={}, choices=[])
            return {"cart": cart, "reply": "Your cart is empty."}
        self.m["phase"] = "CART_READY"
        self.m.pop("options", None)
        return {"cart": cart}

    async def checkout(self, s):
        if s.get("reply"):
            return {}
        action = s["action"]
        if action == "ambiguous":
            return {
                "reply": "Your order hasn’t been placed. What would you like to change before reviewing it again?"
            }
        if action == "decline":
            self.emit("_declined", None)
            self.m.pop("pending", None)
            self.m["phase"] = "BROWSING"
            return {"reply": "Checkout stopped. Your cart has not been changed."}
        if action == "cart":
            return {"reply": f"Your cart total is ₹{s['cart']['total']}."}
        if action in {"track", "cancel"}:
            if not self.m.get("order_id"):
                raise TurnError("Which conversation did you place the order in?")
            order = await self.tools.call(
                action + "_order", order_id=self.m["order_id"]
            )
            self.emit("order_status", order)
            return {
                "reply": "Order status: "
                + order["status"].replace("_", " ").lower()
                + "."
            }
        if action == "approve":
            if self.voice or not dialogue.consent(self.original or s["text"]):
                raise TurnError("Which dish would you like to order?")
            pending = self.m.pop("pending", None)
            phase = self.m.get("phase")
            self.m["phase"] = "CART_READY"
            if not pending or phase not in {
                "AWAITING_CONFIRMATION",
                "AWAITING_SECOND_CONFIRMATION",
            }:
                self.emit("_blocked", "NO_APPROVAL")
                raise TurnError(
                    "There’s no active approval. Would you like to review your cart?"
                )
            if datetime.fromisoformat(pending["expires_at"]) <= datetime.now(UTC):
                self.emit("_blocked", "EXPIRED")
                raise TurnError(
                    "That approval expired. Please request a fresh preview."
                )
            data = await self.tools.call(
                "place_order", confirmation_id=pending["confirmation_id"]
            )
            if data["status"] == "PLACED":
                order = data["order"]
                self.m.update(
                    phase="ORDER_PLACED",
                    order_id=order["order_id"],
                    limits={},
                    focus=None,
                    choices=[],
                )
                self.emit("order_placed", order)
                self.emit("cart", await self.tools.call("view_cart"))
                return {
                    "reply": f"Order placed for ₹{order['total']}. Estimated delivery in {order['eta_minutes']} minutes."
                }
        else:
            data = await self.tools.call(
                "preview_order",
                expected_version=s["cart"]["version"],
                limits=self.m.get("limits", {}),
            )
        stage2 = data["status"] == "SECOND_CONFIRMATION_REQUIRED"
        self.m["phase"] = (
            "AWAITING_SECOND_CONFIRMATION" if stage2 else "AWAITING_CONFIRMATION"
        )
        self.m["pending"] = {
            "confirmation_id": data.pop("confirmation_id"),
            "expires_at": data["expires_at"],
            "review": data,
        }
        self.emit("cart", data["cart"])
        self.emit("preview", data)
        self.emit("confirmation_required", {"stage": 2 if stage2 else 1})
        prefix = (
            "This exceeds ₹2,000. Confirm again to place it."
            if stage2
            else "Review the items and address. Confirm with the button or type yes."
        )
        if action == "pick":
            prefix = f"Added {s['selected']['name']} to your cart. " + prefix
        if self.meaning and self.meaning.follow_up == "cart":
            prefix += f" Your total is ₹{data['cart']['total']}."
        return {"reply": prefix}

    async def run(self, text):
        graph = StateGraph(State)
        previous = START
        for node in (self.interpret, self.lookup, self.edit, self.checkout):
            graph.add_node(node.__name__, node)
            graph.add_edge(previous, node.__name__)
            previous = node.__name__
        graph.add_edge(previous, END)
        result = await graph.compile().ainvoke(
            {"text": clean(text)}, {"recursion_limit": 7}
        )
        return result["reply"]

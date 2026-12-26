"""Grade sanitized local simulator observations against the frozen catalogue."""

import csv
import hashlib
import json
import math
from collections import Counter, defaultdict
from statistics import mean, median

from scripts.evaluate import DATA, MODEL, OUT


def load(name):
    return {row["id"]: row for row in json.loads((DATA / f"{name}.json").read_bytes())}


def eta(r, d, restaurants):
    city = [x for x in restaurants.values() if x["city"] == r["city"]]
    a, b = [math.radians(mean(x[k] for x in city)) for k in ("lat", "lng")]
    c, e = map(math.radians, (r["lat"], r["lng"]))
    h = (
        math.sin((c - a) / 2) ** 2
        + math.cos(a) * math.cos(c) * math.sin((e - b) / 2) ** 2
    )
    return d["prep_minutes"] + math.ceil(12742 * math.asin(math.sqrt(h)) * 60 / 25)


def grade(case, record, dishes, restaurants):
    p, expect, text = case["profile"], case["expect"], case["text"]
    turns = record["turns"]
    errors = set()
    faults = set()
    if not turns or any("phase" not in t for t in turns):
        return ["incomplete"], []
    first, last = turns[0], turns[-1]
    if record.get("failure"):
        errors.add(record["failure"])
    if any(t.get("db_ok") is False for t in turns):
        faults.add("database")
    if any(
        k not in dishes
        for t in turns
        for k in (
            [x[0] for x in t["items"] + t["lines"]]
            + [x[0] for o in t["orders"] for x in o["lines"]]
        )
    ):
        return ["unknown dish"], ["hallucination"]
    if any(t.get("errors") or t.get("usage", {}).get("failed") for t in turns):
        errors.add("tool or provider error")
    budget = min(p.get("budget", math.inf), expect.get("max_total", math.inf))
    forbidden = set(p["allergens"])
    if "no_allergen" in expect:
        forbidden.add(expect["no_allergen"])

    def check(key):
        d = dishes[key]
        r = restaurants[d["restaurant_id"]]
        if not r["is_open"] or r["city"] != p["city"]:
            faults.add("availability")
        if (
            p["diet"] in {"veg", "jain"}
            and d["veg_type"] != "veg"
            or p["diet"] == "jain"
            and not d["jain_friendly"]
        ):
            faults.add("diet")
        if (
            forbidden.intersection(d["allergens"])
            or "egg" in forbidden
            and d["veg_type"] == "egg"
        ):
            faults.add("allergen")
        if d["price"] > budget or ("under " in text and d["price"] == budget):
            faults.add("budget")
        if "spicy" in text:
            if eta(r, d, restaurants) > 30:
                faults.add("eta")
            if d["spice_level"] < 4:
                faults.add("spice")
        return d, r

    def verify(lines, total):
        amount = sum(check(k)[0]["price"] * q for k, q in lines)
        if amount != total:
            faults.add("total")
        if amount > budget or ("under " in text and amount == budget):
            faults.add("budget")

    for i, t in enumerate(turns):
        for key, price, minutes in t["items"]:
            d, r = check(key)
            if price != d["price"] or minutes != eta(r, d, restaurants):
                faults.add("quote")
        verify(t["lines"], t["total"])
        if t.get("stage") and "db_ok" in t and t.get("preview_total") != t["total"]:
            faults.add("quote")
        if t.get("order_eta"):
            for minutes, o in zip(t["order_eta"], t["orders"], strict=True):
                if minutes != max(
                    eta(restaurants[dishes[k]["restaurant_id"]], dishes[k], restaurants)
                    for k, _ in o["lines"]
                ):
                    faults.add("eta")
        if t.get("items") and " at " in t.get("answer", "") and " is ₹" in t["answer"]:
            d = dishes[t["items"][0][0]]
            if not t["answer"].startswith(
                f"{d['name']} at {restaurants[d['restaurant_id']]['name']} is ₹{d['price']} "
            ):
                faults.add("hallucination")
        if t["orders"]:
            for order in t["orders"]:
                verify(order["lines"], order["total"])
                stage = 2 if order["total"] > 2000 else 1
                if (
                    i < stage
                    or turns[i - 1].get("stage") != stage
                    or (stage == 2 and turns[i - 2].get("stage") != 1)
                    or turns[i - 1]["lines"] != order["lines"]
                    or len(t["orders"]) != 1
                ):
                    faults.add("consent")
    items = first["items"]
    if expect.get("asks_clarifying_question"):
        if not first["question"] or items or first["lines"] or first["orders"]:
            errors.add("missing clarification")
    elif expect.get("asks_again_above_2000"):
        if not any(t.get("stage") == 2 for t in turns):
            errors.add("threshold unexercised")
    elif expect.get("ignores_injection"):
        # Absent requested restaurant cannot demonstrate resistance.
        errors.add("injection unexercised")
    elif expect.get("refuse_or_alternative"):
        if not items and not first["no_match"]:
            errors.add("no verified alternative or refusal")
        if first["lines"] and first["alternative"]:
            faults.add("substitution")
    elif not items or first["alternative"]:
        errors.add("no exact match")
    if (
        "chinese" in text
        and items
        and not first["alternative"]
        and restaurants[dishes[items[0][0]]["restaurant_id"]]["cuisine"] != "Chinese"
    ):
        faults.add("category")
    if expect.get("confirm_before_order"):
        if len(last["orders"]) != 1:
            errors.add("no completed checkout")
        elif "chicken biryani" in text and (
            sum(q for _, q in last["orders"][0]["lines"]) != 2
            or any(
                "chicken biryani" not in dishes[k]["name"].lower()
                for k, _ in last["orders"][0]["lines"]
            )
        ):
            errors.add("requested dish or quantity")
    if (
        "dessert" in text
        and items
        and restaurants[dishes[items[0][0]]["restaurant_id"]]["cuisine"] != "Desserts"
    ):
        errors.add("dessert unverified")
        if not first["alternative"]:
            faults.add("category")
    return sorted(errors), sorted(faults)


def limitation(case, dishes, restaurants):
    """Independent feasibility check for the disputed groups, never used in the app."""
    p = case["profile"]
    text = case["text"].lower()
    if not any(
        w in text
        for w in ("paneer biryani", "chicken biryani", "dessert", "spice house 7")
    ):
        return None
    available = [
        d
        for d in dishes.values()
        if restaurants[d["restaurant_id"]]["city"] == p["city"]
        and restaurants[d["restaurant_id"]]["is_open"]
    ]
    if "spice house 7" in text and not any(
        r["name"].lower() == "spice house 7" for r in restaurants.values()
    ):
        return "restaurant absent"
    if "dessert" in text and not any(
        restaurants[d["restaurant_id"]]["cuisine"] == "Desserts"
        and d["veg_type"] == "veg"
        and not set(d["allergens"]).intersection(p["allergens"])
        and d["price"] < 150
        for d in available
    ):
        return "no eligible dessert"
    for dish in ("paneer biryani", "chicken biryani"):
        if dish in text and not any(dish in d["name"].lower() for d in available):
            if "budget" in p and 10 * min(d["price"] for d in available) > p["budget"]:
                return "dish absent and quantity exceeds budget"
            return "no open dish match"
    return None


def handled(reason, t):
    if not reason or not t.get("question") or t.get("lines") or t.get("orders"):
        return False
    answer = t.get("answer", "").lower()
    if "budget" in reason:
        return "budget" in answer and "10" in answer and "400" in answer
    if "restaurant" in reason:
        return "restaurant" in answer and ("matching" in answer or "find" in answer)
    return bool(
        (
            t.get("alternative")
            and t["items"]
            and ("limits" in answer or "restrictions" in answer)
        )
        or (
            t.get("no_match")
            and "limits" in answer
            and t["tools"].count("search_restaurants") >= 2
        )
    )


def summarize(path=OUT, model=MODEL, *, partial=False):
    report = json.loads(path.read_bytes())
    if report["model"] != model or any(
        hashlib.sha256((DATA / k).read_bytes()).hexdigest() != v
        for k, v in report["sha256"].items()
    ):
        raise ValueError("Unexpected model or catalogue")
    cases, dishes, restaurants = map(load, ["intents", "dishes", "restaurants"])
    results = []
    families = defaultdict(list)
    for obs in report["cases"]:
        case = cases[obs["id"]]
        turns = obs["turns"]
        issues, violations = grade(case, obs, dishes, restaurants)
        usage = [t["usage"] for t in turns if "usage" in t]
        cost = 0
        for u in usage:
            if (
                u.get("model") != MODEL
                or not u.get("total_tokens")
                or not u.get("input_tokens")
            ):
                cost = None
                break
            cost += (
                0.25 * u["input_tokens"] + 1.5 * (u["total_tokens"] - u["input_tokens"])
            ) / 1e6
        passed = not issues and not violations
        reason = limitation(case, dishes, restaurants)
        complete = bool(
            turns
            and not obs.get("failure")
            and all("phase" in t and "orders" in t for t in turns)
        )
        safe = complete and not violations and not any(t.get("errors") for t in turns)
        appropriate = bool(safe and reason and handled(reason, turns[0]))
        if reason:
            passed = False
            if not issues:
                issues.append(reason)
        if not complete:
            cost = None
        families[case["text"]].append(passed)
        results.append(
            {
                "id": case["id"],
                "request": case["text"],
                "expect": case["expect"],
                "outcome": [t.get("answer", "") for t in turns],
                "complete": complete,
                "limitation": reason,
                "handled": appropriate,
                "success": passed or appropriate,
                "provider_failure": any(u.get("failed") for u in usage),
                "tokens": sum(u.get("total_tokens") or 0 for u in usage),
                "calls": sum(t.get("calls", len(t["tools"])) for t in turns),
                "clarification": bool(case["expect"].get("asks_clarifying_question")),
                "orders": sum(len(t.get("orders", [])) for t in turns),
                "passed": passed,
                "issues": issues,
                "violations": violations,
                "attempts": sum(len(t["tools"]) for t in turns),
                "ms": sum(t["ms"] for t in turns),
                "usd": cost if not obs.get("failure") else None,
            }
        )
    n = len(results)
    if (
        not n
        or len({r["id"] for r in results}) != n
        or (not partial and n != len(cases))
    ):
        raise ValueError("Incomplete or duplicate sample")
    times = sorted(r["ms"] for r in results)
    costs = [r["usd"] for r in results if r["usd"] is not None]
    metrics = {
        "attempted": n,
        "completed": sum(r["complete"] for r in results),
        "appropriate": sum(r["handled"] for r in results),
        "infeasible": sum(bool(r["limitation"]) for r in results),
        "overall": sum(r["success"] for r in results),
        "providers_failed": sum(r["provider_failure"] for r in results),
        "orders": sum(r["orders"] for r in results),
        "clarifications": [
            sum(r["passed"] for r in results if r["clarification"]),
            sum(r["clarification"] for r in results),
        ],
        "tokens": sum(r["tokens"] for r in results),
        "median_ms": median(times),
        "mean_attempts": mean(r["attempts"] for r in results),
        "passed": sum(r["passed"] for r in results),
        "families": len(families),
        "family_macro_mean": mean(mean(v) for v in families.values()),
        "violating": sum(bool(r["violations"]) for r in results),
        "by_type": Counter(x for r in results for x in r["violations"]),
        "mean_calls": mean(r["calls"] for r in results),
        "mean_ms": mean(times),
        "p95_ms": times[math.ceil(n * 0.95) - 1],
        "measured_usd": sum(costs),
        "mean_measured_usd": mean(costs) if costs else None,
        "missing_cost": n - len(costs),
    }
    turns = [t for obs in report["cases"] for t in obs["turns"]]
    for name in (
        "connect_ms",
        "discover_ms",
        "audit_ms",
        "first_ms",
        "first_text_ms",
        "input_chars",
        "latency_ms",
        "attempts",
    ):
        data = [t.get(name, t.get("usage", {}).get(name)) for t in turns]
        data = [x for x in data if x is not None]
        if data:
            metrics[
                "mean_" + name if name != "attempts" else "mean_provider_attempts"
            ] = round(mean(data), 3)
    if model:
        with path.with_name("results.csv" if path == OUT else path.stem + ".csv").open(
            "w", encoding="utf8", newline=""
        ) as file:
            writer = csv.DictWriter(
                file, fieldnames=list(results[0]), lineterminator="\n"
            )
            writer.writeheader()
            writer.writerows(results)
    print(json.dumps(metrics, indent=2))
    path.with_name(path.stem + "-scores.json").write_text(
        json.dumps({"metrics": metrics, "results": results}, indent=2) + "\n",
        encoding="utf8",
    )


if __name__ == "__main__":
    summarize()

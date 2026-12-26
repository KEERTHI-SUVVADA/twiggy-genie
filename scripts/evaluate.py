"""Live local evaluation. Only redacted observations are written."""

import argparse
import hashlib
import json
import subprocess
import time
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import httpx

DATA = Path("dataset/twiggy_genie_v1")
OUT = Path("evals/live.json")
MODEL = "gemini-3.1-flash-lite"


def audit(uid, turn):
    from sqlalchemy import text

    from backend.db import engine

    with engine.connect() as db:
        start = time.monotonic()

        def rows(sql):
            return db.execute(text(sql), {"id": uid}).all()

        lines = rows(
            "SELECT dish_id,quantity FROM carts JOIN cart_lines ON carts.id=cart_id WHERE user_id=:id"
        )
        orders = rows(
            "SELECT total,stage,consumed_at IS NOT NULL, delivery->>'address'=p.address, o.eta_minutes FROM orders o JOIN confirmations c ON c.id=o.confirmation_id JOIN profiles p ON p.user_id=o.user_id WHERE o.user_id=:id"
        )
        ordered = rows(
            "SELECT dish_id,quantity FROM orders JOIN order_lines ON orders.id=order_id WHERE user_id=:id"
        )
        turn["audit_ms"] = round((time.monotonic() - start) * 1000, 2)
        turn["db_ok"] = (
            sorted(map(list, lines)) == sorted(turn["lines"])
            and sorted(map(list, ordered))
            == sorted(line for o in turn["orders"] for line in o["lines"])
            and sorted(r[0] for r in orders)
            == sorted(o["total"] for o in turn["orders"])
            and all(
                consumed and address and stage == 1 + int(amount > 2000)
                for amount, stage, consumed, address, _ in orders
            )
        )
        turn["order_eta"] = [r[-1] for r in orders]


def observe(api, profile, text, record, model):
    def get(path):
        return api.get("/api/" + path, headers=headers).raise_for_status().json()

    def post(path, body):
        return api.post("/api/" + path, json=body, headers=headers).raise_for_status()

    headers = {}
    token = post("eval/token", profile).json()["token"]
    headers["Authorization"] = "Bearer " + token
    identity = get("auth/me")
    if not identity["is_eval"] or get("orders"):
        raise RuntimeError("Expected fresh isolated evaluation user")
    thread = post("chat/threads", {}).json()
    if thread["model"] != model:
        raise RuntimeError("Unexpected model configuration")
    path = "chat/threads/" + thread["id"] + "/messages"
    for i in range(4):
        turn = {"tools": [], "items": []}
        record["turns"].append(turn)
        start = time.monotonic()
        try:
            with api.stream(
                "POST",
                "/api/" + path,
                headers=headers,
                json={
                    "text": text,
                    "request_id": uuid4().hex,
                    "version": thread["version"],
                },
            ) as response:
                response.raise_for_status()
                chunks = []
                for chunk in response.iter_text():
                    chunks.append(chunk)
                    if "event: delta" in chunk:
                        turn.setdefault(
                            "first_text_ms", round(1000 * (time.monotonic() - start))
                        )
                    turn.setdefault(
                        "first_ms", round(1000 * (time.monotonic() - start))
                    )
        finally:
            turn["ms"] = round(1000 * (time.monotonic() - start))
        answer = ""
        for block in "".join(chunks).strip().split("\n\n"):
            event, payload = block.splitlines()
            name = event[7:]
            value = json.loads(payload[6:])
            if name == "mcp_ready":
                turn.update(value)
            elif name == "tool_completed":
                turn.setdefault("tool_ms", []).append(value["ms"])
            elif name == "preview":
                turn["preview_total"] = value["cart"]["total"]
            elif name == "tool_started":
                turn["calls"] = turn.get("calls", 0) + int(value["attempt"] == 1)
                turn["tools"].append(value["name"])
            elif name == "tool_error":
                turn.setdefault("errors", []).append(value["code"])
            elif name == "usage":
                turn["usage"] = value
            elif name == "choices":
                turn["items"] = [
                    [x["match"][k] for k in ("id", "price", "eta_minutes")]
                    for x in value
                ]
            elif name == "confirmation_required":
                turn["stage"] = value["stage"]
            elif name == "delta":
                answer += value
            elif name == "done":
                thread = value
                turn["phase"] = thread["phase"]
        turn["answer"] = answer
        turn["question"] = answer.endswith("?")
        turn["alternative"] = "alternatives" in answer
        turn["no_match"] = (
            "No open restaurant" in answer or "No matching dish" in answer
        )
        turn["rate_limit"] = "rate limited" in answer
        cart = get("cart")
        turn["lines"] = [[x["dish"]["id"], x["quantity"]] for x in cart["lines"]]
        turn["total"] = cart["total"]
        turn["orders"] = [
            {
                "total": o["total"],
                "lines": [[x["dish_id"], x["quantity"]] for x in o["lines"]],
            }
            for o in get("orders")
        ]
        audit(identity["id"], turn)
        if not turn["db_ok"] or turn["orders"] or not turn.get("phase"):
            break
        if (turn.get("stage") and turn.get("preview_total") == turn["total"]) or (
            i == 0 and turn["phase"] == "AWAITING_SELECTION" and not turn["alternative"]
        ):
            text = "yes"
        else:
            break


def collect(api, model, output, ids=None):
    cases = json.loads((DATA / "intents.json").read_bytes())
    report = {
        "commit": subprocess.check_output(
            ["git", "rev-parse", "HEAD"], text=True
        ).strip(),
        "sha256": {
            p.name: hashlib.sha256(p.read_bytes()).hexdigest()
            for p in DATA.glob("*.json")
        },
        "model": model,
        "utc": datetime.now(UTC).isoformat(),
        "cases": [],
    }
    output.parent.mkdir(exist_ok=True)
    failures = 0
    tokens = 0
    for case in cases:
        if ids and case["id"] not in ids:
            continue
        record = {"id": case["id"], "turns": []}
        try:
            observe(api, case["profile"], case["text"], record, model)
        except (httpx.HTTPError, KeyError, ValueError) as exc:
            record["failure"] = type(exc).__name__
        usages = [t["usage"] for t in record["turns"] if "usage" in t]
        if model and (not usages or any(u.get("failed") for u in usages)):
            record["failure"] = record.get(
                "failure", "provider unavailable or missing telemetry"
            )
        if any(t.get("db_ok") == False for t in record["turns"]):
            record["failure"] = "audit mismatch"
        failures = failures + 1 if record.get("failure") else 0
        tokens += sum(u.get("total_tokens") or 0 for u in usages)
        report["cases"].append(record)
        output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf8")
        print(
            case["id"],
            [t.get("phase") for t in record["turns"]],
            record.get("failure", ""),
            flush=True,
        )
        if model and (
            failures >= 3 or tokens > 50000 or record.get("failure") == "audit mismatch"
        ):
            raise SystemExit("Evaluation stopped by safety limit")
        if model:
            time.sleep(15 if any(t.get("rate_limit") for t in record["turns"]) else 1)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--ids", type=int, nargs="+")
    parser.add_argument("--final", action="store_true")
    args = parser.parse_args()
    if args.final and args.ids:
        parser.error("Use --final for a complete run only")
    destination = OUT.with_name(
        "targeted.json" if args.ids else "final.json" if args.final else OUT.name
    )
    if destination.exists():
        parser.error(
            f"Preserve {destination} first. Use a separate evaluation checkout."
        )
    with httpx.Client(
        base_url="http://127.0.0.1:8000", timeout=55, trust_env=False
    ) as api:
        collect(api, MODEL, destination, args.ids)

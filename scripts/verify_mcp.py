"""Exercise the live simulated ordering flow with a disposable evaluation account."""

import asyncio
import json
import sys

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

NAMES = {
    "search_restaurants",
    "get_menu",
    "add_to_cart",
    "view_cart",
    "preview_order",
    "place_order",
    "track_order",
    "cancel_order",
}


async def verify(base):
    async with httpx.AsyncClient(base_url=base, timeout=30, trust_env=False) as http:
        response = await http.post(
            "/api/eval/token",
            json={
                "diet": "veg",
                "allergens": ["peanut"],
                "city": "Bengaluru",
                "budget": 500,
            },
        )
        response.raise_for_status()
        token = response.json()["token"]
        second = (
            await http.post(
                "/api/eval/token",
                json={
                    "diet": "veg",
                    "allergens": ["peanut"],
                    "city": "Bengaluru",
                    "budget": 500,
                },
            )
        ).json()["token"]
        assert second != token
        http.headers["Authorization"] = "Bearer " + token
        async with (
            streamable_http_client(base + "/mcp", http_client=http) as (
                read,
                write,
                _,
            ),
            ClientSession(read, write) as client,
        ):
            init = await client.initialize()
            assert init.capabilities.tools
            tools = (await client.list_tools()).tools
            assert len(tools) == 8 and {t.name for t in tools} == NAMES
            assert all(
                t.inputSchema["type"] == "object" and t.outputSchema for t in tools
            )
            assert (await client.call_tool("place_order", {})).isError
            print(
                "Negotiated",
                init.protocolVersion,
                "with",
                init.serverInfo.name,
                "and eight tools",
            )

            async def call(name, **args):
                res = await client.call_tool(name, args)
                assert not res.isError, name
                assert json.loads(res.content[0].text) == res.structuredContent
                return res.structuredContent

            found = await call("search_restaurants", dish_name="dosa")
            rid = found["restaurants"][0]["restaurant"]["id"]
            menu = await call("get_menu", restaurant_id=rid)
            dish = next(
                d
                for d in menu["dishes"]
                if d["id"] == found["restaurants"][0]["match"]["id"]
            )
            cart = await call("add_to_cart", dish_id=dish["id"])
            assert cart == await call("view_cart")
            print(
                rid,
                dish["id"],
                dish["name"],
                "INR",
                cart["total"],
                "ETA",
                cart["eta_minutes"],
            )
            preview = await call("preview_order")
            assert preview["cart"] == cart and cart["total"] == dish["price"] <= 500
            # Synthetic test approval for this exact disposable fixture only.
            placed = await call(
                "place_order", confirmation_id=preview["confirmation_id"]
            )
            oid = placed["order"]["order_id"]
            assert (
                await client.call_tool(
                    "place_order", {"confirmation_id": preview["confirmation_id"]}
                )
            ).isError
            async with (
                httpx.AsyncClient(
                    headers={"Authorization": "Bearer " + second}, trust_env=False
                ) as other,
                streamable_http_client(base + "/mcp", http_client=other) as (r, w, _),
                ClientSession(r, w) as isolated,
            ):
                await isolated.initialize()
                assert not (
                    await isolated.call_tool("view_cart", {})
                ).structuredContent["lines"]
                assert (
                    await isolated.call_tool("track_order", {"order_id": oid})
                ).isError
            tracked = await call("track_order", order_id=oid)
            cancelled = await call("cancel_order", order_id=oid)
            assert cancelled["status"] == "CANCELLED"
            print("Tracked", tracked["status"], "then", cancelled["status"])


if __name__ == "__main__":
    asyncio.run(
        verify(
            sys.argv[1].rstrip("/") if len(sys.argv) > 1 else "http://127.0.0.1:8000"
        )
    )

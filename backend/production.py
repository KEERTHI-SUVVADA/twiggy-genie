"""Production-only HTTP boundary. Never log headers, bodies or raw URLs."""

import asyncio
import json
import os
import time
from urllib.parse import urlsplit

from fastapi.middleware.cors import CORSMiddleware
from starlette.datastructures import Headers
from starlette.responses import JSONResponse

from backend.db import engine
from backend.operations import consume


def origins(name):
    values = [v.strip() for v in os.getenv(name, "").split(",") if v.strip()]
    for value in values:
        url = urlsplit(value)
        if (
            url.scheme != "https"
            or not url.hostname
            or "*" in value
            or url.username
            or value != "https://" + url.netloc
        ):
            raise RuntimeError("Expected explicit HTTPS origins for " + name)
    return values


def configure(app):
    hosts = [
        v.strip().lower()
        for v in os.getenv("MCP_ALLOWED_HOSTS", "").split(",")
        if v.strip()
    ]
    cors = origins("CORS_ALLOWED_ORIGINS")
    mcp = origins("MCP_ALLOWED_ORIGINS")
    if not hosts or any("*" in h or "/" in h for h in hosts) or not cors:
        raise RuntimeError("Configure exact hosts and CORS origins")
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(set(cors + mcp)),
        allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
        allow_headers=[
            "Authorization",
            "Content-Type",
            "Mcp-Protocol-Version",
            "Mcp-Session-Id",
        ],
        expose_headers=["Mcp-Session-Id", "Retry-After"],
    )
    app.add_middleware(Boundary, hosts=hosts, cors=cors, mcp=mcp)


class Boundary:
    def __init__(self, app, hosts, cors, mcp):
        self.app, self.hosts, self.cors, self.mcp = app, hosts, cors, mcp

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        path = scope["path"]
        headers = Headers(scope=scope)

        async def deny(code, detail):
            await JSONResponse(
                {"detail": detail}, code, headers={"Cache-Control": "no-store"}
            )(scope, receive, send)

        host = headers.get("host", "").lower()
        if len(headers.getlist("host")) != 1 or host not in self.hosts:
            return await deny(421, "Host not allowed")
        allowed = self.mcp if path.startswith("/mcp") else self.cors
        if any(origin not in allowed for origin in headers.getlist("origin")):
            return await deny(403, "Origin not allowed")
        started = False

        async def output(message):
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
                print(
                    json.dumps(
                        {
                            "event": "response",
                            "service": "mcp" if path == "/mcp" else "api",
                            "status": message["status"],
                            "headers_ms": round(1000 * (time.monotonic() - start)),
                        }
                    ),
                    flush=True,
                )
            await send(message)

        start = time.monotonic()
        try:
            async with asyncio.timeout(65):
                data = bytearray()
                async with asyncio.timeout(10):
                    while True:
                        msg = await receive()
                        if msg["type"] == "http.disconnect":
                            return
                        if len(data) + len(msg.get("body", b"")) > 65536:
                            return await deny(413, "Request too large")
                        data.extend(msg.get("body", b""))
                        if not msg.get("more_body"):
                            break
                sent = False

                async def replay():
                    nonlocal sent
                    if sent:
                        return await receive()
                    sent = True
                    return {
                        "type": "http.request",
                        "body": bytes(data),
                        "more_body": False,
                    }

                await self.app(scope, replay, output)
        except TimeoutError:
            if not started:
                await deny(504, "Request timed out")
        except Exception:  # noqa: BLE001
            print('{"event":"request_failed"}', flush=True)
            if not started:
                await deny(500, "Service unavailable")


def quota(group, identity, setting, default, seconds=60):
    if os.getenv("APP_ENV") != "production":
        return True
    with engine.begin() as db:
        return consume(
            db, group, identity, int(os.getenv(setting, str(default))), seconds
        )

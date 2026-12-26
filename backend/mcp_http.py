"""Stateless Streamable HTTP at one exact ASGI route."""

import os
from contextlib import asynccontextmanager

from anyio import to_thread
from fastapi import HTTPException
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from mcp.server.transport_security import TransportSecuritySettings
from starlette.datastructures import Headers
from starlette.responses import JSONResponse, Response

from backend import auth
from backend.db import engine
from backend.lifecycle import managed_worker
from backend.mcp_tools import server


def configured(name, default):
    return [
        item.strip() for item in os.getenv(name, default).split(",") if item.strip()
    ]


@asynccontextmanager
async def lifespan(app):
    security = TransportSecuritySettings(
        allowed_hosts=configured(
            "MCP_ALLOWED_HOSTS",
            "localhost,localhost:*,127.0.0.1,127.0.0.1:*,[::1]:*,api:8000",
        ),
        allowed_origins=configured(
            "MCP_ALLOWED_ORIGINS", "http://localhost:6274,http://127.0.0.1:6274"
        ),
    )

    def manager(as_json):
        return StreamableHTTPSessionManager(
            server, stateless=True, json_response=as_json, security_settings=security
        )

    app.state.json_mcp = manager(True)
    app.state.stream_mcp = manager(False)
    try:
        async with (
            app.state.json_mcp.run(),
            app.state.stream_mcp.run(),
            managed_worker(app),
        ):
            yield
    finally:
        engine.dispose()


def verify(token):
    with engine.connect() as db:
        return auth.authenticate(db, token).user_id


class MCPTransport:
    async def __call__(self, scope, receive, send):
        headers = Headers(scope=scope)
        values = headers.getlist("authorization")
        scheme, _, token = (
            values[0].partition(" ") if len(values) == 1 else ("", "", "")
        )
        try:
            if scheme.lower() != "bearer" or not token or not token.isascii():
                raise HTTPException(401)
            uid = await to_thread.run_sync(verify, token)
        except HTTPException:
            return await JSONResponse(
                {"code": "UNAUTHORIZED"}, 401, headers={"WWW-Authenticate": "Bearer"}
            )(scope, receive, send)
        except Exception:  # noqa: BLE001 - never return verifier or database diagnostics
            return await JSONResponse({"code": "AUTH_UNAVAILABLE"}, 503)(
                scope, receive, send
            )
        if scope["method"] != "POST":
            # No server-initiated stream or session resource in stateless mode.
            return await Response(status_code=405, headers={"Allow": "POST"})(
                scope, receive, send
            )
        clean = dict(
            scope,
            state={**scope.get("state", {}), "twiggy_uid": uid},
            headers=[
                (k, v)
                for k, v in scope["headers"]
                if k not in (b"authorization", b"mcp-session-id")
            ],
        )
        state = scope["app"].state
        manager = (
            state.stream_mcp
            if "text/event-stream" in headers.get("accept", "")
            else state.json_mcp
        )
        await manager.handle_request(clean, receive, send)

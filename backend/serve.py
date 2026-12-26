"""Render web process. Use the platform port for internal HTTP too."""

import logging
import os

import uvicorn

if __name__ == "__main__":
    port = int(os.getenv("PORT", "8000"))
    os.environ.setdefault("APP_ENV", "production")
    os.environ.setdefault("GENIE_MCP_URL", f"http://127.0.0.1:{port}/mcp")
    if os.getenv("RENDER_EXTERNAL_HOSTNAME"):
        host = os.environ["RENDER_EXTERNAL_HOSTNAME"]
        os.environ["MCP_ALLOWED_HOSTS"] = f"{host},127.0.0.1:{port}"
    logging.disable(logging.CRITICAL)
    print('{"event":"web_start"}', flush=True)
    try:
        uvicorn.run(
            "backend.main:app",
            host="0.0.0.0",
            port=port,
            access_log=False,
            log_config=None,
            proxy_headers=False,
            timeout_keep_alive=10,
            timeout_graceful_shutdown=45,
        )
    except Exception:  # noqa: BLE001
        raise SystemExit(
            "Web startup failed. Check environment and database readiness."
        ) from None

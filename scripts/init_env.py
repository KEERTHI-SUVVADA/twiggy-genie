"""Create local development credentials once, without overwriting an existing file."""

import secrets
from pathlib import Path

if __name__ == "__main__":
    root = Path(__file__).resolve().parents[1]
    template = (root / ".env.example").read_text(encoding="utf8")
    with (root / ".env").open("x", encoding="utf8") as f:
        f.write(
            template.replace(
                "POSTGRES_PASSWORD=", "POSTGRES_PASSWORD=" + secrets.token_hex(24)
            ).replace("JWT_SECRET=", "JWT_SECRET=" + secrets.token_hex(48))
        )

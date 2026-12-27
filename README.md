# Twiggy Genie

Twiggy Genie is a simulated food ordering assistant. Obtain organizer permission before using the data. Dataset files are excluded. Authorized participants should obtain the original files privately through the organizer’s participant dashboard. Place only restaurants.json and dishes.json in the ignored dataset/twiggy_genie_v1/ directory. Keep archives and any evaluation inputs outside the repository. Do not publish organizer data or access links. Obtain permission before hosted use.

## Architecture

React and Vite communicate with FastAPI over JSON and server-sent events. LangGraph uses authenticated Streamable HTTP MCP for commerce. PostgreSQL holds user profiles, carts, confirmation state and simulated orders. The backend enforces dietary restrictions, listed allergens, budgets and single-restaurant carts. The integrated lifecycle simulator catches up after restarts. Category searches stay within the delivery city. When a requested category is unavailable, try a different category.

## Local setup

Use Python 3.12 with a fresh virtual environment and Docker Compose. Run from the project root.

    python -m pip install -r backend/requirements.txt
    python -m scripts.dataset
    python -m scripts.init_env
    docker compose up --build

Alternatively use PostgreSQL, configure DATABASE_URL in the generated private .env and set INTEGRATED_WORKER=1. Run python -m scripts.release then python -m uvicorn backend.main:app. In frontend use Node 22.12+ and run npm ci then npm run dev. Keep the model key empty for local deterministic mode. Open http://127.0.0.1:5173 and sign up. Check http://127.0.0.1:8000/api/ready for database readiness.

## Private database initialization

For an approved remote PostgreSQL target, use a separate private checkout with the two original JSON files. Set DATABASE_URL only in the private environment using a direct TLS connection. Never commit, log or paste the connection string. For Neon use a direct endpoint with sslmode=verify-full and sslrootcert=system. Run the following locally with the target database selected.

    python -m scripts.dataset
    python -m scripts.release
    python -m scripts.release --verify-only

The private release command verifies the two file hashes, migrates and seeds. Expect 120 restaurants, 3,000 dishes and 3,133 allergen links. A second initialization should return the same counts. The hosted command uses --verify-only to check schema and counts without modifying the database. It requires no dataset files. The Docker build excludes the dataset. Local Compose mounts the two JSON files read-only. Never expose catalogue results publicly without permission.

## Hosted demonstration

[Open Twiggy Genie](https://twiggy-genie-c4e.pages.dev) · [Render API](https://twiggy-genie-api-babf.onrender.com) · [MCP](https://twiggy-genie-api-babf.onrender.com/mcp) · Evaluation access via POST /api/eval/token on the API host. Gemini is disabled. Use synthetic details. Independent organizer permission for hosted catalogue use remains unconfirmed.

Cloudflare Pages builds main from frontend with Node 24.18.0, SKIP_DEPENDENCY_INSTALL=true, npm ci && npm run build and output dist. Set VITE_API_BASE_URL to the API origin only. Keep all credentials off Pages. Render Free uses the Docker command in render.yaml, an integrated worker and Neon with full TLS verification and required channel binding. Restrict CORS_ALLOWED_ORIGINS and MCP_ALLOWED_ORIGINS to the exact production frontend origin.

Allow 30–90 seconds for idle recovery. Refresh requires login because credentials stay in memory. A new dish request while another cart awaits review can return to the existing cart. Review the cart before switching dishes. Checkout navigation requests a preview. Only explicit confirmation can place an order. Run python -m pytest tests/test_checkout_navigation.py for the preview and consent distinction.

## MCP access and testing

For local testing in PowerShell, obtain a disposable bearer token in memory. Use a trusted HTTPS API origin for a hosted instance.

    $api = 'http://127.0.0.1:8000'
    $body = @{diet='veg'; allergens=@('peanut'); city='Bengaluru'; budget=500} | ConvertTo-Json
    $session = Invoke-RestMethod -Method Post -Uri "$api/api/eval/token" -ContentType 'application/json' -Body $body
    $headers = @{ Authorization = "Bearer $($session.token)" }

Configure a Streamable HTTP MCP client for `$api/mcp` with that Authorization header on each request. Keep the token private. The tools are search_restaurants, get_menu, add_to_cart, view_cart, preview_order, place_order, track_order and cancel_order. External clients must show the current preview and collect explicit approval before placement. Above ₹2,000 collect a second separate approval.

Use python -m pytest tests/test_language.py for normalization. Against a local simulator only, python -m scripts.verify_mcp exercises two fresh evaluation users and authenticated checkout including cancellation. The unauthenticated POST /api/eval/token creates disposable users. Protect capacity and restrict access outside evaluation. Eight tools share /mcp. Review transcripts before sending and use explicit confirmation for checkout.

## Evaluation

The most recent full historical live sample on development revision 93a8322 scored 35/40 with zero detected constraint violations, 5.325 mean MCP calls and 3.702 seconds mean latency per case. One request timed out. Estimated reference cost was USD 0.0069135 for 39 measured cases, based on historical assumptions. The older 92cdbf1 run scored 39/40. No full live score has been established for this candidate.

The internal structured intent function proposes bounded actions using the current message and conversation state. Only original typed consent on a valid preview can authorize placement in Genie. Voice can prepare checkout. The scripts.evaluate collector and scripts.grade grader require private inputs and Git provenance. Live evaluation requires separate quota authorization. Do not publish logs, user data or evaluation inputs.

## License and third-party notices

Copyright (c) 2026 Keerthi Suvvada

The [MIT license](LICENSE) applies exclusively to the original Twiggy Genie source code and documentation for which Keerthi Suvvada holds licensing rights. It excludes organizer materials, datasets, evaluation inputs, third-party dependencies and third-party assets. Those materials remain subject to their respective owners' terms. A link or checksum grants no redistribution rights.

Keep the [frontend notices](frontend/public/THIRD_PARTY_NOTICES.txt) with the browser build. Vite copies them to /THIRD_PARTY_NOTICES.txt. Python and npm packages retain their own licenses. The source release contains dependency manifests and does not distribute installed packages or container images. Review notices and source obligations separately before distributing binaries, including psycopg and psycopg-binary under LGPL-3.0-only.

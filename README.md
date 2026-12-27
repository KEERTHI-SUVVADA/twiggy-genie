# Twiggy Genie

Twiggy Genie is a simulated food ordering assistant. Obtain organizer permission before using the data. Dataset files are excluded. Authorized participants should obtain the original files privately through the organizer’s participant dashboard. Place only restaurants.json and dishes.json in the ignored dataset/twiggy_genie_v1/ directory. Keep archives and any evaluation inputs outside the repository. Do not publish organizer data or access links. Obtain permission before hosted use.

## Judge quick start

Open the [live demo](https://twiggy-genie-c4e.pages.dev) in a private window. Allow up to 90 seconds for the API to wake. Register a unique disposable address at example.com with a fresh strong password and use those same details to log in. There is no shared privileged login. Use fictional profile data, Bengaluru, vegetarian, peanut exclusion and ₹500. Never enter real delivery or payment details.

Try “Show me vegetarian food under ₹300”. Select an available card, inspect the menu and cart, then request checkout. Review the preview before explicitly confirming a simulated order. Track or cancel promptly while eligible. Reloading requires login again. Independent tool clients can use the evaluation token flow below.

See the [environment template](.env.example) and [architecture and data model](ARCHITECTURE.md).

## Feature status

| Capability | Public demo |
|---|---|
| Accounts, profiles, menu, cart and order lifecycle | Available with simulated fulfillment |
| Remote MCP and evaluation users | Available over HTTPS |
| Genie | Rule-based natural-language routing with multi-turn state. Gemini is disabled. Complex edits and mixed-cart context can require clarification or manual selection. |
| Recommendations and plans | Proposals subject to current catalogue and profile checks |
| Speech | Browser and permission dependent. Review transcripts and use explicit non-voice confirmation. |
| Model evaluation | Historical measurements below. Private developer inference does not run in this deployment. |
| Security | Owner isolation, diet, listed allergen, budget and availability checks, expiring previews and second approval over ₹2,000 |
| Tracking | Simulated status changes and cancellation while eligible |
| Personalization and activity | Saved preferences, reordering with fresh checks and streamed progress |
| Evaluation | Fresh isolated bearer identities and eight production tools verified. Historical full sample and targeted checks reported separately. |

## AI usage log

Keerthi Suvvada selected the stack and free hosting strategy, configured Neon and Cloudflare, reported search and checkout issues, tested multilingual microphone behavior and reviewed release decisions. OpenAI Codex assisted with architecture, implementation, tests, debugging, security checks, deployment verification and documentation. Development included automated PostgreSQL and MCP checks, browser exercises and developer-reported physical voice tests. Gemini was used for private intent and recommendation experiments. Its output cannot approve an order. The public demo has a narrower language range and no live Gemini inference.

## Architecture

React and Vite communicate with FastAPI over JSON and server-sent events. LangGraph uses authenticated Streamable HTTP MCP for commerce. PostgreSQL holds user profiles, carts, confirmation state and simulated orders. The backend enforces dietary restrictions, listed allergens, budgets and single-restaurant carts. The integrated lifecycle simulator catches up after restarts. Category searches stay within the delivery city. When a requested category is unavailable, try a different category.

## Local setup

Install Python 3.12 and Docker with Compose v2. Start Docker and open a terminal in the repository root after placing the two authorized files as described above. Create a virtual environment with `python -m venv .venv`. Activate it with `.venv\Scripts\Activate.ps1` in PowerShell or `source .venv/bin/activate` on macOS/Linux. Run these commands for a first installation.

    python -m pip install -r backend/requirements.txt
    python -m scripts.dataset
    python -m scripts.init_env
    docker compose up --build

Open http://127.0.0.1:5173 after startup. Compose starts PostgreSQL, API, worker and frontend. Stop with `docker compose down`. For later starts reuse the private .env and run `docker compose up --build`. The initializer refuses to overwrite existing credentials.

### Configuration

The [template](.env.example) documents defaults. Never commit .env. Use a disposable local database and leave GEMINI_API_KEY empty.

| Settings | Role |
|---|---|
| POSTGRES_PASSWORD, JWT_SECRET, TOKEN_MINUTES | Generated database and signing secrets, bearer lifetime |
| DATABASE_URL, DB_POOL_SIZE | Private PostgreSQL connection and pool size. Local template uses port 55432. |
| APP_ENV, PORT, INTEGRATED_WORKER | Development or production configuration, service port and in-process lifecycle simulation. Use one worker arrangement. |
| ORDER_STEP_SECONDS, TRAVEL_KMH | Simulated progression and ETA |
| GENIE_MCP_URL, MCP_ALLOWED_HOSTS, MCP_ALLOWED_ORIGINS, CORS_ALLOWED_ORIGINS | Server tool connection and distinct host and browser origin restrictions |
| AUTH_PER_MINUTE, EVAL_PER_MINUTE, CHAT_PER_MINUTE, EVAL_RETENTION_DAYS | Request limits and temporary account retention |
| GEMINI_API_KEY, GEMINI_MODEL, GEMINI_TIMEOUT_SECONDS, GEMINI_RETRIES | Private optional integration. Leave disabled for the public demo. |
| GEMINI_ATTEMPTS_PER_DAY, GEMINI_ATTEMPTS_PER_MINUTE, GENIE_TURN_SECONDS | Provider attempt caps and conversation deadline |
| VITE_API_BASE_URL | Public frontend build setting on Pages. Leave empty for the local Vite proxy. |

### Native alternative

Install the same Python dependencies, validate the files and initialize .env as above, skipping Compose. Start PostgreSQL and create an empty local database owned by your application role. Then configure DATABASE_URL in the generated private .env and set INTEGRATED_WORKER=1. Run python -m scripts.release then python -m uvicorn backend.main:app. In frontend use Node 22.12+ and run npm ci then npm run dev. Keep the model key empty for local deterministic mode. Open http://127.0.0.1:5173 and sign up. Check http://127.0.0.1:8000/api/ready for database readiness.

## Private database initialization

For an approved remote PostgreSQL target, use a separate private checkout with the two original JSON files. Set DATABASE_URL only in the private environment using a direct TLS connection. Never commit, log or paste the connection string. For Neon use a direct endpoint with sslmode=verify-full and sslrootcert=system. Run the following locally with the target database selected.

    python -m scripts.dataset
    python -m scripts.release
    python -m scripts.release --verify-only

The private release command verifies the two file hashes, migrates and seeds. Expect 120 restaurants, 3,000 dishes and 3,133 allergen links. A second initialization should return the same counts. The hosted command uses --verify-only to check schema and counts without modifying the database. It requires no dataset files. The Docker build excludes the dataset. Local Compose mounts the two JSON files read-only. Never expose catalogue results publicly without permission.

## Hosted demonstration

[Open Twiggy Genie](https://twiggy-genie-c4e.pages.dev) · [Render API readiness](https://twiggy-genie-api-babf.onrender.com/api/ready) · Authenticated MCP at `https://twiggy-genie-api-babf.onrender.com/mcp` · Evaluation access via POST /api/eval/token on the API host. Gemini is disabled. Use synthetic details. The developer reports organizer approval for deterministic public ordering with private Gemini verification, simulator hosting with source data excluded, and self-registration plus evaluation tokens for judges. This permission is specific to this competition arrangement.

Cloudflare Pages builds main from frontend with Node 24.18.0, SKIP_DEPENDENCY_INSTALL=true, npm ci && npm run build and output dist. Set VITE_API_BASE_URL to the API origin only. Keep all credentials off Pages. Render Free uses the Docker command in render.yaml, an integrated worker and Neon with full TLS verification and required channel binding. Restrict CORS_ALLOWED_ORIGINS and MCP_ALLOWED_ORIGINS to the exact production frontend origin.

Allow 30–90 seconds for idle recovery. Refresh requires login because credentials stay in memory. A new dish request while another cart awaits review can return to the existing cart. Review the cart before switching dishes. Checkout navigation requests a preview. Only explicit confirmation can place an order. Run python -m pytest tests/test_checkout_navigation.py for the preview and consent distinction.

## MCP access and testing

In PowerShell, request a fresh test identity from the simulator. For local use replace the API origin with http://127.0.0.1:8000. The response has a single `token` field. Never print or share it.

    $api = 'https://twiggy-genie-api-babf.onrender.com'
    $body = @{diet='veg'; allergens=@('peanut'); city='Bengaluru'; budget=500} | ConvertTo-Json
    $session = Invoke-RestMethod -Method Post -Uri "$api/api/eval/token" -ContentType 'application/json' -Body $body
    $headers = @{ Authorization = "Bearer $($session.token)" }

Configure a Streamable HTTP MCP client for `$api/mcp` with that Authorization header on each request. Keep the token private. The tools are search_restaurants, get_menu, add_to_cart, view_cart, preview_order, place_order, track_order and cancel_order. External clients must show the current preview and collect explicit approval before placement. Above ₹2,000 collect a second separate approval.

Use python -m pytest tests/test_language.py for normalization. Against a local simulator only, python -m scripts.verify_mcp exercises two fresh evaluation users and authenticated checkout including cancellation. The unauthenticated POST /api/eval/token creates disposable users. Protect capacity and restrict access outside evaluation. Eight tools share /mcp. Review transcripts before sending and use explicit confirmation for checkout.

## Evaluation

### Private verification and public evidence

On 27 December 2026, a local synthetic session using Gemini 3.1 Flash Lite returned 12/12 genuine provider responses. All 11/11 targeted scenarios passed with zero observed safety violations. Mean provider latency was 1.247 seconds and mean application latency was 1.642 seconds. Reported usage totaled 12,757 tokens. Scenarios covered vegetarian budgets, exact and misspelled dish discovery, alternatives, Hindi, Telugu, Hinglish, contextual selection, meal planning, multi-turn checkout and injection resistance. Deterministic normalization, planning and authorization contributed to these outcomes. Some turns required no inference.

The public demo runs deterministically with Gemini disabled. All eight production MCP tools were independently verified. Previous development regression runs passed 393 tests on the baseline and 409 with a separate unpublished evaluator-access implementation. The latter was never deployed.

### Historical benchmark

The most recent full historical live sample on development revision 93a8322 scored 35/40 with zero detected constraint violations, 5.325 mean MCP calls and 3.702 seconds mean latency per case. One request timed out. Estimated reference cost was USD 0.0069135 for 39 measured cases, based on historical assumptions. The older 92cdbf1 run scored 39/40. No full live score has been established for this candidate.

The internal structured intent function proposes bounded actions using the current message and conversation state. Only original typed consent on a valid preview can authorize placement in Genie. Voice can prepare checkout. The scripts.evaluate collector and scripts.grade grader require private inputs and Git provenance. Live evaluation requires separate quota authorization. Do not publish logs, user data or evaluation inputs.

### Private evaluation workflow

Authorized participants can use a separate private clone with disposable local PostgreSQL and a matching local API. After local seeding, supply the organizer's private intents.json at the path expected by scripts/evaluate.py in that isolated environment. Keep it out of the public source and build context. The collector exercises conversations and checks persisted state. scripts/grade.py summarizes outcomes, constraints, tool calls, latency and reference cost. Preserve Git provenance and keep raw results private. The default collector CLI expects live model access. Do not run it without separate provider permission and request controls. For deterministic evaluation use collect with model=None and a new output path, then summarize that file with model=None. Keep those results separate from live runs.

## License and third-party notices

Copyright (c) 2026 Keerthi Suvvada

The [MIT license](LICENSE) applies exclusively to the original Twiggy Genie source code and documentation for which Keerthi Suvvada holds licensing rights. It excludes organizer materials, datasets, evaluation inputs, third-party dependencies and third-party assets. Those materials remain subject to their respective owners' terms. A link or checksum grants no redistribution rights.

Keep the [frontend notices](frontend/public/THIRD_PARTY_NOTICES.txt) with the browser build. Vite copies them to /THIRD_PARTY_NOTICES.txt. Python and npm packages retain their own licenses. The source release contains dependency manifests and does not distribute installed packages or container images. Review notices and source obligations separately before distributing binaries, including psycopg and psycopg-binary under LGPL-3.0-only.

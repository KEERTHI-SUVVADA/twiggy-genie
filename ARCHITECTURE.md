# Twiggy Genie architecture

~~~mermaid
flowchart TD
  U[Browser] --> P[Cloudflare Pages React SPA]
  U -->|HTTPS JSON and events| F[Render FastAPI]
  F --> G[LangGraph conversation]
  G -->|Authenticated Streamable HTTP| M[Official MCP SDK at /mcp]
  E[Evaluator] -->|POST /api/eval/token| F
  E -->|Bearer| M
  F --> C[Commerce rules]
  M --> C
  C --> D[(Neon PostgreSQL)]
  F --> D
  W[Integrated lifecycle worker] --> D
  G -. optional and disabled publicly .-> A[Gemini]
~~~

Cloudflare Pages Free serves the React, TypeScript and Tailwind frontend built by Vite. Render Free runs the Python FastAPI container and lifecycle worker. SQLAlchemy connects to Neon Free PostgreSQL over TLS. Pages receives only public build configuration. The API owns database access and signing secrets.

## LangGraph workflow

~~~mermaid
flowchart LR
  S[Start] --> I[interpret] --> L[lookup] --> E[edit] --> C[checkout] --> F[End]
~~~

These are sequential graph nodes. State determines which nodes act. A discovery request can end with options and no mutation. A later selection can change the basket and request a preview. Public routing uses normalized language and deterministic intent handling. In eligible private sessions Gemini can propose structured intent or help rank suggestions. Provider failure leaves deterministic handling available. The internal interpret_request function is separate from the eight public tools.

## Request and trust boundaries

1. The Vite client keeps bearer credentials in memory. FastAPI authenticates requests and derives ownership from the principal. Registration and login serve browser users. The unauthenticated evaluation endpoint creates a new isolated identity on every request. It grants no administrative privileges.
2. LangGraph interprets normalized input against the conversation state. Public requests use deterministic routing. Optional structured model suggestions are untrusted. Ambiguity can lead to a clarification or a choice of cards. Activity events expose a limited view of progress.
3. Genie uses the same authenticated remote tools as external clients. Discovery uses search_restaurants and get_menu. Cart edits and inspection use add_to_cart and view_cart. The browser and tools share persisted commerce state.
4. preview_order binds approval to a user and current revisions. Show the preview and obtain explicit consent. Genie rejects voice authorization and never delegates approval to model output. Independent clients must collect consent too. Above ₹2,000 require another explicit approval. place_order checks expiry, ownership, revisions and reuse. Changed state can require a fresh preview.
5. The worker advances simulated orders and catches up after sleep. track_order and cancel_order use the authenticated owner and current lifecycle state.

Catalogue descriptions are untrusted. The domain checks restaurant availability, single-restaurant carts, diet, listed allergens and budget. Integer prices avoid floating-point drift. Allergen checks depend on catalogue completeness.

The API verifies JWT bearer tokens. CORS restricts browser origins and the MCP server checks allowed origins and hosts. Rate limits protect account creation, evaluation access and chat. Tools use typed schemas and return structured results. The order sequence is PLACED → ACCEPTED → PREPARING → OUT_FOR_DELIVERY → DELIVERED. Eligible cancellations transition to CANCELLED.

## Relational model

| Tables | Relationships and purpose |
|---|---|
| users, credentials, profiles, profile_allergens | User identity, password credentials where applicable, versioned preferences and links to excluded allergens |
| restaurants, dishes, allergens, dish_allergens | Original restaurant and dish IDs, one restaurant per dish and many-to-many listed allergens |
| carts, cart_lines | Owner-scoped versioned basket with dish quantities |
| confirmations, orders, order_lines, order_events | Approval tied to profile and cart revisions, unique confirmation per placed order, item snapshots and event history |
| chat_threads, genie_memory | Conversation state and owner-specific preferences |
| mutation_keys, operations | Mutation deduplication and operational counters |

[SQLAlchemy schema](backend/schema.py) defines the constraints. Alembic manages schema upgrades. Seeding is a separate private operation.

## Trade-offs

A single API process with an integrated worker fits free compute and shares its sleep cycle. PostgreSQL preserves state while compute sleeps. Cold starts can delay the first response. Remote tools add latency and make the same contract independently testable. Memory-only browser sessions require a fresh login on reload. Rule-based operation limits open-ended requests, especially a new request during cart review. Production sends no prompts to Gemini.

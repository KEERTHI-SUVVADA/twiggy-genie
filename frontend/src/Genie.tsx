import { useVoice } from "./Voice";
import { useVisible, Tracker, useMemory, type Order } from "./Personal";
import { Activity, Why, Safety, useExpired, type Check } from "./Activity";
import { useState, useEffect, useRef } from "react";
import { request, api, type Profile } from "./api";
import "./genie.css";

type Dish = {
  id: string;
  name: string;
  price: number;
  rating: number;
  eta_minutes: number;
  spice_level: number;
  veg_type: string;
  jain_friendly: boolean;
  allergens: string[];
};
type Match = { restaurant: { name: string; rating: number }; match: Dish };
type Cart = {
  version: number;
  restaurant: { name: string; id: string } | null;
  lines: { dish: Dish; quantity: number; subtotal: number }[];
  total: number;
  budget: number | null;
  eta_minutes: number;
  violations: string[];
};
type Preview = {
  cart: Cart;
  delivery: { address: string; city: string };
  expires_at: string;
  status: string;
  requires_second_confirmation: boolean;
};
type Tool = { name: string; ms?: number; code?: string };
type Signal = { name: string; data: unknown };
type Message = {
  id: string;
  user: string;
  assistant: string;
  events: Signal[];
};
type Thread = {
  id: string;
  title: string;
  version: number;
  phase: string;
  busy: boolean;
  model: string | null;
  order_id?: string;
};
const root = "chat/threads";
const prompts = [
  "Order something spicy under ₹300 that arrives within 30 minutes. I am vegetarian and allergic to peanuts.",
  "Find Jain-friendly food",
  "Show me the cheapest available biryani",
  "Plan my dinner",
  "Order for a group of four under ₹1500",
  "Compare dishes",
  "Find cheaper alternatives",
];

async function stream(
  path: string,
  token: string,
  signal: AbortSignal,
  onEvent: (e: Signal) => void,
  body?: object,
) {
  const res = await request(path, {
    method: body ? "POST" : "GET",
    headers: {
      Authorization: "Bearer " + token,
      "Content-Type": "application/json",
      Accept: "text/event-stream",
    },
    body: body ? JSON.stringify(body) : undefined,
    signal,
  });
  if (res.status === 429)
    throw new Error(
      "Genie is busy. Please wait before sending another message.",
    );
  if (!res.ok || !res.body)
    throw new Error(
      res.status === 409
        ? "Conversation changed. Reloading the latest messages."
        : res.status === 401
          ? "Please sign in again."
          : "Could not connect to Genie.",
    );
  const reader = res.body.pipeThrough(new TextDecoderStream()).getReader();
  let buf = "",
    finished = false;
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buf += value;
    const parts = buf.split("\n\n");
    buf = parts.pop()!;
    for (const part of parts) {
      const [event, data] = part.split("\n");
      const name = event.slice(7);
      if (name === "done") finished = true;
      onEvent({ name, data: JSON.parse(data.slice(6)) });
    }
  }
  if (!finished)
    throw new Error(
      "Connection interrupted. Check your cart and orders before retrying.",
    );
}

type Plan = {
  label: string;
  reason: string;
  meal: string;
  people: number;
  total: number;
  eta: number;
  remaining: number | null;
  existing: number;
  budget: number | null;
  restaurant: { name: string; cuisine: string };
  checks: { diet: string; exclude_allergens: string[] };
  shared: boolean;
  limitations: string;
  components: string[];
  lines: Cart["lines"];
  allocations: {
    ids: string[];
    count: number;
    tag: string;
    cost: number;
    unit_cost: number;
  }[];
};
type Comparison = {
  restaurant: { name: string; cuisine: string };
  dish: Dish;
  price: number;
  eta: number;
  spice: number;
  eta_delta: number;
  price_delta: number;
  plan: boolean;
  fits: boolean;
  names: string[];
  allergens: string[];
  diets: string[];
  jain: boolean;
};
type Alternative = {
  request: string;
  reason: string;
  change: string;
  proposal?: Plan;
};
const signed = (n: number) => (n > 0 ? "+" : "") + n;

function Exchange({
  message,
  active,
  cartVersion,
  busy,
  send,
  read,
}: {
  read?: () => void;
  message: Message;
  active: boolean;
  cartVersion?: number;
  busy: boolean;
  send: (s: string) => void;
}) {
  const get = (name: string) =>
    message.events.find((e) => e.name === name)?.data;
  const plans = get("plans") as Plan[] | undefined;
  const rows = get("comparison") as Comparison[] | undefined;
  const alt = get("alternative") as Alternative | undefined;
  const choices = get("choices") as Match[] | undefined;
  const preview = get("preview") as Preview | undefined;
  const expired = useExpired(preview?.expires_at);
  const last = message.events.at(-1);
  return (
    <div className="exchange">
      <div className="bubble">{message.user}</div>
      <div className="sender">
        <span>✦</span> Genie
      </div>
      <Activity events={message.events} />
      {!preview && (
        <Safety
          title="Cart snapshot checks"
          checks={
            message.events.filter((e) => e.name === "cart_checks").at(-1)
              ?.data as Check[] | undefined
          }
        />
      )}
      {plans?.map((p, i) => (
        <article className="meal-sheet" key={i}>
          <div className="g-row">
            <small>
              PLAN {i + 1} · {p.label}
            </small>
            <strong>{p.eta} min</strong>
          </div>
          <h3>{p.restaurant.name}</h3>
          <p>
            {p.people} {p.people === 1 ? "diner" : "diners"} ·{" "}
            {p.restaurant.cuisine} · {p.checks.diet} ·{" "}
            {p.components.join(" + ")}
          </p>
          {p.checks.exclude_allergens.length > 0 && (
            <p>Excludes listed {p.checks.exclude_allergens.join(", ")}</p>
          )}
          {p.lines.map((l) => (
            <div key={l.dish.id} className="meal-line">
              <div>
                {l.quantity} × {l.dish.name}
                <small>
                  ₹{l.dish.price} each · Spice {l.dish.spice_level}/5 ·{" "}
                  {l.dish.allergens.join(", ") || "No listed allergens"}
                </small>
              </div>
              <strong>₹{l.subtotal}</strong>
            </div>
          ))}
          {p.people > 1 && (
            <div className="meal-groups">
              {p.allocations.map((a, j) => (
                <p key={j}>
                  <b>
                    {a.count} × {a.tag === "profile" ? p.checks.diet : a.tag}
                  </b>{" "}
                  ·{" "}
                  {a.ids
                    .map(
                      (id) => p.lines.find((l) => l.dish.id === id)?.dish.name,
                    )
                    .join(" + ")}{" "}
                  · {p.shared ? "Shared" : "₹" + a.unit_cost + " each"} / ₹
                  {a.cost}
                </p>
              ))}
            </div>
          )}
          {p.existing > 0 && <p>Already in cart · ₹{p.existing}</p>}
          <div className="g-row">
            <b>Cart total ₹{p.total}</b>
            {p.remaining != null && (
              <span>
                ₹{p.remaining} left of ₹{p.budget}
              </span>
            )}
          </div>
          <small>
            {p.reason}. {p.limitations}
          </small>
          <Why events={message.events} kind="plans" index={i} />{" "}
          {active && (
            <div className="meal-actions">
              <button
                disabled={busy}
                className="solid"
                onClick={() => send("Add plan " + (i + 1))}
              >
                {p.people > 1 ? "Add group meal to cart" : "Add meal to cart"}
              </button>
              <button disabled={busy} onClick={() => send("Edit plan")}>
                Edit plan
              </button>
            </div>
          )}
        </article>
      ))}
      {rows && (
        <div className="compare-grid">
          {rows.map((r, i) => (
            <article className="meal-sheet" key={i}>
              <small>
                #{i + 1} · {r.restaurant.name}
              </small>
              <h3>{r.names.join(" + ")}</h3>
              <p>{r.restaurant.cuisine} · Open</p>
              <strong>
                ₹{r.price} · {r.eta} min
              </strong>
              <p>
                {i === 0
                  ? "Reference"
                  : signed(r.price_delta) +
                    " INR · " +
                    signed(r.eta_delta) +
                    " min"}
              </p>
              <div className="badges">
                {rows.every((x) => r.price <= x.price) && (
                  <span>Lowest price</span>
                )}
                {rows.every((x) => r.eta <= x.eta) && (
                  <span>Fastest delivery</span>
                )}
              </div>
              <p>
                Spice {r.spice}/5 · {r.diets.join(", ")} {r.jain && "· Jain"}
              </p>
              <small>
                {r.allergens.join(", ") || "No listed allergens"} ·{" "}
                {r.fits ? "Within budget" : "Over budget"}
              </small>
              <Why events={message.events} kind="comparison" index={i} />
              {active && r.fits && (
                <button
                  className="solid"
                  disabled={busy}
                  onClick={() =>
                    send(r.plan ? "Add plan " + (i + 1) : "Add " + r.dish.id)
                  }
                >
                  Select #{i + 1}
                </button>
              )}
            </article>
          ))}
        </div>
      )}
      {alt && (
        <article className="meal-sheet">
          <small>REQUEST · {alt.request}</small>
          <h3>{alt.reason}</h3>
          <p>
            {choices?.length ? "Alternative · " : "Change needed · "}
            {alt.change}
          </p>
          <small>Diet and listed allergen restrictions remain active.</small>
          {alt.proposal && (
            <>
              <p>
                {alt.proposal.restaurant.name} · ₹{alt.proposal.total} ·{" "}
                {alt.proposal.eta} min
              </p>
              <p>
                {alt.proposal.lines
                  .map((l) => l.quantity + " × " + l.dish.name)
                  .join(" + ")}
              </p>
              <Why events={message.events} kind="proposal" index={0} />{" "}
              {active && (
                <button
                  disabled={busy}
                  className="solid"
                  onClick={() => send("Show revised plan")}
                >
                  Review proposed change
                </button>
              )}
            </>
          )}
        </article>
      )}
      {choices && !preview && (
        <div className="matches">
          {choices.map(({ match: d, restaurant: r }, i) => (
            <div className="food-card" key={d.id}>
              <small>
                {r.name} · ★ {r.rating}
              </small>
              <h4>{d.name}</h4>
              <div className="g-row">
                <strong>₹{d.price}</strong>
                <span>{d.eta_minutes} min</span>
              </div>
              <div className="badges">
                <span>{d.veg_type}</span>
                {d.jain_friendly && <span>Jain</span>}
                <span>Spice {d.spice_level}/5</span>
              </div>
              <small>
                {d.allergens.length
                  ? "Contains " + d.allergens.join(", ")
                  : "No listed allergens"}
              </small>
              <Why events={message.events} kind="choices" index={i} />{" "}
              {active && (
                <button
                  className="solid"
                  disabled={busy}
                  onClick={() => send("Add " + d.id)}
                >
                  {alt ? "Select alternative" : "Add to cart"}
                </button>
              )}
            </div>
          ))}
        </div>
      )}
      {preview && (
        <div className="quote">
          <div className="kicker">
            {preview.status === "SECOND_CONFIRMATION_REQUIRED"
              ? "Second approval · over ₹2,000"
              : "Review your order"}
          </div>
          <h3>{preview.cart.restaurant?.name}</h3>
          {preview.cart.lines.map((l) => (
            <div className="g-row" key={l.dish.id}>
              <span>
                {l.quantity} × {l.dish.name} · ₹{l.dish.price}
              </span>
              <b>₹{l.subtotal}</b>
            </div>
          ))}
          <div className="g-row total">
            <strong>Total ₹{preview.cart.total}</strong>
            {preview.cart.eta_minutes} min
          </div>
          <small>
            Deliver to {preview.delivery.address}, {preview.delivery.city}
          </small>
          <small>
            Approval expires at{" "}
            {new Date(preview.expires_at).toLocaleTimeString()}
          </small>
          {preview.requires_second_confirmation && (
            <p>Above ₹2,000 you’ll need to confirm twice.</p>
          )}
          <Safety checks={get("checkout_checks") as Check[] | undefined} />
          <p className="auth-state">
            {!active
              ? "Previous preview"
              : expired
                ? "Confirmation expired"
                : cartVersion !== preview.cart.version
                  ? "Cart changed · review again"
                  : preview.status === "SECOND_CONFIRMATION_REQUIRED"
                    ? "Awaiting second confirmation"
                    : "Awaiting explicit confirmation"}
          </p>
          <small>
            Cart changes invalidate this preview. Only valid confirmation can
            place an order.
          </small>
          {!expired && active && cartVersion === preview.cart.version && (
            <div className="actions">
              <button
                className="solid"
                disabled={busy}
                data-approval
                onClick={() => send("yes")}
              >
                {preview.status === "SECOND_CONFIRMATION_REQUIRED"
                  ? "Confirm again and place order"
                  : preview.requires_second_confirmation
                    ? "Confirm and continue"
                    : "Confirm order"}
              </button>
              <button disabled={busy} onClick={() => send("edit cart")}>
                Edit cart
              </button>
              <button disabled={busy} onClick={() => send("no")}>
                Cancel
              </button>
            </div>
          )}
          {active && (expired || cartVersion !== preview.cart.version) && (
            <div className="actions">
              <button disabled={busy} onClick={() => send("preview")}>
                Refresh preview
              </button>
            </div>
          )}
        </div>
      )}
      {read && message.assistant && (
        <button className="read" onClick={read}>
          ▷ Read aloud
        </button>
      )}
      <div className="reply" aria-busy={!message.assistant}>
        {message.assistant ||
          (last?.name === "tool_started"
            ? "Using " + (last.data as Tool).name.replaceAll("_", " ") + "…"
            : "Checking availability and your preferences…")}
      </div>
    </div>
  );
}

export default function Genie({
  profile,
  token,
}: {
  profile: Profile;
  token: string;
}) {
  const [threads, setThreads] = useState<Thread[]>([]);
  const [current, setCurrent] = useState<Thread>();
  const [messages, setMessages] = useState<Message[]>([]);
  const [cart, setCart] = useState<Cart>();
  const [order, setOrder] = useState<Order>();
  const [panel, setPanel] = useState("");
  const [error, setError] = useState("");
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const viewport = useRef<HTMLDivElement>(null);
  const sending = useRef(false);
  const epoch = useRef(0);
  const currentId = current?.id;
  const visible = useVisible();
  const voice = useVoice(currentId, text, setText);
  const { prefs } = useMemory(token);
  useEffect(() => {
    if (prefs?.enabled) voice.initial(prefs.language);
  }, [prefs]);
  const lastShop = messages
    .flatMap((m) => m.events.filter((e) => e.name === "preview"))
    .map((e) => e.data as Preview)
    .filter((p) => p.cart.restaurant?.id === order?.restaurant_id)
    .at(-1)?.cart.restaurant?.name;
  function remember(t: Thread) {
    setCurrent(t);
    setThreads((ts) => [t, ...ts.filter((x) => x.id !== t.id)]);
  }
  async function open(id?: string) {
    const ticket = ++epoch.current;
    setPanel("");
    setError("");
    setOrder(undefined);
    setCart(undefined);
    setMessages([]);
    setText("");
    setCurrent(undefined);
    try {
      const t = id
        ? await api<Thread & { messages: Message[] }>(root + "/" + id, token)
        : await api<Thread>(root, token, {});
      if (ticket !== epoch.current) return;
      remember(t);
      setMessages((t as Thread & { messages?: Message[] }).messages ?? []);
    } catch (e) {
      setError((e as Error).message);
    }
  }
  useEffect(() => {
    api<Thread[]>(root, token)
      .then((ts) => {
        setThreads(ts);
        open(ts[0]?.id);
      })
      .catch((e) => setError(e.message));
    return () => {
      epoch.current++;
    };
  }, [token]);
  useEffect(() => {
    const v = viewport.current;
    if (v) v.scrollTop = messages.length ? v.scrollHeight : 0;
    if (!busy)
      v?.querySelector("[data-approval]")?.scrollIntoView({ block: "nearest" });
  }, [messages, order?.status, currentId, busy, cart?.version]);
  function sync(e: Signal) {
    if (e.name === "cart") setCart(e.data as Cart);
    if (e.name === "order_status" || e.name === "order_placed")
      setOrder(e.data as Order);
    if (e.name === "error") setError((e.data as { message: string }).message);
  }
  useEffect(() => {
    if (!currentId || busy || !visible) return;
    if (current?.busy) {
      const id = setTimeout(() => open(currentId), 1600);
      return () => clearTimeout(id);
    }
    const ctrl = new AbortController();
    let timer: number;
    let ended = false;
    const watch = async () => {
      try {
        await stream(
          root + "/" + currentId + "/events",
          token,
          ctrl.signal,
          (e) => {
            if (!ctrl.signal.aborted) {
              sync(e);
              if (
                e.name === "order_status" &&
                ["CANCELLED", "DELIVERED"].includes((e.data as Order).status)
              )
                ended = true;
            }
          },
        );
      } catch {
        if (!ctrl.signal.aborted) setError("Reconnecting to live updates…");
      }
      if (!ctrl.signal.aborted && !ended && current?.order_id)
        timer = window.setTimeout(watch, 5000);
    };
    watch();
    return () => {
      ctrl.abort();
      clearTimeout(timer);
    };
  }, [currentId, current?.version, current?.busy, busy, token, visible]);
  async function send(input: string, fromDraft = false) {
    const ticket = epoch.current;
    const value = input.trim();
    if (!value || !current || current.busy || sending.current) return;
    if (voice.state) return;
    const spoken = fromDraft && voice.origin.current;
    if (
      spoken &&
      ["AWAITING_CONFIRMATION", "AWAITING_SECOND_CONFIRMATION"].includes(
        current.phase,
      ) &&
      viewport.current?.querySelector("[data-approval]") &&
      /^(yes|confirm|yes please|yes, confirm|हाँ|అవును)[ ।.!]*$/i.test(value)
    ) {
      viewport.current
        .querySelector("[data-approval]")
        ?.scrollIntoView({ block: "center" });
      setError("Voice cannot approve checkout. Use the confirmation button.");
      return;
    }
    voice.reset();
    sending.current = true;
    setBusy(true);
    setError("");
    setText("");
    setPanel("");
    const msg = {
      id: crypto.randomUUID(),
      user: value,
      assistant: "",
      events: [] as Signal[],
    };
    setMessages((ms) => [...ms, msg]);
    const ctrl = new AbortController();
    try {
      await stream(
        root + "/" + current.id + "/messages",
        token,
        ctrl.signal,
        (e) => {
          sync(e);
          if (e.name === "done") {
            remember(e.data as Thread);
            if (voice.auto && !ctrl.signal.aborted && epoch.current === ticket)
              voice.speak(
                msg.assistant,
                msg.events.find((x) => x.name === "language")?.data as string,
              );
            return;
          }
          if (e.name === "delta") msg.assistant += String(e.data);
          else msg.events = [...msg.events, e];
          setMessages((ms) => [...ms.slice(0, -1), { ...msg }]);
        },
        {
          text: value,
          version: current.version,
          request_id: msg.id,
          voice: spoken,
          language: voice.language,
        },
      );
    } catch (e) {
      await open(current.id);
      setError((e as Error).message);
    } finally {
      sending.current = false;
      setBusy(false);
    }
  }
  const disabled = busy || !!current?.busy || !current;
  return (
    <div className="genie">
      <div className="mobile-bar">
        <button onClick={() => setPanel(panel === "history" ? "" : "history")}>
          ☰ History
        </button>
        <button onClick={() => setPanel(panel === "cart" ? "" : "cart")}>
          Cart · ₹{cart?.total ?? 0}
        </button>
      </div>
      <nav
        aria-label="Conversations"
        className={panel === "history" ? "shown" : ""}
      >
        <button className="solid" disabled={disabled} onClick={() => open()}>
          ＋ New conversation
        </button>
        <div className="kicker">Recent chats</div>
        {threads.map((t) => (
          <button
            key={t.id}
            disabled={disabled}
            className={t.id === currentId ? "selected" : ""}
            onClick={() => open(t.id)}
          >
            {t.title}
          </button>
        ))}
        <div className="identity">
          <b>{profile.name}</b>
          <small>
            {profile.city} · {profile.diet} ·{" "}
            {profile.budget == null
              ? "No budget set"
              : "₹" + profile.budget + " budget"}
          </small>
          <small>
            {profile.allergens.length
              ? "Exclude " + profile.allergens.join(", ")
              : "No listed exclusions"}
          </small>
        </div>
      </nav>
      <div className="conversation">
        <div className="g-row top">
          <strong>✦ Genie</strong>
          <small>{current?.model || "Rule-based mode · Gemini offline"}</small>
        </div>
        <div className="transcript" ref={viewport} aria-live="polite">
          {!messages.length && (
            <div className="welcome">
              <img src="/bowl.svg" width="176" alt="" />
              <h2>What are you craving?</h2>
              <p>
                Tell me your budget, spice level or delivery time. You’ll always
                review before ordering.
              </p>
              <div>
                {prefs?.enabled &&
                  (prefs.budget !== null || prefs.parts.length > 0) && (
                    <button
                      onClick={() =>
                        setText(
                          "Plan a meal " +
                            prefs.parts.join(" and ") +
                            (prefs.budget !== null
                              ? " within ₹" + prefs.budget
                              : ""),
                        )
                      }
                    >
                      Use saved meal preferences · edit first
                    </button>
                  )}
                {prompts.map((p) => (
                  <button
                    disabled={disabled || !current}
                    key={p}
                    onClick={() => send(p)}
                  >
                    {p}
                  </button>
                ))}
              </div>
            </div>
          )}
          {messages.map((m, i) => (
            <Exchange
              key={m.id}
              message={m}
              read={
                voice.playback && !busy
                  ? () =>
                      voice.speak(
                        m.assistant,
                        m.events.find((e) => e.name === "language")
                          ?.data as string,
                      )
                  : undefined
              }
              send={send}
              busy={disabled}
              cartVersion={cart?.version}
              active={
                i === messages.length - 1 &&
                !busy &&
                !current?.busy &&
                !!current?.phase.startsWith("AWAITING_")
              }
            />
          ))}
          {order && (
            <Tracker
              order={order}
              name={lastShop ?? order.restaurant_id}
              cancel={() => send("Cancel my order")}
            />
          )}
        </div>
        {error && <div role="alert">{error}</div>}
        {voice.controls}
        <form
          className="composer"
          onSubmit={(e) => {
            e.preventDefault();
            send(text, true);
          }}
        >
          {current && !busy && voice.button}
          <input
            readOnly={!!voice.state}
            type="text"
            aria-label="Message Genie"
            disabled={!current}
            maxLength={800}
            placeholder={
              disabled ? "Working on your request…" : "Ask Genie about food…"
            }
            value={text}
            onChange={(e) => setText(e.target.value)}
          />
          <button
            className="solid"
            aria-label="Send message"
            disabled={disabled || !current || !!voice.state || !text.trim()}
          >
            ↑
          </button>
        </form>
      </div>
      <div className={"live " + (panel === "cart" ? "shown" : "")}>
        <div className="g-row">
          <h3>Your cart</h3>
          {!!cart?.lines.length && (
            <button disabled={disabled} onClick={() => send("clear cart")}>
              Clear
            </button>
          )}
        </div>
        {!cart?.lines.length ? (
          <div className="empty">
            <span>◡</span>
            <b>Ready for a bite?</b>
            <p>Items you choose will appear here.</p>
          </div>
        ) : (
          <>
            <small>{cart.restaurant?.name}</small>
            {cart.lines.map(({ dish: d, quantity: q, subtotal }) => (
              <div key={d.id} className="item">
                <div className="g-row">
                  <b>{d.name}</b>₹{subtotal}
                </div>
                <small>
                  {d.veg_type} · Spice {d.spice_level}/5
                </small>
                <div className="stepper">
                  <button
                    disabled={disabled}
                    aria-label={"Decrease " + d.name}
                    onClick={() =>
                      send(
                        q === 1
                          ? "remove " + d.id
                          : "set " + d.id + " to " + (q - 1),
                      )
                    }
                  >
                    −
                  </button>
                  {q}
                  <button
                    disabled={disabled || q >= 99}
                    aria-label={"Increase " + d.name}
                    onClick={() => send("set " + d.id + " to " + (q + 1))}
                  >
                    +
                  </button>
                  <button
                    disabled={disabled}
                    aria-label={"Remove " + d.name}
                    onClick={() => send("remove " + d.id)}
                  >
                    Remove
                  </button>
                </div>
              </div>
            ))}
            <div className="g-row total">
              <b>₹{cart.total}</b>
              {cart.eta_minutes} min
            </div>
            {cart.budget != null && <small>Active budget ₹{cart.budget}</small>}
            {cart.violations.map((v) => (
              <small key={v}>{v.replaceAll("_", " ")}</small>
            ))}
            <button
              disabled={disabled}
              className="solid"
              onClick={() => send("preview")}
            >
              Review cart
            </button>
          </>
        )}
      </div>
    </div>
  );
}

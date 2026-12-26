import { useEffect, useState } from "react";
import { api } from "./api";
import { languages } from "./Voice";
import "./personal.css";
export function useVisible() {
  const [visible, set] = useState(!document.hidden);
  useEffect(() => {
    const update = () => set(!document.hidden);
    document.addEventListener("visibilitychange", update);
    return () => document.removeEventListener("visibilitychange", update);
  }, []);
  return visible;
}
type Props = { token: string };
type Prefs = {
  enabled: boolean;
  cuisines: string[];
  spice: number | null;
  budget: number | null;
  language: string;
  history: boolean;
  parts: string[];
  favorites: string[];
};
function toggle(values: string[], key: string) {
  return values.includes(key)
    ? values.filter((x) => x !== key)
    : [...values, key];
}
export function useMemory(token: string) {
  const [prefs, set] = useState<Prefs>();
  const [notice, notify] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    let active = true;
    api<Prefs>("memory", token)
      .then((x) => {
        if (active) set(x);
      })
      .catch((e) => notify(e.message));
    return () => {
      active = false;
    };
  }, [token]);
  async function save(next?: Prefs) {
    if (busy) return;
    setBusy(true);
    try {
      const value = await api<Prefs>(
        "memory",
        token,
        next,
        next ? "PUT" : "DELETE",
      );
      set(value);
      notify(next ? "Preferences saved" : "Memory cleared and disabled");
    } catch (e) {
      notify((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  return {
    prefs,
    set,
    notice,
    busy,
    save,
    favorite: (id: string) =>
      prefs?.enabled ? (
        <button
          type="button"
          className="heart"
          disabled={busy}
          onClick={() =>
            save({ ...prefs, favorites: toggle(prefs.favorites, id) })
          }
        >
          {prefs.favorites.includes(id)
            ? "♥ Remove favorite"
            : "♡ Save favorite"}
        </button>
      ) : null,
  };
}

export function Memory({ token }: Props) {
  const { prefs: p, set, notice, busy, save } = useMemory(token);
  return (
    <article className="memory">
      <div className="kicker">Optional personalization</div>
      <h2>Genie Memory</h2>
      <p>
        Rank eligible choices by your favorites and spice preference. Your
        account restrictions always apply. Disabling deletes saved preferences.
      </p>
      {!p && !notice && "Loading preferences…"}
      {p && (
        <fieldset disabled={busy}>
          <label>
            <input
              type="checkbox"
              checked={p.enabled}
              onChange={(e) => set({ ...p, enabled: e.target.checked })}
            />{" "}
            Enable personalization
          </label>
          {p.enabled && (
            <>
              {(["cuisines", "parts"] as const).map((k) => (
                <div key={k}>
                  <h3>
                    {k === "parts" ? "Meal suggestions" : "Favorite cuisines"}
                  </h3>
                  {(k === "parts"
                    ? ["main", "side", "dessert", "beverage"]
                    : [
                        "South Indian",
                        "North Indian",
                        "Healthy",
                        "Street Food",
                        "Chinese",
                        "Seafood",
                        "Desserts",
                        "Biryani",
                      ]
                  ).map((x) => (
                    <button
                      key={x}
                      aria-pressed={p[k].includes(x)}
                      onClick={() => set({ ...p, [k]: toggle(p[k], x) })}
                    >
                      {x}
                    </button>
                  ))}
                </div>
              ))}
              <label>
                Preferred spice
                <select
                  value={p.spice ?? ""}
                  onChange={(e) =>
                    set({
                      ...p,
                      spice: e.target.value === "" ? null : +e.target.value,
                    })
                  }
                >
                  <option value="">Any</option>
                  {[0, 1, 2, 3, 4, 5].map((n) => (
                    <option key={n}>{n}</option>
                  ))}
                </select>
              </label>
              <label>
                Usual meal budget · suggestion only
                <input
                  type="number"
                  min="0"
                  value={p.budget ?? ""}
                  onChange={(e) =>
                    set({
                      ...p,
                      budget: e.target.value === "" ? null : +e.target.value,
                    })
                  }
                />
              </label>
              <label>
                Preferred response language
                <select
                  value={p.language}
                  onChange={(e) => set({ ...p, language: e.target.value })}
                >
                  {Object.entries(languages).map(([k, v]) => (
                    <option key={k} value={k}>
                      {v}
                    </option>
                  ))}
                </select>
              </label>
              <label>
                <input
                  type="checkbox"
                  checked={p.history}
                  onChange={(e) => set({ ...p, history: e.target.checked })}
                />{" "}
                Use delivered dish frequency for ranking
              </label>
              <p>Save dishes in Browse food. See names in My Food Journey.</p>
              {p.favorites.map((id) => (
                <button
                  key={id}
                  onClick={() =>
                    set({ ...p, favorites: toggle(p.favorites, id) })
                  }
                >
                  Remove {id}
                </button>
              ))}
            </>
          )}
          <button
            className="solid"
            onClick={() => save(p.enabled ? p : undefined)}
          >
            {p.enabled ? "Save memory" : "Disable and clear"}
          </button>
          {p.enabled && (
            <button onClick={() => save()}>Clear all memory</button>
          )}
        </fieldset>
      )}
      <div role="status">{notice}</div>
    </article>
  );
}

export type Order = {
  order_id: string;
  restaurant_id: string;
  status: string;
  total: number;
  eta_minutes: number;
  created_at: string;
  events: { status: string; occurred_at: string }[];
  lines: {
    dish_id: string;
    name: string;
    quantity: number;
    unit_price: number;
  }[];
};
export const active = (o: Order) =>
  !["CANCELLED", "DELIVERED"].includes(o.status);
export function Tracker({
  order: o,
  name,
  cancel,
}: {
  order: Order;
  name?: string;
  cancel: () => void;
}) {
  const steps =
    o.status === "CANCELLED"
      ? o.events.map((e) => e.status)
      : ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"];
  return (
    <div className="timeline tracking">
      <div className="kicker">Simulated delivery · {o.restaurant_id}</div>
      <h3>
        {name} · ₹{o.total}
      </h3>
      <strong role="status">{o.status.replaceAll("_", " ")}</strong>
      <small>Order {o.order_id}</small>
      <small>
        {new Date(o.created_at).toLocaleString()} · Original estimate{" "}
        {o.eta_minutes} min
      </small>
      <p>{o.lines.map((l) => l.quantity + " × " + l.name).join(" · ")}</p>
      <progress
        aria-label="Recorded delivery stages"
        value={o.events.length}
        max={steps.length}
      />
      <ol>
        {steps.map((step) => {
          const event = o.events.find((x) => x.status === step);
          return (
            <li key={step} className={event ? "reached" : ""}>
              <span>
                {event ? (step === "CANCELLED" ? "×" : "✓") : "○"}{" "}
                {step.replaceAll("_", " ")}
              </span>
              {event && (
                <time>{new Date(event.occurred_at).toLocaleTimeString()}</time>
              )}
            </li>
          );
        })}
      </ol>
      {["PLACED", "ACCEPTED"].includes(o.status) ? (
        <button onClick={cancel}>Cancel order</button>
      ) : (
        <small>Cancellation closed</small>
      )}
    </div>
  );
}
type Summary = {
  orders: Order[];
  restaurants: Record<string, string>;
  monthly: Record<string, number>;
  total: number;
  count: number;
  cuisines: Record<string, number>;
  frequent: { name: string; units: number; dish_id: string }[];
  favorites: Record<string, string>;
};
type Request = { order_id?: string; dish_id?: string };
type Quote = {
  cart: {
    total: number;
    version: number;
    lines: {
      quantity: number;
      dish: { id: string; name: string; price: number };
    }[];
  };
  prices: Record<string, number>;
  previous: Record<string, number>;
};
export function Journey({ token, shop }: Props & { shop: () => void }) {
  const [data, set] = useState<Summary>();
  const [quote, review] = useState<Quote & { request: Request }>();
  const [error, warn] = useState("");
  const [busy, wait] = useState(false);
  const [revision, reload] = useState(0);
  const memory = useMemory(token);
  const visible = useVisible();
  useEffect(() => {
    if (!visible) return;
    let live = true,
      timer = 0;
    async function refresh() {
      try {
        const d = await api<Summary>("journey", token);
        if (!live) return;
        set(d);
        if (d.orders.some(active)) timer = window.setTimeout(refresh, 5000);
      } catch (e) {
        if (live) warn((e as Error).message);
      }
    }
    refresh();
    return () => {
      live = false;
      clearTimeout(timer);
    };
  }, [token, revision, visible]);
  async function run(task: () => Promise<void>) {
    if (busy) return;
    warn("");
    wait(true);
    try {
      await task();
    } catch (e) {
      warn((e as Error).message);
      review(undefined);
    } finally {
      wait(false);
    }
  }
  const repeat = (request: Request) =>
    run(async () => {
      review({ ...(await api<Quote>("reorder", token, request)), request });
      window.scrollTo(0, 0);
    });
  return (
    <div className="journey">
      <div className="kicker">Your table · order history</div>
      <h2>My Food Journey</h2>
      {error && (
        <p role="alert">
          {error}{" "}
          <button
            onClick={() => {
              reload(revision + 1);
              warn("");
            }}
          >
            Retry
          </button>
        </p>
      )}
      {!data && !error && <p role="status">Loading orders…</p>}
      {quote && (
        <article>
          <h3>Review combined cart · ₹{quote.cart.total}</h3>
          {quote.cart.lines.map(({ dish: d, quantity: q }) => (
            <p key={d.id}>
              {q} × {d.name} · ₹{d.price} each{" "}
              {quote.previous[d.id] &&
                quote.previous[d.id] !== d.price &&
                " · previously ₹" + quote.previous[d.id]}
            </p>
          ))}
          <button
            className="solid"
            disabled={busy}
            onClick={() =>
              run(async () => {
                await api("reorder", token, {
                  ...quote.request,
                  prices: quote.prices,
                  expected_version: quote.cart.version,
                });
                shop();
              })
            }
          >
            Add to cart and review
          </button>
          <button onClick={() => review(undefined)}>Dismiss</button>
        </article>
      )}
      {data && (
        <>
          <div className="metrics">
            {[
              ["Delivered", data.count],
              ["Spent", "₹" + data.total],
              [
                "Average",
                data.count ? "₹" + (data.total / data.count).toFixed(2) : "—",
              ],
            ].map(([label, x]) => (
              <article key={label}>
                {label}
                <strong>{x}</strong>
              </article>
            ))}
          </div>
          <p>
            Delivered orders only · by placement month in India. Cancelled and
            active orders excluded.
          </p>
          <div className="history-grid">
            <article>
              <h3>Monthly spending</h3>
              {!data.count && (
                <p>Your first delivery will start your spending chart.</p>
              )}
              {Object.entries(data.monthly).map(([k, v]) => (
                <div key={k}>
                  {k} · ₹{v}
                  <meter
                    min={0}
                    max={Math.max(...Object.values(data.monthly))}
                    value={v}
                  />
                </div>
              ))}
              <h3>Top cuisines</h3>
              {Object.entries(data.cuisines)
                .map(([k, v]) => k + " × " + v)
                .join(" · ") || "No deliveries yet"}
            </article>
            <article>
              <h3>Most ordered</h3>
              {data.frequent.map((x) => (
                <p key={x.dish_id}>
                  {x.name} × {x.units}
                </p>
              ))}
              {!data.frequent.length && "Your regular dishes will appear here."}
              <h3>Favorites</h3>
              {!memory.prefs?.enabled
                ? "Enable Genie Memory in My profile to save favorites."
                : "Save dishes in Browse food."}
              {Object.entries(data.favorites)
                .filter(([id]) => memory.prefs?.favorites.includes(id))
                .map(([id, name]) => (
                  <div key={id}>
                    {name}
                    <button onClick={() => repeat({ dish_id: id })}>
                      Review dish
                    </button>
                    {memory.favorite(id)}
                  </div>
                ))}
              <div role="status">{memory.notice}</div>
            </article>
          </div>
          <h3>Active & recent orders</h3>
          {!data.orders.length && (
            <article>
              <p>
                No orders yet. Find something delicious to start your journey.
              </p>
              <button onClick={shop}>Browse menu</button>
            </article>
          )}
          <div className="history-grid">
            {data.orders.map((o) => (
              <article key={o.order_id}>
                <Tracker
                  order={o}
                  name={data.restaurants[o.restaurant_id]}
                  cancel={() =>
                    run(async () => {
                      await api("orders/" + o.order_id + "/cancel", token, {});
                      reload(revision + 1);
                    })
                  }
                />
                <button
                  disabled={busy}
                  onClick={() => repeat({ order_id: o.order_id })}
                >
                  Reorder meal
                </button>
                {o.lines.map((l) => (
                  <button
                    key={l.dish_id}
                    disabled={busy}
                    onClick={() =>
                      repeat({ order_id: o.order_id, dish_id: l.dish_id })
                    }
                  >
                    Add {l.quantity} × {l.name}
                  </button>
                ))}
              </article>
            ))}
          </div>
        </>
      )}
    </div>
  );
}

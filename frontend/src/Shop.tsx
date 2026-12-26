import { useVisible, useMemory } from "./Personal";
import { useEffect, useRef, useState } from "react";
import { api, type Profile } from "./api";
import "./shop.css";

type Dish = {
  id: string;
  name: string;
  price: number;
  eta_minutes: number;
  spice_level: number;
  veg_type: string;
  allergens: string[];
};
type Store = {
  id: string;
  name: string;
  cuisine: string;
  distance_km: number;
  rating: number;
};
type Match = { restaurant: Store; match: Dish };
type Cart = {
  lines: { dish: Dish; quantity: number; subtotal: number }[];
  restaurant: Store | null;
  total: number;
  version: number;
  eta_minutes: number | null;
  budget: number | null;
  violations: string[];
};
type Preview = {
  status: "CONFIRMATION_REQUIRED" | "SECOND_CONFIRMATION_REQUIRED";
  cart: Cart;
  delivery: { address: string; city: string };
  confirmation_id: string;
  expires_at: string;
  requires_second_confirmation: boolean;
};
type Order = {
  order_id: string;
  total: number;
  status: string;
  lines: { name: string; quantity: number }[];
  events: { status: string; occurred_at: string }[];
};
type Placed = { status: "PLACED"; order: Order };

function Approval({
  data,
  busy,
  close,
  approve,
}: {
  data: Preview;
  busy: boolean;
  close: () => void;
  approve: () => void;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    ref.current?.showModal();
  }, []);
  const second = data.status === "SECOND_CONFIRMATION_REQUIRED";
  return (
    <dialog
      ref={ref}
      aria-labelledby="review"
      onCancel={(e) => {
        e.preventDefault();
        if (!busy) close();
      }}
    >
      <div className="kicker">{second ? "Second approval" : "Checkout"}</div>
      <h2 id="review">
        {second ? "Confirm high-value order" : "Review your order"}
      </h2>
      <p>
        {data.cart.restaurant?.name} · {data.cart.eta_minutes} min
      </p>
      {data.cart.lines.map((l) => (
        <div className="pair" key={l.dish.id}>
          <span>
            {l.quantity} × {l.dish.name} at ₹{l.dish.price}
          </span>
          <b>₹{l.subtotal}</b>
        </div>
      ))}
      <p>
        Deliver to {data.delivery.address}, {data.delivery.city}
      </p>
      <strong>Total ₹{data.cart.total}</strong>
      {data.requires_second_confirmation && (
        <p>
          Orders over ₹2,000 need two approvals. You’ll review this total again.
        </p>
      )}
      <small className="block mt-3">
        Approval expires at {new Date(data.expires_at).toLocaleTimeString()}
      </small>
      <button className="primary" disabled={busy} onClick={approve}>
        {second
          ? "Confirm again and place order"
          : data.requires_second_confirmation
            ? "Confirm and continue"
            : "Confirm and place order"}
      </button>
      <button disabled={busy} onClick={close}>
        Back to cart
      </button>
    </dialog>
  );
}

export default function Shop({
  profile,
  token,
}: {
  profile: Profile;
  token: string;
}) {
  const [cart, setCart] = useState<Cart>();
  const [orders, setOrders] = useState<Order[]>([]);
  const [matches, setMatches] = useState<Match[]>([]);
  const [menu, setMenu] = useState<{ restaurant: Store; dishes: Dish[] }>();
  const [query, setQuery] = useState("");
  const [error, setError] = useState("");
  const memory = useMemory(token);
  const [busy, setBusy] = useState(false);
  const [preview, setPreview] = useState<Preview>();
  const [budget, setBudget] = useState("");
  const history = () => api<Order[]>("orders", token).then(setOrders);
  const refresh = () => api<Cart>("cart", token).then(setCart);
  async function run(action: () => Promise<void>) {
    if (busy) return;
    setBusy(true);
    setError("");
    try {
      await action();
    } catch (e) {
      setPreview(undefined);
      setError((e as Error).message);
      await Promise.allSettled([refresh(), history()]);
    } finally {
      setBusy(false);
    }
  }
  function search(q: string) {
    return run(async () => {
      const data = await api<{ restaurants: Match[] }>(
        "restaurants?" + q,
        token,
      );
      setQuery(q);
      setMenu(undefined);
      setMatches(data.restaurants);
    });
  }
  useEffect(() => {
    search("");
    Promise.all([refresh(), history()]).catch((e) => setError(e.message));
  }, [token]);
  const visible = useVisible();
  const pending =
    visible &&
    orders.some((o) => !["CANCELLED", "DELIVERED"].includes(o.status));
  useEffect(() => {
    if (!pending) return;
    const id = setInterval(
      () => history().catch((e) => setError(e.message)),
      3000,
    );
    return () => clearInterval(id);
  }, [pending, token]);
  function edit(operation: string, dish_id?: string, quantity = 1) {
    return run(async () =>
      setCart(
        await api<Cart>("cart", token, {
          operation,
          dish_id,
          quantity,
          expected_version: cart?.version,
          limits:
            operation === "add" && budget ? { max_total: Number(budget) } : {},
        }),
      ),
    );
  }
  function review() {
    return run(async () => {
      const data = await api<Preview>("orders/preview", token, {
        expected_version: cart?.version,
        limits: budget ? { max_total: Number(budget) } : {},
      });
      setCart(data.cart);
      setPreview(data);
    });
  }
  function confirm() {
    return run(async () => {
      const result = await api<Preview | Placed>("orders/place", token, {
        confirmation_id: preview?.confirmation_id,
      });
      if (result.status === "PLACED") {
        setPreview(undefined);
        setBudget("");
        await Promise.all([refresh(), history()]);
      } else setPreview(result);
    });
  }
  return (
    <div className="shop">
      <div className="kicker">
        {profile.city} · {profile.diet} ·{" "}
        {profile.allergens.length
          ? "Excluding " + profile.allergens.join(", ")
          : "No listed exclusions"}
      </div>
      <h2>What sounds good?</h2>
      <div role="status">{memory.notice}</div>
      {error && (
        <div className="problem" role="alert">
          {error}
        </div>
      )}
      <form
        className="filters"
        onSubmit={(e) => {
          e.preventDefault();
          const params = new URLSearchParams();
          new FormData(e.currentTarget).forEach((v, k) => {
            if (v) params.set(k, String(v));
          });
          search(params.toString());
        }}
      >
        <label>
          Search
          <input type="search" name="query" placeholder="Dish or restaurant" />
        </label>
        <label>
          Cuisine
          <input name="cuisine" placeholder="e.g. Chinese" />
        </label>
        <label>
          Max price ₹<input name="max_price" type="number" min="0" />
        </label>
        <label>
          Max minutes
          <input name="max_eta_minutes" type="number" min="0" />
        </label>
        <label>
          Spice
          <select name="spice_level">
            <option value="">Any</option>
            {[0, 1, 2, 3, 4, 5].map((n) => (
              <option key={n}>{n}</option>
            ))}
          </select>
        </label>
        <button disabled={busy} className="primary">
          Search
        </button>
      </form>
      <div className="shop-grid">
        <div>
          {menu ? (
            <>
              <button onClick={() => setMenu(undefined)}>← Restaurants</button>
              <h3>{menu.restaurant.name}</h3>
              {menu.dishes.map((d) => (
                <article key={d.id} className="pair">
                  <div>
                    <small>
                      {d.veg_type} · Spice {d.spice_level}/5 · {d.eta_minutes}{" "}
                      min
                    </small>
                    <h4>{d.name}</h4>
                    {memory.favorite(d.id)}₹{d.price}
                    <small className="block">
                      {d.allergens.length
                        ? "Contains " + d.allergens.join(", ")
                        : "No listed allergens"}
                    </small>
                  </div>
                  <button
                    className="pill"
                    disabled={busy || !cart}
                    onClick={() => edit("add", d.id)}
                  >
                    + Add
                  </button>
                </article>
              ))}
            </>
          ) : (
            <>
              <h3>Restaurants near you</h3>
              {!busy && !matches.length && (
                <p>No eligible dishes match. Try adjusting your search.</p>
              )}
              {matches.map(({ restaurant: r, match: d }) => (
                <article className="pair" key={r.id}>
                  <div>
                    <small>
                      {r.cuisine} · {r.distance_km.toFixed(1)} km · ★ {r.rating}
                    </small>
                    <h4>{r.name}</h4>
                    {memory.favorite(d.id)}
                    {d.name} · ₹{d.price} · {d.eta_minutes} min
                  </div>
                  <button
                    className="pill"
                    disabled={busy}
                    onClick={() =>
                      run(async () =>
                        setMenu(
                          await api(
                            "restaurants/" + r.id + "/menu?" + query,
                            token,
                          ),
                        ),
                      )
                    }
                  >
                    View menu
                  </button>
                </article>
              ))}
            </>
          )}
        </div>
        <div>
          <article>
            <div className="pair">
              <h3>Your cart</h3>
              {!!cart?.lines.length && (
                <button disabled={busy} onClick={() => edit("clear")}>
                  Clear
                </button>
              )}
            </div>
            {cart?.restaurant ? (
              <>
                <strong>{cart.restaurant.name}</strong>
                {cart.lines.map(({ dish: d, quantity: q, subtotal }) => (
                  <div className="line" key={d.id}>
                    <div className="pair">
                      {d.name}
                      <b>₹{subtotal}</b>
                    </div>
                    <div className="flex gap-3 items-center">
                      <button
                        className="pill"
                        aria-label={"Decrease " + d.name}
                        disabled={busy}
                        onClick={() =>
                          q === 1
                            ? edit("remove", d.id)
                            : edit("set", d.id, q - 1)
                        }
                      >
                        −
                      </button>
                      {q}
                      <button
                        className="pill"
                        aria-label={"Increase " + d.name}
                        disabled={busy || q >= 99}
                        onClick={() => edit("set", d.id, q + 1)}
                      >
                        +
                      </button>
                      <button
                        disabled={busy}
                        onClick={() => edit("remove", d.id)}
                      >
                        Remove
                      </button>
                    </div>
                  </div>
                ))}
                <div className="pair">
                  <b>Total ₹{cart.total}</b>
                  {cart.eta_minutes} min
                </div>
                {cart.violations.map((v) => (
                  <div role="alert" key={v}>
                    {v.replaceAll("_", " ")}
                  </div>
                ))}
              </>
            ) : (
              <p>Add a dish to get started.</p>
            )}
            <label>
              Cart budget ₹
              <input
                type="number"
                min="0"
                placeholder={cart?.budget?.toString() ?? "No limit"}
                value={budget}
                onChange={(e) => setBudget(e.target.value)}
              />
            </label>
            <small>
              Active cap {cart?.budget == null ? "unset" : "₹" + cart.budget}.
              Adding or reviewing can tighten it until the cart is empty.
            </small>
            <button
              className="primary"
              disabled={busy || !cart?.lines.length}
              onClick={review}
            >
              Review order
            </button>
          </article>
          <h3>Recent orders</h3>
          {!orders.length && <p>No orders yet.</p>}
          {orders.map((o) => (
            <article key={o.order_id}>
              <div className="pair">
                <b>{o.status.replaceAll("_", " ")}</b>₹{o.total}
              </div>
              {o.lines.map((l) => (
                <div key={l.name}>
                  {l.quantity} × {l.name}
                </div>
              ))}
              <details>
                <summary>Track order</summary>
                {o.events.map((e) => (
                  <div key={e.status}>
                    {e.status} · {new Date(e.occurred_at).toLocaleTimeString()}
                  </div>
                ))}
              </details>
              {["ACCEPTED", "PLACED"].includes(o.status) && (
                <button
                  disabled={busy}
                  onClick={() =>
                    run(async () => {
                      await api("orders/" + o.order_id + "/cancel", token, {});
                      await history();
                    })
                  }
                >
                  Cancel order
                </button>
              )}
            </article>
          ))}
        </div>
      </div>
      {preview && (
        <Approval
          key={preview.status}
          data={preview}
          busy={busy}
          approve={confirm}
          close={() => setPreview(undefined)}
        />
      )}
    </div>
  );
}

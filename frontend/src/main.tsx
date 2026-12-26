import { Memory, Journey } from "./Personal";
import { useEffect, useState, type FormEvent } from "react";
import { createRoot } from "react-dom/client";
import { api, waitForServer, type Profile } from "./api";
import "./style.css";
import Shop from "./Shop";
import Genie from "./Genie";

type Point = [number, number];
type Areas = { centers: Record<string, Point>; radius: number };
function within([lat, lng]: Point, [a, b]: Point, radius: number) {
  const rad = Math.PI / 180;
  const h =
    Math.sin(((lat - a) * rad) / 2) ** 2 +
    Math.cos(lat * rad) *
      Math.cos(a * rad) *
      Math.sin(((lng - b) * rad) / 2) ** 2;
  return 12742 * Math.asin(Math.sqrt(h)) <= radius;
}
const diets = {
  veg: "Vegetarian",
  jain: "Jain",
  eggetarian: "Eggetarian",
  nonveg: "Non-vegetarian",
};
const allergens = [
  "peanut",
  "tree_nut",
  "soy",
  "egg",
  "gluten",
  "shellfish",
  "dairy",
];
function Brand() {
  return (
    <div className="flex items-center gap-2 text-xl font-black tracking-tight">
      <span className="mark">✦</span>Twiggy Genie
    </div>
  );
}
function Hero() {
  return (
    <aside>
      <Brand />
      <div className="my-auto">
        <h1>
          Good food.
          <br />
          <em>Your way.</em>
        </h1>
        <p>
          Set your preferences once, from the foods you love to the ingredients
          you avoid.
        </p>
        <img src="/bowl.svg" alt="" width="440" height="280" />
      </div>
      <small>
        ✳ &nbsp; Bengaluru · Chennai · Delhi · Hyderabad · Mumbai · Pune
      </small>
    </aside>
  );
}
function App() {
  const [startup, setStartup] = useState<"waiting" | "ready" | "failed">("waiting");
  useEffect(() => {
    if (startup !== "waiting") return;
    const controller = new AbortController();
    void waitForServer(controller.signal).then((ok) => {
      if (!controller.signal.aborted) setStartup(ok ? "ready" : "failed");
    });
    return () => controller.abort();
  }, [startup]);
  const [shop, setShop] = useState(false);
  const [journey, setJourney] = useState(false);
  const [genie, setGenie] = useState(false);
  const [register, setRegister] = useState(false);
  const [session, setSession] = useState<{
    token: string;
    profile: Profile | null;
  } | null>(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const profile = session?.profile;
  const [areas, setAreas] = useState<Areas>({ centers: {}, radius: 0 });
  const [city, setCity] = useState("");
  const [point, setPoint] = useState(["", ""]);
  const [locating, setLocating] = useState(false);
  const center = areas.centers[city];
  const approximate = center && point.every((v, i) => Number(v) === center[i]);
  const mismatch =
    profile &&
    !within(
      [profile.lat, profile.lng],
      areas.centers[profile.city],
      areas.radius,
    );
  function resetLocation(name: string) {
    setCity(name);
    setPoint(areas.centers[name].map(String));
    setError("");
  }
  function locate() {
    if (!navigator.geolocation) {
      setError(
        "Location unavailable. Use the city centre or advanced settings.",
      );
      return;
    }
    setLocating(true);
    navigator.geolocation.getCurrentPosition(
      ({ coords }) => {
        const pair: Point = [coords.latitude, coords.longitude];
        setLocating(false);
        if (!within(pair, center, areas.radius)) {
          setError(
            "Your location is outside the selected city. Check your city or use its centre.",
          );
          return;
        }
        setPoint(pair.map(String));
        setError("");
      },
      () => {
        setLocating(false);
        setError(
          "Location unavailable. Allow location access or use the city centre.",
        );
      },
      { timeout: 10000 },
    );
  }
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (startup !== "ready" || busy) return;
    const form = new FormData(event.currentTarget);
    setBusy(true);
    setError("");
    setNotice("");
    try {
      if (!session) {
        const { token } = await api<{ token: string }>(
          register ? "auth/register" : "auth/login",
          "",
          Object.fromEntries(form),
        );
        const [saved, zones] = await Promise.all([
          api<Profile | null>("profile", token),
          api<Areas>("cities", token),
        ]);
        setAreas(zones);
        setCity(saved?.city ?? "");
        const valid =
          saved &&
          within(
            [saved.lat, saved.lng],
            zones.centers[saved.city],
            zones.radius,
          );
        setPoint(
          saved
            ? (valid ? [saved.lat, saved.lng] : zones.centers[saved.city]).map(
                String,
              )
            : ["", ""],
        );
        setSession({ token, profile: saved });
        setGenie(!!valid);
      } else {
        const saved = await api<Profile>(
          "profile",
          session.token,
          {
            ...Object.fromEntries(form),
            version: profile?.version ?? 0,
            lat: Number(form.get("lat")),
            lng: Number(form.get("lng")),
            budget:
              form.get("budget") === "" ? null : Number(form.get("budget")),
            allergens: form.getAll("allergens"),
          },
          "PUT",
        );
        setSession({ ...session, profile: saved });
        setGenie(true);
      }
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  async function logout() {
    setBusy(true);
    setError("");
    setNotice("");
    try {
      await api("auth/logout", session!.token, {}, "POST");
    } catch {
      setError("Signed out locally. Server revocation could not be confirmed.");
    } finally {
      setSession(null);
      setShop(false);
      setJourney(false);
      setGenie(false);
      setRegister(false);
      setBusy(false);
    }
  }
  return (
    <main className={session ? "signed" : ""}>
      {!session ? (
        <Hero />
      ) : (
        <header className="account-head">
          <Brand />
          {profile && !mismatch && (
            <button
              className="genie-nav"
              disabled={busy}
              onClick={() => {
                setJourney(false);
                setGenie(!genie);
                setShop(false);
              }}
            >
              {genie ? "My profile" : "Open Genie"}
            </button>
          )}
          {profile && !mismatch && (
            <button
              disabled={busy}
              onClick={() => {
                setShop(!shop);
                setJourney(false);
                setGenie(false);
              }}
            >
              {shop ? "My profile" : "Browse food"}
            </button>
          )}
          {profile && !mismatch && (
            <button
              onClick={() => {
                setJourney(!journey);
                setShop(false);
                setGenie(false);
              }}
            >
              {journey ? "My profile" : "My Food Journey"}
            </button>
          )}
          <button disabled={busy} onClick={logout}>
            Sign out
          </button>
        </header>
      )}
      {journey && profile && session ? (
        <Journey
          token={session.token}
          shop={() => {
            setJourney(false);
            setShop(true);
          }}
        />
      ) : genie && profile && session ? (
        <Genie profile={profile} token={session.token} />
      ) : shop && profile && session ? (
        <Shop token={session.token} profile={profile} />
      ) : (
        <section>
          <form
            key={session ? "profile" : register ? "register" : "login"}
            onSubmit={submit}
          >
            <div className="kicker">
              {session
                ? "Food profile"
                : register
                  ? "Join Twiggy"
                  : "Your account"}
            </div>
            <h2>
              {session
                ? profile
                  ? "Your preferences"
                  : "Let’s get set up"
                : register
                  ? "Create an account"
                  : "Welcome back"}
            </h2>
            {!session ? (
              <>
                <p>
                  {register
                    ? "Save your delivery details and dietary needs."
                    : "Sign in to start ordering with Genie."}
                </p>
                <label>
                  Email address
                  <input
                    required
                    name="email"
                    autoComplete="email"
                    type="email"
                    placeholder="you@example.com"
                  />
                </label>
                <label>
                  Password
                  <input
                    required
                    name="password"
                    autoComplete={
                      register ? "new-password" : "current-password"
                    }
                    type="password"
                    minLength={12}
                    maxLength={128}
                    placeholder="At least 12 characters"
                  />
                </label>
              </>
            ) : (
              <>
                <p>Use your delivery location for accurate travel estimates.</p>
                <div className="grid gap-x-5 sm:grid-cols-2">
                  <label>
                    Full name
                    <input
                      required
                      name="name"
                      maxLength={100}
                      autoComplete="name"
                      defaultValue={profile?.name}
                    />
                  </label>
                  <label>
                    City
                    <select
                      required
                      name="city"
                      value={city}
                      disabled={locating}
                      onChange={(e) => resetLocation(e.target.value)}
                    >
                      <option disabled value="">
                        Choose a city
                      </option>
                      {Object.keys(areas.centers)
                        .sort()
                        .map((c) => (
                          <option key={c}>{c}</option>
                        ))}
                    </select>
                  </label>
                  <label className="sm:col-span-2">
                    Delivery address
                    <input
                      required
                      name="address"
                      minLength={3}
                      maxLength={300}
                      autoComplete="street-address"
                      defaultValue={profile?.address}
                    />
                  </label>
                  <div className="sm:col-span-2 rounded-xl bg-orange-50 p-4 text-sm">
                    {mismatch && (
                      <p role="alert">
                        Saved coordinates are outside {profile.city}. Review the
                        suggested location and save to continue.
                      </p>
                    )}
                    <div aria-live="polite">
                      {!center
                        ? "Choose a city for a delivery estimate."
                        : approximate
                          ? "Approximate location · " + city + " city centre"
                          : "Custom delivery coordinates · " + city}
                    </div>
                    <div className="flex gap-4 my-2 text-orange-800 font-bold">
                      <button
                        type="button"
                        disabled={!center || locating}
                        onClick={locate}
                      >
                        {locating ? "Locating…" : "Use my location"}
                      </button>
                      {center && !approximate && (
                        <button
                          type="button"
                          disabled={locating}
                          onClick={() => resetLocation(city)}
                        >
                          Use city centre
                        </button>
                      )}
                    </div>
                    <details>
                      <summary className="cursor-pointer">
                        Advanced location settings
                      </summary>
                      {(["lat", "lng"] as const).map((key, i) => (
                        <label key={key}>
                          {i ? "Longitude" : "Latitude"}
                          <input
                            required
                            name={key}
                            type="number"
                            min={i ? -180 : -90}
                            max={i ? 180 : 90}
                            step="any"
                            value={point[i]}
                            onChange={(e) =>
                              setPoint(
                                point.map((v, j) =>
                                  j === i ? e.target.value : v,
                                ),
                              )
                            }
                          />
                        </label>
                      ))}
                    </details>
                  </div>
                  <label>
                    Diet
                    <select
                      required
                      name="diet"
                      defaultValue={profile?.diet ?? ""}
                    >
                      <option disabled value="">
                        Choose your diet
                      </option>
                      {Object.entries(diets).map(([k, v]) => (
                        <option key={k} value={k}>
                          {v}
                        </option>
                      ))}
                    </select>
                  </label>
                  <label>
                    Default budget (₹)
                    <input
                      name="budget"
                      type="number"
                      min="0"
                      max="2147483647"
                      placeholder="No limit"
                      defaultValue={profile?.budget ?? ""}
                    />
                  </label>
                </div>
                <fieldset className="mt-6">
                  <legend>Allergens to avoid</legend>
                  <div className="flex flex-wrap gap-2 mt-3">
                    {allergens.map((a) => (
                      <label key={a} className="chip">
                        <input
                          type="checkbox"
                          name="allergens"
                          value={a}
                          defaultChecked={profile?.allergens.includes(a)}
                        />
                        {a.replace("_", " ")}
                      </label>
                    ))}
                  </div>
                </fieldset>
              </>
            )}
            {error && (
              <p role="alert" className="text-red-800">
                {error}
              </p>
            )}
            {notice && (
              <p role="status" className="text-green-800">
                {notice}
              </p>
            )}
            {startup === "waiting" && (
              <p role="status">
                Connecting to Twiggy Genie. Our free server can take 30–90 seconds
                to wake up. You can fill in this form while you wait.
              </p>
            )}
            {startup === "failed" && (
              <div role="alert">
                We couldn’t reach Twiggy Genie. Your details are still here.{" "}
                <button type="button" className="underline" onClick={() => setStartup("waiting")}>
                  Retry connection
                </button>
              </div>
            )}
            <button className="primary" disabled={busy || locating || startup !== "ready"}>
              {busy
                ? "Please wait…"
                : session
                  ? "Save profile"
                  : register
                    ? "Create account"
                    : "Sign in"}{" "}
              <span aria-hidden>→</span>
            </button>
            {!session && (
              <p className="text-center text-sm">
                {register ? "Already a member?" : "New to Twiggy Genie?"}{" "}
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => {
                    setRegister(!register);
                    setError("");
                  }}
                >
                  {register ? "Sign in" : "Create account"}
                </button>
              </p>
            )}
          </form>
          {session && profile && !mismatch && <Memory token={session.token} />}
        </section>
      )}
    </main>
  );
}
function SlowRequest() {
  const [count, setCount] = useState(0);
  useEffect(() => {
    const wait = () => setCount((n) => n + 1);
    const done = () => setCount((n) => Math.max(0, n - 1));
    window.addEventListener("twiggy-wait", wait);
    window.addEventListener("twiggy-ready", done);
    return () => {
      window.removeEventListener("twiggy-wait", wait);
      window.removeEventListener("twiggy-ready", done);
    };
  }, []);
  return count > 0 ? (
    <div
      role="status"
      className="fixed bottom-4 left-4 right-4 z-50 rounded-xl bg-orange-950 p-4 text-center text-white pointer-events-none"
    >
      Still connecting. The server may be waking up. This can take about a
      minute. Please leave this page open.
    </div>
  ) : null;
}
createRoot(document.getElementById("root")!).render(
  <>
    <SlowRequest />
    <App />
  </>,
);

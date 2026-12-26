/// <reference types="vite/client" />
const origin = (import.meta.env.VITE_API_BASE_URL ?? "").replace(/\/+$/, "");
if (origin && !/^https:\/\/[a-zA-Z0-9.-]+(:[0-9]+)?$/.test(origin))
  throw new Error("Set VITE_API_BASE_URL to the HTTPS API origin");
export async function waitForServer(signal: AbortSignal) {
  for (const delay of [0, 1000, 2000]) {
    if (delay) {
      await new Promise<void>((resolve) => {
        const timer = window.setTimeout(resolve, delay);
        signal.addEventListener("abort", () => {
          window.clearTimeout(timer);
          resolve();
        }, { once: true });
      });
    }
    if (signal.aborted) return false;
    try {
      const response = await fetch(origin + "/api/ready", {
        signal: AbortSignal.any([signal, AbortSignal.timeout(30000)]),
        cache: "no-store",
        redirect: "error",
      });
      if (response.ok && (await response.json()).ready === true) return true;
      if (response.status < 500 && !response.ok) return false;
    } catch {
      if (signal.aborted) return false;
    }
  }
  return false;
}
export async function request(path: string, options: RequestInit) {
  const timer = window.setTimeout(() => {
    waiting = true;
    window.dispatchEvent(new Event("twiggy-wait"));
  }, 3500);
  let waiting = false;
  try {
    const response = await fetch(origin + "/api/" + path, {
      ...options,
      redirect: "error",
    });
    if (response.headers.get("content-type")?.includes("text/html"))
      throw new Error();
    return response;
  } catch (e) {
    if (options.signal?.aborted) throw e;
    throw new Error(
      "Cannot reach Twiggy. Check your connection and review your cart or orders before retrying.",
    );
  } finally {
    window.clearTimeout(timer);
    if (waiting) window.dispatchEvent(new Event("twiggy-ready"));
  }
}
export type Profile = {
  name: string;
  address: string;
  lat: number;
  lng: number;
  city: string;
  diet: string;
  allergens: string[];
  budget: number | null;
  version: number;
};
export async function api<T>(
  path: string,
  token = "",
  body?: object,
  method = body ? "POST" : "GET",
): Promise<T> {
  const response = await request(path, {
    method,
    headers: {
      ...(token ? { Authorization: "Bearer " + token } : {}),
      ...(body ? { "Content-Type": "application/json" } : {}),
    },
    body: body ? JSON.stringify(body) : undefined,
  });
  if (response.status === 204) return undefined as T;
  if (response.status === 429)
    throw new Error("Too many requests. Please wait and try again.");
  if (response.status >= 500)
    throw new Error(
      "Service temporarily unavailable. Review your cart before retrying.",
    );
  const result = await response.json();
  if (!response.ok) {
    const detail = result.detail;
    throw new Error(
      Array.isArray(detail)
        ? detail.map((e) => e.loc.slice(1).join(" ") + ": " + e.msg).join(". ")
        : detail || "Request failed",
    );
  }
  return result;
}

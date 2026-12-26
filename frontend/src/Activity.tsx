import { useEffect, useState } from "react";
import "./activity.css";

type Status =
  | "completed"
  | "failed"
  | "running"
  | "retrying"
  | "pending"
  | "blocked"
  | "awaiting";
type Entry = {
  id: string;
  conversation: string;
  turn: string;
  sequence: number;
  timestamp: string;
  kind:
    | "tool"
    | "model"
    | "connection"
    | "workflow"
    | "validation"
    | "optimization"
    | "order"
    | "authorization";
  operation: string;
  status: Status;
  summary: string;
  ms?: number;
  attempt?: number;
  call?: string;
  error?: string;
  input?: string;
  counts?: Record<string, number>;
};
export type Check = {
  constraint: string;
  explanation: string;
  status:
    | "satisfied"
    | "not satisfied"
    | "awaiting"
    | "unknown"
    | "not applicable"
    | "requires clarification";
  actual?: number | string;
  requested?: number | string;
  source: string;
  limitation?: string;
};
type Fact = { reason: string; tradeoff?: string; checks: Check[] };
type Signal = { name: string; data: unknown };
const time = (n?: number) =>
  n == null
    ? ""
    : n >= 1000
      ? (n / 1000).toFixed(2) + " s"
      : Number(n.toFixed(2)) + " ms";
const label = (s: string) => s.replaceAll("_", " ");
export function Safety({
  checks,
  title = "Safety Checks",
}: {
  checks?: Check[];
  title?: string;
}) {
  if (!checks?.length) return null;
  const visible = checks.filter((c) => c.status !== "not applicable");
  const blocked = visible.filter((c) => c.status === "not satisfied");
  return (
    <details className="safety">
      <summary>
        {title} · {visible.filter((c) => c.status === "satisfied").length}{" "}
        passed{blocked.length > 0 ? " · " + blocked.length + " failed" : ""}
        {visible.some((c) => c.status === "unknown") ? " · unknowns" : ""}
      </summary>
      <p>Allergens rely on catalogue labels only. Cross-contact is unknown.</p>
      {visible.map((c, i) => (
        <div className="check-line" key={i}>
          <b data-state={c.status}>{c.status}</b> {c.explanation}
        </div>
      ))}
      <details>
        <summary>Check details</summary>
        {checks.map((c, i) => (
          <p key={i}>
            <strong>{c.constraint}</strong> · {c.status}
            {c.actual != null && " · actual " + c.actual}
            {c.requested != null && " · requested " + c.requested}
            <br />
            {c.source} {c.limitation}
          </p>
        ))}
      </details>
    </details>
  );
}
export function Why({
  events,
  kind,
  index,
}: {
  events: Signal[];
  kind: string;
  index: number;
}) {
  const info = events.find(
    (e) => e.name === "explanation" && (e.data as { for: string }).for === kind,
  )?.data as { items: Fact[] } | undefined;
  const fact = info?.items[index];
  if (!fact) return null;
  return (
    <div className="why">
      <details>
        <summary>Why Genie recommends this</summary>
        <p>{fact.reason}</p>
        {fact.checks
          .filter(
            (c) =>
              ["diet", "allergens"].includes(c.constraint) &&
              c.status !== "not applicable",
          )
          .map((c) => (
            <p key={c.constraint}>
              {c.constraint === "diet"
                ? c.requested + " diet"
                : "Listed allergen exclusions"}{" "}
              · {c.status}
            </p>
          ))}
        {fact.checks
          .filter((c) =>
            [
              "budget",
              "eta",
              "components",
              "diners",
              "allocation",
              "cuisine",
            ].includes(c.constraint),
          )
          .map((c, i) => (
            <p key={i}>
              {c.explanation}
              {c.constraint === "components"
                ? " · " + c.actual + "/" + c.requested
                : ""}
            </p>
          ))}
        {fact.tradeoff && <p className="difference">{fact.tradeoff}</p>}
        <p>Eligibility only. Checkout requires separate approval.</p>
      </details>
      <Safety checks={fact.checks} />
    </div>
  );
}
export function useExpired(expiry?: string) {
  const [, refresh] = useState(0);
  useEffect(() => {
    if (!expiry) return;
    const wait = Date.parse(expiry) - Date.now();
    if (wait <= 0) return;
    const timer = window.setTimeout(() => refresh((n) => n + 1), wait + 20);
    return () => clearTimeout(timer);
  }, [expiry]);
  return !!expiry && Date.parse(expiry) <= Date.now();
}
export function Activity({ events }: { events: Signal[] }) {
  const rows = events
    .filter((e) => e.name === "activity")
    .map((e) => e.data as Entry);
  if (!rows.length) return null;
  const calls = rows.filter((r) => r.kind === "tool");
  const starts = calls.filter(
    (r) => r.status === "running" || r.status === "retrying",
  );
  const ends = calls.filter(
    (r) => r.status === "completed" || r.status === "failed",
  );
  const terminal = new Map(ends.map((r) => [r.call, r]));
  const timeline = rows.filter((r) => r.kind !== "tool" || starts.includes(r));
  const total = rows.find((r) => r.operation === "Response");
  const model = rows.find((r) => r.kind === "model");
  const optimization = rows.find((r) => r.kind === "optimization");
  const failed = ends.filter((r) => r.status === "failed").length;
  const retries = starts.filter((r) => r.status === "retrying").length;
  const block = rows.find((r) => r.status === "blocked");
  const auth = rows.filter((r) => r.kind === "authorization").at(-1);
  const ready = rows.some((r) => r.operation === "Discover tools");
  const latest = rows.at(-1)!;
  const duration = ends.reduce((n, r) => n + (r.ms ?? 0), 0);
  return (
    <>
      <details className="activity">
        <summary>
          <strong>Genie Activity</strong>
          <span>
            {starts.length} MCP {starts.length === 1 ? "attempt" : "attempts"}{" "}
            {failed > 0 && " · " + failed + " failed"} ·{" "}
            {total ? time(total.ms) : label(latest.operation)}
          </span>
        </summary>
        <div className="activity-head">
          <b>
            {ready
              ? "MCP verified · 8 tools"
              : rows.some((r) => r.operation === "Initialize MCP")
                ? "MCP initialized"
                : "MCP unverified"}
          </b>
          <p>
            {ends.length - failed} completed · {failed} failed · {retries}{" "}
            retries
          </p>
          <p>
            Tool time {time(duration)} {model && " · Gemini " + time(model.ms)}{" "}
            {optimization && " · Solver " + time(optimization.ms)}
          </p>
          <small>
            Times overlap with the full turn. Response time ends after streaming
            the reply.
          </small>
          {auth && <p>{auth.summary}</p>}
        </div>
        <ol>
          {timeline.map((start) => {
            const end = start.call ? terminal.get(start.call) : undefined;
            const r = end || start;
            return (
              <li key={start.id} data-state={r.status}>
                <details>
                  <summary>
                    <span>
                      <b>{r.kind === "tool" ? "MCP" : r.kind}</b>{" "}
                      {label(r.operation)}
                      {(start.attempt ?? 0) > 1 &&
                        " · retry " + ((start.attempt ?? 1) - 1)}
                    </span>
                    <span>
                      {r.status} {time(r.ms)}
                    </span>
                  </summary>
                  <p>{r.summary}</p>
                  {start.input && <p>Input · {start.input}</p>}
                  <small>
                    {new Date(start.timestamp).toLocaleTimeString()}{" "}
                    {end &&
                      " → " + new Date(end.timestamp).toLocaleTimeString()}{" "}
                    {r.error && " · " + label(r.error)}
                  </small>
                </details>
                {r.counts && (
                  <p className="event-counts">
                    {Object.entries(r.counts)
                      .map(
                        ([key, v]) =>
                          v +
                          " " +
                          (v === 1
                            ? key.replace(/dishes$/, "dish").replace(/s$/, "")
                            : key),
                      )
                      .join(" · ")}
                  </p>
                )}
                {r.kind === "optimization" && (
                  <small>{r.summary} No catalogue-wide ranking.</small>
                )}
              </li>
            );
          })}
        </ol>
      </details>
      {block && (
        <p className="blocked">
          {block.operation} · {block.summary}
        </p>
      )}
      {auth?.operation === "Final checkout" && (
        <p className="authorized">Order placed · {auth.summary}</p>
      )}
    </>
  );
}

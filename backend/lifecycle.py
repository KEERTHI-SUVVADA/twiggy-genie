import asyncio
import os
import time
from contextlib import asynccontextmanager
from datetime import timedelta

from anyio import to_thread
from dotenv import load_dotenv
from sqlalchemy import func, select

from backend import schema as s
from backend.contracts import Order
from backend.guardrails import require

load_dotenv()
STATES = ("PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED")
INTERVAL = timedelta(seconds=int(os.getenv("ORDER_STEP_SECONDS", "30")))
if INTERVAL.total_seconds() <= 0:
    raise ValueError("ORDER_STEP_SECONDS must be positive")


def locked_order(db, uid, oid):
    row = db.execute(
        select(s.orders)
        .where(s.orders.c.user_id == uid, s.orders.c.id == oid)
        .with_for_update()
    ).one_or_none()
    require(row, "NOT_FOUND", "Order not found.")
    if row.next_transition_at:
        row = reconcile(db, row, db.scalar(select(func.clock_timestamp())))
    return row


def track(db, uid, oid):
    row = locked_order(db, uid, oid)
    lines = (
        db.execute(
            select(s.order_lines)
            .where(s.order_lines.c.order_id == oid)
            .order_by(s.order_lines.c.dish_id)
        )
        .mappings()
        .all()
    )
    events = (
        db.execute(
            select(s.order_events)
            .where(s.order_events.c.order_id == oid)
            .order_by(s.order_events.c.sequence)
        )
        .mappings()
        .all()
    )
    return Order(order_id=oid, **row._mapping, lines=lines, events=events)


def history(db, uid, offset, limit):
    ids = db.scalars(
        select(s.orders.c.id)
        .where(s.orders.c.user_id == uid)
        .order_by(s.orders.c.created_at.desc(), s.orders.c.id)
        .offset(offset)
        .limit(limit)
    ).all()
    return [track(db, uid, oid) for oid in ids]


def transition(db, row, status, at):
    deadline = None if status in ("DELIVERED", "CANCELLED") else at + INTERVAL
    updated = db.execute(
        s.orders.update()
        .where(s.orders.c.id == row.id)
        .values(status=status, next_transition_at=deadline)
        .returning(s.orders)
    ).one()
    db.execute(
        s.order_events.insert().values(
            order_id=row.id,
            sequence=STATES.index(row.status) + 2,
            status=status,
            occurred_at=at,
        )
    )
    return updated


def cancel(db, uid, oid):
    row = locked_order(db, uid, oid)
    if row.status != "CANCELLED":
        require(
            row.status in STATES[:2],
            "TOO_LATE",
            "Cancellation ends when preparation starts.",
        )
        transition(db, row, "CANCELLED", db.scalar(select(func.clock_timestamp())))
    return track(db, uid, oid)


def advance(db):
    due = db.execute(
        select(s.orders)
        .where(
            s.orders.c.status.in_(STATES[:-1]),
            s.orders.c.next_transition_at <= func.now(),
        )
        .order_by(s.orders.c.next_transition_at, s.orders.c.id)
        .limit(100)
        .with_for_update(skip_locked=True)
    ).all()
    if due:
        # Finish overdue steps under the same lock, preserving scheduled timestamps.
        now = db.scalar(select(func.now()))
        for row in due:
            reconcile(db, row, now)
    return len(due)


def reconcile(db, row, now):
    while row.next_transition_at and row.next_transition_at <= now:
        row = transition(
            db, row, STATES[STATES.index(row.status) + 1], row.next_transition_at
        )
    return row


def tick(clean):
    from backend.db import engine
    from backend.operations import cleanup

    with engine.begin() as db:
        changed = advance(db)
        pending = db.scalar(
            select(s.orders.c.id)
            .where(s.orders.c.next_transition_at.is_not(None))
            .limit(1)
        )
    if clean:
        with engine.begin() as db:
            cleanup(db)
    return 0.1 if changed == 100 else (1 if pending else 3600)


class WakeOrders:
    """Signal after the request transaction has closed, including MCP calls."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        try:
            await self.app(scope, receive, send)
        finally:
            if (
                scope["type"] == "http"
                and scope["method"] == "POST"
                and scope["path"] in {"/mcp", "/api/orders/place"}
            ):
                wake = getattr(scope["app"].state, "order_wake", None)
                if wake:
                    wake.set()


@asynccontextmanager
async def managed_worker(app):
    if os.getenv("INTEGRATED_WORKER") != "1":
        yield
        return
    wake = app.state.order_wake = asyncio.Event()
    stopping = False

    async def loop():
        cleanup_at = 0
        while not stopping:
            wake.clear()
            clean = time.monotonic() >= cleanup_at
            try:
                delay = await to_thread.run_sync(tick, clean)
                app.state.worker_ok = True
                if clean:
                    cleanup_at = time.monotonic() + 3600
            except Exception:  # noqa: BLE001
                app.state.worker_ok = False
                print('{"event":"worker_error"}', flush=True)
                delay = 10
            if not stopping:
                try:
                    await asyncio.wait_for(wake.wait(), delay)
                except TimeoutError:
                    pass

    task = asyncio.create_task(loop())
    app.state.worker_task = task
    try:
        yield
    finally:
        stopping = True
        wake.set()
        await task
        del app.state.order_wake


def run():
    import signal
    import threading

    from backend.db import engine
    from backend.operations import cleanup, heartbeat

    stopping = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stopping.set())
    next_beat = next_cleanup = 0
    while not stopping.is_set():
        try:
            with engine.begin() as db:
                changed = advance(db)
                if time.monotonic() >= next_beat:
                    heartbeat(db)
                    next_beat = time.monotonic() + 15
            if time.monotonic() >= next_cleanup:
                with engine.begin() as db:
                    removed = cleanup(db)
                print(f'{{"event":"cleanup","expired_users":{removed}}}', flush=True)
                next_cleanup = time.monotonic() + 3600
            if changed:
                continue
        except Exception:  # noqa: BLE001
            print('{"event":"worker_error"}', flush=True)
        stopping.wait(1)
    engine.dispose()


if __name__ == "__main__":
    run()

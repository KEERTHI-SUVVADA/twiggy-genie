"""Cross-process quotas and expired development account retention."""

import os
from datetime import timedelta
from hashlib import sha256

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert

from backend import schema as s


def consume(db, scope, identity, limit, seconds=60):
    if limit <= 0:
        return False
    table = s.operations
    key = scope + ":" + sha256(str(identity).encode()).hexdigest()
    deadline = func.now() + timedelta(seconds=seconds)
    expired = table.c.expires_at <= func.now()
    from sqlalchemy import case, or_

    stmt = insert(table).values(name=key, value=1, expires_at=deadline)
    stmt = stmt.on_conflict_do_update(
        index_elements=["name"],
        set_={
            "value": case((expired, 1), else_=table.c.value + 1),
            "expires_at": case((expired, deadline), else_=table.c.expires_at),
        },
        where=or_(expired, table.c.value < limit),
    ).returning(table.c.value)
    return db.scalar(stmt) is not None


def heartbeat(db):
    op = s.operations
    stmt = insert(op).values(
        name="worker", value=1, expires_at=func.now() + timedelta(seconds=90)
    )
    db.execute(
        stmt.on_conflict_do_update(
            index_elements=["name"], set_={"expires_at": stmt.excluded.expires_at}
        )
    )


def cleanup(db):
    for t in (s.mutation_keys, s.operations):
        db.execute(t.delete().where(t.c.expires_at <= func.now()))
    # No refresh token or password for eval users. Require every credential
    # to have expired at least one full retention period ago.
    cutoff = func.now() - timedelta(
        days=max(1, int(os.getenv("EVAL_RETENTION_DAYS", "14")))
    )
    u = s.users.c
    recent = (
        select(1)
        .where(s.credentials.c.user_id == u.id, s.credentials.c.expires_at > cutoff)
        .exists()
    )
    active = (
        select(1)
        .where(
            s.orders.c.user_id == u.id,
            s.orders.c.status.not_in(["DELIVERED", "CANCELLED"]),
        )
        .exists()
    )
    ids = list(
        db.scalars(
            select(u.id)
            .where(u.is_eval, u.created_at < cutoff, ~recent, ~active)
            .limit(50)
            .with_for_update(skip_locked=True)
        )
    )
    if not ids:
        return 0
    orders = select(s.orders.c.id).where(s.orders.c.user_id.in_(ids))
    carts = select(s.carts.c.id).where(s.carts.c.user_id.in_(ids))
    for t in (s.order_events, s.order_lines):
        db.execute(t.delete().where(t.c.order_id.in_(orders)))
    db.execute(s.cart_lines.delete().where(s.cart_lines.c.cart_id.in_(carts)))
    for t in (
        s.orders,
        s.confirmations,
        s.mutation_keys,
        s.carts,
        s.chat_threads,
        s.credentials,
        s.profile_allergens,
        s.profiles,
    ):
        db.execute(t.delete().where(t.c.user_id.in_(ids)))
    db.execute(s.users.delete().where(u.id.in_(ids), u.is_eval))
    return len(ids)

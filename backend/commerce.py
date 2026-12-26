"""One transaction per caller. Lock the profile first, including on first cart creation."""

import json
import secrets
from datetime import timedelta
from hashlib import sha256

from sqlalchemy import func, select

from backend import schema as s
from backend.catalogue import catalogue, profile
from backend.contracts import Cart, Delivery, Limits, Line, Placed, Preview
from backend.guardrails import enforce, require, tighten, violation
from backend.lifecycle import INTERVAL, track


def digest(value):
    return sha256(value.encode()).hexdigest()


class Basket:
    def __init__(self, db, uid, expected_version=None):
        self.db, self.uid = db, uid
        self.profile, self.policy = profile(db, uid, write=True)
        self.delivery = Delivery(**self.profile._mapping)
        cart = db.execute(
            select(s.carts).where(s.carts.c.user_id == uid).with_for_update()
        ).one_or_none()
        if cart is None:
            cart = db.execute(
                s.carts.insert()
                .values(user_id=uid, version=0, constraints={})
                .returning(s.carts)
            ).one()
        self.id, self.version, self.rid = cart.id, cart.version, cart.restaurant_id
        require(
            expected_version in (None, self.version),
            "CART_CHANGED",
            "Cart changed. Refresh it before continuing.",
        )
        self.limits = Limits(**cart.constraints)
        self.items = dict(
            db.execute(
                select(s.cart_lines.c.dish_id, s.cart_lines.c.quantity).where(
                    s.cart_lines.c.cart_id == self.id
                )
            ).all()
        )

    def view(self):
        rules = tighten(self.policy, self.limits)
        restaurant = None
        lines = []
        errors = []
        if self.items:
            stores, dishes = catalogue(
                self.db, self.profile.lat, self.profile.lng, ids=list(self.items)
            )
            require(
                len(stores) == 1 and (not self.rid or self.rid in stores),
                "MIXED_RESTAURANTS",
                "Clear your cart before switching restaurants.",
            )
            restaurant = next(iter(stores.values()))
            if not restaurant.is_open:
                errors.append("CLOSED")
            if restaurant.city != self.profile.city:
                errors.append("CITY_MISMATCH")
            for d in dishes:
                qty = self.items[d.id]
                require(
                    1 <= qty <= 99,
                    "INVALID_QUANTITY",
                    "Choose between 1 and 99 per dish.",
                )
                if reason := violation(d, rules):
                    errors.append(reason)
                lines.append(Line(dish=d, quantity=qty, subtotal=qty * d.price))
        total = sum(line.subtotal for line in lines)
        if rules.max_total is not None and total > rules.max_total:
            errors.append("BUDGET_EXCEEDED")
        return Cart(
            version=self.version,
            restaurant=restaurant,
            lines=lines,
            subtotal=total,
            total=total,
            eta_minutes=max((line.dish.eta_minutes for line in lines), default=None),
            limits=rules,
            budget=rules.max_total,
            violations=sorted(set(errors)),
        )

    def invalidate(self):
        c = s.confirmations.c
        self.db.execute(
            s.confirmations.update()
            .where(
                c.cart_id == self.id,
                c.user_id == self.uid,
                c.invalidated_at.is_(None),
                c.consumed_at.is_(None),
            )
            .values(invalidated_at=func.clock_timestamp())
        )

    def persist(self, cart):
        self.invalidate()
        self.db.execute(s.cart_lines.delete().where(s.cart_lines.c.cart_id == self.id))
        rid = cart.restaurant.id if cart.restaurant else None
        cart.version = self.version + 1
        self.db.execute(
            s.carts.update()
            .where(s.carts.c.id == self.id, s.carts.c.user_id == self.uid)
            .values(
                version=cart.version,
                restaurant_id=rid,
                constraints=self.limits.model_dump(),
            )
        )
        if self.items:
            self.db.execute(
                s.cart_lines.insert(),
                [
                    {
                        "cart_id": self.id,
                        "restaurant_id": rid,
                        "dish_id": k,
                        "quantity": v,
                    }
                    for k, v in self.items.items()
                ],
            )
        self.rid, self.version = rid, cart.version
        return cart

    def edit(self, data):
        op, key = data.operation, data.dish_id
        if op == "clear":
            self.items.clear()
        elif op == "add":
            self.items[key] = self.items.get(key, 0) + data.quantity
        else:
            old = data.replace_dish_id if op == "replace" else key
            require(old in self.items, "NOT_FOUND", "Dish is not in your cart.")
            del self.items[old]
            if op != "remove":
                self.items[key] = self.items.get(key, 0) + data.quantity
        self.limits = tighten(self.limits, data.limits) if self.items else Limits()
        cart = self.view()
        if op != "remove":
            enforce(cart)
        return self.persist(cart)

    def fingerprint(self, cart, stage):
        return digest(
            json.dumps(
                [
                    str(self.uid),
                    str(self.id),
                    self.profile.version,
                    stage,
                    self.delivery.model_dump(),
                    cart.model_dump(),
                ],
                sort_keys=True,
                allow_nan=False,
            )
        )

    def challenge(self, cart, stage):
        raw = secrets.token_urlsafe(32)
        expiry = self.db.scalar(
            s.confirmations.insert()
            .values(
                user_id=self.uid,
                cart_id=self.id,
                token_digest=digest(raw),
                cart_version=self.version,
                profile_version=self.profile.version,
                limits=self.limits.model_dump(),
                snapshot_hash=self.fingerprint(cart, stage),
                stage=stage,
                expires_at=func.clock_timestamp() + timedelta(minutes=5),
            )
            .returning(s.confirmations.c.expires_at)
        )
        return Preview(
            status="SECOND_CONFIRMATION_REQUIRED"
            if stage == 2
            else "CONFIRMATION_REQUIRED",
            cart=cart,
            delivery=self.delivery,
            confirmation_id=raw,
            expires_at=expiry,
            requires_second_confirmation=stage == 1 and cart.total > 2000,
        )

    def preview_order(self, data):
        require(self.items, "EMPTY_CART", "Add a dish before checkout.")
        updated = tighten(self.limits, data.limits)
        changed = updated != self.limits
        self.limits = updated
        cart = self.view()
        enforce(cart)
        if changed:
            self.persist(cart)
        else:
            self.invalidate()
        return self.challenge(cart, 1)

    def place_order(self, confirmation_id):
        c = s.confirmations.c
        live = (
            c.cart_id == self.id,
            c.user_id == self.uid,
            c.token_digest == digest(confirmation_id),
            c.cart_version == self.version,
            c.profile_version == self.profile.version,
            c.invalidated_at.is_(None),
            c.consumed_at.is_(None),
            c.expires_at > func.clock_timestamp(),
        )
        row = self.db.execute(
            select(s.confirmations).where(*live).with_for_update()
        ).one_or_none()
        invalid = (
            "INVALID_CONFIRMATION",
            "Invalid or expired confirmation. Preview again.",
        )
        require(row and self.items, *invalid)
        cart = self.view()
        enforce(cart)
        require(
            row.snapshot_hash == self.fingerprint(cart, row.stage)
            and row.limits == self.limits.model_dump(),
            *invalid,
        )
        used = self.db.execute(
            s.confirmations.update()
            .where(c.id == row.id, *live)
            .values(consumed_at=func.clock_timestamp())
        )
        require(used.rowcount == 1, *invalid)
        if cart.total > 2000 and row.stage == 1:
            return self.challenge(cart, 2)
        require(row.stage == (2 if cart.total > 2000 else 1), *invalid)
        now = self.db.scalar(select(func.clock_timestamp()))
        oid = self.db.scalar(
            s.orders.insert()
            .values(
                user_id=self.uid,
                restaurant_id=self.rid,
                confirmation_id=row.id,
                status="PLACED",
                total=cart.total,
                delivery=self.delivery.model_dump(),
                eta_minutes=cart.eta_minutes,
                created_at=now,
                next_transition_at=now + INTERVAL,
            )
            .returning(s.orders.c.id)
        )
        self.db.execute(
            s.order_lines.insert(),
            [
                {
                    "order_id": oid,
                    "restaurant_id": self.rid,
                    "dish_id": line.dish.id,
                    "name": line.dish.name,
                    "unit_price": line.dish.price,
                    "quantity": line.quantity,
                }
                for line in cart.lines
            ],
        )
        self.db.execute(
            s.order_events.insert().values(
                order_id=oid, sequence=1, status="PLACED", occurred_at=now
            )
        )
        self.items.clear()
        self.limits = Limits()
        self.persist(self.view())
        return Placed(order=track(self.db, self.uid, oid))


def edit_cart(db, uid, data):
    # Basket holds the profile and cart locks until commit. A retry must be
    # recognized before checking its now-stale expected_version.
    basket = Basket(db, uid)
    key = data.idempotency_key
    if key:
        table = s.mutation_keys
        identity = {"user_id": uid, "operation": "edit_cart", "key": digest(key)}
        payload = digest(json.dumps(data.model_dump(), sort_keys=True))
        previous = db.execute(
            select(table)
            .filter_by(**identity)
            .where(table.c.expires_at > func.clock_timestamp())
        ).one_or_none()
        if previous:
            require(
                previous.payload_hash == payload,
                "IDEMPOTENCY_CONFLICT",
                "Use a fresh key for a different cart edit.",
            )
            return basket.view()
    require(
        data.expected_version in (None, basket.version),
        "CART_CHANGED",
        "Cart changed. Refresh before continuing.",
    )
    cart = basket.edit(data)
    if key:
        db.execute(table.delete().filter_by(**identity))
        db.execute(
            table.insert().values(
                **identity,
                payload_hash=payload,
                outcome=str(cart.version),
                expires_at=func.clock_timestamp() + timedelta(hours=24),
            )
        )
    return cart

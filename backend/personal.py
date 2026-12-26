from typing import Literal
from uuid import UUID

from fastapi import APIRouter
from pydantic import Field
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert

from backend import lifecycle
from backend import schema as s
from backend.commerce import Basket
from backend.contracts import Amount, DishID, Spice
from backend.guardrails import enforce, require
from backend.routes import DB, Identity
from backend.validation import Strict

router = APIRouter(prefix="/api")
Locale = Literal["en-IN", "hi-IN", "te-IN"]
Cuisine = Literal[
    "South Indian",
    "North Indian",
    "Healthy",
    "Street Food",
    "Chinese",
    "Seafood",
    "Desserts",
    "Biryani",
]


class Memory(Strict):
    enabled: bool = False
    cuisines: list[Cuisine] = Field(default_factory=list, max_length=8)
    favorites: list[DishID] = Field(default_factory=list, max_length=30)
    spice: Spice | None = None
    budget: Amount | None = None
    parts: list[Literal["main", "dessert", "side", "beverage"]] = Field(
        default_factory=list, max_length=4
    )
    language: Locale = "en-IN"
    history: bool = False


m = s.genie_memory
o, l, r, d = s.orders, s.order_lines, s.restaurants, s.dishes


def frequent(db, uid):
    units = func.sum(l.c.quantity).label("units")
    return (
        db.execute(
            select(l.c.dish_id, l.c.name, units)
            .select_from(l.join(o, l.c.order_id == o.c.id))
            .where(o.c.user_id == uid, o.c.status == "DELIVERED")
            .group_by(l.c.dish_id, l.c.name)
            .order_by(units.desc(), l.c.dish_id)
            .limit(8)
        )
        .mappings()
        .all()
    )


def read_memory(db, uid):
    return Memory(
        **(db.scalar(select(m.c.preferences).where(m.c.user_id == uid)) or {})
    )


def signals(db, uid):
    value = read_memory(db, uid)
    if not value.enabled:
        return {}
    return {
        **value.model_dump(),
        "usual": [x.dish_id for x in frequent(db, uid)] if value.history else [],
    }


@router.get("/memory")
def get_memory(db: DB, user: Identity):
    return read_memory(db, user.user_id)


@router.put("/memory")
def save_memory(data: Memory, db: DB, user: Identity):
    uid = user.user_id
    require(
        db.scalar(
            select(s.profiles.c.user_id)
            .where(s.profiles.c.user_id == uid)
            .with_for_update()
        ),
        "PROFILE_REQUIRED",
        "Set up your profile first.",
    )
    require(data.enabled, "CONSENT", "Enable memory to save preferences.")
    ids = list(dict.fromkeys(data.favorites))
    require(
        len(ids) == len(data.favorites)
        and len(ids)
        == db.scalar(select(func.count()).select_from(d).where(d.c.id.in_(ids))),
        "NOT_FOUND",
        "Choose distinct catalogue dishes.",
    )
    values = data.model_dump()
    db.execute(
        insert(m)
        .values(user_id=uid, preferences=values)
        .on_conflict_do_update(
            index_elements=[m.c.user_id], set_={"preferences": values}
        )
    )
    return data


@router.delete("/memory")
def clear(db: DB, user: Identity):
    db.execute(m.delete().where(m.c.user_id == user.user_id))
    return Memory()


@router.get("/journey")
def journey(db: DB, user: Identity):
    uid = user.user_id
    active = db.scalars(
        select(o.c.id)
        .where(o.c.user_id == uid, o.c.next_transition_at.is_not(None))
        .order_by(o.c.id)
    ).all()
    live = [lifecycle.track(db, uid, i) for i in active]
    recent = lifecycle.history(db, uid, 0, 10)
    ids = {x.restaurant_id for x in live + recent}
    done = (o.c.user_id == uid) & (o.c.status == "DELIVERED")
    count, total = db.execute(
        select(func.count(), func.coalesce(func.sum(o.c.total), 0)).where(done)
    ).one()
    month = func.to_char(func.timezone("Asia/Kolkata", o.c.created_at), "YYYY-MM")
    monthly = db.execute(
        select(month, func.sum(o.c.total))
        .where(done)
        .group_by(month)
        .order_by(month.desc())
        .limit(6)
    )
    cuisines = db.execute(
        select(r.c.cuisine, func.count())
        .select_from(o.join(r, o.c.restaurant_id == r.c.id))
        .where(done)
        .group_by(r.c.cuisine)
        .order_by(func.count().desc(), r.c.cuisine)
    )
    favorites = read_memory(db, uid).favorites
    return {
        "count": count,
        "total": total,
        "monthly": dict(monthly.all()),
        "cuisines": dict(cuisines.all()),
        "frequent": frequent(db, uid),
        "restaurants": dict(
            db.execute(select(r.c.id, r.c.name).where(r.c.id.in_(ids))).all()
        ),
        "orders": list({x.order_id: x for x in recent + live}.values()),
        "favorites": dict(
            db.execute(select(d.c.id, d.c.name).where(d.c.id.in_(favorites))).all()
        ),
    }


class Repeat(Strict):
    order_id: UUID | None = Field(None, strict=False)
    dish_id: DishID | None = None
    expected_version: Amount | None = None
    prices: dict[DishID, Amount] | None = Field(None, max_length=100)


@router.post("/reorder")
def reorder(data: Repeat, db: DB, user: Identity):
    uid = user.user_id
    basket = Basket(db, uid, data.expected_version)
    previous = {}
    if data.order_id:
        order = lifecycle.track(db, uid, data.order_id)
        items = {
            x.dish_id: x.quantity
            for x in order.lines
            if not data.dish_id or x.dish_id == data.dish_id
        }
        previous = {x.dish_id: x.unit_price for x in order.lines if x.dish_id in items}
    else:
        items = (
            {data.dish_id: 1}
            if data.dish_id and data.dish_id in read_memory(db, uid).favorites
            else {}
        )
    require(items, "NOT_FOUND", "No matching order or favorite.")
    for key, n in items.items():
        basket.items[key] = basket.items.get(key, 0) + n
    cart = basket.view()
    enforce(cart)
    prices = {line.dish.id: line.dish.price for line in cart.lines}
    require(set(items) <= prices.keys(), "NOT_FOUND", "Dish unavailable.")
    if data.prices is not None:
        require(
            data.expected_version is not None and data.prices == prices,
            "CART_CHANGED",
            "Prices changed. Review again.",
        )
        basket.persist(cart)
    return {
        "cart": cart,
        "previous": previous,
        "prices": prices,
        "added": data.prices is not None,
    }

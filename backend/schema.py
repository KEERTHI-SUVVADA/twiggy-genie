"""SQLAlchemy Core. Catalogue IDs are strings, application IDs are UUIDs."""

import uuid

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

metadata = sa.MetaData()
Int, S, U, T = sa.Integer, sa.Text, sa.Uuid, sa.DateTime(timezone=True)
check, unique, fk = sa.CheckConstraint, sa.UniqueConstraint, sa.ForeignKeyConstraint


def table(name, *parts):
    return sa.Table(name, metadata, *parts)


def col(name, kind=S, *args, **kwargs):
    return sa.Column(name, kind, *args, nullable=False, **kwargs)


def key(name="id", kind=U):
    return col(name, kind, primary_key=True, default=uuid.uuid4 if kind is U else None)


def ref(name, target, kind=U, **opts):
    return col(name, kind, sa.ForeignKey(target), **opts)


def created():
    return col("created_at", T, server_default=sa.func.now())


def location():
    return (
        col("city"),
        col("lat", sa.Float),
        col("lng", sa.Float),
        check("lat between -90 and 90 and lng between -180 and 180"),
        check("city in ('Bengaluru','Mumbai','Delhi','Pune','Chennai','Hyderabad')"),
    )


def rating():
    return col("rating", sa.Numeric(2, 1)), check("rating between 0 and 5")


operations = table(
    "operations", key("name", S), col("value", Int), col("expires_at", T, index=True)
)

restaurants = table(
    "restaurants",
    key(kind=S),
    col("name"),
    col("cuisine"),
    col("description"),
    *location(),
    *rating(),
    col("open_hours"),
    col("is_open", sa.Boolean),
    col("price_band", Int),
    check("price_band between 1 and 4"),
    sa.Index("ix_discovery", "city", "is_open", "cuisine"),
)
dishes = table(
    "dishes",
    key(kind=S),
    ref("restaurant_id", "restaurants.id", S),
    col("name"),
    col("veg_type"),
    col("jain_friendly", sa.Boolean),
    col("spice_level", Int),
    col("price", Int),
    col("prep_minutes", Int),
    *rating(),
    unique("restaurant_id", "id"),
    check(
        "veg_type in ('veg','egg','nonveg') and (not jain_friendly or veg_type='veg')"
    ),
    check("price>0 and prep_minutes>0 and spice_level between 0 and 5"),
    sa.Index("ix_menu", "restaurant_id", "veg_type", "price"),
)
allergens = table("allergens", key("code", S))
dish_allergens = table(
    "dish_allergens",
    ref("dish_id", "dishes.id", S, primary_key=True),
    ref("code", "allergens.code", S, primary_key=True, index=True),
)

users = table(
    "users",
    key(),
    sa.Column("email", S, unique=True),
    sa.Column("password_hash", S),
    col("is_eval", sa.Boolean),
    created(),
    check(
        "(is_eval and email is null and password_hash is null) or (not is_eval and email is not null and password_hash is not null and email=lower(email))"
    ),
)
profiles = table(
    "profiles",
    ref("user_id", "users.id", primary_key=True),
    col("name"),
    col("address"),
    *location(),
    col("diet"),
    sa.Column("budget", Int),
    col("version", Int),
    check("version>0 and (budget is null or budget>=0)"),
    check("diet in ('veg','jain','eggetarian','nonveg')"),
)
profile_allergens = table(
    "profile_allergens",
    ref("user_id", "profiles.user_id", primary_key=True),
    ref("code", "allergens.code", S, primary_key=True),
)
credentials = table(
    "credentials",
    key(),
    ref("user_id", "users.id", index=True),
    col("purpose"),
    col("digest", unique=True),
    col("expires_at", T),
    sa.Column("revoked_at", T),
)
carts = table(
    "carts",
    key(),
    ref("user_id", "users.id", unique=True),
    sa.Column("restaurant_id", S, sa.ForeignKey("restaurants.id")),
    col("version", Int),
    col("constraints", JSONB),
    unique("id", "restaurant_id"),
    unique("id", "user_id"),
)
cart_lines = table(
    "cart_lines",
    key("cart_id", sa.UUID),
    key("dish_id", S),
    col("restaurant_id"),
    col("quantity", Int),
    check("quantity between 1 and 99"),
    fk(["cart_id", "restaurant_id"], ["carts.id", "carts.restaurant_id"]),
    fk(["restaurant_id", "dish_id"], ["dishes.restaurant_id", "dishes.id"]),
)
confirmations = table(
    "confirmations",
    key(),
    col("token_digest", unique=True),
    col("user_id", U),
    col("cart_id", U),
    col("cart_version", Int),
    col("profile_version", Int),
    col("limits", JSONB),
    col("snapshot_hash"),
    col("stage", Int),
    check("stage in (1,2)"),
    col("expires_at", T),
    sa.Column("consumed_at", T),
    sa.Column("invalidated_at", T),
    unique("id", "user_id"),
    fk(["cart_id", "user_id"], ["carts.id", "carts.user_id"]),
    sa.Index(
        "ix_live_challenge",
        "cart_id",
        unique=True,
        postgresql_where=sa.text("consumed_at IS NULL AND invalidated_at IS NULL"),
    ),
)


def status():
    return col("status"), check(
        "status in ('PLACED','ACCEPTED','PREPARING','OUT_FOR_DELIVERY','DELIVERED','CANCELLED')"
    )


orders = table(
    "orders",
    key(),
    ref("user_id", "users.id"),
    ref("restaurant_id", "restaurants.id", S),
    col("confirmation_id", U, unique=True),
    fk(["confirmation_id", "user_id"], ["confirmations.id", "confirmations.user_id"]),
    *status(),
    col("total", Int),
    col("delivery", JSONB),
    col("eta_minutes", Int),
    created(),
    sa.Column("next_transition_at", T, index=True),
    check("total>=0 and eta_minutes>=0"),
    sa.Index("ix_history", "user_id", "created_at"),
    unique("id", "restaurant_id"),
)
order_lines = table(
    "order_lines",
    col("order_id", U, primary_key=True),
    key("dish_id", S),
    col("restaurant_id"),
    fk(["order_id", "restaurant_id"], ["orders.id", "orders.restaurant_id"]),
    fk(["restaurant_id", "dish_id"], ["dishes.restaurant_id", "dishes.id"]),
    col("name"),
    col("quantity", Int),
    col("unit_price", Int),
    check("quantity between 1 and 99 and unit_price>0"),
)
order_events = table(
    "order_events",
    ref("order_id", "orders.id", primary_key=True),
    key("sequence", Int),
    *status(),
    col("occurred_at", T),
)
chat_threads = table(
    "chat_threads",
    ref("user_id", "users.id", primary_key=True),
    key(),
    col("version", Int),
    col("state", JSONB),
)
mutation_keys = table(
    "mutation_keys",
    ref("user_id", "users.id", primary_key=True),
    key("operation", S),
    key("key", S),
    col("payload_hash"),
    col("outcome"),
    col("expires_at", T),
)

genie_memory = table(
    "genie_memory",
    col(
        "user_id",
        U,
        sa.ForeignKey("profiles.user_id", ondelete="CASCADE"),
        primary_key=True,
    ),
    col("preferences", JSONB),
)

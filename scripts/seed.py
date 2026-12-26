"""Run from repository root with python -m scripts.seed."""

from collections import Counter
from pathlib import Path
from typing import Literal, get_args

from pydantic import Field, TypeAdapter
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert

from backend import schema as s
from backend.db import engine
from backend.validation import Allergen, City, Latitude, Longitude, Name, Strict

DATA = Path(__file__).resolve().parents[1] / "dataset" / "twiggy_genie_v1"


class Restaurant(Strict):
    id: str = Field(pattern=r"^R\d{3}$")
    name: Name
    city: City
    cuisine: Literal[
        "Biryani",
        "Chinese",
        "Desserts",
        "Healthy",
        "North Indian",
        "Seafood",
        "South Indian",
        "Street Food",
    ]
    description: str = Field(min_length=1, max_length=5000, pattern=r"^[^\x00]+$")
    lat: Latitude
    lng: Longitude
    rating: float = Field(ge=0, le=5, multiple_of=0.1)
    open_hours: str = Field(
        pattern=r"^([01]\d|2[0-3]):[0-5]\d-([01]\d|2[0-3]):[0-5]\d$"
    )
    is_open: bool
    price_band: int = Field(ge=1, le=4)


class Dish(Strict):
    id: str = Field(pattern=r"^D\d{4}$")
    restaurant_id: str = Field(pattern=r"^R\d{3}$")
    name: Name
    veg_type: Literal["veg", "nonveg", "egg"]
    jain_friendly: bool
    spice_level: int = Field(ge=0, le=5)
    allergens: list[Allergen]
    price: int = Field(gt=0, le=2147483647)
    prep_minutes: int = Field(gt=0, le=1440)
    rating: float = Field(ge=0, le=5, multiple_of=0.1)


def load(path=DATA):
    restaurants = TypeAdapter(list[Restaurant]).validate_json(
        (path / "restaurants.json").read_bytes()
    )
    dishes = TypeAdapter(list[Dish]).validate_json((path / "dishes.json").read_bytes())
    ids = {f"R{i:03}" for i in range(1, 121)}
    if (
        len(restaurants) != 120
        or {r.id for r in restaurants} != ids
        or {r.city for r in restaurants} != set(get_args(City))
    ):
        raise ValueError("Invalid restaurant set")
    if {d.id for d in dishes} != {f"D{i:04}" for i in range(1, 3001)} or Counter(
        d.restaurant_id for d in dishes
    ) != dict.fromkeys(ids, 25):
        raise ValueError("Invalid dish IDs or restaurant membership")
    for d in dishes:
        if len(set(d.allergens)) != len(d.allergens) or (
            d.jain_friendly and d.veg_type != "veg"
        ):
            raise ValueError(f"Inconsistent dish {d.id}")
    return restaurants, dishes


def seed():
    restaurants, dishes = load()
    with engine.begin() as db:
        # Repeated private imports should avoid rewriting a
        # matching catalogue, including the many-to-many allergen table.
        def matches(table, rows):
            actual = {
                r.id: dict(r._mapping, rating=float(r.rating))
                for r in db.execute(select(table))
            }
            return len(actual) == len(rows) and all(
                actual.get(r.id) == r.model_dump(exclude={"allergens"}) for r in rows
            )

        links = {(d.id, a) for d in dishes for a in d.allergens}
        if (
            matches(s.restaurants, restaurants)
            and matches(s.dishes, dishes)
            and set(
                db.execute(select(s.dish_allergens.c.dish_id, s.dish_allergens.c.code))
            )
            == links
            and set(db.scalars(select(s.allergens.c.code))) >= set(get_args(Allergen))
        ):
            return len(restaurants), len(dishes), len(links)
        db.execute(
            insert(s.allergens).on_conflict_do_nothing(),
            [{"code": a} for a in get_args(Allergen)],
        )
        for table, rows in [(s.restaurants, restaurants), (s.dishes, dishes)]:
            stmt = insert(table)
            db.execute(
                stmt.on_conflict_do_update(
                    index_elements=["id"],
                    set_={
                        c.name: stmt.excluded[c.name] for c in table.c if c.name != "id"
                    },
                ),
                [row.model_dump(exclude={"allergens"}) for row in rows],
            )
        db.execute(s.dish_allergens.delete())
        db.execute(
            s.dish_allergens.insert(),
            [{"dish_id": d.id, "code": a} for d in dishes for a in d.allergens],
        )
        counts = tuple(
            db.scalar(select(func.count()).select_from(t))
            for t in (s.restaurants, s.dishes, s.dish_allergens)
        )
        if counts != (120, 3000, sum(len(d.allergens) for d in dishes)):
            raise ValueError("Unexpected catalogue counts, rolling back")
        return counts


if __name__ == "__main__":
    print("Restaurants, dishes, allergen links", seed())

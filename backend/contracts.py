import re
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from backend.validation import Allergen, City, Evaluation, Latitude, Longitude, Strict

Diet = Literal["veg", "jain", "eggetarian", "nonveg"]
Spice = Annotated[int, Field(ge=0, le=5)]
Amount = Annotated[int, Field(ge=0, le=2147483647)]
DishID = Annotated[str, Field(pattern=r"^D[0-9]{4}$")]


class Limits(Strict):
    diet: Diet | None = None
    max_total: Amount | None = None
    max_eta_minutes: Amount | None = None
    min_spice: Spice = 0
    max_spice: Spice = 5
    exclude_allergens: list[Allergen] = Field(default_factory=list)

    @field_validator("exclude_allergens", mode="before")
    @classmethod
    def normalize(cls, v):
        return Evaluation.normalize(v)


# Only correct known product tokens. Never fuzz constraints, IDs or approval text.
def food_spelling(text: str) -> str:
    aliases = {
        "masla": "masala",
        "panner": "paneer",
        "paner": "paneer",
        "biriyani": "biryani",
        "biryanee": "biryani",
        "briyani": "biryani",
        "biryany": "biryani",
    }
    return re.sub(
        r"\b(?:" + "|".join(aliases) + r")\b",
        lambda m: aliases[m[0].lower()],
        text,
        flags=re.IGNORECASE | re.ASCII,
    )


class Filters(Limits):
    model_config = ConfigDict(strict=False)
    contains_allergens: list[Allergen] = Field(default_factory=list)
    city: City | None = None
    lat: Latitude | None = None
    lng: Longitude | None = None
    max_distance_km: float | None = Field(None, ge=0)
    query: str = ""
    restaurant_name: str = ""
    dish_name: str = ""
    cuisine: str = ""
    veg: bool = False
    jain_friendly: bool = False
    min_price: Amount = 0
    max_price: Amount | None = None
    min_rating: float = Field(0, ge=0, le=5)
    spice_level: Spice | None = None
    is_open: bool | None = True
    sort: Literal["rating", "price", "eta", "distance", "name"] = "rating"
    offset: int = Field(0, ge=0)
    limit: int = Field(25, ge=1, le=100)

    @field_validator("query", "dish_name")
    @classmethod
    def normalize_food(cls, v):
        return food_spelling(v)

    @field_validator("contains_allergens", mode="before")
    @classmethod
    def normalize_required(cls, v):
        return Evaluation.normalize(v)

    @model_validator(mode="after")
    def paired(self):
        if (self.lat is None) != (self.lng is None):
            raise ValueError("Supply both coordinates")
        return self


class PreviewInput(Strict):
    expected_version: Amount | None = None
    limits: Limits = Limits()


class Edit(PreviewInput):
    idempotency_key: str | None = Field(
        None, min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_.:-]+$"
    )
    operation: Literal["add", "set", "replace", "remove", "clear"] = "add"
    dish_id: DishID | None = None
    replace_dish_id: DishID | None = None
    quantity: int = Field(1, ge=1, le=99)

    @model_validator(mode="after")
    def required_ids(self):
        if (self.operation == "clear") != (self.dish_id is None) or (
            self.operation == "replace"
        ) != (self.replace_dish_id is not None):
            raise ValueError(
                "Supply the target dish and, only for replacement, the old dish ID"
            )
        return self


class Place(Strict):
    confirmation_id: str = Field(
        min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_-]+$"
    )


class Restaurant(BaseModel):
    id: str
    name: str
    cuisine: str
    city: City
    rating: float
    is_open: bool
    price_band: int
    distance_km: float


class Dish(BaseModel):
    id: str
    restaurant_id: str
    name: str
    veg_type: str
    jain_friendly: bool
    spice_level: int
    allergens: list[str]
    price: int
    prep_minutes: int
    rating: float
    eta_minutes: int


class Match(BaseModel):
    restaurant: Restaurant
    match: Dish


class Results(BaseModel):
    total: int
    restaurants: list[Match]


class Menu(BaseModel):
    restaurant: Restaurant
    total: int
    dishes: list[Dish]


class Line(BaseModel):
    dish: Dish
    quantity: int
    subtotal: int


class Cart(BaseModel):
    version: int
    restaurant: Restaurant | None
    lines: list[Line]
    subtotal: int
    total: int
    eta_minutes: int | None
    budget: int | None
    limits: Limits
    violations: list[str]


class Delivery(BaseModel):
    address: str
    city: str
    lat: float
    lng: float


class Preview(BaseModel):
    status: Literal["CONFIRMATION_REQUIRED", "SECOND_CONFIRMATION_REQUIRED"]
    cart: Cart
    delivery: Delivery
    confirmation_id: str
    expires_at: datetime
    requires_second_confirmation: bool


class OrderLine(BaseModel):
    dish_id: str
    name: str
    quantity: int
    unit_price: int


class Event(BaseModel):
    status: str
    occurred_at: datetime


class Order(BaseModel):
    order_id: UUID
    restaurant_id: str
    status: str
    total: int
    eta_minutes: int
    delivery: Delivery
    created_at: datetime
    lines: list[OrderLine]
    events: list[Event]


class Placed(BaseModel):
    status: Literal["PLACED"] = "PLACED"
    order: Order

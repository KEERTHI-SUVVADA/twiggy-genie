import re
import unicodedata
from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    StringConstraints,
    field_validator,
)

City = Literal["Bengaluru", "Mumbai", "Delhi", "Hyderabad", "Chennai", "Pune"]
Allergen = Literal["peanut", "tree_nut", "dairy", "soy", "gluten", "egg", "shellfish"]
Latitude = Annotated[float, Field(ge=-90, le=90)]
Longitude = Annotated[float, Field(ge=-180, le=180)]
Name = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, min_length=1, max_length=100, pattern=r"^[^\x00-\x1f]+$"
    ),
]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class Evaluation(Strict):
    city: City
    diet: Literal["veg", "jain", "eggetarian", "nonveg"]
    allergens: list[Allergen]
    budget: int | None = Field(default=None, ge=0, le=2147483647)

    @field_validator("allergens", mode="before")
    @classmethod
    def normalize(cls, values):
        if (
            not isinstance(values, list)
            or len(values) > 50
            or not all(isinstance(s, str) for s in values)
        ):
            raise ValueError("Expected an allergen list")
        codes = set()
        for s in values:
            code = re.sub(
                r"[\s_-]+", "_", unicodedata.normalize("NFKC", s).strip().casefold()
            )
            codes.add(
                {
                    "peanuts": "peanut",
                    "pea_nut": "peanut",
                    "pea_nuts": "peanut",
                    "ground_nut": "peanut",
                    "ground_nuts": "peanut",
                    "soy_bean": "soy",
                    "soy_beans": "soy",
                    "shell_fish": "shellfish",
                    "shell_fishes": "shellfish",
                    "prawn": "shellfish",
                    "shrimps": "shellfish",
                    "crab": "shellfish",
                    "crabs": "shellfish",
                    "cashew": "tree_nut",
                    "cashews": "tree_nut",
                    "almonds": "tree_nut",
                    "almond": "tree_nut",
                    "walnut": "tree_nut",
                    "walnuts": "tree_nut",
                    "groundnut": "peanut",
                    "groundnuts": "peanut",
                    "treenut": "tree_nut",
                    "treenuts": "tree_nut",
                    "soybean": "soy",
                    "soybeans": "soy",
                    "shellfishes": "shellfish",
                    "prawns": "shellfish",
                    "shrimp": "shellfish",
                    "tree_nuts": "tree_nut",
                    "eggs": "egg",
                    "milk": "dairy",
                    "soya": "soy",
                }.get(code, code)
            )
        return sorted(codes)


class Profile(Evaluation):
    name: Name
    address: str = Field(min_length=3, max_length=300, pattern=r"^[^\x00-\x1f]+$")
    lat: Latitude
    lng: Longitude
    version: int = Field(ge=0, le=2147483646)

    @field_validator("address", mode="before")
    @classmethod
    def trim(cls, v):
        return v.strip() if isinstance(v, str) else v


class Login(Strict):
    email: EmailStr
    password: str = Field(min_length=12, max_length=128)

    @field_validator("email")
    @classmethod
    def normalize_email(cls, v):
        return v.lower()

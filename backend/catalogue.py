from collections import defaultdict

from sqlalchemy import func, select, text

from backend import schema as s
from backend.contracts import Dish, Limits, Match, Menu, Restaurant, Results
from backend.guardrails import distance, require, tighten, travel, violation

# Simulation boundary around the seeded city centroid.
CITY_RADIUS_KM = 35


def centers(db):
    r = s.restaurants.c
    return {
        row.city: row
        for row in db.execute(
            select(
                r.city, func.avg(r.lat).label("lat"), func.avg(r.lng).label("lng")
            ).group_by(r.city)
        )
    }


def valid_location(db, city, lat, lng):
    center = centers(db).get(city)
    return center is not None and distance(lat, lng, center) <= CITY_RADIUS_KM


def profile(db, uid, write=False):
    p = db.execute(
        select(s.profiles)
        .where(s.profiles.c.user_id == uid)
        .with_for_update(read=not write)
    ).one_or_none()
    require(p, "PROFILE_REQUIRED", "Set up your delivery profile first.")
    require(
        valid_location(db, p.city, p.lat, p.lng),
        "LOCATION_MISMATCH",
        "Update your delivery location in My profile.",
    )
    codes = db.scalars(
        select(s.profile_allergens.c.code).where(s.profile_allergens.c.user_id == uid)
    ).all()
    return p, Limits(diet=p.diet, max_total=p.budget, exclude_allergens=sorted(codes))


def catalogue(db, lat, lng, *, city=None, rid=None, ids=None):
    # Never select description. Stabilize prices, availability and allergen membership through checkout.
    r, d, a = s.restaurants, s.dishes, s.dish_allergens
    query = select(*[c for c in r.c if c.name != "description"])
    if city:
        query = query.where(r.c.city == city)
    if rid:
        query = query.where(r.c.id == rid)
    if ids is not None:
        query = (
            query.where(r.c.id.in_(select(d.c.restaurant_id).where(d.c.id.in_(ids))))
            .order_by(r.c.id)
            .with_for_update(read=True)
        )
    stores = {}
    for row in db.execute(query):
        stores[row.id] = Restaurant(**row._mapping, distance_km=distance(lat, lng, row))
    dishes = select(d).where(d.c.restaurant_id.in_(stores))
    if ids is not None:
        dishes = (
            dishes.where(d.c.id.in_(ids)).order_by(d.c.id).with_for_update(read=True)
        )
    rows = db.execute(dishes).all()
    if ids is not None:
        require(len(rows) == len(ids), "NOT_FOUND", "Dish not found.")
        # Block even new link insertions during validation. Catalogue writes are seed-only.
        db.execute(text("LOCK TABLE dish_allergens IN SHARE MODE"))
    codes = defaultdict(list)
    for key, code in db.execute(
        select(a).where(a.c.dish_id.in_([row.id for row in rows])).order_by(a.c.code)
    ):
        codes[key].append(code)
    return stores, [
        Dish(
            **row._mapping,
            allergens=codes[row.id],
            eta_minutes=row.prep_minutes
            + travel(stores[row.restaurant_id].distance_km),
        )
        for row in rows
    ]


def browse(db, uid, f, rid=None, reasons=None):
    p, policy = profile(db, uid)
    limits = tighten(policy, f)
    if f.veg or f.jain_friendly:
        limits = tighten(limits, Limits(diet="jain" if f.jain_friendly else "veg"))
    require(
        f.city in (None, p.city),
        "CITY_MISMATCH",
        "Change your delivery city in My profile first.",
    )
    if f.lat is not None:
        require(
            valid_location(db, p.city, f.lat, f.lng),
            "LOCATION_MISMATCH",
            "Check your search location.",
        )
    stores, rows = catalogue(
        db,
        p.lat if f.lat is None else f.lat,
        p.lng if f.lng is None else f.lng,
        city=f.city or p.city,
        rid=rid,
    )
    if rid:
        require(rid in stores, "NOT_FOUND", "Restaurant not found in this city.")
    matches = defaultdict(list)
    if reasons is not None:
        if (
            not f.restaurant_name
            and (f.dish_name or f.query).casefold().endswith("biryani")
            and not any("biryani" in row.name.casefold() for row in rows)
        ):
            reasons.add("no matching dish because this city has no listed biryani")
        named = [
            r
            for r in stores.values()
            if f.restaurant_name.casefold() in r.name.casefold()
        ]
        if not named:
            reasons.add("restaurant not found in this city")
        elif f.is_open and not any(r.is_open for r in named):
            reasons.add("restaurant closed")
        elif f.cuisine:
            relevant = [
                r for r in named if r.cuisine.casefold() == f.cuisine.casefold()
            ]
            if not relevant:
                scope = (
                    "at this restaurant" if f.restaurant_name or rid else f"in {p.city}"
                )
                reasons.add(f"no listings for this cuisine {scope}")
            elif f.is_open and not any(r.is_open for r in relevant):
                reasons.add("matching restaurants closed")
    for d in rows:
        if not set(f.contains_allergens).issubset(d.allergens):
            continue
        r = stores[d.restaurant_id]
        if (
            f.is_open is not None and r.is_open != f.is_open
        ) or r.rating < f.min_rating:
            continue
        if f.max_distance_km is not None and r.distance_km > f.max_distance_km:
            continue
        if f.cuisine and f.cuisine.casefold() != r.cuisine.casefold():
            continue
        if (
            f.restaurant_name.casefold() not in r.name.casefold()
            or f.dish_name.casefold() not in d.name.casefold()
        ):
            continue
        if (
            f.query.casefold()
            not in (r.name + " " + d.name + " " + r.cuisine).casefold()
        ):
            continue
        if reasons is not None:
            why = violation(d, limits)
            if why:
                reasons.add(
                    {
                        "DIET_CONFLICT": "diet restriction",
                        "ALLERGEN_CONFLICT": "excluded allergen",
                        "ETA_EXCEEDED": "delivery time",
                        "SPICE_CONFLICT": "spice level",
                    }[why]
                )
            elif any(
                cap is not None and d.price > cap
                for cap in (f.max_price, limits.max_total)
            ):
                reasons.add("budget")
        if d.price < f.min_price or any(
            cap is not None and d.price > cap for cap in (f.max_price, limits.max_total)
        ):
            continue
        if (f.spice_level is not None and d.spice_level != f.spice_level) or violation(
            d, limits
        ):
            continue
        matches[r.id].append(d)
    page = slice(f.offset, f.offset + f.limit)

    def key(d):
        return (
            {
                "rating": -d.rating,
                "price": d.price,
                "name": d.name,
                "distance": d.price,
                "eta": d.eta_minutes,
            }[f.sort],
            d.id,
        )

    if rid:
        items = sorted(matches[rid], key=key)
        return Menu(restaurant=stores[rid], total=len(items), dishes=items[page])

    def rank(m):
        r = m.restaurant
        return (
            {
                "rating": -r.rating,
                "price": m.match.price,
                "name": r.name,
                "distance": r.distance_km,
                "eta": m.match.eta_minutes,
            }[f.sort],
            r.id,
        )

    def representative(d):
        if f.sort == "eta":
            return key(d)
        exact = (f.dish_name or f.query).casefold() == d.name.casefold()
        return (f.sort == "rating" and not exact, d.price, d.id)

    results = [
        Match(
            restaurant=stores[k],
            match=min(items, key=representative),
        )
        for k, items in matches.items()
    ]
    return Results(total=len(results), restaurants=sorted(results, key=rank)[page])

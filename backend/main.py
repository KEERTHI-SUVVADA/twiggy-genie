import os
from threading import Lock
from typing import Annotated

from argon2.exceptions import VerifyMismatchError
from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy import Connection, Row, func, select
from sqlalchemy.dialects.postgresql import insert
from starlette.routing import Route

from backend import auth
from backend import schema as s
from backend.catalogue import CITY_RADIUS_KM, centers, valid_location
from backend.genie.chat import router as chat_router
from backend.guardrails import Conflict
from backend.lifecycle import WakeOrders
from backend.mcp_http import MCPTransport, lifespan
from backend.personal import router as personal_router
from backend.production import configure, quota
from backend.routes import router
from backend.schema import (
    confirmations,
    credentials,
    profile_allergens,
    profiles,
    restaurants,
    users,
)
from backend.validation import Evaluation, Login, Profile

hash_lock = Lock()
prod = os.getenv("APP_ENV") == "production"
app = FastAPI(
    title="Twiggy Genie",
    lifespan=lifespan,
    redirect_slashes=False,
    openapi_url=None if prod else "/openapi.json",
)
if prod:
    configure(app)
app.add_middleware(WakeOrders)


@app.get("/api/live")
async def live():
    return {"live": True}


def limit(request: Request, group: str):
    # The edge proxy address is a conservative shared bucket. Do not trust client forwarding headers.
    if not quota(
        group,
        request.client.host if request.client else "shared",
        group.upper() + "_PER_MINUTE",
        120 if group == "eval" else 60,
    ):
        raise HTTPException(
            429,
            "Too many requests. Try again in a minute.",
            headers={"Retry-After": "60"},
        )


@app.get("/api/ready")
def ready(db: Annotated[Connection, Depends(auth.transaction, scope="function")]):
    if (
        db.scalar(select(func.count()).select_from(s.restaurants)) != 120
        or db.scalar(select(func.count()).select_from(s.dishes)) != 3000
        or db.scalar(select(func.count()).select_from(s.dish_allergens)) != 3133
    ):
        raise HTTPException(503, "Catalogue unavailable")
    return {"ready": True}


@app.get("/api/worker")
def worker(db: Annotated[Connection, Depends(auth.transaction, scope="function")]):
    task = getattr(app.state, "worker_task", None)
    if task is not None and os.getenv("INTEGRATED_WORKER") == "1":
        if task.done() or not getattr(app.state, "worker_ok", False):
            raise HTTPException(503, "Worker unavailable")
        return {"ready": True}
    if not db.scalar(
        select(s.operations.c.value).where(
            s.operations.c.name == "worker", s.operations.c.expires_at > func.now()
        )
    ):
        raise HTTPException(503, "Worker heartbeat missing")
    return {"ready": True}


app.router.routes.append(Route("/mcp", MCPTransport()))
app.include_router(router)
app.include_router(personal_router)
app.include_router(chat_router)


@app.exception_handler(Conflict)
async def conflict(request, exc):
    return JSONResponse(
        status_code=404 if exc.code == "NOT_FOUND" else 409,
        content={
            "code": exc.code,
            "detail": exc.message,
            "retryable": exc.code == "CART_CHANGED",
        },
    )


DB = Annotated[Connection, Depends(auth.transaction, scope="function")]
Identity = Annotated[Row, Depends(auth.principal)]


@app.exception_handler(RequestValidationError)
async def invalid(request, exc):
    # Never echo a submitted password or other raw inputs.
    return JSONResponse(
        status_code=422,
        content={
            "code": "INVALID_INPUT",
            "retryable": False,
            "detail": [{"loc": e["loc"], "msg": e["msg"]} for e in exc.errors()],
        },
    )


@app.middleware("http")
async def no_cache(request, call_next):
    response = await call_next(request)
    response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/api/health")
def health(db: DB):
    return {"ready": db.scalar(select(1)) == 1}


@app.post("/api/auth/register", status_code=201)
def register(data: Login, db: DB, request: Request):
    limit(request, "auth")
    with hash_lock:
        hashed = auth.passwords.hash(data.password)
    uid = db.scalar(
        insert(users)
        .values(
            email=data.email,
            password_hash=hashed,
            is_eval=False,
        )
        .on_conflict_do_nothing(index_elements=["email"])
        .returning(users.c.id)
    )
    if uid is None:
        raise HTTPException(409, "Email already registered")
    return auth.issue(db, uid)


@app.post("/api/auth/login")
def login(data: Login, db: DB, request: Request):
    limit(request, "auth")
    user = db.execute(select(users).where(users.c.email == data.email)).one_or_none()
    try:
        with hash_lock:
            auth.passwords.verify(
                user.password_hash if user else auth.dummy, data.password
            )
    except VerifyMismatchError:
        raise HTTPException(401, "Invalid email or password") from None
    if not user:
        raise HTTPException(401, "Invalid email or password")
    return auth.issue(db, user.id)


@app.get("/api/auth/me")
def me(identity: Identity, db: DB):
    return (
        db.execute(
            select(users.c.id, users.c.email, users.c.is_eval).where(
                users.c.id == identity.user_id
            )
        )
        .mappings()
        .one()
    )


@app.post("/api/auth/logout", status_code=204)
def logout(identity: Identity, db: DB):
    db.execute(
        credentials.update()
        .where(credentials.c.id == identity.id)
        .values(revoked_at=func.now())
    )
    return Response(status_code=204)


def save(db, uid, data):
    # Lock even during first setup when the profile row does not exist yet.
    # Serialize profile setup without blocking cart/order foreign key checks.
    db.execute(
        select(users.c.id).where(users.c.id == uid).with_for_update(key_share=True)
    )
    version = (
        db.scalar(select(profiles.c.version).where(profiles.c.user_id == uid)) or 0
    )
    if data.version != version:
        raise HTTPException(409, "Profile changed. Reload before saving.")
    values = data.model_dump(exclude={"allergens"})
    values["version"] = version + 1
    if version:
        db.execute(profiles.update().where(profiles.c.user_id == uid).values(**values))
        db.execute(profile_allergens.delete().where(profile_allergens.c.user_id == uid))
        db.execute(
            confirmations.update()
            .where(
                confirmations.c.user_id == uid,
                confirmations.c.consumed_at.is_(None),
                confirmations.c.invalidated_at.is_(None),
            )
            .values(invalidated_at=func.now())
        )
    else:
        db.execute(profiles.insert().values(user_id=uid, **values))
    if data.allergens:
        db.execute(
            profile_allergens.insert(),
            [{"user_id": uid, "code": a} for a in data.allergens],
        )
    return dict(**values, allergens=data.allergens)


@app.get("/api/cities")
def cities(db: DB):
    return {
        "radius": CITY_RADIUS_KM,
        "centers": {city: [r.lat, r.lng] for city, r in centers(db).items()},
    }


@app.put("/api/profile", response_model=Profile)
def update_profile(data: Profile, identity: Identity, db: DB):
    if not valid_location(db, data.city, data.lat, data.lng):
        raise HTTPException(
            422,
            "Location outside selected city. Choose the city centre or update coordinates.",
        )
    return save(db, identity.user_id, data)


@app.get("/api/profile", response_model=Profile | None)
def profile(identity: Identity, db: DB):
    uid = identity.user_id
    row = (
        db.execute(
            select(profiles).where(profiles.c.user_id == uid).with_for_update(read=True)
        )
        .mappings()
        .first()
    )
    if row is None:
        return None
    codes = db.scalars(
        select(profile_allergens.c.code)
        .where(profile_allergens.c.user_id == uid)
        .order_by(profile_allergens.c.code)
    ).all()
    return {**{k: v for k, v in row.items() if k != "user_id"}, "allergens": codes}


@app.post("/api/eval/token")
def evaluation(data: Evaluation, db: DB, request: Request):
    limit(request, "eval")
    lat, lng = db.execute(
        select(func.avg(restaurants.c.lat), func.avg(restaurants.c.lng)).where(
            restaurants.c.city == data.city
        )
    ).one()
    if lat is None:
        raise HTTPException(503, "Catalogue is not seeded")
    uid = db.scalar(users.insert().values(is_eval=True).returning(users.c.id))
    save(
        db,
        uid,
        Profile(
            **data.model_dump(),
            name="Evaluation",
            address=f"{data.city} simulation",
            lat=lat,
            lng=lng,
            version=0,
        ),
    )
    return auth.issue(db, uid)

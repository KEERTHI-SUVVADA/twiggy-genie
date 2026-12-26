from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy import Connection, Row

from backend import auth, commerce, lifecycle
from backend.catalogue import browse
from backend.commerce import Basket
from backend.contracts import (
    Cart,
    Edit,
    Filters,
    Menu,
    Order,
    Place,
    Placed,
    Preview,
    PreviewInput,
    Results,
)

router = APIRouter(prefix="/api", tags=["Commerce"])
DB = Annotated[Connection, Depends(auth.transaction, scope="function")]
# Share the auth transaction. Its dependency scope must match principal.
Identity = Annotated[Row, Depends(auth.principal)]
Search = Annotated[Filters, Query()]


@router.get("/restaurants")
def search_restaurants(db: DB, user: Identity, filters: Search) -> Results:
    return browse(db, user.user_id, filters)


@router.get("/restaurants/{restaurant_id}/menu")
def get_menu(restaurant_id: str, db: DB, user: Identity, filters: Search) -> Menu:
    return browse(db, user.user_id, filters, restaurant_id)


@router.get("/cart")
def view_cart(db: DB, user: Identity) -> Cart:
    return Basket(db, user.user_id).view()


@router.post(
    "/cart",
    description="Add, set quantity, replace, remove or clear. replace_dish_id identifies the old line.",
)
def edit_cart(data: Edit, db: DB, user: Identity) -> Cart:
    return commerce.edit_cart(db, user.user_id, data)


@router.post("/orders/preview")
def preview_order(db: DB, user: Identity, data: PreviewInput | None = None) -> Preview:
    data = data or PreviewInput()
    return Basket(db, user.user_id, data.expected_version).preview_order(data)


@router.post(
    "/orders/place",
    description="Submit one approval. A second challenge requires a separate user decision.",
)
def place_order(data: Place, db: DB, user: Identity) -> Placed | Preview:
    return Basket(db, user.user_id).place_order(data.confirmation_id)


@router.get("/orders")
def history(
    db: DB,
    user: Identity,
    offset: int = Query(0, ge=0),
    limit: int = Query(25, ge=1, le=100),
) -> list[Order]:
    return lifecycle.history(db, user.user_id, offset, limit)


@router.get("/orders/{order_id}")
def track_order(order_id: UUID, db: DB, user: Identity) -> Order:
    return lifecycle.track(db, user.user_id, order_id)


@router.post("/orders/{order_id}/cancel")
def cancel_order(order_id: UUID, db: DB, user: Identity) -> Order:
    return lifecycle.cancel(db, user.user_id, order_id)

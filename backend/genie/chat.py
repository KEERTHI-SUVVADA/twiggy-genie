import asyncio
import base64
import hmac
import json
import os
import time
from typing import Annotated
from uuid import UUID

from cryptography.fernet import Fernet, InvalidToken
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import Field
from sqlalchemy import Connection, Row, func, select
from sqlalchemy.dialects.postgresql import JSONB

from backend import auth
from backend.db import engine
from backend.genie.activity import ActivityLog, prune
from backend.genie.agent import Turn
from backend.genie.client import TurnError, connect
from backend.genie.dialogue import consent
from backend.genie.language import describe, localize, normalize
from backend.genie.provider import configured, model
from backend.personal import Locale, signals
from backend.production import quota
from backend.schema import chat_threads as threads
from backend.validation import Strict

router = APIRouter(prefix="/api/chat", tags=["Genie"])
DB = Annotated[Connection, Depends(auth.transaction, scope="function")]
Identity = Annotated[Row, Depends(auth.principal)]
Credential = Annotated[HTTPAuthorizationCredentials, Depends(auth.bearer)]
cipher = Fernet(
    base64.urlsafe_b64encode(
        hmac.digest(auth.SECRET.encode(), b"twiggy/chat/pending/v1", "sha256")
    )
)
TIMEOUT = max(5, min(90, int(os.getenv("GENIE_TURN_SECONDS", "35"))))
tasks = set()


class Message(Strict):
    language: Locale | None = None
    voice: bool = False
    request_id: str = Field(pattern=r"^[a-zA-Z0-9_-]{8,80}$")
    version: int = Field(ge=0)
    text: str = Field(min_length=1, max_length=800, pattern=r"^[^\x00]+$")


def owner(uid, tid):
    return (threads.c.user_id == uid) & (threads.c.id == tid)


def read(db, uid, tid, lock=False):
    stmt = select(threads).where(owner(uid, tid))
    row = db.execute(stmt.with_for_update() if lock else stmt).one_or_none()
    if not row:
        raise HTTPException(404, "Conversation not found")
    return row


def public(row):
    state = row.state
    return {
        "id": str(row.id),
        "version": row.version,
        "title": state.get("title", "New conversation"),
        "phase": state.get("phase", "BROWSING"),
        "busy": state.get("deadline", 0) > time.time(),
        "order_id": state.get("order_id"),
        "model": model() if configured() else None,
    }


@router.post("/threads")
def create(db: DB, user: Identity):
    return public(
        db.execute(
            threads.insert()
            .values(
                user_id=user.user_id,
                version=0,
                state={"messages": [], "updated": time.time()},
            )
            .returning(threads)
        ).one()
    )


@router.get("/threads")
def history(db: DB, user: Identity):
    # Avoid transferring every transcript, private preview and activity record
    # to the API process just to render the conversation picker.
    state = threads.c.state
    summary = func.jsonb_strip_nulls(
        func.jsonb_build_object(
            "title",
            state["title"],
            "phase",
            state["phase"],
            "order_id",
            state["order_id"],
            "deadline",
            state["deadline"],
            type_=JSONB,
        ),
        type_=JSONB,
    ).label("state")
    return [
        public(row)
        for row in db.execute(
            select(threads.c.id, threads.c.version, summary)
            .where(threads.c.user_id == user.user_id)
            .order_by(threads.c.state["updated"].as_float().desc())
        )
    ]


@router.get("/threads/{tid}")
def detail(tid: UUID, db: DB, user: Identity):
    row = read(db, user.user_id, tid)
    return {**public(row), "messages": row.state["messages"]}


def frame(name, value):
    return f"event: {name}\ndata: {json.dumps(value, ensure_ascii=False)}\n\n"


def stream(events):
    return StreamingResponse(
        events,
        media_type="text/event-stream",
        headers={"X-Accel-Buffering": "no", "Cache-Control": "no-store"},
    )


def complete(uid, tid, version, state):
    with engine.begin() as db:
        row = db.execute(
            threads.update()
            .where(owner(uid, tid), threads.c.version == version)
            .values(state=state)
            .returning(threads)
        ).one()
        return public(row)


async def process(uid, tid, version, token, data, state, queue, preferences):
    start = time.monotonic()
    events = []

    def publish(name, value):
        packet = frame(name, value)
        events.append({"name": name, "data": value})
        queue.put_nowait(packet)

    activity = ActivityLog(tid, state, publish)

    def emit(name, value):
        if not name.startswith("_"):
            publish(name, value)
        activity.observe(name, value)

    emit("_received", None)

    try:
        try:
            if state.get("pending"):
                state["pending"] = json.loads(cipher.decrypt(state["pending"].encode()))
            async with asyncio.timeout(TIMEOUT), connect(token, emit) as tools:
                try:
                    locale = data.language or preferences.get("language", "en-IN")
                    try:
                        text, locale = (
                            (data.text, locale)
                            if consent(data.text)
                            else normalize(data.text, locale, data.voice)
                        )
                    except TurnError:
                        if not configured():
                            raise
                        text = data.text
                    if text == "@memory":
                        reply = {
                            "en-IN": "Open My profile → Genie Memory. Enable memory and save spice 4 for spicy food. No preference has been saved.",
                            "hi-IN": "My profile में Genie Memory खोलें और पसंद सेव करें। अभी कुछ सेव नहीं हुआ।",
                            "te-IN": "My profile లో Genie Memory తెరిచి అభిరుచులు సేవ్ చేయండి. ఏదీ సేవ్ కాలేదు.",
                        }[locale]
                    elif text == "@explain":
                        reply = describe(state, locale)
                    else:
                        turn = Turn(
                            tools, state, emit, f"genie:{tid}:{data.request_id}"
                        )
                        turn.preferences = preferences
                        turn.voice = data.voice
                        turn.original = data.text
                        reply = localize(await turn.run(text), locale, events)
                    emit("language", locale)
                except TurnError as exc:
                    state.pop("pending", None)
                    state["phase"] = "CART_READY" if state.get("focus") else "BROWSING"
                    reply = localize(str(exc), locale, [])
                    emit("language", locale)
        except (
            TimeoutError,
            ExceptionGroup,
            InvalidToken,
            TurnError,
            ValueError,
            RuntimeError,
        ):
            state.pop("pending", None)
            state["phase"] = "BROWSING"
            reply = "The turn was interrupted. Your cart may be partially updated. Check your cart and order history before retrying."
            emit("_interrupted", None)
            emit("tool_error", {"code": "INTERRUPTED", "name": "Genie"})
        if state.get("pending"):
            state["pending"] = cipher.encrypt(
                json.dumps(state["pending"]).encode()
            ).decode()
        state.pop("deadline", None)
        state["updated"] = time.time()
        state.setdefault("title", data.text[:50])
        for i in range(0, len(reply), 24):
            queue.put_nowait(frame("delta", reply[i : i + 24]))
            await asyncio.sleep(0.015)
        emit("_finish", round(1000 * (time.monotonic() - start), 2))
        state["messages"].append(
            {
                "id": data.request_id,
                "user": data.text,
                "assistant": reply,
                "events": events,
                "ms": round(1000 * (time.monotonic() - start)),
            }
        )
        prune(state["messages"])
        info = await asyncio.to_thread(complete, uid, tid, version, state)
        queue.put_nowait(frame("done", info))
    except Exception:  # noqa: BLE001 - never expose internal or provider errors
        queue.put_nowait(
            frame("error", {"message": "Please reload this thread to check its state."})
        )
    finally:
        queue.put_nowait(None)


@router.post("/threads/{tid}/messages")
def submit(tid: UUID, data: Message, db: DB, user: Identity, auth_header: Credential):
    if (
        not data.text.strip()
        or auth_header.credentials in data.text
        or (os.getenv("GEMINI_API_KEY") and os.environ["GEMINI_API_KEY"] in data.text)
    ):
        raise HTTPException(422, "Enter a message without credentials.")
    uid = user.user_id
    if not quota("chat", uid, "CHAT_PER_MINUTE", 30):
        raise HTTPException(429, "Message limit reached. Try again shortly.")
    row = read(db, uid, tid, True)
    state = row.state
    preferences = signals(db, uid)
    if (
        data.request_id in state.get("seen", [])
        or row.version != data.version
        or public(row)["busy"]
    ):
        raise HTTPException(409, "Duplicate or stale turn. Reload the conversation.")
    if "deadline" in state:
        # Abandoned reservation after a restart. Never reuse its consent.
        state.pop("pending", None)
        state["phase"] = "BROWSING"
    state["deadline"] = time.time() + TIMEOUT + 10
    state.setdefault("seen", []).append(data.request_id)
    version = row.version + 1
    db.execute(
        threads.update().where(owner(uid, tid)).values(state=state, version=version)
    )

    async def events():
        queue = asyncio.Queue()
        # Keep the writer alive independently of the SSE reader.
        task = asyncio.create_task(
            process(
                uid,
                tid,
                version,
                auth_header.credentials,
                data,
                state,
                queue,
                preferences,
            )
        )
        tasks.add(task)
        task.add_done_callback(tasks.discard)
        while (line := await queue.get()) is not None:
            yield line

    return stream(events())


@router.get("/threads/{tid}/events")
def watch(tid: UUID, db: DB, user: Identity, auth_header: Credential):
    order_id = read(db, user.user_id, tid).state.get("order_id")

    async def events():
        try:
            async with connect(auth_header.credentials, lambda *_: None) as tools:
                yield frame("cart", await tools.call("view_cart"))
                if order_id:
                    last = None
                    for _ in range(8):
                        order = await tools.call("track_order", order_id=order_id)
                        if last != order["status"]:
                            yield frame("order_status", order)
                            last = order["status"]
                        if last in ("CANCELLED", "DELIVERED"):
                            break
                        await asyncio.sleep(3)
        except Exception:  # noqa: BLE001 - transient reconnect handled in client
            yield frame("error", {"message": "Live updates unavailable. Reconnecting."})
        yield frame("done", {})

    return stream(events())

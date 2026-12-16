"""The HTTP API (Phase 6, ADR 0005): start a run, watch it live over SSE, approve the result.

How the pieces fit:

- `POST /runs` starts `orchestrator.run_task` in a worker thread (the agent loop is blocking
  code) and returns 202 with a run id at once.
- Every event the run emits goes to two sinks: the store (the durable record, with the hash
  chain) and the `RunBroker` (live fan-out to open SSE connections on this process).
- `GET /runs/{id}/events` replays stored events after `Last-Event-ID`, then streams live ones.
  To lose nothing it subscribes FIRST, then reads the store, then drops live events it already
  replayed (by `seq`).
- `POST /runs/{id}/approvals/{request_id}` is the human gate (C9). The admin token proves who
  is calling; the run is rebuilt from its stored events (C6) and resumed.

Hardening follows the sibling project `multimodal-doc-rag` (its ADR 0023): a body-size cap,
security headers, a CORS allowlist, docs off by default, per-IP rate limits, a daily spend
cap. The task text is never logged. Rate limits, the spend cap and the broker are in memory,
so the deployment must run one machine.
"""

import asyncio
import contextlib
import hmac
import logging
import tomllib
from collections.abc import AsyncIterator, Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from threading import Lock
from typing import Any
from uuid import UUID

from fastapi import FastAPI, Header, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
from psycopg_pool import ConnectionPool, PoolTimeout
from pydantic import BaseModel, Field, SecretStr, model_validator
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from agent_orchestration.approval import ApprovalError, request_from_events
from agent_orchestration.config import Settings, settings
from agent_orchestration.events import Event, EventType
from agent_orchestration.guardrails import Limits, Spend
from agent_orchestration.llm import MessagesClient, OpenRouterMessages
from agent_orchestration.orchestrator import DEFAULT_LIMITS, resume_after_approval, run_task
from agent_orchestration.ratelimit import DailySpend, SlidingWindowLimiter, client_ip
from agent_orchestration.recorder import Recorder
from agent_orchestration.state import RunState
from agent_orchestration.store import (
    EventStore,
    MemoryEventStore,
    PostgresEventStore,
    StoreSink,
    is_pause_or_end,
)
from agent_orchestration.tools.dispatch import ToolFn
from agent_orchestration.tools.edgar import EdgarClient
from agent_orchestration.tools.registry import default_registry

logger = logging.getLogger("agent_orchestration.api")

NOTICE = (
    "AI-generated; figures are drawn from SEC XBRL filings and may contain errors. "
    "Not financial or betting advice."
)

ClientFactory = Callable[[], MessagesClient]
RegistryFactory = Callable[[], Mapping[str, ToolFn]]


# --- live fan-out -------------------------------------------------------------------------


class RunBroker:
    """Per-run list of subscriber queues. Lives on the event loop; only `publish` is fed,
    via `call_soon_threadsafe`, from the worker thread that runs the agents."""

    def __init__(self) -> None:
        self._subs: dict[UUID, list[asyncio.Queue[Event]]] = {}

    def subscribe(self, run_id: UUID) -> asyncio.Queue[Event]:
        queue: asyncio.Queue[Event] = asyncio.Queue()
        self._subs.setdefault(run_id, []).append(queue)
        return queue

    def unsubscribe(self, run_id: UUID, queue: asyncio.Queue[Event]) -> None:
        queues = self._subs.get(run_id, [])
        if queue in queues:
            queues.remove(queue)
        if not queues:
            self._subs.pop(run_id, None)

    def publish(self, event: Event) -> None:
        for queue in list(self._subs.get(event.run_id, [])):
            queue.put_nowait(event)


class BrokerSink:
    """An `EventSink` for the worker thread: hands each event to the loop that owns the broker.

    asyncio queues are not thread-safe, so the worker must not touch them directly;
    `call_soon_threadsafe` schedules the publish on the loop thread instead."""

    def __init__(self, loop: asyncio.AbstractEventLoop, broker: RunBroker) -> None:
        self._loop = loop
        self._broker = broker

    def write(self, event: Event) -> None:
        # RuntimeError means the loop is closed (shutdown): nobody is listening.
        with contextlib.suppress(RuntimeError):
            self._loop.call_soon_threadsafe(self._broker.publish, event)


# --- app state ----------------------------------------------------------------------------


@dataclass
class AppState:
    cfg: Settings
    store: EventStore
    broker: RunBroker
    client_factory: ClientFactory
    registry_factory: RegistryFactory
    tasks: dict[str, dict[str, str]]
    limiter: SlidingWindowLimiter
    spend: DailySpend
    executor: ThreadPoolExecutor
    keepalive_s: float
    limits: Limits = DEFAULT_LIMITS
    active: set[UUID] = field(default_factory=set)
    lock: Lock = field(default_factory=Lock)  # guards `active`
    approval_lock: Lock = field(default_factory=Lock)  # one approval at a time


def _load_tasks(path: Path) -> dict[str, dict[str, str]]:
    if not path.exists():
        return {}
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    return {t["id"]: t for t in data.get("task", [])}


def _default_client_factory(cfg: Settings) -> ClientFactory:
    def make() -> MessagesClient:
        return OpenRouterMessages()  # raises RuntimeError without OPENROUTER_API_KEY

    return make


def _default_registry_factory(cfg: Settings) -> RegistryFactory:
    def make() -> Mapping[str, ToolFn]:
        # EdgarClient raises RuntimeError without SEC_USER_AGENT.
        return default_registry(EdgarClient(cfg.sec_user_agent, cfg.edgar_cache_dir))

    return make


# --- hardening middleware (patterns from multimodal-doc-rag, ADR 0023 there) ---------------


class BodySizeLimit:
    """Refuse oversized request bodies before anything reads them (413).

    A plain ASGI middleware, so it runs before FastAPI parses JSON. It decides from
    `Content-Length` alone; a body-carrying request without one gets 411. The server's HTTP
    parser stops at the declared length, so the header cannot understate the body.
    """

    BODY_METHODS = frozenset({"POST", "PUT", "PATCH"})

    def __init__(self, app: ASGIApp, max_bytes: int) -> None:
        self.app = app
        self.max_bytes = max_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope["method"] in self.BODY_METHODS:
            raw = dict(scope["headers"]).get(b"content-length")
            if raw is None:
                await JSONResponse({"detail": "Content-Length required"}, 411)(scope, receive, send)
                return
            try:
                length = int(raw)
            except ValueError:
                length = -1
            if length < 0:
                await JSONResponse({"detail": "bad Content-Length"}, 400)(scope, receive, send)
                return
            if length > self.max_bytes:
                await JSONResponse({"detail": "request body too large"}, 413)(scope, receive, send)
                return
        await self.app(scope, receive, send)


# The API returns JSON and an event stream, never HTML for a browser, so it can forbid
# everything a page could do: no scripts, no framing, no MIME sniffing, no referrer.
SECURITY_HEADERS: tuple[tuple[bytes, bytes], ...] = (
    (b"x-content-type-options", b"nosniff"),
    (b"referrer-policy", b"no-referrer"),
    (b"x-frame-options", b"DENY"),
    (b"strict-transport-security", b"max-age=63072000; includeSubDomains"),
)
STRICT_CSP = (b"content-security-policy", b"default-src 'none'; frame-ancestors 'none'")
# Swagger UI and ReDoc are HTML pages that load scripts, so they skip the strict CSP. They
# exist only when API_DOCS is on (local development).
DOCS_PATHS = frozenset({"/docs", "/docs/oauth2-redirect", "/redoc"})


class SecurityHeaders:
    """Add SECURITY_HEADERS (and the strict CSP) to every HTTP response."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        extra = list(SECURITY_HEADERS)
        if scope["path"] not in DOCS_PATHS:
            extra.append(STRICT_CSP)

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                message = {**message, "headers": [*message.get("headers", []), *extra]}
            await send(message)

        await self.app(scope, receive, send_with_headers)


# --- request models -------------------------------------------------------------------------


class RunRequest(BaseModel):
    """Exactly one of: a preset `task_id` (open to everyone) or free-text `task` (token)."""

    task_id: str | None = Field(default=None, max_length=64)
    task: str | None = Field(default=None, min_length=1, max_length=2_000)

    @model_validator(mode="after")
    def _exactly_one(self) -> "RunRequest":
        if (self.task_id is None) == (self.task is None):
            raise ValueError("send exactly one of task_id or task")
        if self.task is not None and ("\x00" in self.task or not self.task.strip()):
            raise ValueError("task must be non-empty text without NUL characters")
        return self


class ApprovalBody(BaseModel):
    approved: bool
    note: str = Field(default="", max_length=500)


# --- helpers --------------------------------------------------------------------------------


def _bearer(request: Request) -> str | None:
    header = request.headers.get("authorization", "")
    scheme, _, token = header.partition(" ")
    return token.strip() if scheme.lower() == "bearer" and token.strip() else None


def _token_matches(presented: str | None, expected: SecretStr | None) -> bool:
    """Constant-time compare, so response timing leaks nothing about the token."""
    if presented is None or expected is None:
        return False
    return hmac.compare_digest(presented.encode(), expected.get_secret_value().encode())


def _unauthorized(detail: str) -> HTTPException:
    return HTTPException(401, detail, headers={"WWW-Authenticate": "Bearer"})


def _frame(event: Event) -> str:
    """One SSE message. `id` is the seq, which is what the browser sends back as
    Last-Event-ID on reconnect. The JSON has no raw newlines, so it fits one `data:` line."""
    return f"id: {event.seq}\nevent: {event.type.value}\ndata: {event.model_dump_json()}\n\n"


def _execute_run(
    state: AppState,
    recorder: Recorder,
    task: str,
    client: MessagesClient,
    registry: Mapping[str, ToolFn],
    reserved: Decimal,
) -> None:
    """The worker thread body. Never raises: a crash becomes a failed run in the log."""
    actual = Decimal(0)
    try:
        outcome = run_task(
            task=task, client=client, recorder=recorder, registry=registry, limits=state.limits
        )
        actual = outcome.cost_usd
    except Exception as exc:
        # Log only the exception type: messages can carry request content (task text).
        logger.error("run %s crashed: %s", recorder.run_id, type(exc).__name__)
        actual = Spend.from_events(recorder.events).cost_usd
        try:
            recorder.emit(
                agent="system",
                type=EventType.RUN_FINISHED,
                text=f"run failed: internal error ({type(exc).__name__})",
                payload={"status": "failed", "reason": "internal_error"},
            )
        except Exception as inner:
            logger.error("run %s: could not record the failure: %s", recorder.run_id, inner)
    finally:
        state.spend.settle(reserved, actual)
        with state.lock:
            state.active.discard(recorder.run_id)


def create_app(
    cfg: Settings | None = None,
    *,
    store: EventStore | None = None,
    client_factory: ClientFactory | None = None,
    registry_factory: RegistryFactory | None = None,
    keepalive_s: float = 15.0,
) -> FastAPI:
    """Build the app. Tests inject a store and fake client/registry factories; production
    passes nothing and gets Postgres (if DATABASE_URL is set) and the real OpenRouter client."""
    cfg = cfg or settings
    pool: ConnectionPool[Any] | None = None
    if store is None:
        if cfg.database_url is not None:
            pool = ConnectionPool(
                cfg.database_url.get_secret_value(), min_size=1, max_size=5, open=False, timeout=5
            )
            store = PostgresEventStore(pool)
        else:
            store = MemoryEventStore()
    state = AppState(
        cfg=cfg,
        store=store,
        broker=RunBroker(),
        client_factory=client_factory or _default_client_factory(cfg),
        registry_factory=registry_factory or _default_registry_factory(cfg),
        tasks=_load_tasks(cfg.demo_tasks_path),
        limiter=SlidingWindowLimiter(cfg.rate_limit_runs_per_hour, 3600.0),
        spend=DailySpend(Decimal(str(cfg.daily_spend_cap_usd))),
        executor=ThreadPoolExecutor(max_workers=2, thread_name_prefix="run"),
        keepalive_s=keepalive_s,
    )

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        if pool is not None:
            pool.open()
        try:
            yield
        finally:
            state.executor.shutdown(wait=False, cancel_futures=True)
            if pool is not None:
                pool.close()

    docs = cfg.api_docs
    app = FastAPI(
        title="agent-orchestration",
        lifespan=lifespan,
        docs_url="/docs" if docs else None,
        redoc_url="/redoc" if docs else None,
        openapi_url="/openapi.json" if docs else None,
    )
    app.state.app_state = state

    @app.exception_handler(PoolTimeout)
    def database_busy(_: Request, exc: PoolTimeout) -> JSONResponse:
        return JSONResponse(
            {"detail": "server busy; try again shortly"}, 503, headers={"Retry-After": "5"}
        )

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/tasks")
    def list_tasks() -> list[dict[str, str]]:
        return [{"id": t["id"], "title": t.get("title", t["id"])} for t in state.tasks.values()]

    @app.post("/runs", status_code=202)
    async def start_run(body: RunRequest, request: Request) -> JSONResponse:
        if body.task is not None:
            # Free text is the injection and cost risk, so it is for allowlisted visitors.
            if not _token_matches(_bearer(request), cfg.run_api_token):
                raise _unauthorized("free-text tasks need a valid bearer token")
            task = body.task
        else:
            preset = state.tasks.get(body.task_id or "")
            if preset is None:
                raise HTTPException(404, "unknown task_id")
            task = preset["task"]
        try:
            client = state.client_factory()
            registry = state.registry_factory()
        except RuntimeError:  # a missing key or SEC_USER_AGENT; the message stays server-side
            raise HTTPException(503, "run service is not configured") from None

        decision = state.limiter.check(client_ip(request, cfg.trusted_proxy_hops))
        if not decision.allowed:
            raise HTTPException(
                429,
                f"too many runs from this address; try again in {decision.retry_after_s}s",
                headers={"Retry-After": str(decision.retry_after_s)},
            )
        with state.lock:
            busy = len(state.active) >= cfg.max_active_runs
        if busy:
            raise HTTPException(503, "too many runs in progress", headers={"Retry-After": "30"})
        reserved = state.limits.max_usd
        if not state.spend.reserve(reserved):
            raise HTTPException(
                429,
                "daily demo budget reached; try again tomorrow (UTC)",
                headers={"Retry-After": str(state.spend.seconds_until_reset())},
            )

        loop = asyncio.get_running_loop()
        recorder = Recorder(sinks=[StoreSink(state.store), BrokerSink(loop, state.broker)])
        with state.lock:
            state.active.add(recorder.run_id)
        state.executor.submit(_execute_run, state, recorder, task, client, registry, reserved)
        return JSONResponse(
            {"run_id": str(recorder.run_id), "status": "running", "notice": NOTICE},
            status_code=202,
        )

    async def load_events(run_id: UUID) -> list[Event]:
        # A worker can persist events and leave active during the store read.
        with state.lock:
            starting = run_id in state.active
        events = await asyncio.to_thread(state.store.events, run_id, -1)
        if not events and not starting:
            raise HTTPException(404, "unknown run")
        return events

    @app.get("/runs/{run_id}")
    async def get_run(run_id: UUID) -> dict[str, Any]:
        run = RunState.from_events(await load_events(run_id))
        spent = run.spend
        return {
            "run_id": str(run_id),
            "status": run.status,
            "turns": spent.turns,
            "cost_usd": str(spent.cost_usd),
            "revisions": spent.revisions,
            "workers_run": list(run.workers_run),
            "final_report": run.final_report,
            "pending_approval_id": (
                str(run.pending_approval_id) if run.pending_approval_id else None
            ),
            "notice": NOTICE,
        }

    @app.get("/runs/{run_id}/events")
    async def stream_events(
        run_id: UUID,
        after: int | None = Query(default=None, ge=-1),
        last_event_id: str | None = Header(default=None),
    ) -> StreamingResponse:
        cursor = after
        if cursor is None:
            try:
                cursor = int(last_event_id) if last_event_id is not None else -1
            except ValueError:
                raise HTTPException(400, "Last-Event-ID must be an event seq number") from None
        await load_events(run_id)  # 404 for an unknown run, before the stream starts
        return StreamingResponse(
            _stream(state, run_id, cursor),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.post("/runs/{run_id}/approvals/{request_id}")
    async def answer_approval(
        run_id: UUID, request_id: UUID, body: ApprovalBody, request: Request
    ) -> dict[str, Any]:
        if cfg.admin_token is None:
            raise HTTPException(503, "approvals are not enabled on this server")
        if not _token_matches(_bearer(request), cfg.admin_token):
            raise _unauthorized("approving needs the admin bearer token")
        loop = asyncio.get_running_loop()
        return await asyncio.to_thread(_resolve, state, loop, run_id, request_id, body)

    # Middleware added later wraps the earlier ones: CORS is outermost, so even a 413 or 429
    # carries CORS headers the browser can read; then security headers; then the body cap.
    app.add_middleware(BodySizeLimit, max_bytes=cfg.max_body_bytes)
    app.add_middleware(SecurityHeaders)
    origins = cfg.cors_origin_list
    if origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=origins,
            allow_methods=["GET", "POST"],
            allow_headers=["Content-Type", "Authorization", "Last-Event-ID"],
            expose_headers=["Retry-After"],
            allow_credentials=False,
            max_age=600,
        )
    return app


def _resolve(
    state: AppState,
    loop: asyncio.AbstractEventLoop,
    run_id: UUID,
    request_id: UUID,
    body: ApprovalBody,
) -> dict[str, Any]:
    """Resume a run from its stored events (C6): rebuild the recorder, record the answer."""
    with state.approval_lock:  # one process, so a lock makes "check then resolve" atomic
        events = state.store.events(run_id)
        if not any(
            e.type is EventType.APPROVAL
            and e.payload.get("request_id") == str(request_id)
            and e.payload.get("status") == "requested"
            for e in events
        ):
            raise HTTPException(404, "unknown approval request")
        try:
            request = request_from_events(events, request_id)
            recorder = Recorder.from_events(
                run_id,
                events,
                sinks=[
                    StoreSink(state.store, state.store.last_hash(run_id)),
                    BrokerSink(loop, state.broker),
                ],
            )
            outcome = resume_after_approval(
                recorder=recorder,
                request=request,
                approver=state.cfg.approver_name,
                approved=body.approved,
                note=body.note,
            )
        except ApprovalError as exc:
            raise HTTPException(409, str(exc)) from None
    return {
        "run_id": str(run_id),
        "status": outcome.status,
        "report": outcome.report if outcome.status == "finished" else None,
        "notice": NOTICE,
    }


async def _stream(state: AppState, run_id: UUID, after: int) -> AsyncIterator[str]:
    """Replay stored events after `after`, then stream live ones, then close.

    Order matters: subscribe BEFORE reading the store. An event emitted in between then
    sits in the queue and in the store, and the `seq` check drops the duplicate; reading the
    store first would lose it.

    The stream ends once the run is finished or waiting for a person AND its worker thread has
    stopped emitting. Closing right at the approval request would lose the events recorded just
    after it (the `finish` tool result), so we drain until the worker is done.
    """
    queue = state.broker.subscribe(run_id)
    try:
        stored = await asyncio.to_thread(state.store.events, run_id, -1)
        last = after
        for event in stored:
            if event.seq > after:
                yield _frame(event)
                last = event.seq
        # Derived from the whole log, so an old, already answered request cannot end a stream.
        closing = RunState.from_events(stored).status in ("awaiting_approval", "finished", "failed")
        while True:
            if closing:
                with state.lock:
                    working = run_id in state.active
                if not working:
                    await asyncio.sleep(0)  # let publishes already scheduled by the worker run
                    while not queue.empty():
                        event = queue.get_nowait()
                        if event.seq > last:
                            yield _frame(event)
                            last = event.seq
                    return
            try:
                event = await asyncio.wait_for(queue.get(), 0.05 if closing else state.keepalive_s)
            except TimeoutError:
                if closing:
                    continue
                with state.lock:
                    if run_id not in state.active:
                        return  # the worker is gone and nothing more will arrive
                yield ": keep-alive\n\n"  # also lets the server notice a closed connection
                continue
            if event.seq <= last:
                continue
            yield _frame(event)
            last = event.seq
            if is_pause_or_end(event):
                closing = True
    finally:
        state.broker.unsubscribe(run_id, queue)


app = create_app()

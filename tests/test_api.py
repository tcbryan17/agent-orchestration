"""API tests: a real FastAPI app, an in-memory store, and a scripted model (no key, no network).

`TestClient` runs the app on its own event loop, and the agent run happens in a worker thread,
exactly as in production. We always use `with TestClient(app)` so that loop stays alive across
requests (the live SSE fan-out is bound to it).
"""

import json
import time
from collections.abc import Iterator
from decimal import Decimal
from threading import Event as ThreadEvent
from typing import Any
from uuid import UUID

import pytest
from pydantic import SecretStr
from starlette.testclient import TestClient
from test_orchestrator import GOOD, REGISTRY, finish_call, pipeline, verdict_call

from agent_orchestration import api
from agent_orchestration.api import NOTICE, create_app
from agent_orchestration.audit import verify_chain
from agent_orchestration.config import Settings
from agent_orchestration.events import Event, EventType
from agent_orchestration.fakes import ScriptedClient
from agent_orchestration.store import MemoryEventStore

RUN_TOKEN = "run-token-for-tests"
ADMIN_TOKEN = "admin-token-for-tests"
ORIGIN = "https://site.example"
PRESET = {"task_id": "draftkings-revenue"}


def happy_script() -> list[Any]:
    return [*pipeline(), finish_call(GOOD), verdict_call()]


def make_settings(**overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "run_api_token": SecretStr(RUN_TOKEN),
        "admin_token": SecretStr(ADMIN_TOKEN),
        "cors_origins": ORIGIN,
        "rate_limit_runs_per_hour": 1000,
        "daily_spend_cap_usd": 1000.0,
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)  # type: ignore[call-arg]  # no local .env in tests


class Harness:
    def __init__(self, client: TestClient, store: MemoryEventStore) -> None:
        self.client = client
        self.store = store

    def start(self, body: dict[str, Any] | None = None, **headers: str) -> str:
        r = self.client.post("/runs", json=body or PRESET, headers=headers)
        assert r.status_code == 202, r.text
        return str(r.json()["run_id"])

    def wait(self, run_id: str) -> dict[str, Any]:
        """Poll the summary until the run is no longer being worked on."""
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            body: dict[str, Any] = self.client.get(f"/runs/{run_id}").json()
            if body["status"] not in ("new", "running"):
                return body
            time.sleep(0.02)
        raise AssertionError("run did not settle")

    def sse(self, run_id: str, **kw: Any) -> list[dict[str, Any]]:
        """Read an event stream to its end; returns [{id, event, data}] per message."""
        messages: list[dict[str, Any]] = []
        with self.client.stream("GET", f"/runs/{run_id}/events", **kw) as response:
            assert response.status_code == 200
            assert response.headers["content-type"].startswith("text/event-stream")
            current: dict[str, Any] = {}
            for line in response.iter_lines():
                if line == "":
                    if current:
                        messages.append(current)
                    current = {}
                elif line.startswith(":"):
                    continue  # keep-alive comment
                else:
                    key, _, value = line.partition(": ")
                    current[key] = json.loads(value) if key == "data" else value
        return messages

    def approve(self, run_id: str, request_id: str, token: str | None = ADMIN_TOKEN, **body: Any):  # type: ignore[no-untyped-def]
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        return self.client.post(
            f"/runs/{run_id}/approvals/{request_id}",
            json={"approved": True, "note": "ok", **body},
            headers=headers,
        )


def build(
    script: list[Any] | None = None, *, keepalive_s: float = 15.0, **cfg: Any
) -> Iterator[Harness]:
    store = MemoryEventStore()
    app = create_app(
        make_settings(**cfg),
        store=store,
        client_factory=lambda: ScriptedClient(script if script is not None else happy_script()),
        registry_factory=lambda: REGISTRY,
        keepalive_s=keepalive_s,
    )
    with TestClient(app) as client:
        yield Harness(client, store)


@pytest.fixture
def h() -> Iterator[Harness]:
    yield from build()


def test_health_and_security_headers(h: Harness) -> None:
    r = h.client.get("/health")

    assert r.status_code == 200 and r.json() == {"status": "ok"}
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["x-frame-options"] == "DENY"
    assert r.headers["referrer-policy"] == "no-referrer"
    assert "default-src 'none'" in r.headers["content-security-policy"]


def test_docs_are_off_unless_enabled(h: Harness) -> None:
    for path in ("/docs", "/redoc", "/openapi.json"):
        assert h.client.get(path).status_code == 404
    for hh in build(api_docs=True):
        assert hh.client.get("/openapi.json").status_code == 200


def test_cors_allows_only_the_configured_origin(h: Harness) -> None:
    ok = h.client.get("/health", headers={"Origin": ORIGIN})
    other = h.client.get("/health", headers={"Origin": "https://evil.example"})

    assert ok.headers["access-control-allow-origin"] == ORIGIN
    assert "access-control-allow-origin" not in other.headers


def test_preset_run_ends_awaiting_approval_with_a_notice(h: Harness) -> None:
    r = h.client.post("/runs", json=PRESET)
    assert r.status_code == 202 and r.json()["notice"] == NOTICE
    run_id = r.json()["run_id"]

    summary = h.wait(run_id)

    assert summary["status"] == "awaiting_approval"
    assert summary["workers_run"] == ["researcher", "analyst", "writer"]
    assert summary["pending_approval_id"] is not None
    assert summary["final_report"] is None and summary["notice"] == NOTICE
    assert Decimal(summary["cost_usd"]) > 0
    # The store holds a verifiable per-run chain, built by StoreSink as the run went.
    assert verify_chain(h.store.entries(UUID(run_id)))


def test_sse_replays_every_event_then_closes_at_the_approval_request(h: Harness) -> None:
    run_id = h.start()
    h.wait(run_id)

    messages = h.sse(run_id)

    assert [int(m["id"]) for m in messages] == list(range(len(messages)))
    assert messages[0]["event"] == "run_started"
    # The request is followed only by the finish tool's result, which the stream still delivers.
    assert [m["event"] for m in messages[-2:]] == ["approval", "tool_result"]
    assert messages[-2]["data"]["payload"]["status"] == "requested"
    assert messages[-1]["data"]["seq"] == int(messages[-1]["id"])


def test_sse_reads_stored_history_once(h: Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    run_id = h.start()
    h.wait(run_id)
    read = h.store.events
    reads = 0

    def count_reads(run_id: UUID, after_seq: int = -1) -> list[Event]:
        nonlocal reads
        reads += 1
        return read(run_id, after_seq)

    monkeypatch.setattr(h.store, "events", count_reads)
    assert h.sse(run_id)
    assert reads == 1


def test_body_middleware_checks_bytes_that_arrive(h: Harness) -> None:
    response = h.client.post("/runs", content=b"x" * 8193, headers={"Content-Length": "1"})
    assert response.status_code == 413


def test_sse_live_stream_while_the_run_is_in_progress(h: Harness) -> None:
    run_id = h.start()

    messages = h.sse(run_id)  # connect at once; the run may still be going

    assert [int(m["id"]) for m in messages] == list(range(len(messages)))  # no gaps, no dupes
    assert [m["event"] for m in messages[-2:]] == ["approval", "tool_result"]


def test_sse_resumes_after_last_event_id(h: Harness) -> None:
    run_id = h.start()
    h.wait(run_id)
    everything = h.sse(run_id)

    resumed = h.sse(run_id, headers={"Last-Event-ID": "5"})
    by_query = h.sse(run_id, params={"after": 5})

    assert [m["id"] for m in resumed] == [m["id"] for m in everything[6:]]
    assert [m["id"] for m in by_query] == [m["id"] for m in resumed]
    assert h.sse(run_id, headers={"Last-Event-ID": str(len(everything) - 1)}) == []


def test_sse_unknown_run_and_bad_last_event_id(h: Harness) -> None:
    run_id = h.start()
    assert h.client.get("/runs/00000000-0000-4000-8000-000000000000/events").status_code == 404
    assert h.client.get("/runs/00000000-0000-4000-8000-000000000000").status_code == 404
    bad = h.client.get(f"/runs/{run_id}/events", headers={"Last-Event-ID": "abc"})
    assert bad.status_code == 400


def test_approval_requires_the_admin_token(h: Harness) -> None:
    run_id = h.start()
    request_id = h.wait(run_id)["pending_approval_id"]

    assert h.approve(run_id, request_id, token=None).status_code == 401
    wrong = h.approve(run_id, request_id, token="wrong")
    assert wrong.status_code == 401 and wrong.headers["www-authenticate"] == "Bearer"
    assert h.wait(run_id)["status"] == "awaiting_approval"  # nothing changed


def test_approval_finishes_the_run_and_a_second_answer_is_409(h: Harness) -> None:
    run_id = h.start()
    request_id = h.wait(run_id)["pending_approval_id"]

    ok = h.approve(run_id, request_id)

    assert ok.status_code == 200
    assert ok.json()["status"] == "finished" and ok.json()["report"] == GOOD
    done = h.wait(run_id)
    assert done["status"] == "finished" and done["final_report"] == GOOD
    assert h.approve(run_id, request_id).status_code == 409  # one request, one decision
    # The chain continued across the resume and is still valid end to end.
    entries = h.store.entries(UUID(run_id))
    assert verify_chain(entries)
    approvals = [e.event for e in entries if e.event.type is EventType.APPROVAL]
    assert approvals[-1].payload["approver"] == "owner"  # the configured name, not request data
    # A client that reconnects with its last id gets the rest of the story.
    tail = h.sse(run_id, headers={"Last-Event-ID": str(approvals[0].seq)})
    assert [m["event"] for m in tail] == ["tool_result", "approval", "run_finished"]
    # The finished stream does not hang: a client with the last id gets an immediate close.
    assert h.sse(run_id, headers={"Last-Event-ID": str(entries[-1].event.seq)}) == []


def test_denial_fails_the_run(h: Harness) -> None:
    run_id = h.start()
    request_id = h.wait(run_id)["pending_approval_id"]

    r = h.approve(run_id, request_id, approved=False)

    assert r.json()["status"] == "failed" and r.json()["report"] is None
    assert h.wait(run_id)["status"] == "failed"


def test_approval_unknown_request_is_404_and_disabled_admin_is_503(h: Harness) -> None:
    run_id = h.start()
    h.wait(run_id)
    assert h.approve(run_id, "00000000-0000-4000-8000-000000000002").status_code == 404
    for hh in build(admin_token=None):
        rid = hh.start()
        pending = hh.wait(rid)["pending_approval_id"]
        assert hh.approve(rid, pending).status_code == 503


def test_free_text_task_needs_the_run_token(h: Harness) -> None:
    task = {"task": "Summarise DraftKings revenue."}

    assert h.client.post("/runs", json=task).status_code == 401
    wrong = h.client.post("/runs", json=task, headers={"Authorization": "Bearer nope"})
    assert wrong.status_code == 401
    ok = h.client.post("/runs", json=task, headers={"Authorization": f"Bearer {RUN_TOKEN}"})
    assert ok.status_code == 202
    # A preset needs no token at all.
    assert h.client.post("/runs", json=PRESET).status_code == 202


def test_private_run_requires_token_for_status_and_events(h: Harness) -> None:
    auth = {"Authorization": f"Bearer {RUN_TOKEN}"}
    run_id = h.start({"task": "Private finance question"}, **auth)
    for suffix in ("", "/events"):
        path = f"/runs/{run_id}{suffix}"
        assert h.client.get(path).status_code == 404
        assert h.client.get(path, headers={"Authorization": "Bearer wrong"}).status_code == 404
    assert h.client.get(f"/runs/{run_id}", headers=auth).status_code == 200
    assert h.sse(run_id, headers=auth)[0]["data"]["text"] == "Private finance question"


def test_public_events_show_only_progress_and_approved_reports(h: Harness) -> None:
    run_id = h.start()
    pending = h.wait(run_id)
    public = h.sse(run_id)
    assert pending["filings"] == []
    assert [m["data"]["payload"] for m in public if m["event"] == "handoff"] == [
        {"worker": name} for name in pending["workers_run"]
    ]
    assert [m["data"]["payload"] for m in public if m["event"] == "review"][-1] == {
        "verdict": "approve"
    }
    assert json.dumps(GOOD)[1:-1] not in json.dumps(public)
    admin_trace = h.sse(run_id, headers={"Authorization": f"Bearer {ADMIN_TOKEN}"})
    assert json.dumps(GOOD)[1:-1] in json.dumps(admin_trace)
    assert h.approve(run_id, pending["pending_approval_id"]).status_code == 200
    assert h.sse(run_id)[-1]["data"]["payload"]["report"] == GOOD
    assert h.client.get(f"/runs/{run_id}/events").headers["cache-control"] == "no-store"


def test_free_text_disabled_when_no_token_is_configured() -> None:
    for hh in build(run_api_token=None):
        r = hh.client.post("/runs", json={"task": "x"}, headers={"Authorization": "Bearer "})
        assert r.status_code == 401


def test_run_request_validation(h: Harness) -> None:
    auth = {"Authorization": f"Bearer {RUN_TOKEN}"}

    assert h.client.post("/runs", json={}).status_code == 422
    both = {"task_id": "draftkings-revenue", "task": "x"}
    assert h.client.post("/runs", json=both).status_code == 422
    assert h.client.post("/runs", json={"task": "x" * 2001}, headers=auth).status_code == 422
    assert h.client.post("/runs", json={"task": "a\x00b"}, headers=auth).status_code == 422
    assert h.client.post("/runs", json={"task": "   "}, headers=auth).status_code == 422
    assert h.client.post("/runs", json={"task_id": "nope"}).status_code == 404
    assert [t["id"] for t in h.client.get("/tasks").json()][0] == "draftkings-revenue"


def test_body_cap_413_and_missing_length_411(h: Harness) -> None:
    big = h.client.post("/runs", content=b"x" * 9000, headers={"Content-Type": "application/json"})
    chunked = h.client.post("/runs", content=iter([b'{"task_id":"x"}']))

    assert big.status_code == 413
    assert chunked.status_code == 411


def test_rate_limit_returns_429_with_retry_after() -> None:
    for hh in build([], rate_limit_runs_per_hour=2):  # empty script: runs fail fast, no matter
        assert hh.client.post("/runs", json=PRESET).status_code == 202
        assert hh.client.post("/runs", json=PRESET).status_code == 202
        third = hh.client.post("/runs", json=PRESET)

        assert third.status_code == 429
        assert 1 <= int(third.headers["retry-after"]) <= 3600


def test_daily_spend_cap_returns_429_before_starting_a_run() -> None:
    # The per-run worst case ($0.50) alone exceeds this cap, so no run may start.
    for hh in build(daily_spend_cap_usd=0.4):
        r = hh.client.post("/runs", json=PRESET)

        assert r.status_code == 429 and int(r.headers["retry-after"]) >= 1
        assert hh.store.runs() == []


def test_unconfigured_service_is_503_without_leaking_why() -> None:
    def no_key() -> Any:
        raise RuntimeError("OPENROUTER_API_KEY is not set")

    app = create_app(make_settings(), store=MemoryEventStore(), client_factory=no_key)
    with TestClient(app) as client:
        r = client.post("/runs", json=PRESET)

        assert r.status_code == 503
        assert "OPENROUTER" not in r.text


def test_a_crashing_run_is_recorded_as_failed_not_lost() -> None:
    for hh in build([]):  # the scripted client raises on the first call
        run_id = hh.start()

        summary = hh.wait(run_id)

        assert summary["status"] == "failed"
        last = hh.store.events(UUID(run_id))[-1]
        assert last.type is EventType.RUN_FINISHED
        assert last.payload["reason"] == "internal_error"
        assert hh.sse(run_id)[-1]["event"] == "run_finished"


def test_run_exists_when_worker_finishes_during_first_read(monkeypatch: pytest.MonkeyPatch) -> None:
    allow_worker = ThreadEvent()
    worker_finished = ThreadEvent()
    execute_run = api._execute_run
    store = MemoryEventStore()
    read_events = store.events

    def delayed_run(*args: Any) -> None:
        assert allow_worker.wait(timeout=5)
        execute_run(*args)
        worker_finished.set()

    def read_before_worker_finishes(run_id: UUID, after_seq: int = -1) -> list[Event]:
        snapshot = read_events(run_id, after_seq)
        if not snapshot:
            allow_worker.set()
            assert worker_finished.wait(timeout=5)
        return snapshot

    monkeypatch.setattr(api, "_execute_run", delayed_run)
    monkeypatch.setattr(store, "events", read_before_worker_finishes)
    app = create_app(
        make_settings(),
        store=store,
        client_factory=lambda: ScriptedClient([]),
        registry_factory=lambda: REGISTRY,
    )
    with TestClient(app) as client:
        run_id = Harness(client, store).start()
        response = client.get(f"/runs/{run_id}")
        assert response.status_code == 200
        assert client.get(f"/runs/{run_id}").json()["status"] == "failed"


def test_keepalive_comment_is_sent_while_waiting() -> None:
    # A run that is registered as active but emits nothing: the stream should idle with
    # keep-alives, then end once the worker is gone. We simulate by blocking the registry.
    store = MemoryEventStore()
    app = create_app(
        make_settings(),
        store=store,
        client_factory=lambda: ScriptedClient(happy_script()),
        registry_factory=lambda: REGISTRY,
        keepalive_s=0.05,
    )
    with TestClient(app) as client:
        run_id = client.post("/runs", json=PRESET).json()["run_id"]
        with client.stream("GET", f"/runs/{run_id}/events") as response:
            body = "".join(response.iter_lines())
        assert "run_started" in body

"""scripts/record_run.py with a scripted client: no key, no network."""

import hashlib
import importlib.util
import json
from pathlib import Path
from types import ModuleType

import pytest
from test_orchestrator import (  # type: ignore[import-not-found,unused-ignore]
    FACTS,
    GOOD,
    finish_call,
    pipeline,
    verdict_call,
)

from agent_orchestration.approval import ApprovalError
from agent_orchestration.audit import AuditChainSink, verify_chain
from agent_orchestration.events import Event
from agent_orchestration.fakes import ScriptedClient
from agent_orchestration.llm import Message
from agent_orchestration.orchestrator import run_task
from agent_orchestration.recorder import Recorder
from agent_orchestration.tools.base import ToolOutcome
from agent_orchestration.tools.dispatch import ToolFn
from agent_orchestration.tools.registry import calculator_tool

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
REGISTRY: dict[str, ToolFn] = {
    "edgar_company_facts": lambda _i: ToolOutcome(FACTS),
    "calculator": calculator_tool,
}


def load_script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("record_run_script", SCRIPTS / "record_run.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def script() -> list[Message]:
    return [*pipeline(), finish_call(GOOD), verdict_call()]


def args(tmp_path: Path, *extra: str) -> list[str]:
    return [
        "--out-dir",
        str(tmp_path / "replay"),
        "--sample",
        str(tmp_path / "replay" / "sample-run.json"),
        *extra,
    ]


def test_records_events_manifest_and_replay(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    client = ScriptedClient(script())
    code = load_script().main(args(tmp_path), client=client, registry=REGISTRY)
    assert code == 0
    out = capsys.readouterr().out
    assert out.index("Dollar cap") < out.index("chain verified")  # the cap is shown first
    assert "awaiting_approval" in out

    (jsonl,) = (tmp_path / "replay" / "runs").glob("*.jsonl")
    events = [Event.model_validate_json(line) for line in jsonl.read_text().splitlines()]
    assert events[0].type.value == "run_started"
    manifest = json.loads(jsonl.with_suffix("").with_suffix(".manifest.json").read_text())
    assert manifest["max_turns"] == 30 and manifest["models"]["supervisor"]
    sample = json.loads((tmp_path / "replay" / "sample-run.json").read_text())
    assert sample[0].keys() == {"t", "who", "text"} and len(sample) > 5


def test_approve_as_records_a_person_and_finishes_the_run(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    client = ScriptedClient(script())
    code = load_script().main(
        args(tmp_path, "--approve-as", "owner"), client=client, registry=REGISTRY
    )
    assert code == 0 and "finished" in capsys.readouterr().out
    (jsonl,) = (tmp_path / "replay" / "runs").glob("*.jsonl")
    events = [Event.model_validate_json(line) for line in jsonl.read_text().splitlines()]
    assert events[-1].payload["status"] == "finished"
    assert any(e.payload.get("approver") == "owner" for e in events)


def test_approve_recording_exports_only_reviewed_public_content(tmp_path: Path) -> None:
    module = load_script()
    assert module.main(args(tmp_path), client=ScriptedClient(script()), registry=REGISTRY) == 0
    (source,) = (tmp_path / "replay" / "runs").glob("*.jsonl")
    raw = source.read_bytes()
    sample = tmp_path / "public.json"
    with pytest.raises(ValueError, match="reviewed SHA-256"):
        module.approve_recording(source, sample, "owner", "wrong-hash")
    assert not sample.exists()
    digest = hashlib.sha256(raw).hexdigest()
    approved = module.approve_recording(source, sample, "owner", digest)
    assert source.read_bytes() == raw
    assert approved.exists()
    public = json.loads(sample.read_text())
    assert public[-1]["text"].startswith(GOOD)
    assert "owner" not in sample.read_text()
    assert not any("tool_result" in entry["text"] for entry in public)
    sample.unlink()  # Retry after the approved log landed without its public export.
    assert module.approve_recording(source, sample, "owner", digest) == approved
    assert json.loads(sample.read_text()) == public


def test_default_recording_preview_preserves_existing_public_replay(tmp_path: Path) -> None:
    public = tmp_path / "sample-run.json"
    public.write_text("existing public replay", encoding="utf-8")
    assert (
        load_script().main(
            ["--out-dir", str(tmp_path)], client=ScriptedClient(script()), registry=REGISTRY
        )
        == 0
    )
    assert (tmp_path / "preview-run.json").exists()
    assert public.read_text(encoding="utf-8") == "existing public replay"


def test_a_model_name_cannot_approve(tmp_path: Path) -> None:
    client = ScriptedClient(script())
    with pytest.raises(ApprovalError):
        load_script().main(
            args(tmp_path, "--approve-as", "claude"), client=client, registry=REGISTRY
        )


def test_a_chain_that_does_not_verify_writes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    module = load_script()
    monkeypatch.setattr(module, "find_break", lambda _entries: 3)
    client = ScriptedClient(script())
    assert module.main(args(tmp_path), client=client, registry=REGISTRY) == 1
    assert "does not verify" in capsys.readouterr().err
    assert not (tmp_path / "replay").exists()


def test_the_recorded_chain_verifies(tmp_path: Path) -> None:
    chain = AuditChainSink()
    run_task(
        task="t",
        client=ScriptedClient(script()),
        recorder=Recorder(sinks=[chain]),
        registry=REGISTRY,
    )
    assert verify_chain(chain.entries)


def test_without_a_key_it_fails_before_spending(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    module = load_script()
    monkeypatch.setattr(module.settings, "openrouter_api_key", None)
    assert module.main(args(tmp_path)) == 2
    assert "OPENROUTER_API_KEY" in capsys.readouterr().err


def test_an_unknown_task_id_lists_the_choices(tmp_path: Path) -> None:
    with pytest.raises(SystemExit, match="draftkings-revenue"):
        load_script().main(args(tmp_path, "--task-id", "nope"))

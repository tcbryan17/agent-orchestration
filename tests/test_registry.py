"""Tests for the tool functions and registry, using the EDGAR fixture and a mock transport."""

import json
from pathlib import Path
from typing import Any

import httpx2

from agent_orchestration.tools.dispatch import bind
from agent_orchestration.tools.edgar import EdgarClient
from agent_orchestration.tools.registry import default_registry
from agent_orchestration.tools.untrusted import wrap_result

FIXTURE = Path(__file__).parent / "fixtures" / "edgar" / "CIK0001883685.json"


def make_registry(
    tmp_path: Path, status: int = 200, facts: dict[str, Any] | None = None
) -> dict[str, Any]:
    data = facts if facts is not None else json.loads(FIXTURE.read_text())

    def handler(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(status, json=data)

    http = httpx2.Client(transport=httpx2.MockTransport(handler))
    return default_registry(EdgarClient("alias a@example.com", tmp_path, http))


def test_edgar_returns_numbers_with_provenance(tmp_path: Path) -> None:
    out = make_registry(tmp_path)["edgar_company_facts"](
        {"company": "DraftKings", "metric": "revenue"}
    )
    assert not out.is_error
    lines = out.content.splitlines()
    assert lines[0] == "DraftKings revenue (us-gaap:Revenues, USD), annual, from SEC XBRL:"
    assert lines[1] == "FY2023 (period end 2023-12-31): 1,000 USD [10-K, filed 2024-02-20]"
    assert lines[2].startswith("FY2024 (period end 2024-12-31): 1,500 USD")
    assert out.source["accns"] == ["0000000000-24-000001", "0000000000-25-000002"]
    assert out.source["concept"] == "Revenues" and out.source["cik"] == 1883685


def test_edgar_keeps_the_latest_filing_per_period_and_the_last_five_years(
    tmp_path: Path,
) -> None:
    def point(end: str, val: int, filed: str, fy: int) -> dict[str, Any]:
        return {"end": end, "val": val, "accn": f"a-{filed}", "fy": fy, "fp": "FY",
                "form": "10-K", "filed": filed}  # fmt: skip

    points = [point(f"{y}-12-31", y, f"{y + 1}-02-01", y) for y in range(2017, 2025)]
    points.append(point("2024-12-31", 9999, "2025-06-01", 2024))  # restated later
    facts = {"facts": {"us-gaap": {"Revenues": {"units": {"USD": points}}}}}
    out = make_registry(tmp_path, facts=facts)["edgar_company_facts"](
        {"company": "DraftKings", "metric": "revenue"}
    )
    lines = out.content.splitlines()[1:]
    assert [ln.split(" ")[0] for ln in lines] == ["FY2020", "FY2021", "FY2022", "FY2023", "FY2024"]
    assert ": 9,999 USD" in lines[-1]


def test_edgar_missing_metric_is_not_an_error(tmp_path: Path) -> None:
    out = make_registry(tmp_path)["edgar_company_facts"](
        {"company": "DraftKings", "metric": "cash"}
    )
    assert out.content == "not found: DraftKings does not report cash in SEC XBRL"
    assert not out.is_error


def test_edgar_revenue_accepts_the_including_assessed_tax_tag(tmp_path: Path) -> None:
    facts = json.loads(FIXTURE.read_text())
    concepts = facts["facts"]["us-gaap"]
    concept = "RevenueFromContractWithCustomerIncludingAssessedTax"
    concepts[concept] = concepts.pop("Revenues")
    out = make_registry(tmp_path, facts=facts)["edgar_company_facts"](
        {"company": "Flutter", "metric": "revenue"}
    )
    assert not out.is_error
    assert out.source["concept"] == concept
    assert "FY2024 (period end 2024-12-31): 1,500 USD" in out.content


def test_edgar_validates_values_even_if_the_schema_should_prevent_them(tmp_path: Path) -> None:
    tool = make_registry(tmp_path)["edgar_company_facts"]
    assert tool({"company": "Enron", "metric": "revenue"}).is_error
    assert tool({"company": "DraftKings", "metric": "vibes"}).is_error
    assert tool({}).is_error


def test_edgar_http_error_names_the_status_without_a_traceback(tmp_path: Path) -> None:
    out = make_registry(tmp_path, status=503)["edgar_company_facts"](
        {"company": "DraftKings", "metric": "revenue"}
    )
    assert out.is_error and "503" in out.content and "Traceback" not in out.content


def test_calculator_normalises_the_result(tmp_path: Path) -> None:
    calc = make_registry(tmp_path)["calculator"]
    assert calc({"expression": "(1500 - 1000) / 1000"}).content == "(1500 - 1000) / 1000 = 0.5"
    assert calc({"expression": "1000 * 100"}).content.endswith("= 100,000")  # no 1E+5
    assert calc({"expression": "1 / 0"}).is_error
    assert calc({"expression": "__import__('os')"}).is_error


def test_calculator_keeps_long_operands_in_audit_and_returns_only_result(tmp_path: Path) -> None:
    calc = make_registry(tmp_path)["calculator"]
    expression = "(4767699000 - 3665393000) / 3665393000 * 100"
    outcome = calc({"expression": expression})

    assert outcome.content == f"{expression} = 30.07333729289055771100124871"
    wrapped = wrap_result(outcome, tool_name="calculator")
    assert 'status="ok"' in wrapped
    assert "Result: 30.07333729289055771100124871" in wrapped
    assert "4767699000" not in wrapped
    assert "3665393000" not in wrapped


def test_build_table_tool(tmp_path: Path) -> None:
    table = make_registry(tmp_path)["build_table"]
    ok = table({"columns": ["a", "b"], "rows": [["1", "2"]]})
    assert ok.content.startswith("| a | b |") and not ok.is_error
    assert table({"columns": ["a"], "rows": [["1", "2"]]}).is_error


def test_end_to_end_dispatch_respects_the_allowlist(tmp_path: Path) -> None:
    registry = make_registry(tmp_path)
    researcher = bind(registry, frozenset({"edgar_company_facts"}))
    assert not researcher(
        "edgar_company_facts", {"company": "DraftKings", "metric": "revenue"}
    ).is_error
    assert researcher("calculator", {"expression": "1+1"}).is_error

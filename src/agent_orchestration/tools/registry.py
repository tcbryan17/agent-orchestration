"""The tool functions the agents can call, and the registry that maps names to them.

Tools return numbers and short labels only, never filing prose (C4, option B): that keeps
hostile text and personal data out of the model's context.
"""

from decimal import Decimal
from typing import Any

import httpx2

from agent_orchestration.tools.base import ToolOutcome
from agent_orchestration.tools.calculator import calculate
from agent_orchestration.tools.dispatch import ToolFn
from agent_orchestration.tools.edgar import COMPANIES, EdgarClient, annual_values
from agent_orchestration.tools.table import build_table

# Friendly metric -> XBRL candidates in order of preference, covering US GAAP and IFRS.
# Companies tag the same idea differently (and change tags between years), so the tool tries
# each candidate and uses the first one with data.
METRIC_CONCEPTS: dict[str, list[tuple[str, str]]] = {
    "revenue": [
        ("us-gaap", "Revenues"),
        ("us-gaap", "RevenueFromContractWithCustomerExcludingAssessedTax"),
        ("us-gaap", "RevenueFromContractWithCustomerIncludingAssessedTax"),
        ("ifrs-full", "Revenue"),
    ],
    "net_income": [("us-gaap", "NetIncomeLoss"), ("ifrs-full", "ProfitLoss")],
    "operating_income": [
        ("us-gaap", "OperatingIncomeLoss"),
        ("ifrs-full", "ProfitLossFromOperatingActivities"),
    ],
    "total_assets": [("us-gaap", "Assets"), ("ifrs-full", "Assets")],
    "cash": [
        ("us-gaap", "CashAndCashEquivalentsAtCarryingValue"),
        ("ifrs-full", "CashAndCashEquivalents"),
    ],
}
UNITS = ("USD", "GBP", "EUR")
YEARS_KEPT = 5


def edgar_tool(client: EdgarClient) -> ToolFn:
    """Build the `edgar_company_facts` tool function around an EDGAR client."""

    def run(tool_input: dict[str, Any]) -> ToolOutcome:
        company, metric = tool_input.get("company"), tool_input.get("metric")
        if not isinstance(company, str) or company not in COMPANIES:
            return ToolOutcome(f"unknown company {company!r}; use {sorted(COMPANIES)}", True)
        if not isinstance(metric, str) or metric not in METRIC_CONCEPTS:
            return ToolOutcome(
                f"unknown metric {metric!r}; use one of {sorted(METRIC_CONCEPTS)}", True
            )
        cik = COMPANIES[company]
        try:
            facts = client.company_facts(cik)
        except httpx2.HTTPStatusError as exc:
            return ToolOutcome(
                f"SEC request failed with HTTP status {exc.response.status_code}", is_error=True
            )
        except httpx2.HTTPError as exc:
            return ToolOutcome(f"SEC request failed: {type(exc).__name__}", is_error=True)

        for taxonomy, concept in METRIC_CONCEPTS[metric]:
            for unit in UNITS:
                points = annual_values(facts, taxonomy, concept, unit)
                if points:
                    return _found(company, metric, cik, taxonomy, concept, unit, points)
        return ToolOutcome(f"not found: {company} does not report {metric} in SEC XBRL")

    return run


def _found(
    company: str,
    metric: str,
    cik: int,
    taxonomy: str,
    concept: str,
    unit: str,
    points: list[dict[str, Any]],
) -> ToolOutcome:
    # A 10-K repeats prior years, so one period end appears in several filings. Keep the
    # latest filing's value for each period end (restatements win), then the last five years.
    latest: dict[str, dict[str, Any]] = {}
    for p in sorted(points, key=lambda p: p["filed"]):
        latest[p["end"]] = p
    kept = sorted(latest.values(), key=lambda p: p["end"])[-YEARS_KEPT:]
    lines = [f"{company} {metric} ({taxonomy}:{concept}, {unit}), annual, from SEC XBRL:"]
    for p in kept:
        # The label is the year the period ends in, not the filing's `fy` field, which is the
        # fiscal year of the filing that reported it and so is wrong for prior-year figures.
        lines.append(
            f"FY{p['end'][:4]} (period end {p['end']}): {Decimal(str(p['value'])):,f} {unit} "
            f"[{p['form']}, filed {p['filed']}]"
        )
    return ToolOutcome(
        "\n".join(lines),
        source={
            "url": f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json",
            "cik": cik,
            "taxonomy": taxonomy,
            "concept": concept,
            "unit": unit,
            "accns": [p["accn"] for p in kept],
            "filings": [
                {"period_end": p["end"], "filed": p["filed"], "form": p["form"], "accn": p["accn"]}
                for p in kept
            ],
        },
    )


def calculator_tool(tool_input: dict[str, Any]) -> ToolOutcome:
    """The `calculator` tool: exact decimal arithmetic."""
    expression = tool_input.get("expression")
    if not isinstance(expression, str):
        return ToolOutcome("expression must be a string", is_error=True)
    try:
        result = calculate(expression)
    except ValueError as exc:
        return ToolOutcome(str(exc), is_error=True)
    value = f"{result.normalize():,f}"
    return ToolOutcome(f"{expression} = {value}", model_content=f"Result: {value}")


def build_table_tool(tool_input: dict[str, Any]) -> ToolOutcome:
    """The `build_table` tool: a validated markdown table."""
    columns, rows = tool_input.get("columns"), tool_input.get("rows")
    if not isinstance(columns, list) or not isinstance(rows, list):
        return ToolOutcome("columns and rows must be lists", is_error=True)
    try:
        return ToolOutcome(build_table(columns, rows))
    except (ValueError, TypeError) as exc:
        return ToolOutcome(str(exc), is_error=True)


def default_registry(edgar_client: EdgarClient) -> dict[str, ToolFn]:
    """The explicit name -> function registry (a plain dict, see dispatch.py)."""
    return {
        "edgar_company_facts": edgar_tool(edgar_client),
        "calculator": calculator_tool,
        "build_table": build_table_tool,
    }

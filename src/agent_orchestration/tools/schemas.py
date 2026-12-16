"""Tool schemas: what the model is told about each tool (C3).

The schema and description are a prompt: the model reads them to decide when and how to call
the tool, so how tight they are shapes both errors and flexibility.
"""

from agent_orchestration.llm import ToolParam
from agent_orchestration.tools.edgar import COMPANIES

METRICS = ("revenue", "net_income", "operating_income", "total_assets", "cash")


def edgar_schema() -> ToolParam:
    """The schema the model sees for the EDGAR facts tool (C3): enums plus `strict`.

    Chosen: option A (enums for company and metric) with option C (`strict: true`, so the API
    guarantees the input matches the schema) and a description that says what comes back,
    the units, and when NOT to use the tool (option D). A small model invents CIKs and XBRL
    concept names; with enums an invalid call is impossible, and the friendly-metric to XBRL
    concept mapping lives in code we test (tools/registry.py), not in the model's head.
    The tool still validates the values itself (C2), as defence in depth.

    Trades away: the enum must be updated whenever a company or metric is added. Rejected:
    free strings (invented CIKs and concept names) and a loose schema validated only in
    dispatch (more failed calls, each one a wasted turn and dollars).

    Guide: docs/concepts/c03-tool-schema.md
    Governance: NIST AI RMF MANAGE; OWASP LLM excessive agency (narrow tools, narrow inputs).
    """
    return {
        "name": "edgar_company_facts",
        "description": (
            "Look up one annual financial figure for one company from SEC XBRL filings "
            "(10-K and 20-F). Returns the last five annual values, one line each, with fiscal "
            "year, period end, unit, form and accession number. Units are as filed: USD for "
            "US filers, GBP for Manchester United. Returns a 'not found' message if the "
            "company does not report that metric. Not for Premier League club accounts "
            "other than Manchester United, not for quarterly data, and not for anything that "
            "is not a number in an SEC filing."
        ),
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {
                "company": {
                    "type": "string",
                    "enum": sorted(COMPANIES),
                    "description": "The company to look up.",
                },
                "metric": {
                    "type": "string",
                    "enum": list(METRICS),
                    "description": "Which annual figure to return.",
                },
            },
            "required": ["company", "metric"],
            "additionalProperties": False,
        },
    }


def calculator_schema() -> ToolParam:
    """Schema for the calculator tool: one expression string, strict like the EDGAR tool."""
    return {
        "name": "calculator",
        "description": (
            "Evaluate plain arithmetic exactly (decimal, not floating point). Allowed: "
            "numbers, + - * /, unary minus and parentheses, for example "
            "'(4767698000 - 3665240000) / 3665240000'. Use it for every sum, difference, "
            "ratio or percentage change instead of working it out yourself."
        ),
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {
                "expression": {"type": "string", "description": "The arithmetic expression."}
            },
            "required": ["expression"],
            "additionalProperties": False,
        },
    }


def build_table_schema() -> ToolParam:
    """Schema for the table builder: columns plus rows of strings, strict."""
    return {
        "name": "build_table",
        "description": (
            "Build a markdown table. Every row must have exactly one cell per column. Use it "
            "to present comparisons so no cell is dropped or misaligned."
        ),
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {
                "columns": {"type": "array", "items": {"type": "string"}},
                "rows": {
                    "type": "array",
                    "items": {"type": "array", "items": {"type": "string"}},
                },
            },
            "required": ["columns", "rows"],
            "additionalProperties": False,
        },
    }


_SCHEMAS = {
    "edgar_company_facts": edgar_schema,
    "calculator": calculator_schema,
    "build_table": build_table_schema,
}


def tools_for(names: frozenset[str]) -> list[ToolParam]:
    """The schemas for an agent's allowed tool names, sorted by name for a stable request.

    A stable order keeps the request identical between runs (cache-friendly and diffable).
    Raises KeyError for a name with no schema, so a typo in an agent spec fails at start-up.
    """
    return [_SCHEMAS[name]() for name in sorted(names)]

"""Acceptance tests for C3, tools.schemas.edgar_schema."""

from typing import Any, cast

from agent_orchestration.tools.schemas import edgar_schema


def test_schema_is_well_formed() -> None:
    schema = edgar_schema()
    assert schema["name"]
    assert schema["input_schema"]["type"] == "object"
    assert str(schema.get("description", "")).strip()


def test_schema_requires_the_company() -> None:
    input_schema = cast(dict[str, Any], edgar_schema()["input_schema"])
    required = input_schema.get("required", [])
    assert any("company" in str(r).lower() or "cik" in str(r).lower() for r in required)


def test_schema_is_strict_with_enums_and_no_extra_properties() -> None:
    from agent_orchestration.tools.edgar import COMPANIES

    schema = edgar_schema()
    input_schema = cast(dict[str, Any], schema["input_schema"])
    assert schema["name"] == "edgar_company_facts" and schema.get("strict") is True
    assert input_schema["additionalProperties"] is False
    assert input_schema["required"] == ["company", "metric"]
    assert set(input_schema["properties"]["company"]["enum"]) == set(COMPANIES)
    assert "revenue" in input_schema["properties"]["metric"]["enum"]
    assert "not for" in str(schema["description"]).lower()


def test_other_schemas_and_tools_for() -> None:
    from agent_orchestration.tools.schemas import tools_for

    names = [t["name"] for t in tools_for(frozenset({"calculator", "build_table"}))]
    assert names == ["build_table", "calculator"]  # sorted, stable
    assert tools_for(frozenset()) == []
    for tool in tools_for(frozenset({"edgar_company_facts", "calculator", "build_table"})):
        assert tool.get("strict") is True
        assert cast(dict[str, Any], tool["input_schema"])["additionalProperties"] is False

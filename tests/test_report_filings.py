from collections.abc import Callable

from agent_orchestration.events import Event, EventType
from agent_orchestration.provenance import report_filings


def test_only_matching_sec_metadata_is_released(make_event: Callable[..., Event]) -> None:
    call = make_event(type=EventType.TOOL_CALL, payload={"tool": "edgar_company_facts"})
    filing = {"form": "10-K", "filed": "2026-02-13", "accn": "0001883685-26-000013"}
    result = make_event(
        1,
        type=EventType.TOOL_RESULT,
        parent_id=call.event_id,
        payload={
            "source": {
                "url": "private",
                "cik": 1883685,
                "filings": [
                    filing,
                    filing,
                    {**filing, "accn": "../secret"},
                    {**filing, "filed": "2025-02-13", "accn": "0001883685-25-000013"},
                ],
            }
        },
    )
    assert report_filings([call, result], "10-K filed 2026-02-13") == [{"cik": "1883685", **filing}]
    assert report_filings([call, result], "No filing cited") == []
    assert report_filings([result], "10-K filed 2026-02-13") == []

"""Slots carry a system-computed weekday.

The live browser booking call read the Monday 2026-12-07 slot back as "Sunday".
The model should never have to derive a weekday from an ISO date; the MCP tool
labels it deterministically and the prompt tells the model to use that label.
"""

from __future__ import annotations

import pytest

from agent.tools import mcp_server


@pytest.mark.asyncio
async def test_availability_slots_are_labelled_with_the_weekday(monkeypatch) -> None:
    async def fake_call(method, path, **kwargs):
        assert method == "GET"
        assert path == "/availability"
        return {
            "ok": True,
            "status": 200,
            "data": {
                "service_id": "2",
                "slots": [
                    {
                        "slot_id": "2026-12-07T09:00:00+05:30",
                        "starts_at": "2026-12-07T09:00:00+05:30",
                        "duration_min": 45,
                    },
                    {
                        "slot_id": "2026-12-08T10:00:00+05:30",
                        "starts_at": "2026-12-08T10:00:00+05:30",
                        "duration_min": 45,
                    },
                ],
            },
        }

    monkeypatch.setattr(mcp_server, "_call", fake_call)
    result = await mcp_server.get_availability("2")

    assert [slot["weekday"] for slot in result["data"]["slots"]] == [
        "Monday",
        "Tuesday",
    ]


@pytest.mark.asyncio
async def test_availability_errors_are_returned_unchanged(monkeypatch) -> None:
    async def fake_call(method, path, **kwargs):
        return {"ok": False, "status": 503, "error": "unavailable"}

    monkeypatch.setattr(mcp_server, "_call", fake_call)
    assert await mcp_server.get_availability("2") == {
        "ok": False,
        "status": 503,
        "error": "unavailable",
    }

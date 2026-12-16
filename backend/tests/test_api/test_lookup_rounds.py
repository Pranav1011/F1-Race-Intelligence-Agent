"""Exercise the real tool scheduler and both chat transports without external services."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

from agent.nodes.execute import execute_tools
from agent.state import create_initial_state, reset_turn_state
from api.routers import chat


def tool(name, value):
    async def run(**kwargs):
        if isinstance(value, Exception):
            raise value
        return value

    return SimpleNamespace(name=name, coroutine=run)


async def test_parallel_and_sequential_calls_remain_distinct():
    state = create_initial_state("demo")
    names = ["get_lap_times", "get_driver_info", "search_race_reports", "invented"]
    state["data_plan"] = {
        "tool_calls": [
            {"tool_name": name, "id": str(i), "parameters": {"driver": "PRIVATE"}}
            for i, name in enumerate(names)
        ],
        "parallel_groups": [["0", "1"]],
    }
    result = await execute_tools(
        state,
        [tool(names[0], [{"time": "PRIVATE"}])],
        [tool(names[1], RuntimeError("PRIVATE"))],
        [tool(names[2], [{"error": "No matching rows", "code": "NO_TELEMETRY_DATA"}])],
    )
    state.update(result)
    report = state["lookup_rounds"]
    assert len(report) == 1 and report[0]["duration_ms"] >= 0
    assert "PRIVATE" not in str(report)
    assert "invented" not in str(report)
    assert [(c["source"], c["outcome"]) for c in report[0]["calls"]] == [
        ("TimescaleDB", "data"),
        ("Neo4j", "failed"),
        ("Qdrant", "empty"),
        ("Unknown", "failed"),
    ]
    state["data_plan"] = {"tool_calls": [{"tool_name": names[0], "id": "0"}]}
    state.update(await execute_tools(state, [tool(names[0], [])], [], []))
    assert len(state["lookup_rounds"]) == 2
    assert state["lookup_rounds"][0] == report[0]
    assert state["lookup_rounds"][1]["calls"][0]["outcome"] == "empty"
    reset_turn_state(state)
    assert state["lookup_rounds"] == []


def test_http_and_websocket_report_same_lookups(client, monkeypatch):
    rounds = [
        {
            "duration_ms": 31,
            "calls": [
                {
                    "source": "TimescaleDB",
                    "tool": "get_lap_times",
                    "duration_ms": 28,
                    "outcome": "data",
                }
            ],
        }
    ]
    agent = AsyncMock()
    agent.chat.return_value = {"message": "Race result", "lookup_rounds": rounds, "confidence": 0.5}
    monkeypatch.setattr(chat, "get_chat_agent", lambda: agent)
    monkeypatch.setattr(chat, "get_query_history_manager", AsyncMock(return_value=AsyncMock()))
    payload = {"content": "Monza 2024 lap times", "session_id": "demo"}
    reply = client.post("/api/v1/chat/", json=payload)
    assert reply.status_code == 200
    assert reply.json()["lookup_rounds"] == rounds
    with client.websocket_connect("/api/v1/chat/ws") as ws:
        ws.send_json({"type": "message", **payload})
        frames = []
        while len(frames) < 20:
            frame = ws.receive_json()
            frames.append(frame)
            if frame["type"] == "done":
                break
        assert frames[-1]["type"] == "done"
        assert [m["lookup_rounds"] for m in frames if m["type"] == "metadata"] == [rounds]


async def test_repeated_parallel_reference_runs_once():
    lookup = AsyncMock(return_value=[{"lap_number": 1}])
    state = create_initial_state("duplicate")
    state["data_plan"] = {
        "tool_calls": [{"id": "laps", "tool_name": "get_lap_times"}],
        "parallel_groups": [["laps", "laps"], ["laps"]],
    }
    tools = [SimpleNamespace(name="get_lap_times", coroutine=lookup)]
    update = await execute_tools(state, tools, [], [])
    lookup.assert_awaited_once()
    assert len(update["lookup_rounds"][0]["calls"]) == 1

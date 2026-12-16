"""Offline paired planner replay. Run python -m eval.replay_routes from backend."""

import asyncio
import json
import os
from statistics import quantiles
from time import perf_counter
from types import SimpleNamespace
from unittest.mock import patch

from agent.nodes.plan import plan_data_retrieval

CASES = [
    (
        "Fastest pit stops at Monaco in 2024?",
        "race_analysis",
        "get_pit_stops",
        {"year": 2024, "event_name": "Monaco"},
    ),
    (
        "Summarize Norris in 2024",
        "driver_stat",
        "get_driver_season_summary",
        {"driver_id": "NOR", "year": 2024},
    ),
    ("2024 driver standings?", "standings", "get_season_standings", {"year": 2024}),
    (
        "Compare Norris and Verstappen in 2024",
        "compare",
        "get_head_to_head",
        {"driver_1": "NOR", "driver_2": "VER", "year": 2024},
    ),
    (
        "Simulate an alternative stop for Norris at Monaco",
        "whatif",
        "simulate_pit_strategy",
        {"session_id": "2024_08_R", "driver_id": "NOR"},
    ),
    ("Which 2024 sessions are available?", None, "get_available_sessions", {"year": 2024}),
]


async def replay(case, mode):
    question, group, target, args = case
    grouped = mode == "consolidated" and group
    call = {
        "id": "lookup",
        "tool_name": group if grouped else target,
        "parameters": {"metric": target, "extra": args} if grouped else args,
    }

    async def scripted(messages):
        assert target in messages[1].content
        return SimpleNamespace(
            content=json.dumps({"tool_calls": [call], "parallel_groups": [["lookup"]]})
        )

    state = {
        "query_understanding": {
            "query_type": "general",
            "scope": "multi_race",
            "sub_queries": [question],
        }
    }
    with patch.dict(os.environ, F1_PLANNER_MODE=mode):
        start = perf_counter()
        result = await plan_data_retrieval(state, SimpleNamespace(ainvoke=scripted))
        elapsed_ms = (perf_counter() - start) * 1000
    if "error" in result:
        raise ValueError(result["error"])
    return result["data_plan"], elapsed_ms


async def main():
    for mode in ("original", "consolidated"):
        timings = []
        for case in CASES:
            for _ in range(20):
                plan, elapsed = await replay(case, mode)
                calls = plan["tool_calls"]
                if len(calls) != 1 or (calls[0]["tool_name"], calls[0]["parameters"]) != case[2:]:
                    raise ValueError(f"Wrong route for {case[0]}")
                timings.append(elapsed)
        print(
            mode,
            len(timings),
            "scripted calls matched, planner p95 ms",
            round(quantiles(timings, n=100, method="inclusive")[94], 3),
        )
    print("No live model or SQL. Answer quality and database failures unmeasured.")


if __name__ == "__main__":
    asyncio.run(main())

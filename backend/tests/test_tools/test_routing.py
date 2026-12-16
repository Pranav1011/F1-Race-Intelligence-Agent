import pytest

from agent.tools.routing import expand_call, grouped_catalogue
from agent.tools.timescale_tools import TIMESCALE_TOOLS
from eval.replay_routes import CASES, replay


@pytest.mark.asyncio
@pytest.mark.parametrize("case", CASES)
async def test_paired_scripted_plans(case):
    original, _ = await replay(case, "original")
    grouped, _ = await replay(case, "consolidated")
    assert original == grouped
    (call,) = grouped["tool_calls"]
    assert (call["tool_name"], call["parameters"]) == case[2:]


def test_catalogue_includes_every_metric():
    assert all(t.name + "(" in grouped_catalogue() for t in TIMESCALE_TOOLS)


@pytest.mark.parametrize(
    "name,params",
    [
        ("race_analysis", {"metric": "get_head_to_head"}),
        ("compare", {"metric": "get_head_to_head", "extra": {"driver_1": "NOR"}}),
        ("standings", {"metric": "get_season_standings", "year": 2024, "extra": {"year": 2023}}),
        ("race_analysis", {"metric": "get_pit_stops", "extra": {"unknown": True}}),
        ("race_analysis", {"metric": "get_pit_stops", "year": "2024"}),
        ("race_analysis", {"metric": "get_pit_stops", "extra": []}),
        ("driver_stat", {"metric": "query_f1_database"}),
        ("get_pit_stops", {"year": 2024}),
        ("invented", {}),
    ],
)
def test_invalid_dispatch_never_reaches_executor(name, params):
    with pytest.raises(ValueError):
        expand_call(name, params)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "name,args,expected",
    [
        ("get_track_specialist", {"event_name": "Silverstone"}, ("%British Grand Prix%", None, 10)),
        (
            "get_constructor_evolution",
            {"team_names": [" Red   Bull Racing "], "year": 2024},
            (2024, ["red bull racing"]),
        ),
        ("get_team_lockouts", {"team": " Red  Bull "}, (None, "Red Bull")),
    ],
)
async def test_filter_parameters_reach_database(monkeypatch, name, args, expected):
    from unittest.mock import MagicMock

    from agent.tools import timescale_tools

    pool = MagicMock()
    conn = pool.acquire.return_value.__aenter__.return_value
    from unittest.mock import AsyncMock

    conn.fetch = AsyncMock(return_value=[])
    monkeypatch.setattr(timescale_tools, "_pool", pool)
    await getattr(timescale_tools, name).ainvoke(args)
    assert conn.fetch.await_args.args[1:] == expected

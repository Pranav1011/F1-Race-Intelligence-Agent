"""PLAN node - Create data retrieval execution plan."""

import json
import logging
import os
from typing import Any

from langchain_core.messages import HumanMessage, SystemMessage

from agent.llm import LLMRouter
from agent.prompts.plan import PLAN_PROMPT, PLAN_SYSTEM
from agent.schemas.query import DataPlan, QueryUnderstanding, ToolCall
from agent.tools.routing import expand_call, grouped_catalogue, original_catalogue

logger = logging.getLogger(__name__)


async def plan_data_retrieval(state: dict, llm_router: LLMRouter) -> dict[str, Any]:
    """
    PLAN node: Create an execution plan for data retrieval.

    The LLM decides which tools to call based on the query understanding,
    organizing them into parallel groups for efficient execution.

    Args:
        state: Current agent state with query_understanding
        llm_router: LLM router for inference

    Returns:
        Updated state with data_plan
    """
    understanding = QueryUnderstanding(**state.get("query_understanding", {}))

    # Include feedback from EVALUATE if we're looping
    previous_feedback = ""
    if state.get("evaluation_feedback"):
        previous_feedback = f"\n\nPREVIOUS ATTEMPT FEEDBACK:\n{state['evaluation_feedback']}\n\nPlease adjust the plan to fetch the missing data."

    grouped = os.getenv("F1_PLANNER_MODE", "original") == "consolidated"
    system = PLAN_SYSTEM
    if grouped:
        # Legacy examples specify direct calls, which conflict with dispatcher names.
        system = PLAN_SYSTEM.split("## CRITICAL ROUTING RULES")[0] + (
            "Use only the supplied catalogue. Metrics are never top-level tools. "
            "Return raw JSON and keep dependent calls in separate groups."
        )
    prompt = PLAN_PROMPT.format(
        understanding=json.dumps(understanding.model_dump(), indent=2),
        available_tools=grouped_catalogue() if grouped else original_catalogue(),
        previous_feedback=previous_feedback,
    )

    try:
        # Use router's ainvoke for automatic fallback on rate limits
        response = await llm_router.ainvoke(
            [
                SystemMessage(content=system),
                HumanMessage(content=prompt),
            ]
        )

        # Parse JSON response
        content = response.content
        if "```json" in content:
            content = content.split("```json")[1].split("```")[0]
        elif "```" in content:
            content = content.split("```")[1].split("```")[0]

        parsed = json.loads(content.strip())

        # Build ToolCall objects
        tool_calls = []
        for tc in parsed.get("tool_calls", []):
            tool_name = tc.get("tool_name") or tc.get("name") or ""
            if not tool_name:
                logger.warning(f"Skipping tool call with missing name: {tc}")
                continue
            parameters = tc.get("parameters", {})
            if grouped:
                tool_name, parameters = expand_call(tool_name, parameters)
            tool_calls.append(
                ToolCall(
                    id=tc.get("id", f"tool_{len(tool_calls)}"),
                    tool_name=tool_name,
                    parameters=parameters,
                    depends_on=tc.get("depends_on", []),
                    purpose=tc.get("purpose", ""),
                )
            )

        plan = DataPlan(
            tool_calls=tool_calls,
            parallel_groups=parsed.get("parallel_groups", []),
            expected_data_points=parsed.get("expected_data_points", 0),
            reasoning=parsed.get("reasoning", ""),
        )

        logger.info(
            f"Plan created: {len(plan.tool_calls)} tools, "
            f"{len(plan.parallel_groups)} parallel groups"
        )

        return {"data_plan": plan.model_dump()}

    except json.JSONDecodeError as e:
        logger.warning(f"Failed to parse plan response: {e}")
        # Fallback to basic plan based on understanding
        return {"data_plan": _create_fallback_plan(understanding).model_dump()}
    except Exception as e:
        logger.error(f"Error in plan_data_retrieval: {e}")
        return {
            "data_plan": _create_fallback_plan(understanding).model_dump(),
            "error": str(e),
        }


def _create_fallback_plan(understanding: QueryUnderstanding) -> DataPlan:
    """Create a basic fallback plan when LLM planning fails."""
    tool_calls = []

    # Build the search query from extracted entities
    query_parts = []
    if understanding.races:
        query_parts.extend(understanding.races)
    if understanding.seasons:
        query_parts.append(str(understanding.seasons[0]))
    if understanding.drivers:
        query_parts.extend(understanding.drivers[:2])

    search_query = " ".join(query_parts) if query_parts else "race results"

    # Always search race reports for context
    tool_calls.append(
        ToolCall(
            id="race_reports",
            tool_name="search_race_reports",
            parameters={
                "query": search_query,
                "season": understanding.seasons[0] if understanding.seasons else None,
                "limit": 5,
            },
            purpose="Search race reports for context",
        )
    )

    # Also try to get session results if we have a year
    if understanding.seasons:
        year = understanding.seasons[0]
        tool_calls.append(
            ToolCall(
                id="results",
                tool_name="get_session_results",
                parameters={"year": year},
                purpose="Get race results",
            )
        )

    # Get lap times for mentioned drivers
    for driver in understanding.drivers[:2]:  # Limit to 2 drivers
        tool_calls.append(
            ToolCall(
                id=f"laps_{driver}",
                tool_name="get_lap_times",
                parameters={
                    "driver_id": driver,
                    "year": understanding.seasons[0] if understanding.seasons else 2024,
                },
                purpose=f"Get lap times for {driver}",
            )
        )

    # Build parallel groups - race_reports and results can run in parallel
    parallel_groups = [["race_reports"]]
    if "results" in [tc.id for tc in tool_calls]:
        parallel_groups[0].append("results")

    lap_ids = [tc.id for tc in tool_calls if tc.id.startswith("laps_")]
    if lap_ids:
        parallel_groups.append(lap_ids)

    return DataPlan(
        tool_calls=tool_calls,
        parallel_groups=parallel_groups,
        expected_data_points=100,
        reasoning="Fallback plan: search race reports and fetch results for mentioned drivers",
    )

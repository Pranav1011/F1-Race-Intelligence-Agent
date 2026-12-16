"""Translate grouped plans into the existing executor's named calls."""

from functools import lru_cache

from agent.tools import ALL_TOOLS, NEO4J_TOOLS, VECTOR_TOOLS
from agent.tools.consolidated_tools import _GROUP_MEMBERS, CONSOLIDATED_TIMESCALE_TOOLS

_ORIGINAL = {tool.name: tool for tool in ALL_TOOLS}
_EXPOSED = {tool.name: tool for tool in CONSOLIDATED_TIMESCALE_TOOLS + NEO4J_TOOLS + VECTOR_TOOLS}


@lru_cache(maxsize=1)
def grouped_catalogue() -> str:
    """Derive allowed arguments from the same tools that validate the plan."""
    lines = [
        "Call only the named tools below. An asterisk marks a required parameter.",
        "For grouped tools choose one metric and put its arguments inside extra.",
        'Example parameters: {"metric":"get_pit_stops","extra":{"year":2024}}',
        "Use three-letter driver codes and event names such as Monaco.",
    ]
    for name in _EXPOSED:
        members = _GROUP_MEMBERS.get(name)
        if members:
            lines.append(f"{name}(metric, extra) — available metrics")
        for target in members or (name,):
            fields = _ORIGINAL[target].get_input_schema().model_fields
            args = [key + ("*" if field.is_required() else "") for key, field in fields.items()]
            lines.append(("  - " if members else "") + target + "(" + ", ".join(args) + ")")
    return "\n".join(lines)


def _validated(tool, params: dict) -> dict:
    schema = tool.get_input_schema()
    if not isinstance(params, dict) or params.keys() - schema.model_fields.keys():
        raise ValueError(f"Unexpected parameters for {tool.name}")
    return schema.model_validate(params, strict=True).model_dump(exclude_unset=True)


def expand_call(name: str, params: dict) -> tuple[str, dict]:
    """Validate both layers. Reject misrouted calls before invoking any tool."""
    if name not in _EXPOSED:
        raise ValueError(f"Unknown grouped planner tool: {name}")
    payload = _validated(_EXPOSED[name], params)
    if name not in _GROUP_MEMBERS:
        return name, payload
    metric = payload.pop("metric")
    extra = payload.pop("extra", None) or {}
    if payload.keys() & extra.keys():
        raise ValueError(f"Duplicate parameters for {metric}")
    return metric, _validated(_ORIGINAL[metric], {**payload, **extra})


@lru_cache(maxsize=1)
def original_catalogue() -> str:
    """Preserve the hand-written examples and fill gaps in the direct tool list."""
    from agent.prompts.plan import TOOL_DESCRIPTIONS

    missing = [
        name + "(" + ", ".join(tool.get_input_schema().model_fields) + ")"
        for name, tool in _ORIGINAL.items()
        if name + "(" not in TOOL_DESCRIPTIONS
    ]
    return TOOL_DESCRIPTIONS + "\nAdditional direct tools\n" + "\n".join(missing)

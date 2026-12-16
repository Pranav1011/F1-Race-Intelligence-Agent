"""
F1 Race Intelligence Agent

Enhanced LangGraph-based conversational agent for F1 race analysis.

Architecture:
UNDERSTAND → PLAN → EXECUTE → PROCESS → EVALUATE → GENERATE
                                          ↓
                                    [CRAG loop if insufficient]
"""

from agent.graph import F1Agent, create_agent_graph, get_agent
from agent.llm import LLMConfig, LLMProvider, LLMRouter
from agent.schemas.analysis import (
    ChartType,
    DriverComparison,
    EvaluationResult,
    LapAnalysis,
    ProcessedAnalysis,
    StintSummary,
)

# Import Pydantic schemas for external use
from agent.schemas.query import (
    AnalysisScope,
    AnalysisType,
    DataPlan,
    QueryUnderstanding,
    ToolCall,
)
from agent.state import AgentStateDict, EnhancedAgentState, create_initial_state

__all__ = [
    # Agent
    "F1Agent",
    "create_agent_graph",
    "get_agent",
    # State
    "EnhancedAgentState",
    "AgentStateDict",
    "create_initial_state",
    # LLM
    "LLMRouter",
    "LLMConfig",
    "LLMProvider",
    # Schemas - Query
    "AnalysisType",
    "AnalysisScope",
    "QueryUnderstanding",
    "DataPlan",
    "ToolCall",
    # Schemas - Analysis
    "ChartType",
    "ProcessedAnalysis",
    "LapAnalysis",
    "StintSummary",
    "DriverComparison",
    "EvaluationResult",
]

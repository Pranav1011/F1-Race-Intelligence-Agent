"""
Agent Graph

Enhanced LangGraph graph definition for the F1 Race Intelligence Agent.

Architecture:
UNDERSTAND → PLAN → EXECUTE → PROCESS → EVALUATE → ENRICH → GENERATE → VALIDATE → END
                                          ↓
                                    [is_sufficient?]
                                    NO → back to PLAN (CRAG pattern)
                                    YES → ENRICH → GENERATE → VALIDATE → END
                                    NO DATA, retries spent → NO_DATA → END

Nodes:
- UNDERSTAND: Parse query, extract entities, generate HyDE
- PLAN: Create tool execution DAG with parallel groups
- EXECUTE: Run tools concurrently
- PROCESS: Aggregate raw data into analysis
- EVALUATE: Check data quality (CRAG loop if insufficient)
- ENRICH: Fetch RAG context (race reports, Reddit, regulations)
- GENERATE: Create response with visualization using enriched context
- VALIDATE: Verify response quality before returning
- NO_DATA: Say which data sources failed instead of answering without data

Memory Integration:
- User context is loaded from Mem0 before UNDERSTAND
- Conversation is stored to Mem0 after GENERATE
- Session context is maintained in Redis

Observability:
- Langfuse tracing for LLM calls and agent flow
- Sentry error capture for exceptions
"""

import asyncio
import logging
from collections import OrderedDict
from functools import partial
from typing import Any

from langchain_core.messages import HumanMessage
from langgraph.graph import END, StateGraph

from agent.llm import (
    DEFAULT_OLLAMA_BASE_URL,
    DEFAULT_OLLAMA_MODEL,
    LLMConfig,
    LLMRouter,
    LLMUnavailableError,
    ModelNotPulledError,
)
from agent.nodes import (
    enrich_context,
    evaluate_data,
    execute_tools,
    generate_response,
    plan_data_retrieval,
    process_data,
    should_continue,
    understand_query,
    validate_response,
)
from agent.nodes.evaluate import is_failed_result
from agent.preflight import DataServicePreflight
from agent.state import EnhancedAgentState, create_initial_state, reset_turn_state
from agent.tools.neo4j_tools import NEO4J_TOOLS
from agent.tools.timescale_tools import TIMESCALE_TOOLS
from agent.tools.vector_tools import VECTOR_TOOLS

logger = logging.getLogger(__name__)

# Upper bound on in-process conversations kept by F1Agent before the least
# recently used one is dropped.
DEFAULT_MAX_SESSIONS = 500

# Data source behind each tool, named in the no-data answer
TOOL_SOURCES: dict[str, str] = {
    **{t.name: "the race database (TimescaleDB)" for t in TIMESCALE_TOOLS},
    **{t.name: "the knowledge graph (Neo4j)" for t in NEO4J_TOOLS},
    **{t.name: "race report search (Qdrant)" for t in VECTOR_TOOLS},
}


def create_enhanced_agent_graph(
    llm_config: LLMConfig | None = None,
) -> StateGraph:
    """
    Create the enhanced F1 Race Intelligence Agent graph.

    Features:
    - CRAG pattern with EVALUATE loop for data quality
    - Parallel tool execution in EXECUTE node
    - Pydantic-validated structured outputs
    - HyDE for vague queries
    - Query decomposition for complex questions

    Args:
        llm_config: LLM configuration (uses env vars if not provided)

    Returns:
        Compiled LangGraph StateGraph
    """
    logger.info("Creating enhanced agent graph")

    # Initialize LLM router
    llm_router = LLMRouter(llm_config)

    # Create the graph with enhanced state
    graph = StateGraph(EnhancedAgentState)

    # Add nodes with their dependencies
    graph.add_node("understand", partial(_understand_node, llm_router=llm_router))
    graph.add_node("plan", partial(_plan_node, llm_router=llm_router))
    graph.add_node("execute", _execute_node)
    graph.add_node("process", process_data)
    graph.add_node("evaluate", evaluate_data)
    graph.add_node("enrich", enrich_context)
    graph.add_node("generate", partial(_generate_node, llm_router=llm_router))
    graph.add_node("validate", partial(_validate_node, llm_router=llm_router))
    graph.add_node("no_data", _no_data_node)

    # Set entry point
    graph.set_entry_point("understand")

    # Add edges for the main flow
    graph.add_edge("understand", "plan")
    graph.add_edge("plan", "execute")
    graph.add_edge("execute", "process")
    graph.add_edge("process", "evaluate")

    # Add conditional edge from evaluate (CRAG pattern)
    # If data is insufficient, loop back to plan
    # If sufficient, continue to enrich (then generate)
    # If no tool returned usable data after the retries, never generate
    graph.add_conditional_edges(
        "evaluate",
        should_continue,
        {
            "plan": "plan",  # Loop back for more data
            "generate": "enrich",  # Continue to enrich with RAG context
            "no_data": "no_data",  # Say what failed instead of answering
        },
    )
    graph.add_edge("no_data", END)

    # Enrich → Generate → Validate → END
    graph.add_edge("enrich", "generate")
    graph.add_edge("generate", "validate")
    graph.add_edge("validate", END)

    logger.info("Enhanced agent graph created with ENRICH and VALIDATE nodes")
    return graph.compile()


async def _understand_node(
    state: EnhancedAgentState,
    llm_router: LLMRouter,
) -> dict[str, Any]:
    """Wrapper for understand_query node."""
    return await understand_query(state, llm_router)


async def _plan_node(
    state: EnhancedAgentState,
    llm_router: LLMRouter,
) -> dict[str, Any]:
    """Wrapper for plan_data_retrieval node."""
    return await plan_data_retrieval(state, llm_router)


async def _execute_node(state: EnhancedAgentState) -> dict[str, Any]:
    """Wrapper for execute_tools node."""
    return await execute_tools(
        state,
        timescale_tools=TIMESCALE_TOOLS,
        neo4j_tools=NEO4J_TOOLS,
        vector_tools=VECTOR_TOOLS,
    )


async def _generate_node(
    state: EnhancedAgentState,
    llm_router: LLMRouter,
) -> dict[str, Any]:
    """Wrapper for generate_response node."""
    return await generate_response(state, llm_router)


async def _validate_node(
    state: EnhancedAgentState,
    llm_router: LLMRouter,
) -> dict[str, Any]:
    """Wrapper for validate_response node."""
    return await validate_response(state, llm_router)


async def _no_data_node(state: EnhancedAgentState) -> dict[str, Any]:
    """Answer honestly when no tool returned usable data: name what failed."""
    return describe_missing_data(state)


def unreachable_data_answer(failed_sources: list[str]) -> str:
    """The no-data reply when data services could not be reached."""
    return (
        "I couldn't reach the race data, so I can't answer with data right now. "
        f"Failed: {', '.join(failed_sources)}. "
        "Check that these services are running, then ask again."
    )


def describe_missing_data(state: dict) -> dict[str, Any]:
    """Build the no-data answer from the last plan's failed tool calls."""
    tool_names = {
        call.get("id"): call.get("tool_name", "")
        for call in state.get("data_plan", {}).get("tool_calls", [])
    }
    failed_sources: list[str] = []
    empty_sources: list[str] = []
    for tool_id, result in state.get("raw_data", {}).items():
        tool_name = tool_names.get(tool_id, tool_id)
        source = TOOL_SOURCES.get(tool_name, f"the {tool_name} tool")
        sources = failed_sources if is_failed_result(result) else empty_sources
        if source not in sources:
            sources.append(source)

    if failed_sources:
        answer = unreachable_data_answer(failed_sources)
    elif empty_sources:
        answer = (
            f"I couldn't find data for that in {' or '.join(empty_sources)}, "
            "so I can't answer it with data. Try naming the season, race and drivers."
        )
    else:
        answer = (
            "I couldn't find any race data for this question, so I can't answer "
            "it with data. Try naming the season, race and drivers."
        )

    # A missing or unreachable LLM is the first thing to fix, so it leads the
    # answer. Without a model the agent cannot plan the lookup, so any data
    # failures after it are reported as secondary.
    upstream_error = state.get("error")
    if ModelNotPulledError.matches(upstream_error):
        answer = f"Agent error: {upstream_error}. {answer}"
    elif LLMUnavailableError.matches(upstream_error):
        answer = (
            "I couldn't reach a language model, so I couldn't plan or answer this. "
            "Start Ollama (`ollama serve`) and check OLLAMA_BASE_URL, or add an API key, "
            "then ask again."
        )
        if failed_sources:
            answer += f" The data lookups also failed: {', '.join(failed_sources)}."

    logger.warning(f"No usable data, not generating an answer: {answer}")
    return {
        "analysis_result": answer,
        "visualization_spec": None,
        "response_type": "TEXT",
        "error": answer,
    }


# Keep old function name for backwards compatibility
create_agent_graph = create_enhanced_agent_graph


class F1Agent:
    """
    High-level interface for the F1 Race Intelligence Agent.

    Enhanced with:
    - CRAG pattern for data quality assurance
    - Parallel tool execution
    - Structured Pydantic outputs
    - Visualization specification generation
    - Memory integration (Mem0 + Redis)
    """

    def __init__(
        self,
        openai_api_key: str | None = None,
        deepseek_api_key: str | None = None,
        groq_api_key: str | None = None,
        google_api_key: str | None = None,
        ollama_base_url: str = DEFAULT_OLLAMA_BASE_URL,
        ollama_model: str = DEFAULT_OLLAMA_MODEL,
        # Memory configuration
        enable_memory: bool = True,
        qdrant_host: str = "qdrant",
        qdrant_port: int = 6333,
        redis_host: str = "redis",
        redis_port: int = 6379,
        memory_llm_provider: str = "ollama",
        max_sessions: int = DEFAULT_MAX_SESSIONS,
        data_preflight: DataServicePreflight | None = None,
    ):
        """
        Initialize the F1 Agent.

        Args:
            openai_api_key: OpenAI API key (primary LLM - GPT-4)
            deepseek_api_key: DeepSeek API key (backup - good reasoning)
            groq_api_key: Groq API key (fast backup)
            google_api_key: Google API key (backup LLM)
            ollama_base_url: Ollama server URL (local fallback)
            ollama_model: Ollama model name; it must already be pulled
            enable_memory: Whether to enable memory system
            qdrant_host: Qdrant host for Mem0
            qdrant_port: Qdrant port
            redis_host: Redis host for session state
            redis_port: Redis port
            memory_llm_provider: LLM provider for Mem0 memory extraction
            max_sessions: Most sessions kept in memory; least recently used are evicted
        """
        if max_sessions < 1:
            raise ValueError(
                f"max_sessions must be at least 1, got {max_sessions}. "
                "Pass a positive cap on in-memory sessions."
            )
        self.config = LLMConfig(
            openai_api_key=openai_api_key,
            deepseek_api_key=deepseek_api_key,
            groq_api_key=groq_api_key,
            google_api_key=google_api_key,
            ollama_base_url=ollama_base_url,
            ollama_model=ollama_model,
        )
        self.graph = create_enhanced_agent_graph(self.config)
        # Checked before each turn: with every data service down, answer at once
        self.data_preflight = data_preflight or DataServicePreflight()
        self.max_sessions = max_sessions
        # Session id -> conversation state, oldest access first (LRU order).
        self._sessions: OrderedDict[str, EnhancedAgentState] = OrderedDict()
        # One lock per session so concurrent turns on a session run one at a time.
        self._session_locks: dict[str, asyncio.Lock] = {}
        # Turns holding or waiting for each session's lock; such sessions are
        # never evicted, including while the lock is handed to a waiting turn.
        self._session_turns: dict[str, int] = {}

        # Memory configuration
        self.enable_memory = enable_memory
        self.qdrant_host = qdrant_host
        self.qdrant_port = qdrant_port
        self.redis_host = redis_host
        self.redis_port = redis_port
        self.memory_llm_provider = memory_llm_provider
        self.ollama_base_url = ollama_base_url

        # Memory instances (initialized lazily)
        self._user_memory = None
        self._session_state = None

        logger.info(f"F1Agent initialized with enhanced architecture (memory={enable_memory})")

    async def _get_user_memory(self):
        """Get or create user memory instance."""
        if self._user_memory is None and self.enable_memory:
            try:
                from memory.user_memory import UserMemory

                self._user_memory = UserMemory(
                    qdrant_host=self.qdrant_host,
                    qdrant_port=self.qdrant_port,
                    llm_provider=self.memory_llm_provider,
                    llm_config={"ollama_base_url": self.ollama_base_url},
                )
                self._user_memory.initialize()
                logger.info("UserMemory initialized")
            except Exception as e:
                logger.warning(f"Failed to initialize UserMemory: {e}")
                self._user_memory = None
        return self._user_memory

    async def _get_session_state(self):
        """Get or create session state instance."""
        if self._session_state is None and self.enable_memory:
            try:
                from memory.session_state import SessionState

                self._session_state = SessionState(
                    redis_host=self.redis_host,
                    redis_port=self.redis_port,
                )
                await self._session_state.initialize()
                logger.info("SessionState initialized")
            except Exception as e:
                logger.warning(f"Failed to initialize SessionState: {e}")
                self._session_state = None
        return self._session_state

    def get_or_create_session(
        self,
        session_id: str,
        user_id: str | None = None,
        user_context: str = "",
        session_context: dict | None = None,
    ) -> EnhancedAgentState:
        """Get existing session or create new one, marking it most recently used."""
        if session_id in self._sessions:
            self._sessions.move_to_end(session_id)
        else:
            self._sessions[session_id] = create_initial_state(
                session_id, user_id, user_context, session_context
            )
            self._evict_idle_sessions()
        return self._sessions[session_id]

    def _evict_idle_sessions(self) -> None:
        """Drop least recently used sessions above the cap, skipping busy ones."""
        excess = len(self._sessions) - self.max_sessions
        if excess <= 0:
            return
        for session_id in list(self._sessions):
            if excess <= 0:
                break
            if self._session_turns.get(session_id):
                continue
            del self._sessions[session_id]
            self._session_locks.pop(session_id, None)
            excess -= 1
            logger.info(f"Evicted least recently used session {session_id}")

    async def chat(
        self,
        message: str,
        session_id: str,
        user_id: str | None = None,
        status_callback=None,
        preprocessed: dict | None = None,
    ) -> dict[str, Any]:
        """
        Process a user message and generate a response.

        Turns on the same session are serialized: a second message waits for
        the first to finish instead of mutating the same state concurrently.

        The enhanced agent flow:
        0. PREPROCESS: Fuzzy matching, intent classification, entity extraction (done before this)
        1. MEMORY: Load user context from Mem0, session context from Redis
        2. UNDERSTAND: Parse query, extract entities, generate HyDE (uses preprocessing hints)
        3. PLAN: Create tool execution DAG with parallel groups
        4. EXECUTE: Run tools concurrently
        5. PROCESS: Aggregate raw data into analysis
        6. EVALUATE: Check data quality (CRAG loop if insufficient)
        7. GENERATE: Create response with visualization
        8. MEMORY: Store conversation to Mem0 for future context

        Args:
            message: User's message
            session_id: Session identifier
            user_id: Optional user identifier
            status_callback: Optional async callback for status updates (stage, message)
            preprocessed: Optional preprocessed query info (from QueryPreprocessor)

        Returns:
            Response dict with analysis, visualization, and metadata
        """
        lock = self._session_locks.setdefault(session_id, asyncio.Lock())
        self._session_turns[session_id] = self._session_turns.get(session_id, 0) + 1
        try:
            async with lock:
                return await self._run_turn(
                    message, session_id, user_id, status_callback, preprocessed
                )
        finally:
            self._session_turns[session_id] -= 1
            if not self._session_turns[session_id]:
                del self._session_turns[session_id]

    async def _run_turn(
        self,
        message: str,
        session_id: str,
        user_id: str | None,
        status_callback,
        preprocessed: dict | None,
    ) -> dict[str, Any]:
        """Run one turn of the graph. Callers must hold the session lock."""

        # Helper to send status if callback is provided
        async def send_status(stage: str, message: str):
            if status_callback:
                try:
                    await status_callback(stage, message)
                except Exception as e:
                    logger.debug(f"Status callback error: {e}")

        logger.info(f"Processing message in session {session_id}")

        # Load memory context
        user_context = ""
        session_context = {}

        if self.enable_memory and user_id:
            try:
                user_memory = await self._get_user_memory()
                if user_memory:
                    user_context = await user_memory.get_user_context(user_id, message)
                    logger.debug(f"Loaded user context: {len(user_context)} chars")
            except Exception as e:
                logger.warning(f"Error loading user context: {e}")

        if self.enable_memory:
            try:
                session_state = await self._get_session_state()
                if session_state:
                    session_context = await session_state.get_context(session_id) or {}
                    # Track message in Redis
                    await session_state.add_message(session_id, "user", message)
            except Exception as e:
                logger.warning(f"Error loading session context: {e}")

        # Get or create session state
        state = self.get_or_create_session(session_id, user_id, user_context, session_context)

        # Start the turn clean: CRAG loop count, feedback, tool results,
        # validation and error belong to the previous message, not this one.
        # The memory context loaded above is for this message.
        reset_turn_state(state)
        state["user_context"] = user_context
        state["session_context"] = session_context

        # Add user message
        state["messages"].append(HumanMessage(content=message))

        # Add preprocessed query hints if available
        if preprocessed:
            state["preprocessed_query"] = preprocessed
            logger.debug(
                f"Using preprocessed hints: intent={preprocessed.get('intent')}, "
                f"drivers={preprocessed.get('drivers')}"
            )

        # Get Langfuse callback handler for tracing
        langfuse_handler = None
        try:
            from observability.langfuse_tracer import get_langfuse_handler

            langfuse_handler = get_langfuse_handler(
                session_id=session_id,
                user_id=user_id,
                trace_name="f1-agent-chat",
                metadata={
                    "message_preview": message[:100],
                },
            )
        except Exception as e:
            logger.debug(f"Langfuse handler not available: {e}")

        last_node = "start"
        try:
            # Run the enhanced graph with streaming for status updates
            config = {}
            if langfuse_handler:
                config["callbacks"] = [langfuse_handler]

            # Map node names to F1 pit wall radio style status messages
            node_status_messages = {
                "understand": ("understanding", "Copy, we are checking..."),
                "plan": ("planning", "Analyzing strategy... Plan A, B, or C?"),
                "execute": ("executing", "Braking late into the data..."),
                "process": ("processing", "Overtaking from the outside..."),
                "evaluate": ("evaluating", "Box box, we are getting to you..."),
                "enrich": ("enriching", "Adding context, stay focused..."),
                "generate": ("generating", "Hammer time, composing response..."),
                "validate": ("validating", "Final sector, P1 in sight..."),
                "no_data": ("validating", "No data on the timing screens..."),
            }

            result = state

            # Every data service down: no plan can return data, so answer now
            # instead of spending understand/plan LLM calls first
            all_down = await self.data_preflight.all_unreachable()
            if all_down:
                answer = unreachable_data_answer(all_down)
                logger.warning(
                    f"Preflight: no data service reachable, not running the agent: {answer}"
                )
                last_node = "no_data"
                result.update(
                    {
                        "analysis_result": answer,
                        "visualization_spec": None,
                        "response_type": "TEXT",
                        "error": answer,
                        "data_outcome": "no_data",
                    }
                )
                stage, msg = node_status_messages["no_data"]
                await send_status(stage, msg)
            else:
                # Stream through the graph nodes for live status updates
                async for event in self.graph.astream(state, config=config, stream_mode="updates"):
                    # event is a dict with node name as key
                    for node_name, node_output in event.items():
                        last_node = node_name
                        result.update(node_output)
                        # Send status update for this node
                        if node_name in node_status_messages:
                            stage, msg = node_status_messages[node_name]
                            await send_status(stage, msg)

            # result is the stored session state, updated in place above. It is
            # not re-inserted, so a session cleared mid-turn stays cleared.

            # Extract query understanding for response
            understanding = result.get("query_understanding", {})
            evaluation = result.get("evaluation", {})
            validation = result.get("validation_result", {})
            processed_analysis = result.get("processed_analysis", {})
            analysis_result = result.get("analysis_result", "")

            # Store to memory (async, don't block response)
            if self.enable_memory and user_id:
                try:
                    user_memory = await self._get_user_memory()
                    if user_memory:
                        # Store the conversation for memory extraction
                        await user_memory.add_memory(
                            user_id=user_id,
                            messages=[
                                {"role": "user", "content": message},
                                {"role": "assistant", "content": analysis_result[:500]},
                            ],
                            metadata={
                                "session_id": session_id,
                                "query_type": understanding.get("query_type"),
                            },
                        )
                except Exception as e:
                    logger.warning(f"Error storing to user memory: {e}")

            if self.enable_memory:
                try:
                    session_state = await self._get_session_state()
                    if session_state:
                        await session_state.add_message(
                            session_id, "assistant", analysis_result[:500]
                        )
                        # Update context with current entities
                        await session_state.update_context(
                            session_id,
                            {
                                "last_query_type": understanding.get("query_type"),
                                "drivers": understanding.get("drivers", []),
                                "races": understanding.get("races", []),
                            },
                        )
                except Exception as e:
                    logger.warning(f"Error updating session state: {e}")

            # Calculate confidence - use the higher of completeness or processed confidence
            completeness = evaluation.get("score", 0.0)
            data_confidence = processed_analysis.get("confidence_score", 0.0)
            # Use the higher confidence (both measure data quality differently)
            final_confidence = max(completeness, data_confidence)
            if result.get("data_outcome") == "no_data":
                final_confidence = 0.0

            # Build response
            response = {
                "message": analysis_result,
                "query_type": understanding.get("query_type", "unknown"),
                "response_type": result.get("response_type", "TEXT"),
                "visualization": result.get("visualization_spec"),
                "confidence": final_confidence,
                "validation_score": validation.get("score", 0.0) if validation else None,
                "validation_issues": validation.get("issues", []) if validation else [],
                "iterations": result.get("iteration_count", 0),
                "session_id": session_id,
                "lookup_rounds": state.get("lookup_rounds", []),
                "error": result.get("error"),
            }

            return response

        except Exception as e:
            logger.error(f"Chat error after '{last_node}' step: {e}", exc_info=True)
            error = (
                f"Agent stopped after the '{last_node}' step: {e}. "
                "Send the question again; if it keeps failing, check the backend "
                "logs and that the data services are running."
            )
            return {
                "message": f"I apologize, but I encountered an error: {error}",
                "query_type": "error",
                "response_type": "TEXT",
                "visualization": None,
                "confidence": 0.0,
                "iterations": 0,
                "session_id": session_id,
                "lookup_rounds": state.get("lookup_rounds", []),
                "error": error,
            }

    def get_session_history(self, session_id: str) -> list[dict]:
        """Get conversation history for a session."""
        state = self._sessions.get(session_id)
        if not state:
            return []

        history = []
        for msg in state.get("messages", []):
            if isinstance(msg, HumanMessage):
                history.append({"role": "user", "content": msg.content})
            else:
                history.append({"role": "assistant", "content": msg.content})

        return history

    def get_session_analysis(self, session_id: str) -> dict | None:
        """Get the latest analysis for a session."""
        state = self._sessions.get(session_id)
        if not state:
            return None

        return {
            "query_understanding": state.get("query_understanding"),
            "processed_analysis": state.get("processed_analysis"),
            "evaluation": state.get("evaluation"),
            "visualization_spec": state.get("visualization_spec"),
        }

    def clear_session(self, session_id: str):
        """Clear a session's history."""
        if session_id in self._sessions:
            del self._sessions[session_id]
            if not self._session_turns.get(session_id):
                self._session_locks.pop(session_id, None)
            logger.info(f"Cleared session {session_id}")


# Singleton agent instance (initialized on first use)
_agent: F1Agent | None = None


def get_agent(
    openai_api_key: str | None = None,
    deepseek_api_key: str | None = None,
    groq_api_key: str | None = None,
    google_api_key: str | None = None,
    ollama_base_url: str = DEFAULT_OLLAMA_BASE_URL,
    ollama_model: str = DEFAULT_OLLAMA_MODEL,
    enable_memory: bool = True,
    qdrant_host: str = "qdrant",
    redis_host: str = "redis",
) -> F1Agent:
    """
    Get or create the singleton F1Agent instance.

    Args:
        openai_api_key: OpenAI API key (primary - GPT-4)
        deepseek_api_key: DeepSeek API key (backup)
        groq_api_key: Groq API key (fast backup)
        google_api_key: Google API key
        ollama_base_url: Ollama server URL
        ollama_model: Ollama model name; it must already be pulled
        enable_memory: Whether to enable memory system
        qdrant_host: Qdrant host for Mem0
        redis_host: Redis host for session state

    Returns:
        F1Agent instance
    """
    global _agent
    if _agent is None:
        _agent = F1Agent(
            openai_api_key=openai_api_key,
            deepseek_api_key=deepseek_api_key,
            groq_api_key=groq_api_key,
            google_api_key=google_api_key,
            ollama_base_url=ollama_base_url,
            ollama_model=ollama_model,
            enable_memory=enable_memory,
            qdrant_host=qdrant_host,
            redis_host=redis_host,
        )
    return _agent

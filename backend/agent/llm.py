"""
LLM Router

Implements fallback chain: OpenAI -> Groq -> DeepSeek -> Gemini -> Ollama.
Only providers with an API key are tried; local Ollama is always last.
Handles rate limiting, errors, and automatic failover.
"""

import logging
import re
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import BaseMessage
from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_groq import ChatGroq
from langchain_ollama import ChatOllama
from langchain_openai import ChatOpenAI  # DeepSeek uses OpenAI-compatible API
from ollama import ResponseError as OllamaResponseError
from tenacity import (
    retry,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)

logger = logging.getLogger(__name__)

# Local Ollama model used when OLLAMA_MODEL is not set. llama3.1:8b is the
# model the agent is tested with and the one `make setup` pulls.
DEFAULT_OLLAMA_MODEL = "llama3.1:8b"

# Ollama URL used when OLLAMA_BASE_URL is not set: a local `ollama serve`.
# docker-compose sets OLLAMA_BASE_URL=http://ollama:11434 for the container.
DEFAULT_OLLAMA_BASE_URL = "http://localhost:11434"


class LLMProvider(StrEnum):
    """Available LLM providers."""

    OPENAI = "openai"
    DEEPSEEK = "deepseek"
    GROQ = "groq"
    GEMINI = "gemini"
    OLLAMA = "ollama"


@dataclass
class LLMConfig:
    """Configuration for LLM providers."""

    # OpenAI (primary - GPT-4)
    openai_api_key: str | None = None
    openai_model: str = "gpt-4o"  # GPT-4o - fast and capable
    openai_fast_model: str = "gpt-4o-mini"  # Fast model for planning

    # DeepSeek (backup - excellent reasoning, very cheap)
    deepseek_api_key: str | None = None
    deepseek_model: str = "deepseek-reasoner"  # R1 reasoning model
    deepseek_base_url: str = "https://api.deepseek.com"

    # Groq (fast backup - free tier)
    groq_api_key: str | None = None
    groq_model: str = "llama-3.3-70b-versatile"
    groq_fast_model: str = "llama-3.1-8b-instant"  # Fast planning model

    # Gemini (backup - free tier)
    google_api_key: str | None = None
    gemini_model: str = "gemini-2.0-flash-exp"

    # Ollama (local fallback, no API key needed)
    ollama_base_url: str = DEFAULT_OLLAMA_BASE_URL
    ollama_model: str = DEFAULT_OLLAMA_MODEL  # Overridden by OLLAMA_MODEL

    # General settings
    temperature: float = 0.7
    max_tokens: int = 4096


class RateLimitError(Exception):
    """Raised when rate limited by provider."""

    pass


class ModelNotPulledError(RuntimeError):
    """Raised when the configured Ollama model is not available locally."""

    MESSAGE = re.compile(r"model \S+ is not pulled; run `ollama pull \S+` or set OLLAMA_MODEL")

    def __init__(self, model: str):
        super().__init__(
            f"model {model} is not pulled; run `ollama pull {model}` or set OLLAMA_MODEL"
        )
        self.model = model

    @classmethod
    def matches(cls, message: str | None) -> bool:
        """True when an error message kept in agent state came from this error."""
        return bool(message) and cls.MESSAGE.fullmatch(message) is not None


class LLMUnavailableError(RuntimeError):
    """Raised when every configured provider failed, e.g. Ollama is not running."""

    MESSAGE = "All LLM providers failed"

    def __init__(self):
        super().__init__(self.MESSAGE)

    @classmethod
    def matches(cls, message: str | None) -> bool:
        """True when an error message kept in agent state came from this error,
        including wrapped forms such as "Agent error: All LLM providers failed"."""
        return bool(message) and cls.MESSAGE in message


# Ollama's reply for a model that is not pulled, e.g. "model 'x:8b' not found".
# A wrong base URL also gives a 404 ("404 page not found") and must not match.
MISSING_MODEL_MESSAGE = re.compile(r"model ['\"]?\S+?['\"]? not found")


def _is_missing_ollama_model(error: Exception) -> bool:
    """True when Ollama rejected the request because the model is not pulled."""
    return (
        isinstance(error, OllamaResponseError)
        and error.status_code == 404
        and MISSING_MODEL_MESSAGE.search(str(error.error)) is not None
    )


class LLMRouter:
    """
    Routes LLM requests through fallback chain.

    Priority: OpenAI -> Groq -> DeepSeek -> Gemini -> Ollama

    Supports two-stage routing:
    - Stage 1 (Planning): Fast 8B model for query understanding and tool selection
    - Stage 2 (Analysis): Capable 70B model for reasoning over retrieved data
    """

    def __init__(self, config: LLMConfig | None = None):
        """Initialize the LLM router."""
        self.config = config or LLMConfig()
        self._providers: dict[LLMProvider, BaseChatModel | None] = {}
        self._fast_providers: dict[
            LLMProvider, BaseChatModel | None
        ] = {}  # Fast models for planning
        self._initialize_providers()
        self._current_provider: LLMProvider | None = None

    def _initialize_providers(self):
        """Initialize available LLM providers."""
        # OpenAI (primary - GPT-4)
        if self.config.openai_api_key:
            try:
                self._providers[LLMProvider.OPENAI] = ChatOpenAI(
                    api_key=self.config.openai_api_key,
                    model=self.config.openai_model,
                    temperature=self.config.temperature,
                    max_tokens=self.config.max_tokens,
                )
                logger.info(f"OpenAI initialized with model {self.config.openai_model}")

                # Fast planning model (GPT-4o-mini)
                self._fast_providers[LLMProvider.OPENAI] = ChatOpenAI(
                    api_key=self.config.openai_api_key,
                    model=self.config.openai_fast_model,
                    temperature=0.3,  # Lower temp for planning
                    max_tokens=1024,  # Shorter responses for planning
                )
                logger.info(f"OpenAI fast model initialized: {self.config.openai_fast_model}")
            except Exception as e:
                logger.warning(f"Failed to initialize OpenAI: {e}")
                self._providers[LLMProvider.OPENAI] = None
                self._fast_providers[LLMProvider.OPENAI] = None
        else:
            logger.info("OpenAI API key not provided, skipping")
            self._providers[LLMProvider.OPENAI] = None
            self._fast_providers[LLMProvider.OPENAI] = None

        # DeepSeek (backup - excellent reasoning)
        if self.config.deepseek_api_key:
            try:
                self._providers[LLMProvider.DEEPSEEK] = ChatOpenAI(
                    api_key=self.config.deepseek_api_key,
                    base_url=self.config.deepseek_base_url,
                    model=self.config.deepseek_model,
                    temperature=self.config.temperature,
                    max_tokens=self.config.max_tokens,
                )
                logger.info(f"DeepSeek initialized with model {self.config.deepseek_model}")
            except Exception as e:
                logger.warning(f"Failed to initialize DeepSeek: {e}")
                self._providers[LLMProvider.DEEPSEEK] = None
        else:
            logger.info("DeepSeek API key not provided, skipping")
            self._providers[LLMProvider.DEEPSEEK] = None

        # Groq (fast backup)
        if self.config.groq_api_key:
            try:
                # Main capable model (70B)
                self._providers[LLMProvider.GROQ] = ChatGroq(
                    api_key=self.config.groq_api_key,
                    model=self.config.groq_model,
                    temperature=self.config.temperature,
                    max_tokens=self.config.max_tokens,
                )
                logger.info(f"Groq initialized with model {self.config.groq_model}")

                # Fast planning model (8B) - for two-stage routing
                self._fast_providers[LLMProvider.GROQ] = ChatGroq(
                    api_key=self.config.groq_api_key,
                    model=self.config.groq_fast_model,
                    temperature=0.3,  # Lower temp for planning
                    max_tokens=1024,  # Shorter responses for planning
                )
                logger.info(f"Groq fast model initialized: {self.config.groq_fast_model}")
            except Exception as e:
                logger.warning(f"Failed to initialize Groq: {e}")
                self._providers[LLMProvider.GROQ] = None
                self._fast_providers[LLMProvider.GROQ] = None
        else:
            logger.info("Groq API key not provided, skipping")
            self._providers[LLMProvider.GROQ] = None
            self._fast_providers[LLMProvider.GROQ] = None

        # Gemini (backup)
        if self.config.google_api_key:
            try:
                self._providers[LLMProvider.GEMINI] = ChatGoogleGenerativeAI(
                    google_api_key=self.config.google_api_key,
                    model=self.config.gemini_model,
                    temperature=self.config.temperature,
                    max_output_tokens=self.config.max_tokens,
                )
                logger.info(f"Gemini initialized with model {self.config.gemini_model}")
            except Exception as e:
                logger.warning(f"Failed to initialize Gemini: {e}")
                self._providers[LLMProvider.GEMINI] = None
        else:
            logger.info("Google API key not provided, skipping Gemini")
            self._providers[LLMProvider.GEMINI] = None

        # Ollama (local fallback - always try to initialize)
        try:
            self._providers[LLMProvider.OLLAMA] = ChatOllama(
                base_url=self.config.ollama_base_url,
                model=self.config.ollama_model,
                temperature=self.config.temperature,
            )
            logger.info(f"Ollama initialized with model {self.config.ollama_model}")
        except Exception as e:
            logger.warning(f"Failed to initialize Ollama: {e}")
            self._providers[LLMProvider.OLLAMA] = None

    def get_available_providers(self) -> list[LLMProvider]:
        """Get list of available providers in priority order."""
        # Priority: OpenAI (GPT-4) -> Groq -> DeepSeek -> Gemini -> Ollama
        priority_order = [
            LLMProvider.OPENAI,  # GPT-4o - primary, reliable
            LLMProvider.GROQ,  # Fast and free backup
            LLMProvider.DEEPSEEK,  # DeepSeek API (cheap, good reasoning)
            LLMProvider.GEMINI,  # Google Gemini backup
            LLMProvider.OLLAMA,  # Local fallback (slow on CPU)
        ]
        return [p for p in priority_order if self._providers.get(p) is not None]

    def get_llm(self, provider: LLMProvider | None = None) -> BaseChatModel:
        """
        Get an LLM instance.

        Args:
            provider: Specific provider to use, or None for auto-selection

        Returns:
            LLM instance

        Raises:
            RuntimeError: If no providers are available
        """
        if provider and self._providers.get(provider):
            return self._providers[provider]

        # Auto-select based on priority
        for p in self.get_available_providers():
            if self._providers.get(p):
                self._current_provider = p
                return self._providers[p]

        raise RuntimeError("No LLM providers available")

    @retry(
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=1, min=1, max=10),
        retry=retry_if_exception_type((RateLimitError,)),
    )
    async def ainvoke(
        self,
        messages: list[BaseMessage],
        **kwargs: Any,
    ) -> BaseMessage:
        """
        Invoke LLM with automatic fallback.

        Args:
            messages: Messages to send to LLM
            **kwargs: Additional arguments for the LLM

        Returns:
            LLM response message
        """
        providers = self.get_available_providers()

        for provider in providers:
            try:
                llm = self._providers[provider]
                logger.debug(f"Trying provider: {provider.value}")

                response = await llm.ainvoke(messages, **kwargs)
                self._current_provider = provider
                logger.info(f"Success with provider: {provider.value}")
                return response

            except Exception as e:
                if provider == LLMProvider.OLLAMA and _is_missing_ollama_model(e):
                    missing = ModelNotPulledError(self.config.ollama_model)
                    logger.error(f"Error with {provider.value}: {missing}")
                    raise missing from e

                error_str = str(e).lower()

                # Check for rate limiting
                if "rate" in error_str or "limit" in error_str or "429" in error_str:
                    logger.warning(f"Rate limited by {provider.value}: {e}")
                    continue

                # Check for quota exceeded
                if "quota" in error_str or "exceeded" in error_str:
                    logger.warning(f"Quota exceeded for {provider.value}: {e}")
                    continue

                # Other errors - log and try next provider
                logger.error(f"Error with {provider.value}: {e}")
                continue

        raise LLMUnavailableError()

    def invoke(
        self,
        messages: list[BaseMessage],
        **kwargs: Any,
    ) -> BaseMessage:
        """
        Synchronous invoke with automatic fallback.

        Args:
            messages: Messages to send to LLM
            **kwargs: Additional arguments for the LLM

        Returns:
            LLM response message
        """
        providers = self.get_available_providers()

        for provider in providers:
            try:
                llm = self._providers[provider]
                logger.debug(f"Trying provider: {provider.value}")

                response = llm.invoke(messages, **kwargs)
                self._current_provider = provider
                logger.info(f"Success with provider: {provider.value}")
                return response

            except Exception as e:
                if provider == LLMProvider.OLLAMA and _is_missing_ollama_model(e):
                    missing = ModelNotPulledError(self.config.ollama_model)
                    logger.error(f"Error with {provider.value}: {missing}")
                    raise missing from e

                error_str = str(e).lower()

                if "rate" in error_str or "limit" in error_str or "429" in error_str:
                    logger.warning(f"Rate limited by {provider.value}: {e}")
                    continue

                if "quota" in error_str or "exceeded" in error_str:
                    logger.warning(f"Quota exceeded for {provider.value}: {e}")
                    continue

                logger.error(f"Error with {provider.value}: {e}")
                continue

        raise LLMUnavailableError()

    @property
    def current_provider(self) -> LLMProvider | None:
        """Get the currently active provider."""
        return self._current_provider

    def get_fast_llm(self, provider: LLMProvider | None = None) -> BaseChatModel:
        """
        Get a fast LLM instance for planning/routing tasks.

        Uses smaller, faster models (e.g., 8B instead of 70B) for:
        - Query understanding
        - Tool selection
        - Data filtering decisions

        Args:
            provider: Specific provider to use, or None for auto-selection

        Returns:
            Fast LLM instance
        """
        if provider and self._fast_providers.get(provider):
            return self._fast_providers[provider]

        # Auto-select - prefer Groq for fastest inference
        for p in [LLMProvider.GROQ, LLMProvider.GEMINI]:
            if self._fast_providers.get(p):
                return self._fast_providers[p]

        # Fallback to main providers if no fast models available
        return self.get_llm(provider)

    async def ainvoke_fast(
        self,
        messages: list[BaseMessage],
        **kwargs: Any,
    ) -> BaseMessage:
        """
        Invoke fast LLM for planning tasks.

        Use this for:
        - Understanding what data is needed
        - Selecting which tools to call
        - Quick classification tasks

        Args:
            messages: Messages to send to LLM
            **kwargs: Additional arguments

        Returns:
            LLM response message
        """
        providers = [LLMProvider.OPENAI, LLMProvider.GROQ, LLMProvider.GEMINI]

        for provider in providers:
            if self._fast_providers.get(provider):
                try:
                    llm = self._fast_providers[provider]
                    logger.debug(f"Fast invoke with: {provider.value}")
                    response = await llm.ainvoke(messages, **kwargs)
                    return response
                except Exception as e:
                    logger.warning(f"Fast invoke failed for {provider.value}: {e}")
                    continue

        # Fallback to regular invoke
        logger.info("No fast models available, using regular invoke")
        return await self.ainvoke(messages, **kwargs)

    async def two_stage_invoke(
        self,
        planning_messages: list[BaseMessage],
        analysis_messages: list[BaseMessage],
        **kwargs: Any,
    ) -> tuple[BaseMessage, BaseMessage]:
        """
        Two-stage LLM invocation for optimal speed and quality.

        Stage 1: Fast model plans what data is needed
        Stage 2: Capable model analyzes the data

        Args:
            planning_messages: Messages for stage 1 (planning)
            analysis_messages: Messages for stage 2 (analysis)
            **kwargs: Additional arguments

        Returns:
            Tuple of (planning_response, analysis_response)
        """
        # Stage 1: Fast planning
        planning_response = await self.ainvoke_fast(planning_messages, **kwargs)

        # Stage 2: Deep analysis
        analysis_response = await self.ainvoke(analysis_messages, **kwargs)

        return planning_response, analysis_response


def create_llm_router(
    openai_api_key: str | None = None,
    deepseek_api_key: str | None = None,
    groq_api_key: str | None = None,
    google_api_key: str | None = None,
    ollama_base_url: str = DEFAULT_OLLAMA_BASE_URL,
) -> LLMRouter:
    """
    Factory function to create an LLM router.

    Args:
        openai_api_key: OpenAI API key (primary - GPT-4)
        deepseek_api_key: DeepSeek API key (backup)
        groq_api_key: Groq API key (fast backup)
        google_api_key: Google API key for Gemini
        ollama_base_url: Ollama server URL

    Returns:
        Configured LLM router
    """
    config = LLMConfig(
        openai_api_key=openai_api_key,
        deepseek_api_key=deepseek_api_key,
        groq_api_key=groq_api_key,
        google_api_key=google_api_key,
        ollama_base_url=ollama_base_url,
    )
    return LLMRouter(config)

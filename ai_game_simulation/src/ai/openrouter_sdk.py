"""
OpenRouter client using official OpenAI SDK.
Handles structured outputs, model fallback, and LangSmith tracing.
"""

import asyncio
import logging
import os
import time
from typing import Any, Dict, List, Optional, Tuple, Type

from langsmith import traceable, wrappers
from openai import AsyncOpenAI
from pydantic import BaseModel

logger = logging.getLogger(__name__)


class NonRetryableLLMError(RuntimeError):
    """Raised on authentication or configuration errors that fallback cannot fix."""


class OpenRouterSDKClient:
    """
    OpenRouter client using OpenAI SDK for structured JSON outputs.
    """

    def __init__(
        self,
        api_key: Optional[str] = None,
        default_model: str = "google/gemini-3-flash-preview",
        max_concurrent: int = 20,
        timeout: float = 45.0,
    ):
        self.api_key = api_key or os.getenv("OPENROUTER_API_KEY")
        if not self.api_key:
            raise ValueError("OPENROUTER_API_KEY not found")

        self.default_model = default_model

        self._base_client = AsyncOpenAI(
            base_url="https://openrouter.ai/api/v1",
            api_key=self.api_key,
            default_headers={
                "HTTP-Referer": "https://imposter.drewburchfield.com",
                "X-Title": "Imposter Mystery AI Game",
            },
            timeout=timeout,
        )
        logger.info("OpenRouter SDK client initialized with %.0fs timeout", timeout)

        # Wrap client with LangSmith for observability (no-op when tracing disabled)
        self.client = wrappers.wrap_openai(self._base_client)
        self.semaphore = asyncio.Semaphore(max_concurrent)

    async def aclose(self) -> None:
        """Close the underlying AsyncOpenAI httpx connection pool."""
        await self._base_client.close()

    @traceable(name="openrouter_llm_call")
    async def call(
        self,
        messages: List[Dict[str, str]],
        model: Optional[str] = None,
        response_format: Optional[Type[BaseModel]] = None,
        temperature: float = 0.7,
        max_tokens: int = 5000,
        max_retries: int = 2,
    ) -> Any:
        """
        Make a single structured API call using OpenAI SDK with retry logic.
        """
        async with self.semaphore:
            model = model or self.default_model
            logger.info("📤 SDK Call: %s", model)

            last_error: Optional[Exception] = None
            for attempt in range(max_retries):
                try:
                    completion = await self.client.beta.chat.completions.parse(
                        model=model,
                        messages=messages,
                        temperature=temperature,
                        max_tokens=max_tokens,
                        response_format=response_format if response_format else None,
                    )

                    if not completion.choices:
                        raise ValueError(f"Empty choices returned by model {model}")

                    message = completion.choices[0].message
                    if response_format:
                        result = message.parsed
                        if result is None:
                            refusal = getattr(message, "refusal", None)
                            raise ValueError(
                                f"Model {model} returned unparsed response"
                                + (f" (refusal: {refusal})" if refusal else "")
                            )
                        logger.info("📥 ✅ Success (%s): %s", model, type(result).__name__)
                        return result

                    content = message.content or ""
                    logger.info("📥 ✅ Success (%s): %d chars", model, len(content))
                    return {"content": content}

                except Exception as exc:
                    last_error = exc
                    logger.warning(
                        "📥 ⚠️  Attempt %d/%d failed for %s: %s",
                        attempt + 1,
                        max_retries,
                        model,
                        exc,
                    )

                    error_str = str(exc).lower()
                    if any(
                        term in error_str
                        for term in ("unauthorized", "invalid api key", "authentication", "insufficient credits")
                    ):
                        logger.error("📥 ❌ Non-retryable auth/billing error: %s", exc)
                        raise NonRetryableLLMError(str(exc)) from exc

                    if "not a valid model" in error_str:
                        logger.error("📥 ❌ Invalid model ID %s: %s", model, exc)
                        raise

                    if attempt < max_retries - 1:
                        backoff = 2 ** attempt
                        await asyncio.sleep(backoff)

            logger.error("📥 ❌ All %d attempts failed for %s: %s", max_retries, model, last_error)
            assert last_error is not None
            raise last_error

    @traceable(name="openrouter_call_with_fallback")
    async def call_with_fallback(
        self,
        messages: List[Dict[str, str]],
        model: str,
        response_format: Optional[Type[BaseModel]] = None,
        temperature: float = 0.7,
        max_tokens: int = 5000,
        max_retries: int = 2,
        fallback_models: Optional[List[str]] = None,
    ) -> Tuple[Any, str, int]:
        """
        Make API call with model fallback for resilience.

        Returns:
            Tuple of (parsed_response, actual_model_key, latency_ms) so callers
            can attribute the response accurately if fallback was used.
        """
        primary_key = get_model_key(model)
        models_to_try = [primary_key]
        if fallback_models is not None:
            models_to_try.extend(fallback_models)
        else:
            models_to_try.extend(get_fallback_models(primary_key))

        last_error: Optional[Exception] = None
        for idx, current_key in enumerate(models_to_try):
            model_id = get_model_id(current_key)
            if idx > 0:
                logger.warning("🔄 Trying fallback model %d: %s", idx, current_key)

            start = time.perf_counter()
            try:
                result = await self.call(
                    messages=messages,
                    model=model_id,
                    response_format=response_format,
                    temperature=temperature,
                    max_tokens=max_tokens,
                    max_retries=max_retries,
                )
                latency_ms = int((time.perf_counter() - start) * 1000)
                if idx > 0:
                    logger.info("✅ Fallback model %s succeeded in %dms", current_key, latency_ms)
                return result, current_key, latency_ms
            except NonRetryableLLMError:
                raise
            except Exception as exc:
                last_error = exc
                logger.warning("❌ Model %s failed: %s", current_key, exc)

        raise RuntimeError(
            f"All {len(models_to_try)} models failed. "
            f"Tried: {', '.join(models_to_try)}. "
            f"Last error: {last_error}"
        ) from last_error


# Model registry - Top performers from comprehensive 30-model testing
AVAILABLE_MODELS = {
    # GOOGLE - Ultra-fast Gemini models (1.3-2.3s)
    "gemini-2.0": {
        "id": "google/gemini-2.0-flash-001",
        "name": "Gemini 2.0 Flash",
        "latency_ms": 1330,
        "creativity": 90,
        "provider": "Google",
    },
    "gemini-3": {
        "id": "google/gemini-3-flash-preview",
        "name": "Gemini 3 Flash",
        "latency_ms": 1979,
        "creativity": 100,
        "provider": "Google",
    },
    "gemini-2.5": {
        "id": "google/gemini-2.5-flash",
        "name": "Gemini 2.5 Flash",
        "latency_ms": 2321,
        "creativity": 100,
        "provider": "Google",
    },
    # OPENAI - Premium quality (2.6-3.6s)
    "gpt4o-mini": {
        "id": "openai/gpt-4o-mini",
        "name": "GPT-4o Mini",
        "latency_ms": 2597,
        "creativity": 100,
        "provider": "OpenAI",
    },
    "gpt4o": {
        "id": "openai/gpt-4o",
        "name": "GPT-4o",
        "latency_ms": 3629,
        "creativity": 100,
        "provider": "OpenAI",
    },
    # ANTHROPIC - Best strategic reasoning (3.4-5.3s)
    "haiku": {
        "id": "anthropic/claude-3.5-haiku",
        "name": "Claude 3.5 Haiku",
        "latency_ms": 3368,
        "creativity": 83,
        "provider": "Anthropic",
    },
    "sonnet": {
        "id": "anthropic/claude-3.5-sonnet",
        "name": "Claude 3.5 Sonnet",
        "latency_ms": 5316,
        "creativity": 91,
        "provider": "Anthropic",
    },
    # QWEN (Open Source) - Good balance (4.2-9.5s)
    "qwen-coder": {
        "id": "qwen/qwen3-coder",
        "name": "Qwen3 Coder",
        "latency_ms": 4180,
        "creativity": 100,
        "provider": "Qwen",
    },
    "qwen-32b": {
        "id": "qwen/qwen3-32b",
        "name": "Qwen3 32B",
        "latency_ms": 9488,
        "creativity": 79,
        "provider": "Qwen",
    },
    # MISTRAL (Open Source) - Reliable (7-9.4s)
    "mistral-large": {
        "id": "mistralai/mistral-large",
        "name": "Mistral Large",
        "latency_ms": 7041,
        "creativity": 100,
        "provider": "Mistral",
    },
    "mistral-7b": {
        "id": "mistralai/mistral-7b-instruct",
        "name": "Mistral 7B",
        "latency_ms": 9440,
        "creativity": 79,
        "provider": "Mistral",
    },
    # ALTERNATIVES - Specialized models
    "phi-4": {
        "id": "microsoft/phi-4",
        "name": "Microsoft Phi-4",
        "latency_ms": 7440,
        "creativity": 100,
        "provider": "Microsoft",
    },
    "grok": {
        "id": "x-ai/grok-4.1-fast",
        "name": "Grok 4.1 Fast",
        "latency_ms": 10066,
        "creativity": 100,
        "provider": "X.AI",
    },
    "deepseek": {
        "id": "deepseek/deepseek-chat-v3",
        "name": "DeepSeek V3",
        "latency_ms": 12785,
        "creativity": 89,
        "provider": "DeepSeek",
    },
}

# Fallback chain for resilience - fast -> reliable -> premium
MODEL_FALLBACK_CHAIN = [
    "gemini-2.0",
    "gpt4o-mini",
    "haiku",
    "gemini-2.5",
    "sonnet",
]


def is_valid_model_key(model_key: str) -> bool:
    """Return True if model_key is an allowed model in AVAILABLE_MODELS."""
    return model_key in AVAILABLE_MODELS


def get_model_key(model_or_id: str) -> str:
    """Resolve an OpenRouter model ID back to its short key when known."""
    if model_or_id in AVAILABLE_MODELS:
        return model_or_id
    for key, info in AVAILABLE_MODELS.items():
        if info["id"] == model_or_id:
            return key
    return model_or_id


def get_model_id(model_key: str) -> str:
    """Convert short model key to full OpenRouter model ID."""
    if model_key in AVAILABLE_MODELS:
        return AVAILABLE_MODELS[model_key]["id"]
    raise ValueError(
        f"Unknown model key '{model_key}'. Allowed models: {', '.join(sorted(AVAILABLE_MODELS))}"
    )


def get_fallback_models(primary_model: str) -> List[str]:
    """Get ordered list of fallback model keys, excluding the primary."""
    model_key = get_model_key(primary_model)
    return [m for m in MODEL_FALLBACK_CHAIN if m != model_key]

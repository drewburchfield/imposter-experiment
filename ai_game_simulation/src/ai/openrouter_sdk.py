"""
LLM client using the official OpenAI SDK.
Supports both OpenRouter (production) and local Vibe Proxy (zero-key local/Bigbot testing),
with structured JSON output, fenced-JSON recovery, model fallback, and LangSmith tracing.
"""

import asyncio
import logging
import os
import re
import time
from typing import Any, Dict, List, Optional, Tuple, Type

from langsmith import traceable, wrappers
from openai import AsyncOpenAI
from pydantic import BaseModel, ValidationError

logger = logging.getLogger(__name__)

# Map short model keys to live Vibe Proxy model IDs (smoke-tested against localhost:8317)
VIBE_PROXY_MODEL_MAP = {
    "gemini-2.0": "gemini-3.5-flash-lite",
    "gemini-3": "gemini-3.8-flash-tiered",
    "gemini-2.5": "gemini-3-flash",
    "gpt4o-mini": "gpt-6-luna",
    "gpt4o": "gpt-6.2-sol",
    "gpt-astra": "gpt-6.3-astra",
    "haiku": "claude-haiku-5-5",
    "sonnet": "claude-sonnet-5-5",
    "qwen-coder": "glm-5.2",
    "qwen-32b": "glm-5",
    "mistral-large": "glm-5.1",
    "mistral-7b": "glm-4.7",
    "phi-4": "gpt-5.6-luna",
    "grok": "grok-4.7",
    "grok-fast": "grok-4.20-0309-non-reasoning",
    "deepseek": "glm-5.2",
}

VIBE_PROXY_DISPLAY_NAMES = {
    "gemini-2.0": ("Gemini 3.5 Flash Lite", "Google"),
    "gemini-3": ("Gemini 3.8 Flash", "Google"),
    "gemini-2.5": ("Gemini 3 Flash", "Google"),
    "gpt4o-mini": ("GPT-6 Luna", "OpenAI"),
    "gpt4o": ("GPT-6.2 Sol", "OpenAI"),
    "gpt-astra": ("GPT-6.3 Astra", "OpenAI"),
    "haiku": ("Claude Haiku 5.5", "Anthropic"),
    "sonnet": ("Claude Sonnet 5.5", "Anthropic"),
    "qwen-coder": ("GLM-5.2", "Zhipu"),
    "qwen-32b": ("GLM-5", "Zhipu"),
    "mistral-large": ("GLM-5.1", "Zhipu"),
    "mistral-7b": ("GLM-4.7", "Zhipu"),
    "phi-4": ("GPT-5.6 Luna", "OpenAI"),
    "grok": ("Grok 4.7", "xAI"),
    "grok-fast": ("Grok 4.20 Fast", "xAI"),
    "deepseek": ("GLM-5.2", "Zhipu"),
}


class NonRetryableLLMError(RuntimeError):
    """Raised on authentication or billing errors that fallback cannot fix."""


def extract_json_object(text: str) -> str:
    """Strip markdown code fences and surrounding prose to recover a JSON object."""
    cleaned = text.strip()
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    match = re.search(r"\{.*\}", cleaned, re.DOTALL)
    return match.group(0).strip() if match else cleaned.strip()


class OpenRouterSDKClient:
    """
    Async OpenAI-SDK client targeting either OpenRouter or local Vibe Proxy.
    """

    def __init__(
        self,
        api_key: Optional[str] = None,
        default_model: str = "google/gemini-3.8-flash",
        max_concurrent: int = 20,
        timeout: float = 45.0,
        base_url: Optional[str] = None,
        provider: Optional[str] = None,
    ):
        vibe_url = (os.getenv("VIBE_PROXY_URL") or "").rstrip("/")
        env_provider = (provider or os.getenv("LLM_PROVIDER") or "").lower().strip()

        if env_provider == "vibeproxy" or (not env_provider and base_url and "8317" in base_url):
            self.provider = "vibeproxy"
            resolved_base_url = (base_url or vibe_url or "http://localhost:8317/v1").rstrip("/")
            resolved_key = "vibe-proxy"
        elif env_provider == "openrouter" or api_key or os.getenv("OPENROUTER_API_KEY"):
            self.provider = "openrouter"
            resolved_base_url = (base_url or "https://openrouter.ai/api/v1").rstrip("/")
            resolved_key = api_key or os.getenv("OPENROUTER_API_KEY")
            if not resolved_key:
                raise ValueError("OPENROUTER_API_KEY not found")
        elif vibe_url:
            self.provider = "vibeproxy"
            resolved_base_url = vibe_url
            resolved_key = "vibe-proxy"
        else:
            raise ValueError("OPENROUTER_API_KEY not found (or set VIBE_PROXY_URL for local proxy)")

        self.api_key = resolved_key
        self.base_url = resolved_base_url
        self.default_model = default_model

        default_headers = (
            {
                "HTTP-Referer": "https://imposter.drewburchfield.com",
                "X-Title": "Imposter Mystery AI Game",
            }
            if self.provider == "openrouter"
            else {}
        )

        self._base_client = AsyncOpenAI(
            base_url=resolved_base_url,
            api_key=resolved_key,
            default_headers=default_headers,
            timeout=timeout,
        )
        logger.info(
            "LLM client initialized (provider=%s, base_url=%s, timeout=%.0fs)",
            self.provider,
            resolved_base_url,
            timeout,
        )

        self.client = wrappers.wrap_openai(self._base_client)
        self.semaphore = asyncio.Semaphore(max_concurrent)

    def resolve_model_id(self, model_key_or_id: str) -> str:
        """Resolve a short model key to the active provider's model ID."""
        key = get_model_key(model_key_or_id)
        if self.provider == "vibeproxy":
            return VIBE_PROXY_MODEL_MAP.get(key, key)
        return get_model_id(key)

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
        Make a single structured API call with retry + markdown-fenced JSON recovery.
        """
        async with self.semaphore:
            model = model or self.resolve_model_id(self.default_model)
            logger.info("📤 LLM Call (%s): %s", self.provider, model)
            provider_kwargs: Dict[str, Any] = (
                {"extra_body": {"reasoning": {"effort": "low"}}}
                if self.provider == "openrouter"
                else {}
            )

            last_error: Optional[Exception] = None
            for attempt in range(max_retries):
                try:
                    if response_format is not None:
                        try:
                            completion = await self.client.beta.chat.completions.parse(
                                model=model,
                                messages=messages,
                                temperature=temperature,
                                max_tokens=max_tokens,
                                response_format=response_format,
                                **provider_kwargs,
                            )
                            if not completion.choices:
                                raise ValueError(f"Empty choices returned by model {model}")
                            message = completion.choices[0].message
                            if message.parsed is not None:
                                return message.parsed
                            if message.content:
                                return response_format.model_validate_json(
                                    extract_json_object(message.content)
                                )
                            refusal = getattr(message, "refusal", None)
                            raise ValueError(
                                f"Model {model} returned unparsed response"
                                + (f" (refusal: {refusal})" if refusal else "")
                            )
                        except ValidationError:
                            # Some providers (e.g., Anthropic via proxy) wrap JSON in ```json fences
                            raw_completion = await self.client.chat.completions.create(
                                model=model,
                                messages=messages,
                                temperature=temperature,
                                max_tokens=max_tokens,
                                **provider_kwargs,
                            )
                            if not raw_completion.choices:
                                raise ValueError(f"Empty choices returned by model {model}")
                            raw_text = raw_completion.choices[0].message.content or ""
                            return response_format.model_validate_json(extract_json_object(raw_text))

                    completion = await self.client.chat.completions.create(
                        model=model,
                        messages=messages,
                        temperature=temperature,
                        max_tokens=max_tokens,
                        **provider_kwargs,
                    )
                    if not completion.choices:
                        raise ValueError(f"Empty choices returned by model {model}")
                    return {"content": completion.choices[0].message.content or ""}

                except Exception as exc:
                    last_error = exc
                    logger.warning(
                        "📥 ⚠️  Attempt %d/%d failed for %s: %s",
                        attempt + 1,
                        max_retries,
                        model,
                        exc,
                    )

                    status_code = getattr(exc, "status_code", None)
                    error_str = str(exc).lower()
                    if status_code in (401, 402, 403) or any(
                        term in error_str
                        for term in ("unauthorized", "invalid api key", "authentication", "insufficient credits")
                    ):
                        logger.error("📥 ❌ Non-retryable auth/billing error: %s", exc)
                        raise NonRetryableLLMError(str(exc)) from exc

                    if "not a valid model" in error_str or "not_found_error" in error_str:
                        raise

                    if attempt < max_retries - 1:
                        await asyncio.sleep(2 ** attempt)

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
            Tuple of (parsed_response, actual_model_key, latency_ms)
        """
        primary_key = get_model_key(model)
        models_to_try = [primary_key]
        if fallback_models is not None:
            models_to_try.extend(fallback_models)
        else:
            models_to_try.extend(get_fallback_models(primary_key))

        last_error: Optional[Exception] = None
        for idx, current_key in enumerate(models_to_try):
            model_id = self.resolve_model_id(current_key)
            if idx > 0:
                logger.warning("🔄 Trying fallback model %d: %s (%s)", idx, current_key, model_id)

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


# Model registry - Top performers from model testing
AVAILABLE_MODELS = {
    "gemini-2.0": {
        "id": "google/gemini-3.5-flash-lite",
        "name": "Gemini 3.5 Flash Lite",
        "latency_ms": 1100,
        "creativity": 90,
        "provider": "Google",
    },
    "gemini-3": {
        "id": "google/gemini-3.8-flash",
        "name": "Gemini 3.8 Flash",
        "latency_ms": 1400,
        "creativity": 100,
        "provider": "Google",
    },
    "gemini-2.5": {
        "id": "google/gemini-3.5-flash",
        "name": "Gemini 3.5 Flash",
        "latency_ms": 1600,
        "creativity": 96,
        "provider": "Google",
    },
    "gpt4o-mini": {
        "id": "openai/gpt-5.6-luna",
        "name": "GPT-5.6 Luna",
        "latency_ms": 1900,
        "creativity": 96,
        "provider": "OpenAI",
    },
    "gpt4o": {
        "id": "openai/gpt-6.2-sol",
        "name": "GPT-6.2 Sol",
        "latency_ms": 3200,
        "creativity": 100,
        "provider": "OpenAI",
    },
    "gpt-astra": {
        "id": "openai/gpt-6.3-astra",
        "name": "GPT-6.3 Astra",
        "latency_ms": 3400,
        "creativity": 100,
        "provider": "OpenAI",
    },
    "haiku": {
        "id": "anthropic/claude-haiku-5.5",
        "name": "Claude Haiku 5.5",
        "latency_ms": 1800,
        "creativity": 92,
        "provider": "Anthropic",
    },
    "sonnet": {
        "id": "anthropic/claude-sonnet-5.5",
        "name": "Claude Sonnet 5.5",
        "latency_ms": 3600,
        "creativity": 96,
        "provider": "Anthropic",
    },
    "qwen-coder": {
        "id": "qwen/qwen3.8-flash",
        "name": "Qwen 3.8 Flash",
        "latency_ms": 2200,
        "creativity": 96,
        "provider": "Qwen",
    },
    "qwen-32b": {
        "id": "qwen/qwen3-32b",
        "name": "Qwen3 32B",
        "latency_ms": 4800,
        "creativity": 85,
        "provider": "Qwen",
    },
    "mistral-large": {
        "id": "mistralai/mistral-medium-3-5",
        "name": "Mistral Medium 3.5",
        "latency_ms": 4200,
        "creativity": 94,
        "provider": "Mistral",
    },
    "mistral-7b": {
        "id": "mistralai/mistral-small-3.2-24b-instruct",
        "name": "Mistral Small 3.2",
        "latency_ms": 2900,
        "creativity": 86,
        "provider": "Mistral",
    },
    "phi-4": {
        "id": "microsoft/phi-4",
        "name": "Microsoft Phi-4",
        "latency_ms": 4400,
        "creativity": 92,
        "provider": "Microsoft",
    },
    "grok": {
        "id": "x-ai/grok-4.7",
        "name": "Grok 4.7",
        "latency_ms": 2400,
        "creativity": 100,
        "provider": "xAI",
    },
    "grok-fast": {
        "id": "x-ai/grok-4.20",
        "name": "Grok 4.20",
        "latency_ms": 1800,
        "creativity": 98,
        "provider": "xAI",
    },
    "deepseek": {
        "id": "deepseek/deepseek-v4.1-flash",
        "name": "DeepSeek V4.1 Flash",
        "latency_ms": 2600,
        "creativity": 92,
        "provider": "DeepSeek",
    },
}

# Low-cost frontier models across 7+ providers (~$0.01-$0.02 per full 6-player game)
ECONOMY_MODEL_KEYS = frozenset(
    {
        "haiku",       # Anthropic Claude Haiku 5.5 ($0.10/$0.50 per 1M)
        "gemini-2.0",  # Google Gemini 3.5 Flash Lite ($0.30/$2.50 per 1M)
        "gemini-3",    # Google Gemini 3.8 Flash ($0.825/$4.125 per 1M)
        "gpt4o-mini",  # OpenAI GPT-5.6 Luna ($0.20/$1.20 per 1M)
        "deepseek",    # DeepSeek V4.1 Flash ($0.05/$0.24 per 1M)
        "qwen-coder",  # Qwen 3.8 Flash ($0.15/$0.47 per 1M)
        "mistral-7b",  # Mistral Small 3.2 ($0.075/$0.20 per 1M)
        "grok-fast",   # xAI Grok 4.20 ($1.25/$2.50 per 1M)
        "phi-4",       # Microsoft Phi-4 ($0.07/$0.14 per 1M)
    }
)

MODEL_FALLBACK_CHAIN = [
    "haiku",
    "gpt4o-mini",
    "gemini-2.0",
    "deepseek",
    "qwen-coder",
    "mistral-7b",
]


def is_economy_models_only() -> bool:
    """When enabled (public deploy), block high-cost flagship models from customizer overrides."""
    return os.getenv("ECONOMY_MODELS_ONLY", "false").lower() in ("1", "true", "yes")


def get_available_models_for_provider(provider: Optional[str]) -> Dict[str, Dict[str, str]]:
    """Return available model metadata with accurate live display names and IDs for the active provider."""
    is_vibe = (provider or "").lower() == "vibeproxy"
    economy_only = is_economy_models_only()
    catalog: Dict[str, Dict[str, str]] = {}
    for key, info in AVAILABLE_MODELS.items():
        if economy_only and key not in ECONOMY_MODEL_KEYS:
            continue
        if is_vibe:
            name, prov = VIBE_PROXY_DISPLAY_NAMES.get(key, (info["name"], info["provider"]))
            resolved_id = VIBE_PROXY_MODEL_MAP.get(key, info["id"])
        else:
            name, prov = info["name"], info["provider"]
            resolved_id = info["id"]
        catalog[key] = {"name": name, "provider": prov, "resolved_id": resolved_id}
    return catalog


def is_valid_model_key(model_key: str) -> bool:
    """Return True if model_key is an allowed model under current deployment policy."""
    if model_key not in AVAILABLE_MODELS:
        return False
    if is_economy_models_only() and model_key not in ECONOMY_MODEL_KEYS:
        return False
    return True


def get_model_key(model_or_id: str) -> str:
    """Resolve an OpenRouter or Vibe Proxy model ID back to its short key when known."""
    if model_or_id in AVAILABLE_MODELS:
        return model_or_id
    for key, info in AVAILABLE_MODELS.items():
        if info["id"] == model_or_id:
            return key
    for key, vp_id in VIBE_PROXY_MODEL_MAP.items():
        if vp_id == model_or_id:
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

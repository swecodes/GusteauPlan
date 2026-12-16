"""Models. Agent: Gemini Flash -> Gemini Flash-Lite -> Groq Qwen. Jury: Gemini (key 2) + Groq GPT-OSS.

Every model has its own rate limiter, because free-tier limits are counted per model.
Call these "LLM calls" when reading the code: every .ainvoke on these objects uses quota.
"""
from functools import lru_cache

from langchain.agents.middleware import ModelFallbackMiddleware
from langchain_core.rate_limiters import InMemoryRateLimiter
from langchain_google_genai import ChatGoogleGenerativeAI, GoogleGenerativeAIEmbeddings
from langchain_groq import ChatGroq

from .config import get_settings

TIMEOUT_SECONDS = 60


def _limiter(rpm: float) -> InMemoryRateLimiter:
    return InMemoryRateLimiter(requests_per_second=rpm / 60, check_every_n_seconds=0.1, max_bucket_size=1)


def _gemini(model: str, key) -> ChatGoogleGenerativeAI:
    s = get_settings()
    # max_retries=1 so a rate-limited call moves to the fallback quickly instead of waiting
    return ChatGoogleGenerativeAI(model=model, google_api_key=key, temperature=0, timeout=TIMEOUT_SECONDS,
                                  max_retries=1, rate_limiter=_limiter(s.gemini_rpm))


def _groq(model: str) -> ChatGroq:
    s = get_settings()
    return ChatGroq(model=model, groq_api_key=s.groq_api_key, temperature=0, request_timeout=TIMEOUT_SECONDS,
                    max_retries=1, rate_limiter=_limiter(s.groq_rpm), reasoning_format="hidden")


@lru_cache
def agent_models() -> tuple:
    s = get_settings()
    return (_gemini(s.agent_model, s.gemini_api_key),
            _gemini(s.agent_fallback_model, s.gemini_api_key),
            _groq(s.groq_fallback_model))


def primary_model():
    return agent_models()[0]


def fallback_middleware() -> ModelFallbackMiddleware:
    """For create_agent: on any error (rate limit, timeout, server error) try the next model."""
    return ModelFallbackMiddleware(*agent_models()[1:])


def text_model():
    primary, *rest = agent_models()
    return primary.with_fallbacks(rest)


def structured_model(schema):
    primary, *rest = agent_models()
    return primary.with_structured_output(schema).with_fallbacks([m.with_structured_output(schema) for m in rest])


def vision_model(schema):
    """Photo reading: Gemini models only."""
    flash, lite, _ = agent_models()
    return flash.with_structured_output(schema).with_fallbacks([lite.with_structured_output(schema)])


@lru_cache
def judge_models() -> dict:
    s = get_settings()
    return {"gemini": _gemini(s.judge_gemini_model, s.gemini_judge_api_key), "groq": _groq(s.judge_groq_model)}


@lru_cache
def embeddings() -> GoogleGenerativeAIEmbeddings:
    s = get_settings()
    return GoogleGenerativeAIEmbeddings(model=s.embed_model, google_api_key=s.gemini_api_key,
                                        output_dimensionality=s.embed_dims)

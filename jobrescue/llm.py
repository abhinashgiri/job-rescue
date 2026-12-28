"""Claude client factory and a structured-output helper.

FOUNDATION file: see ARCHITECTURE.md before changing.

Credentials: the key the user saved in the app (secret store) wins; otherwise the SDK's
own chain is used (`ANTHROPIC_API_KEY`, `ANTHROPIC_AUTH_TOKEN`, or an `ant auth login`
profile). The key is never logged or returned to callers outside this module.
"""

from __future__ import annotations

from typing import Any, Optional, TypeVar

import anthropic
from pydantic import BaseModel

from . import config

T = TypeVar("T", bound=BaseModel)

# Server-side refusal fallback: if the chosen model declines on policy grounds the API
# re-runs the request on a fallback model inside the same call. Needs client.beta.messages.
FALLBACK_BETA = "server-side-fallback-2026-07-01"
FALLBACK_KW: dict[str, Any] = {"betas": [FALLBACK_BETA], "fallbacks": "default"}


class LLMError(RuntimeError):
    """A Claude call that produced nothing usable. `.user_message` is safe to show."""

    def __init__(self, user_message: str, *, detail: str = "") -> None:
        super().__init__(user_message + (f" ({detail})" if detail else ""))
        self.user_message = user_message
        self.detail = detail


def client() -> anthropic.AsyncAnthropic:
    key = config.get_secret(config.API_KEY_SECRET)
    if key:
        return anthropic.AsyncAnthropic(api_key=key)
    return anthropic.AsyncAnthropic()


def model() -> str:
    return config.get_settings().model


def scoring_model() -> Optional[str]:
    """The `model_override` for small reading jobs, or None to use the main model."""
    return config.get_settings().scoring_model.strip() or None


def effort() -> str:
    return config.get_settings().effort


def explain(exc: Exception) -> LLMError:
    """Turn an SDK exception into an LLMError with a message a user can act on."""
    if isinstance(exc, LLMError):
        return exc
    if isinstance(exc, anthropic.AuthenticationError):
        return LLMError("Claude rejected the API key. Check it under Settings.")
    if isinstance(exc, anthropic.PermissionDeniedError):
        return LLMError("This API key is not allowed to use the chosen model.")
    if isinstance(exc, anthropic.NotFoundError):
        return LLMError("The chosen Claude model was not found. Pick another under Settings.")
    if isinstance(exc, anthropic.RateLimitError):
        return LLMError("Claude's rate limit was hit. Try again in a minute.")
    if isinstance(exc, anthropic.BadRequestError):
        return LLMError("Claude rejected the request.", detail=str(getattr(exc, "message", exc))[:300])
    if isinstance(exc, anthropic.APIStatusError):
        return LLMError(f"Claude returned an error ({exc.status_code}). Try again later.")
    if isinstance(exc, anthropic.APIConnectionError):
        return LLMError("Could not reach the Claude API. Check the internet connection.")
    if isinstance(exc, (anthropic.AnthropicError, TypeError)) and "api_key" in str(exc).lower():
        return LLMError("No Claude API key found. Add one under Settings.")
    return LLMError("The Claude call failed.", detail=f"{type(exc).__name__}: {exc}"[:300])


async def structured(
    *,
    system: str,
    user: str | list[dict[str, Any]],
    schema: type[T],
    max_tokens: int = 16000,
    effort_override: Optional[str] = None,
    model_override: Optional[str] = None,
) -> T:
    """One request that returns a validated `schema` instance, or raises LLMError."""
    try:
        response = await client().beta.messages.parse(
            model=model_override or model(),
            max_tokens=max_tokens,
            system=system,
            messages=[{"role": "user", "content": user}],
            output_format=schema,
            output_config={"effort": effort_override or effort()},
            **FALLBACK_KW,
        )
    except Exception as exc:  # SDK errors and pydantic.ValidationError on cut-off JSON
        raise explain(exc) from exc
    if response.stop_reason == "refusal":
        raise LLMError("Claude declined this request.")
    if response.stop_reason != "end_turn" or response.parsed_output is None:
        raise LLMError("Claude did not return a usable answer.", detail=str(response.stop_reason))
    return response.parsed_output


async def ping() -> tuple[bool, str]:
    """A tiny call to check that the credential and model work. Returns (ok, detail)."""
    try:
        response = await client().beta.messages.create(
            model=model(),
            max_tokens=64,
            messages=[{"role": "user", "content": "Reply with the single word: ready"}],
            output_config={"effort": "low"},
            **FALLBACK_KW,
        )
    except Exception as exc:
        return False, explain(exc).user_message
    return True, f"{response.model} answered."

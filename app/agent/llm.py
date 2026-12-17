"""The one place that talks to the Claude API.
"""

import logging
from datetime import datetime, timezone
from functools import lru_cache
from typing import TypeVar

import anthropic
from pydantic import BaseModel, ValidationError

from app import config
from app.agent.schemas import AgentRunMetadata

logger = logging.getLogger(__name__)

# Server-side refusal fallback: if the model declines on safety grounds, the API
# re-runs the request on a suitable fallback model inside the same call. Only sent
# for models that support it (see config.CLAUDE_USE_REFUSAL_FALLBACK).
FALLBACK_BETA = "server-side-fallback-2026-07-01"

T = TypeVar("T", bound=BaseModel)


class AgentError(RuntimeError):
    """The model call finished but did not produce a usable structured answer.

    `runs` holds the audit records of every Claude call made before the failure
    (including the failed one when it got a response), so a failed pipeline run
    can still be audited: those calls happened and were billed.
    """

    def __init__(self, message: str, runs: list[AgentRunMetadata] | None = None):
        super().__init__(message)
        self.runs = list(runs or [])


@lru_cache(maxsize=1)
def get_client() -> anthropic.Anthropic:
    # With no arguments the SDK reads ANTHROPIC_API_KEY from the environment.
    return anthropic.Anthropic()


def run_structured(
    *,
    agent: str,
    system: str,
    user_content: str,
    output_model: type[T],
    prompt_version: str,
    client: anthropic.Anthropic | None = None,
) -> tuple[T, AgentRunMetadata]:
    client = client or get_client()
    started = datetime.now(timezone.utc)
    fallback = {"betas": [FALLBACK_BETA], "fallbacks": "default"} if config.CLAUDE_USE_REFUSAL_FALLBACK else {}

    try:
        with client.beta.messages.stream(
            model=config.CLAUDE_MODEL,
            max_tokens=config.CLAUDE_MAX_TOKENS,
            system=system,
            messages=[{"role": "user", "content": user_content}],
            output_config={
                "effort": config.AGENT_EFFORT[agent],
                "format": {"type": "json_schema", "schema": anthropic.transform_schema(output_model)},
            },
            **fallback,
        ) as stream:
            response = stream.get_final_message()
    except TypeError as exc:
        # The SDK signals "no credentials found" with a TypeError, not an API error.
        if "authentication" not in str(exc):
            raise
        raise AgentError("No Anthropic credentials: set ANTHROPIC_API_KEY in .env (or run `ant auth login`)") from exc

    metadata = AgentRunMetadata(
        agent=agent,
        model=response.model,  # may differ from the configured model if a fallback served the request
        prompt_version=prompt_version,
        request_id=getattr(response, "_request_id", None),
        stop_reason=response.stop_reason,
        input_tokens=response.usage.input_tokens,
        output_tokens=response.usage.output_tokens,
        started_at=started,
        finished_at=datetime.now(timezone.utc),
    )
    logger.info("%s run: %s", agent, metadata.model_dump_json())

    # Check why the model stopped before trusting anything it wrote.
    if response.stop_reason == "refusal":
        raise AgentError(f"{agent}: model refused the request (request_id={metadata.request_id})", [metadata])
    if response.stop_reason == "max_tokens":
        raise AgentError(f"{agent}: output hit max_tokens ({config.CLAUDE_MAX_TOKENS}) and is incomplete "
                         f"(request_id={metadata.request_id})", [metadata])

    # Read content blocks by type: the response may start with thinking blocks.
    text = next((block.text for block in response.content if block.type == "text"), None)
    if not text:
        raise AgentError(f"{agent}: no structured output returned (stop_reason={response.stop_reason})", [metadata])
    try:
        return output_model.model_validate_json(text), metadata
    except ValidationError as exc:
        raise AgentError(f"{agent}: output did not match the {output_model.__name__} schema: {exc}", [metadata]) from exc

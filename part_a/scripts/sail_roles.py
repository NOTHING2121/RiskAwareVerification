"""ToolSandbox roles backed by OpenAI-compatible APIs (Sail Research or OpenAI).

* `make_agent(model)` -> main agent (e.g. Sail `deepseek-ai/DeepSeek-V4.1-Flash-1017`)
* `make_user(model)`  -> user simulator (`gpt-*` -> OpenAI, anything else -> Sail)

Differences from ToolSandbox's stock OpenAI roles:
  * base_url / api_key chosen per provider (keys come from env: SAIL_API_KEY, OPENAI_API_KEY)
  * our own httpx client (the pinned openai SDK breaks with new httpx: "proxies")
  * temperature 0 (+ seed) for reproducibility, as Research Plan C4 asks
  * retries on 503 / rate limit / connection errors (Sail returns 503 when out of capacity)
"""

from __future__ import annotations

import os
import re
from typing import Any, Iterable, Union, cast

import httpx
import openai
from openai import NotGiven, OpenAI
from openai.types.chat import ChatCompletion, ChatCompletionMessageParam, ChatCompletionToolParam
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_random_exponential

from tool_sandbox.common.utils import all_logging_disabled
from tool_sandbox.roles.openai_api_agent import OpenAIAPIAgent
from tool_sandbox.roles.openai_api_user import OpenAIAPIUser

SAIL_BASE_URL = "https://api.sailresearch.com/v1"
OPENAI_BASE_URL = "https://api.openai.com/v1"
SEED = 0

RETRYABLE = (
    openai.InternalServerError,  # includes Sail 503 model_capacity_unavailable
    openai.RateLimitError,
    openai.APIConnectionError,
    openai.APITimeoutError,
)


def make_client(model: str) -> OpenAI:
    if model.startswith("gpt-"):
        base_url, env = OPENAI_BASE_URL, "OPENAI_API_KEY"
    else:
        base_url, env = SAIL_BASE_URL, "SAIL_API_KEY"
    key = os.environ.get(env)
    if not key:
        raise RuntimeError(f"{env} is not set (needed for model {model})")
    return OpenAI(base_url=base_url, api_key=key, http_client=httpx.Client(timeout=600))


def _create(client: OpenAI, model: str, messages: Any, tools: Any) -> ChatCompletion:
    # Sail rejects `seed` (400 unsupported_feature); only OpenAI gets it.
    extra = {"seed": SEED} if model.startswith("gpt-") else {}
    with all_logging_disabled():
        response = client.chat.completions.create(
            model=model,
            messages=cast(list[ChatCompletionMessageParam], messages),
            tools=tools,
            temperature=0,
            **extra,
        )
    # ToolSandbox turns the tool-call id into a Python variable name
    # (`<id>_parameters = {...}`). Sail ids contain '-', which is a SyntaxError,
    # so make them valid identifiers. Later turns echo the sanitized id back.
    for choice in response.choices:
        for tc in choice.message.tool_calls or []:
            tc.id = re.sub(r"\W", "_", tc.id)
    return response


_retry = retry(
    wait=wait_random_exponential(multiplier=2, max=60),
    stop=stop_after_attempt(8),
    retry=retry_if_exception_type(RETRYABLE),
    reraise=True,
)


class APIAgent(OpenAIAPIAgent):
    def __init__(self, model: str) -> None:  # noqa: D107 — skip parent's hard-coded client
        self.model_name = model
        self.openai_client = make_client(model)

    @_retry
    def model_inference(
        self,
        openai_messages: list[dict[str, Any]],
        openai_tools: Union[Iterable[ChatCompletionToolParam], NotGiven],
    ) -> ChatCompletion:
        return _create(self.openai_client, self.model_name, openai_messages, openai_tools)


class APIUser(OpenAIAPIUser):
    def __init__(self, model: str) -> None:  # noqa: D107
        self.model_name = model
        self.openai_client = make_client(model)

    @_retry
    def model_inference(
        self,
        openai_messages: list[dict[str, Any]],
        openai_tools: Union[Iterable[ChatCompletionToolParam], NotGiven],
    ) -> ChatCompletion:
        return _create(self.openai_client, self.model_name, openai_messages, openai_tools)


def make_agent(model: str) -> APIAgent:
    return APIAgent(model)


def make_user(model: str) -> APIUser:
    return APIUser(model)

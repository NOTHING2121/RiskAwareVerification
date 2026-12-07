"""Part B's Qwen diagnostic, using the exact Part A q1 messages and decoding settings."""

import os
import sys
import time
from functools import lru_cache
from pathlib import Path

import httpx
from openai import OpenAI

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "part_a/finetune"))
from prompt_q1 import (
    HOOK_CATEGORIES,
    OUTPUT_KEYS,
    PROMPT_VERSION,
    build_messages,
    parse_output,
)

QWEN = "q1-lora-v1"
KIMI = "moonshotai/Kimi-K3.1-Pro"
MAX_TOKENS = {QWEN: 512, KIMI: 4096}


@lru_cache
def client(model):
    if model == QWEN:
        base_url = os.environ["QWEN_BASE_URL"].rstrip("/")
        key = "not-needed"
    elif model == KIMI:
        base_url = "https://api.sailresearch.com/v1"
        key = os.environ["SAIL_API_KEY"]
    else:
        raise ValueError(f"Unknown q1 model {model}")
    return OpenAI(base_url=base_url, api_key=key, http_client=httpx.Client(timeout=600))


@lru_cache
def private_service():
    import modal

    return modal.Cls.from_name("risk-aware-part-b-q1", "Diagnostic")()


def review_messages(hook, messages, model):
    started = time.monotonic()
    options = (
        {"extra_body": {"chat_template_kwargs": {"enable_thinking": False}}}
        if model == QWEN
        else {}
    )
    if model == QWEN and not os.environ.get("QWEN_BASE_URL"):
        from openai.types.chat import ChatCompletion

        response = ChatCompletion.model_validate(
            private_service().complete.remote(messages)
        )
    else:
        response = client(model).chat.completions.create(
            model=model,
            messages=messages,
            temperature=0,
            max_tokens=MAX_TOKENS[model],
            **options,
        )
    raw = response.choices[0].message.content or ""
    obj = parse_output(raw)
    valid = (
        obj is not None
        and isinstance(obj.get("error_flag"), bool)
        and (not obj["error_flag"] or obj.get("category") in HOOK_CATEGORIES[hook])
    )
    verdict = {k: None for k in OUTPUT_KEYS}
    verdict["error_flag"] = False
    if valid and obj["error_flag"]:
        verdict.update({k: obj.get(k) for k in OUTPUT_KEYS})
    details = getattr(response.usage, "prompt_tokens_details", None)
    if isinstance(details, dict):
        cached = details.get("cached_tokens")
    else:
        cached = getattr(details, "cached_tokens", None)
    return dict(
        **verdict,
        model=model,
        prompt_version=PROMPT_VERSION,
        raw={
            "text": raw,
            "finish_reason": response.choices[0].finish_reason,
            "notes": [] if valid else ["invalid output"],
        },
        cost={
            "input_tokens": response.usage.prompt_tokens,
            "output_tokens": response.usage.completion_tokens,
            "cached_input_tokens": cached,
            "latency_ms": round((time.monotonic() - started) * 1000),
            "calls": 1,
        },
    )


def diagnose(hook, event_context):
    messages = build_messages(
        hook,
        event_context["context"],
        event_context["proposed"],
        event_context["tools"],
        event_context.get("tier0"),
    )
    return review_messages(hook, messages, QWEN)

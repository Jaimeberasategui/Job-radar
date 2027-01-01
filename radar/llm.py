"""Thin wrapper around the Claude API for the radar's judgement steps.

Every call asks for JSON that matches a schema (structured outputs), streams so long answers don't time out,
and opts into server-side fallbacks so a classifier decline is retried on Anthropic's recommended model.
Credentials: `ant auth login`, or ANTHROPIC_API_KEY in .env.
"""

import base64
import json
import os
import sys
from pathlib import Path

import anthropic

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "engine"))
import costs  # noqa: E402

MODEL = os.environ.get("RADAR_MODEL", "claude-opus-5-5")
PICK_MODEL = os.environ.get("RADAR_PICK_MODEL", "claude-sonnet-5-5")  # for choosing the jobs and tailoring: as good as Opus here, half the price
SMALL_MODEL = os.environ.get("RADAR_SMALL_MODEL", "claude-haiku-5-5")  # for simple sorting, like classifying companies
# USD per million tokens: input, output, cache write (5 min), cache read. https://platform.claude.com/docs/en/about-claude/pricing
PRICES = {
    "claude-opus-5-5": (4, 20, 5, 0.20),
    "claude-sonnet-5-5": (2, 10, 2.5, 0.10),
    "claude-haiku-5-5": (0.10, 0.50, 0.125, 0.01),
    "claude-fable-5-2": (8, 40, 10, 0.20),
    "claude-opus-4-8": (5, 25, 6.25, 0.50),
    "claude-opus-5": (5, 25, 6.25, 0.50),
}
WEB_SEARCH_USD = 0.01  # each
DATA_DIR = None  # set by the commands: where this person's costs are recorded
_client = None


class LLMError(RuntimeError):
    pass


def client():
    global _client
    if _client is None:
        _client = anthropic.Anthropic()
    return _client


def pdf_block(path):
    data = base64.standard_b64encode(open(path, "rb").read()).decode()
    return {"type": "document", "source": {"type": "base64", "media_type": "application/pdf", "data": data}}


def record(msg, label):
    """Work out what an answer cost, print it and keep it. Called before any check: a failed answer is billed too."""
    u = msg.usage
    model = max((m for m in PRICES if msg.model.startswith(m)), key=len, default="claude-opus-5-5")
    write, read = u.cache_creation_input_tokens or 0, u.cache_read_input_tokens or 0
    sent = u.input_tokens + write + read
    p_in, p_out, p_write, p_read = PRICES[model]
    long = 5 if model == "claude-haiku-5-5" and sent > 100_000 else 1  # Haiku's price for long prompts
    searches = getattr(getattr(u, "server_tool_use", None), "web_search_requests", 0) or 0
    usd = (u.input_tokens * p_in + u.output_tokens * p_out + write * p_write + read * p_read) * long / 1e6
    usd += searches * WEB_SEARCH_USD
    print(
        f"  [{label}] {sent:,} in / {u.output_tokens:,} out tokens" + (f", {searches} web searches" if searches else "") + f", about ${usd:.3f} ({msg.model})"
    )
    if DATA_DIR:
        costs.add(DATA_DIR, label, usd, model=msg.model)
    return usd


def ask_json(system, content, schema, effort="high", max_tokens=32000, label="call", model=None):
    """One request, JSON out. `content` is a string or a list of content blocks."""
    model = model or MODEL
    extra = {} if "haiku" in model else {"betas": ["server-side-fallback-2026-07-01"], "fallbacks": "default"}
    if isinstance(content, str):
        content = [{"type": "text", "text": content}]
    try:
        with client().beta.messages.stream(
            model=model,
            max_tokens=max_tokens,
            system=system,
            messages=[{"role": "user", "content": content}],
            output_config={"effort": effort, "format": {"type": "json_schema", "schema": schema}},
            **extra,
        ) as stream:
            msg = stream.get_final_message()
    except anthropic.AuthenticationError:
        raise LLMError("Claude API sign-in failed. Run `ant auth login` or set ANTHROPIC_API_KEY in .env.") from None
    except anthropic.RateLimitError:
        raise LLMError("Claude API rate limit reached after retries. Wait a minute and run again.") from None
    except anthropic.APIStatusError as e:
        raise LLMError(f"Claude API error {e.status_code} during {label}: {e.message}") from e
    except anthropic.APIConnectionError:
        raise LLMError("Can't reach the Claude API. Check your internet connection.") from None
    record(msg, label)
    if msg.stop_reason == "refusal" and model != MODEL:  # last resort: ask the main model
        return ask_json(system, content, schema, effort, max_tokens, label)
    if msg.stop_reason == "refusal":
        cat = getattr(msg.stop_details, "category", None) if msg.stop_details else None
        raise LLMError(f"Claude declined the {label} step (category: {cat}).")
    if msg.stop_reason == "max_tokens":
        raise LLMError(f"The {label} answer was cut off at {max_tokens} tokens.")
    text = next((b.text for b in msg.content if b.type == "text"), "")
    try:
        return json.loads(text)
    except json.JSONDecodeError as e:
        raise LLMError(f"The {label} answer was not valid JSON: {e}") from e

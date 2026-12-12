"""Thin wrapper around the Claude API for the radar's judgement steps.

Every call asks for JSON that matches a schema (structured outputs), streams so long answers don't time out,
and opts into server-side fallbacks so a classifier decline is retried on Anthropic's recommended model.
Credentials: `ant auth login`, or ANTHROPIC_API_KEY in .env.
"""
import base64
import json
import os

import anthropic

MODEL = os.environ.get("RADAR_MODEL", "claude-opus-5-5")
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


def ask_json(system, content, schema, effort="high", max_tokens=32000, label="call"):
    """One request, JSON out. `content` is a string or a list of content blocks."""
    if isinstance(content, str):
        content = [{"type": "text", "text": content}]
    try:
        with client().beta.messages.stream(
            model=MODEL,
            max_tokens=max_tokens,
            system=system,
            messages=[{"role": "user", "content": content}],
            output_config={"effort": effort, "format": {"type": "json_schema", "schema": schema}},
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
        ) as stream:
            msg = stream.get_final_message()
    except anthropic.AuthenticationError:
        raise LLMError("Claude API sign-in failed. Run `ant auth login` or set ANTHROPIC_API_KEY in .env.")
    except anthropic.RateLimitError:
        raise LLMError("Claude API rate limit reached after retries. Wait a minute and run again.")
    except anthropic.APIStatusError as e:
        raise LLMError(f"Claude API error {e.status_code} during {label}: {e.message}")
    except anthropic.APIConnectionError:
        raise LLMError("Can't reach the Claude API. Check your internet connection.")
    if msg.stop_reason == "refusal":
        cat = getattr(msg.stop_details, "category", None) if msg.stop_details else None
        raise LLMError(f"Claude declined the {label} step (category: {cat}).")
    if msg.stop_reason == "max_tokens":
        raise LLMError(f"The {label} answer was cut off at {max_tokens} tokens.")
    text = next((b.text for b in msg.content if b.type == "text"), "")
    try:
        out = json.loads(text)
    except json.JSONDecodeError as e:
        raise LLMError(f"The {label} answer was not valid JSON: {e}")
    u = msg.usage
    usd = (u.input_tokens * 4 + u.output_tokens * 20) / 1e6  # Claude Opus 5.5 list price; an estimate
    print(f"  [{label}] {u.input_tokens:,} in / {u.output_tokens:,} out tokens, about ${usd:.3f}")
    return out

"""
Free-tier LLM access with automatic fallback.

complete_json(...) walks a chain of (provider, model) pairs. A model that is
rate-limited, overloaded, retired or returns unparseable output is put on a
cooldown and the next one is tried, so a single provider hiccup never stops the
pipeline. Both providers are called over plain HTTPS — no SDKs to break.
"""

from __future__ import annotations

import base64
import json
import logging
import re
import threading
import time
from dataclasses import dataclass

import requests

from stocksage import db
from stocksage.config import config
from stocksage.timeutil import ist_today

log = logging.getLogger(__name__)

GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"


class LLMError(RuntimeError):
    """Every model in the chain failed."""


@dataclass
class Attachment:
    mime: str
    data: bytes


class _Retryable(Exception):
    def __init__(self, msg: str, cooldown: float):
        super().__init__(msg)
        self.cooldown = cooldown


_cooldowns: dict[str, float] = {}
_last_errors: dict[str, str] = {}
_lock = threading.Lock()


def _key(provider: str, model: str) -> str:
    return f"{provider}:{model}"


def _cool(provider: str, model: str, seconds: float, reason: str) -> None:
    with _lock:
        _cooldowns[_key(provider, model)] = time.time() + seconds
        _last_errors[_key(provider, model)] = reason[:300]
    log.warning("LLM %s:%s cooling down %.0fs — %s", provider, model, seconds, reason[:160])


def _available(provider: str, model: str) -> bool:
    return config.llm_available(provider) and _cooldowns.get(_key(provider, model), 0) < time.time()


def _record(provider: str, model: str, ok: bool, tokens: int = 0) -> None:
    try:
        with db.connect() as conn:
            conn.execute(
                """INSERT INTO llm_usage (day, provider, model, requests, failures, tokens)
                   VALUES (?, ?, ?, 1, ?, ?)
                   ON CONFLICT(day, provider, model) DO UPDATE SET
                     requests = llm_usage.requests + 1,
                     failures = llm_usage.failures + excluded.failures,
                     tokens = llm_usage.tokens + excluded.tokens""",
                (ist_today().isoformat(), provider, model, 0 if ok else 1, tokens),
            )
    except Exception:  # usage stats must never break a call
        pass


# ─────────────────────────────────────────────────────────────────────────────
# JSON extraction
# ─────────────────────────────────────────────────────────────────────────────

def parse_json(text: str):
    text = (text or "").strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.I).strip()
    try:
        return json.loads(text)
    except ValueError:
        pass
    # First balanced-looking object/array in the text.
    for open_c, close_c in (("{", "}"), ("[", "]")):
        start, end = text.find(open_c), text.rfind(close_c)
        if start != -1 and end > start:
            try:
                return json.loads(text[start:end + 1])
            except ValueError:
                continue
    raise ValueError("no JSON found in model output")


# ─────────────────────────────────────────────────────────────────────────────
# Providers
# ─────────────────────────────────────────────────────────────────────────────

def _retry_after(resp: requests.Response, default: float) -> float:
    try:
        return max(5.0, float(resp.headers.get("retry-after", default)))
    except ValueError:
        return default


def _call_groq(model: str, system: str, user: str, max_tokens: int, temperature: float,
               attachments: list[Attachment]) -> tuple[str, int]:
    if attachments:
        raise _Retryable("groq chain entry has no vision support", 0)
    body = {
        "model": model,
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        "temperature": temperature,
        "max_completion_tokens": max_tokens,
        "response_format": {"type": "json_object"},
    }
    if "gpt-oss" in model:
        body["reasoning_effort"] = "low"        # keeps reasoning tokens (and TPM use) small
    elif "qwen" in model:
        body["reasoning_effort"] = "none"
    resp = requests.post(GROQ_URL, json=body, timeout=90,
                         headers={"Authorization": f"Bearer {config.groq_api_key}"})
    if resp.status_code == 400 and "reasoning" in resp.text:
        body.pop("reasoning_effort", None)       # model doesn't accept the knob
        resp = requests.post(GROQ_URL, json=body, timeout=90,
                             headers={"Authorization": f"Bearer {config.groq_api_key}"})
    if resp.status_code == 429:
        daily = "per day" in resp.text or "RPD" in resp.text or "TPD" in resp.text
        raise _Retryable(f"429 {resp.text[:200]}", _retry_after(resp, 3600 if daily else 60))
    if resp.status_code in (404, 410) or "decommissioned" in resp.text:
        raise _Retryable(f"model unavailable: {resp.text[:200]}", 24 * 3600)
    if resp.status_code == 413 or "reduce your message size" in resp.text or "Request too large" in resp.text:
        raise _Retryable("request too large for this model's free-tier limit", 0)  # no cooldown
    if resp.status_code >= 500:
        raise _Retryable(f"{resp.status_code} server error", 120)
    if resp.status_code != 200:
        raise _Retryable(f"{resp.status_code} {resp.text[:200]}", 300)
    data = resp.json()
    text = data["choices"][0]["message"].get("content") or ""
    return text, int(data.get("usage", {}).get("total_tokens", 0))


def _call_gemini(model: str, system: str, user: str, max_tokens: int, temperature: float,
                 attachments: list[Attachment]) -> tuple[str, int]:
    parts: list[dict] = [{"text": user}]
    for a in attachments:
        parts.append({"inline_data": {"mime_type": a.mime, "data": base64.b64encode(a.data).decode()}})
    body = {
        "system_instruction": {"parts": [{"text": system}]},
        "contents": [{"role": "user", "parts": parts}],
        "generationConfig": {
            "temperature": temperature,
            "maxOutputTokens": max_tokens,
            "responseMimeType": "application/json",
        },
    }
    resp = requests.post(GEMINI_URL.format(model=model), json=body, timeout=150,
                         params={"key": config.gemini_api_key})
    if resp.status_code == 429:
        raise _Retryable(f"429 {resp.text[:200]}", 120)
    if resp.status_code in (404, 410):
        raise _Retryable(f"model unavailable: {resp.text[:200]}", 24 * 3600)
    if resp.status_code >= 500:
        raise _Retryable(f"{resp.status_code} {resp.text[:120]}", 120)
    if resp.status_code != 200:
        raise _Retryable(f"{resp.status_code} {resp.text[:200]}", 300)
    data = resp.json()
    cands = data.get("candidates") or []
    if not cands:
        raise _Retryable(f"no candidates (blocked?) {str(data.get('promptFeedback'))[:120]}", 30)
    text = "".join(p.get("text", "") for p in cands[0].get("content", {}).get("parts", [])
                   if not p.get("thought"))
    return text, int(data.get("usageMetadata", {}).get("totalTokenCount", 0))


_PROVIDERS = {"groq": _call_groq, "gemini": _call_gemini}


# ─────────────────────────────────────────────────────────────────────────────
# Public API
# ─────────────────────────────────────────────────────────────────────────────

def complete_json(system: str, user: str, *, task: str = "text", max_tokens: int = 1500,
                  temperature: float = 0.1, attachments: list[Attachment] | None = None,
                  validate=None):
    """
    Ask the first available model for a JSON answer.

    task: "text", "document" (long inputs) or "vision" (used automatically with attachments).
    validate: optional callable(result) that raises ValueError on a bad shape;
              the next model is tried if it does.
    Returns (result, "provider:model").
    """
    attachments = attachments or []
    if task == "vision" or attachments:
        chain = config.vision_chain
    elif task == "document":
        # Long inputs: Gemini's free tier accepts big prompts; Groq's per-minute token cap doesn't.
        chain = config.vision_chain[::-1] + [c for c in config.text_chain if c not in config.vision_chain]
    else:
        chain = config.text_chain
    errors = []
    for provider, model in chain:
        if provider not in _PROVIDERS:
            continue
        if not _available(provider, model):
            continue
        try:
            text, tokens = _PROVIDERS[provider](model, system, user, max_tokens, temperature, attachments)
            result = parse_json(text)
            if validate:
                validate(result)
            _record(provider, model, True, tokens)
            return result, f"{provider}:{model}"
        except _Retryable as e:
            _record(provider, model, False)
            if e.cooldown:
                _cool(provider, model, e.cooldown, str(e))
            errors.append(f"{provider}:{model} → {e}")
        except requests.Timeout:
            _record(provider, model, False)
            _cool(provider, model, 180, "timeout")
            errors.append(f"{provider}:{model} → timeout")
        except (ValueError, KeyError, TypeError) as e:
            # Bad/odd output: don't cool the model for long, just move on.
            _record(provider, model, False)
            _cool(provider, model, 10, f"bad output: {e}")
            errors.append(f"{provider}:{model} → bad output: {e}")
        except requests.RequestException as e:
            _record(provider, model, False)
            _cool(provider, model, 60, f"network: {e}")
            errors.append(f"{provider}:{model} → network error")
    if not errors:
        raise LLMError("No AI provider configured or all models are cooling down. "
                       "Add GROQ_API_KEY and/or GEMINI_API_KEY to .env.")
    raise LLMError("All AI models failed: " + " | ".join(errors[-4:]))


def any_configured() -> bool:
    return bool(config.groq_api_key or config.gemini_api_key)


def status() -> dict:
    now = time.time()
    chains = {}
    for name, chain in (("text", config.text_chain), ("vision", config.vision_chain)):
        chains[name] = [{
            "provider": p, "model": m,
            "configured": config.llm_available(p),
            "cooling_down_s": max(0, round(_cooldowns.get(_key(p, m), 0) - now)),
            "last_error": _last_errors.get(_key(p, m)),
        } for p, m in chain]
    usage = db.query("SELECT provider, model, requests, failures, tokens FROM llm_usage WHERE day = ? "
                     "ORDER BY requests DESC", (ist_today().isoformat(),))
    return {"chains": chains, "usage_today": usage}

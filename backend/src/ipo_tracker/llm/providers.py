"""One interface over Anthropic and OpenRouter: give it a schema and inputs, get validated data back.

Answers are cached by (task, model, prompt, schema, input), so the same document is never paid for
twice and always yields the same facts until you change the model.
"""
from __future__ import annotations

import base64
import hashlib
import json
from dataclasses import dataclass

import anthropic
import httpx
from pydantic import BaseModel, ValidationError

from ..config import Settings, now, secret
from ..db import get_meta, get_settings, set_meta

OPENROUTER = "https://openrouter.ai/api/v1"
MAX_TOKENS = 16000
# USD per million tokens (input, output). Only used to track spend.
ANTHROPIC_PRICES = {"claude-opus-5-5": (4, 20), "claude-sonnet-5-5": (2, 10), "claude-haiku-5-5": (.1, .5),
                    "claude-fable-5-2": (8, 40), "claude-opus-5": (5, 25), "claude-sonnet-5": (2, 10)}
SERVER_FALLBACK = {"claude-opus-5-5", "claude-opus-5", "claude-sonnet-5-5", "claude-fable-5-2"}


class Unavailable(RuntimeError):
    """The model could not be used: no key, over budget, refusal, bad reply or API error."""


@dataclass
class Reply:
    data: dict
    tokens_in: int
    tokens_out: int
    usd: float


def strict_schema(schema: type[BaseModel]) -> dict:
    """Pydantic schema with every field required and no extras, as strict modes expect."""
    def walk(node):
        if isinstance(node, dict):
            node.pop("default", None)
            if node.get("type") == "object" and "properties" in node:
                node["required"] = list(node["properties"])
                node["additionalProperties"] = False
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)
        return node
    return walk(schema.model_json_schema())


def spent_this_month(db) -> float:
    month = now().strftime("%Y-%m")
    return sum(c.get("usd") or 0 for c in db.llm_calls.find({"ts": {"$gte": month}}, {"usd": 1}))


def key_name(provider: str) -> str:
    return {"anthropic": "ANTHROPIC_API_KEY", "openrouter": "OPENROUTER_API_KEY"}[provider]


def check_ready(db, task: str, cfg: Settings | None = None) -> None:
    """Cheap test before downloading large files."""
    cfg = cfg or get_settings(db)
    if not cfg.ai_enabled:
        raise Unavailable("AI reading is switched off")
    provider = cfg.models[task].provider
    if not secret(key_name(provider)):
        raise Unavailable(f"{key_name(provider)} is not set")
    if spent_this_month(db) >= cfg.monthly_llm_budget_usd:
        raise Unavailable("monthly AI budget reached")


# ---------- Anthropic ----------

def _anthropic(model: str, system: str, text: str, pdfs: list[bytes], schema, effort: str) -> Reply:
    content: list[dict] = [{"type": "document", "source": {
        "type": "base64", "media_type": "application/pdf", "data": base64.standard_b64encode(b).decode()}} for b in pdfs]
    content.append({"type": "text", "text": text})
    extra: dict = {}
    if model in SERVER_FALLBACK:
        extra = {"betas": ["server-side-fallback-2026-07-01"], "fallbacks": "default"}
    if "haiku-4" not in model:
        extra["output_config"] = {"effort": effort}
    try:
        r = anthropic.Anthropic(api_key=secret("ANTHROPIC_API_KEY"), timeout=600).beta.messages.parse(
            model=model, max_tokens=MAX_TOKENS, system=system, output_format=schema,
            messages=[{"role": "user", "content": content}], **extra)
    except anthropic.AuthenticationError as e:
        raise Unavailable("Anthropic rejected the API key") from e
    except anthropic.RateLimitError as e:
        raise Unavailable("Anthropic rate limit") from e
    except anthropic.APIStatusError as e:
        raise Unavailable(f"Anthropic error {e.status_code}: {str(e)[:150]}") from e
    except anthropic.APIConnectionError as e:
        raise Unavailable("could not reach Anthropic") from e
    except (ValidationError, anthropic.AnthropicError) as e:
        raise Unavailable(f"unusable reply from {model}: {type(e).__name__}") from e
    u = r.usage
    tin = u.input_tokens + (u.cache_creation_input_tokens or 0) + (u.cache_read_input_tokens or 0)
    pin, pout = ANTHROPIC_PRICES.get(model, (10, 50))      # unknown model: assume expensive
    if model == "claude-haiku-5-5" and tin > 100_000:
        pin, pout = .5, 2.5
    usd = (tin * pin + u.output_tokens * pout) / 1e6
    if r.stop_reason != "end_turn" or r.parsed_output is None:
        raise Paid(f"{model} stopped early: {r.stop_reason}", tin, u.output_tokens, usd)
    return Reply(r.parsed_output.model_dump(), tin, u.output_tokens, usd)


class Paid(Unavailable):
    """A failure that still cost money."""
    def __init__(self, msg, tokens_in, tokens_out, usd):
        super().__init__(msg)
        self.tokens_in, self.tokens_out, self.usd = tokens_in, tokens_out, usd


# ---------- OpenRouter ----------

def openrouter_models(db) -> dict[str, dict]:
    """Models that support strict JSON output, refreshed daily."""
    cached = get_meta(db, "openrouter_models")
    if cached and cached["day"] == now().date().isoformat():
        return {m["id"]: m for m in cached["models"]}
    try:
        r = httpx.get(f"{OPENROUTER}/models", timeout=30)
        r.raise_for_status()
        rows = r.json()["data"]
    except (httpx.HTTPError, ValueError, KeyError) as e:
        if cached:
            return {m["id"]: m for m in cached["models"]}
        raise Unavailable("could not read OpenRouter's model list") from e
    models = [dict(id=m["id"], name=m.get("name", m["id"]), context=m.get("context_length") or 0,
                   usd_in=float(m["pricing"]["prompt"]) * 1e6, usd_out=float(m["pricing"]["completion"]) * 1e6,
                   params=[p for p in ("temperature", "seed") if p in m["supported_parameters"]],
                   pdf="file" in (m["architecture"].get("input_modalities") or []))
              for m in rows if "structured_outputs" in m.get("supported_parameters", [])
              and "text" in (m["architecture"].get("output_modalities") or []) and not m["id"].endswith(":batch")]
    set_meta(db, "openrouter_models", {"day": now().date().isoformat(), "models": models})
    return {m["id"]: m for m in models}


def openrouter_body(info: dict, system: str, text: str, pdfs: list[bytes], schema) -> dict:
    content: list[dict] = [{"type": "text", "text": text}]
    content += [{"type": "file", "file": {"filename": f"document-{n}.pdf", "file_data":
                 "data:application/pdf;base64," + base64.standard_b64encode(b).decode()}} for n, b in enumerate(pdfs, 1)]
    body = {"model": info["id"], "max_tokens": MAX_TOKENS,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": content}],
            "provider": {"require_parameters": True},
            "response_format": {"type": "json_schema", "json_schema": {
                "name": schema.__name__, "strict": True, "schema": strict_schema(schema)}}}
    if "temperature" in info["params"]:
        body["temperature"] = 0
    if "seed" in info["params"]:
        body["seed"] = 7
    if pdfs:    # anchor letters are scans, so models without PDF support need OCR
        body["plugins"] = [{"id": "file-parser", "pdf": {"engine": "native" if info["pdf"] else "mistral-ocr"}}]
    return body


def _openrouter(db, model: str, system: str, text: str, pdfs: list[bytes], schema) -> Reply:
    info = openrouter_models(db).get(model)
    if not info:
        raise Unavailable(f"{model} is not on OpenRouter or lacks strict JSON output")
    try:
        r = httpx.post(f"{OPENROUTER}/chat/completions", timeout=600, json=openrouter_body(info, system, text, pdfs, schema),
                       headers={"Authorization": f"Bearer {secret('OPENROUTER_API_KEY')}"})
        d = r.json()
    except (httpx.HTTPError, ValueError) as e:
        raise Unavailable(f"could not reach OpenRouter ({type(e).__name__})") from e
    if r.status_code != 200 or "error" in d:
        raise Unavailable(f"OpenRouter error {r.status_code}: {str((d.get('error') or {}).get('message', ''))[:150]}")
    u = d.get("usage") or {}
    tin, tout = u.get("prompt_tokens", 0), u.get("completion_tokens", 0)
    usd = u["cost"] if u.get("cost") is not None else (tin * info["usd_in"] + tout * info["usd_out"]) / 1e6
    choice = d["choices"][0]
    try:
        if choice.get("finish_reason") != "stop":
            raise ValueError(choice.get("finish_reason"))
        data = schema.model_validate_json(choice["message"]["content"]).model_dump()
    except (ValueError, KeyError, TypeError) as e:     # pydantic's ValidationError is a ValueError
        raise Paid(f"unusable reply from {model}: {str(e)[:120]}", tin, tout, usd) from e
    return Reply(data, tin, tout, usd)


# ---------- entry point ----------

def ask(db, task: str, schema: type[BaseModel], system: str, text: str, pdfs: list[bytes] = (), effort: str = "medium",
        subject: str = "", fresh: bool = False) -> dict:
    cfg = get_settings(db)
    choice = cfg.models[task]
    h = hashlib.sha256(json.dumps([task, choice.provider, choice.model, system, text, effort, strict_schema(schema)],
                                  sort_keys=True, ensure_ascii=False).encode())
    for b in pdfs:
        h.update(hashlib.sha256(b).digest())
    key = h.hexdigest()
    if not fresh and (hit := db.llm_calls.find_one({"_id": key, "result": {"$ne": None}})):
        return hit["result"]
    check_ready(db, task, cfg)
    row = dict(ts=now().isoformat(), task=task, subject=subject, provider=choice.provider, model=choice.model)
    try:
        if choice.provider == "anthropic":
            reply = _anthropic(choice.model, system, text, list(pdfs), schema, effort)
        else:
            reply = _openrouter(db, choice.model, system, text, list(pdfs), schema)
    except Paid as e:
        db.llm_calls.insert_one(row | dict(result=None, error=str(e), tokens_in=e.tokens_in, tokens_out=e.tokens_out, usd=e.usd))
        raise
    except Unavailable as e:
        db.llm_calls.insert_one(row | dict(result=None, error=str(e), tokens_in=0, tokens_out=0, usd=0))
        raise
    db.llm_calls.replace_one({"_id": key}, row | dict(_id=key, result=reply.data, error=None, tokens_in=reply.tokens_in,
                                                       tokens_out=reply.tokens_out, usd=reply.usd), upsert=True)
    return reply.data

"""OpenRouter client (GW-04..10): OpenAI-compatible chat completions with model fallbacks, tool calls, streamed text, structured output, retries and cost capture."""
from __future__ import annotations

import asyncio
import hashlib
import json
import random
import time
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

import httpx

from app.ai import config
from app.core.config import settings


class LLMError(Exception):
    def __init__(self, message: str, status: int | None = None, retryable: bool = False, request_id: str | None = None):
        super().__init__(message)
        self.message, self.status, self.retryable, self.request_id = message, status, retryable, request_id


class BudgetExceeded(LLMError):
    pass


@dataclass
class LLMResponse:
    text: str = ""
    tool_calls: list[dict] = field(default_factory=list)   # [{id, name, arguments: dict, raw: str}]
    model: str | None = None
    provider: str | None = None
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cached_tokens: int = 0
    reasoning_tokens: int = 0
    cost_usd: float = 0.0
    ttft_ms: int | None = None
    latency_ms: int = 0
    finish_reason: str | None = None
    request_id: str | None = None


def prompt_hash(messages: list[dict]) -> str:
    return hashlib.sha256(json.dumps(messages[:1], sort_keys=True, default=str).encode()).hexdigest()[:12]


_PARAMS_CACHE: dict = {}                       # model slug -> supported parameters, from OpenRouter's public model list
_OPTIONAL = ("temperature",)                    # settings we can drop without changing what the agent asks for


class OpenRouterClient:
    default_transport: httpx.AsyncBaseTransport | None = None      # tests point this at a fake provider

    def __init__(self, transport: httpx.AsyncBaseTransport | None = None):
        self._transport = transport or OpenRouterClient.default_transport

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {settings.openrouter_api_key}", "HTTP-Referer": settings.openrouter_app_url, "X-Title": settings.openrouter_app_title, "Content-Type": "application/json"}

    def build_body(self, role_name: str, messages: list[dict], tools: list[dict] | None, schema: dict | None, user_hash: str, stream: bool = True, model_override: str | None = None) -> dict:
        r = config.role(role_name)
        chain = [model_override or r["model"], *([] if model_override else r.get("fallbacks", []))]
        pol = config.provider_policy()
        body: dict[str, Any] = {"model": chain[0], "models": chain, "messages": messages, "temperature": r.get("temperature", 0.2), "max_tokens": r.get("max_tokens", 2000), "stream": stream,
                                "usage": {"include": True}, "user": user_hash}
        prov = {"require_parameters": bool(pol.get("require_parameters", True)), "allow_fallbacks": bool(pol.get("allow_fallbacks", True))}
        if pol.get("data_collection"):
            prov["data_collection"] = pol["data_collection"]
        if pol.get("zdr"):
            prov["zdr"] = True
        if pol.get("sort"):
            prov["sort"] = pol["sort"]
        body["provider"] = prov
        if tools:
            body["tools"] = tools
            body["tool_choice"] = "auto"
        if schema:
            body["response_format"] = {"type": "json_schema", "json_schema": {"name": schema["name"], "strict": True, "schema": schema["schema"]}}
        return body

    async def _fit_parameters(self, body: dict) -> None:
        """Some models refuse optional settings (Claude Haiku 5.5 takes no temperature). With require_parameters on, OpenRouter would then skip the model
        and silently answer with a fallback, so drop what the primary model does not list. The public model list is cached for an hour; if it cannot be read, the body is sent as is."""
        now = time.time()
        if now - _PARAMS_CACHE.get("_at", 0) > 3600:
            try:
                _PARAMS_CACHE.clear()
                _PARAMS_CACHE.update({m["id"]: set(m.get("supported_parameters") or []) for m in await self.list_models()})
            except Exception:  # noqa: BLE001  (offline, blocked in tests, or OpenRouter down: keep the body)
                pass
            _PARAMS_CACHE["_at"] = now
        sup = _PARAMS_CACHE.get(body.get("model"))
        if isinstance(sup, set) and sup:
            for opt in _OPTIONAL:
                if opt in body and opt not in sup:
                    body.pop(opt)

    async def complete(self, body: dict, on_text: Callable[[str], Awaitable[None]] | None = None, cancelled: Callable[[], bool] | None = None) -> LLMResponse:
        """One request with retries on 408/429/5xx and network errors (GW-09). 4xx other than those are never retried."""
        await self._fit_parameters(body)
        last: LLMError | None = None
        for attempt in range(3):
            try:
                return await self._once(body, on_text, cancelled)
            except LLMError as e:
                last = e
                if not e.retryable or attempt == 2:
                    raise
                await asyncio.sleep(min(8.0, (2 ** attempt)) + random.random() * 0.4)
            except (httpx.TransportError, httpx.TimeoutException) as e:
                last = LLMError(f"Network error talking to OpenRouter: {type(e).__name__}", retryable=True)
                if attempt == 2:
                    raise last from e
                await asyncio.sleep(min(8.0, (2 ** attempt)) + random.random() * 0.4)
        raise last or LLMError("The model request failed.")

    async def _once(self, body: dict, on_text: Callable[[str], Awaitable[None]] | None, cancelled: Callable[[], bool] | None) -> LLMResponse:
        url = settings.openrouter_base_url.rstrip("/") + "/chat/completions"
        t0 = time.perf_counter()
        resp = LLMResponse()
        calls: dict[int, dict] = {}
        timeout = httpx.Timeout(connect=10.0, read=120.0, write=30.0, pool=10.0)
        async with httpx.AsyncClient(timeout=timeout, transport=self._transport) as c:
            async with c.stream("POST", url, headers=self._headers(), json=body) as r:
                resp.request_id = r.headers.get("x-request-id") or r.headers.get("cf-ray")
                if r.status_code != 200:
                    text = (await r.aread()).decode("utf-8", "replace")[:600]
                    if r.status_code == 402:
                        raise BudgetExceeded("The OpenRouter account has no credits left. Add credits and try again.", 402, request_id=resp.request_id)
                    retry = r.status_code in (408, 429) or r.status_code >= 500
                    if retry and r.headers.get("retry-after", "").isdigit():
                        await asyncio.sleep(min(10, int(r.headers["retry-after"])))
                    raise LLMError(f"OpenRouter returned {r.status_code}: {text}", r.status_code, retry, resp.request_id)
                async for line in r.aiter_lines():
                    if cancelled and cancelled():
                        raise LLMError("Stopped by the user.", None, False)
                    if not line or line.startswith(":"):           # OpenRouter keep-alive comments
                        continue
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        break
                    try:
                        ch = json.loads(data)
                    except json.JSONDecodeError:
                        continue
                    if ch.get("error"):
                        e = ch["error"]
                        raise LLMError(f"The model provider reported: {e.get('message', e)}", e.get("code") if isinstance(e.get("code"), int) else None, retryable=True, request_id=resp.request_id)
                    resp.model = ch.get("model") or resp.model
                    resp.provider = ch.get("provider") or resp.provider
                    for choice in ch.get("choices") or []:
                        d = choice.get("delta") or {}
                        if d.get("content"):
                            if resp.ttft_ms is None:
                                resp.ttft_ms = int((time.perf_counter() - t0) * 1000)
                            resp.text += d["content"]
                            if on_text:
                                await on_text(d["content"])
                        for tc in d.get("tool_calls") or []:
                            slot = calls.setdefault(tc.get("index", 0), {"id": "", "name": "", "raw": ""})
                            slot["id"] = tc.get("id") or slot["id"]
                            fn = tc.get("function") or {}
                            slot["name"] = fn.get("name") or slot["name"]
                            slot["raw"] += fn.get("arguments") or ""
                            if resp.ttft_ms is None:
                                resp.ttft_ms = int((time.perf_counter() - t0) * 1000)
                        resp.finish_reason = choice.get("finish_reason") or resp.finish_reason
                    u = ch.get("usage")
                    if u:
                        resp.prompt_tokens = u.get("prompt_tokens", 0)
                        resp.completion_tokens = u.get("completion_tokens", 0)
                        resp.cached_tokens = (u.get("prompt_tokens_details") or {}).get("cached_tokens", 0)
                        resp.reasoning_tokens = (u.get("completion_tokens_details") or {}).get("reasoning_tokens", 0)
                        resp.cost_usd = float(u.get("cost") or 0)
        for i in sorted(calls):
            slot = calls[i]
            try:
                args = json.loads(slot["raw"]) if slot["raw"].strip() else {}
            except json.JSONDecodeError:
                args = {"_unparsed": slot["raw"][:500]}
            resp.tool_calls.append({"id": slot["id"] or f"call_{i}", "name": slot["name"], "arguments": args, "raw": slot["raw"]})
        resp.latency_ms = int((time.perf_counter() - t0) * 1000)
        return resp

    async def list_models(self) -> list[dict]:
        """GW-02, GW-03: the public model list (no key needed)."""
        async with httpx.AsyncClient(timeout=30, transport=self._transport) as c:
            r = await c.get(settings.openrouter_base_url.rstrip("/") + "/models", headers={"Authorization": f"Bearer {settings.openrouter_api_key}"} if settings.openrouter_api_key else {})
            r.raise_for_status()
            return r.json().get("data", [])

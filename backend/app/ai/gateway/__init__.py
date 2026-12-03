"""LLM gateway (GW-01..24). Every model call in the app goes through here: role routing, redaction, record and replay, the offline provider, structured output with one repair turn, budgets and cost capture."""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any, Awaitable, Callable

from pydantic import BaseModel, ValidationError

from app.ai import config
from app.ai.facts import scrub
from app.ai.gateway.client import BudgetExceeded, LLMError, LLMResponse, OpenRouterClient, prompt_hash

CASSETTES = Path(__file__).resolve().parents[3] / "data" / "ai_cassettes"
_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
_TIME = re.compile(r"\d{4}-\d{2}-\d{2}T[\d:.+-]+Z?")

__all__ = ["Gateway", "LLMError", "BudgetExceeded", "LLMResponse", "redact_messages", "cassette_key"]


def redact_messages(messages: list[dict]) -> list[dict]:
    """GW-16: strings are scrubbed of emails, tax IDs and long digit runs. Image parts are left alone (the caller warns in strict mode)."""
    out = []
    for m in messages:
        mm = dict(m)
        c = m.get("content")
        if isinstance(c, str):
            mm["content"] = scrub(c)
        elif isinstance(c, list):
            mm["content"] = [({**p, "text": scrub(p["text"])} if p.get("type") == "text" and isinstance(p.get("text"), str) else p) for p in c]
        out.append(mm)
    return out


def loggable(messages: list[dict]) -> list[dict]:
    """The form stored with a run: images replaced by a marker so the log stays small and holds no screenshot."""
    out = []
    for m in messages:
        c = m.get("content")
        if isinstance(c, list):
            c = [({"type": "image", "note": "image sent"} if p.get("type") == "image_url" else p) for p in c]
        out.append({**m, "content": c})
    return out


def cassette_key(role: str, messages: list[dict]) -> str:
    """Role plus a hash of the normalised messages: IDs and timestamps that change from run to run are blanked."""
    txt = json.dumps(loggable(messages), sort_keys=True, default=str)
    txt = _TIME.sub("T", _UUID.sub("ID", txt))
    return f"{role}:{hashlib.sha256(txt.encode()).hexdigest()[:20]}"


class Cassette:
    def __init__(self, name: str):
        self.path = CASSETTES / f"{name}.jsonl"
        self._entries: dict[str, dict] | None = None

    def _load(self) -> dict[str, dict]:
        if self._entries is None:
            self._entries = {}
            if self.path.exists():
                for line in self.path.read_text(encoding="utf-8").splitlines():
                    if line.strip():
                        e = json.loads(line)
                        self._entries[e["key"]] = e
        return self._entries

    def get(self, key: str) -> LLMResponse | None:
        e = self._load().get(key)
        return LLMResponse(**e["response"]) if e else None

    def put(self, key: str, role: str, resp: LLMResponse, request: list[dict]) -> None:
        CASSETTES.mkdir(parents=True, exist_ok=True)
        e = {"key": key, "role": role, "request": loggable(request)[-2:], "response": {k: v for k, v in resp.__dict__.items()}}
        self._load()[key] = e
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(e, default=str) + "\n")


class Gateway:
    """One per run. `recorder` is awaited after each model call with a step dict (the run inspector and usage tables read it); `check_budget` is awaited before each call."""

    def __init__(self, user_hash: str, offline: Any | None = None, client: OpenRouterClient | None = None, recorder: Callable[[dict], Awaitable[None]] | None = None,
                 check_budget: Callable[[], Awaitable[None]] | None = None, cancelled: Callable[[], bool] | None = None, cassette: str = "default", mode: str | None = None):
        self.user_hash = user_hash
        self.offline = offline
        self.client = client or OpenRouterClient()
        self.recorder = recorder
        self.check_budget = check_budget
        self.cancelled = cancelled
        self.mode = mode or config.mode()
        self.cassette = Cassette(cassette)
        self.calls = 0
        self.used_offline = False

    async def call(self, role: str, messages: list[dict], tools: list[dict] | None = None, schema: dict | None = None, on_text: Callable[[str], Awaitable[None]] | None = None) -> LLMResponse:
        if self.check_budget:
            await self.check_budget()
        safe = redact_messages(messages)
        key = cassette_key(role, safe)
        resp: LLMResponse | None = None
        via = self.mode
        if self.mode == "replay":
            resp = self.cassette.get(key)
            via = "replay"
        if resp is None and self.mode in ("live", "record") or (resp is None and self.mode == "replay" and config.has_key()):
            body = self.client.build_body(role, safe, tools, schema, self.user_hash)
            try:
                resp = await self.client.complete(body, on_text, self.cancelled)
            except LLMError as e:
                if isinstance(e, BudgetExceeded):
                    raise
                await self._record(role, safe, None, body.get("model"), error=e.message)
                raise
            if self.mode == "record":
                self.cassette.put(key, role, resp, safe)
            via = "live"
        if resp is None:
            if self.offline is None:
                raise LLMError("There is no model available and no offline answer for this request.")
            resp = await self.offline.complete(role, safe, tools, schema)
            self.used_offline = True
            via = "offline"
            if on_text and resp.text:
                await on_text(resp.text)
        self.calls += 1
        await self._record(role, safe, resp, None, via=via)
        return resp

    async def structured(self, role: str, messages: list[dict], model: type[BaseModel], name: str) -> tuple[BaseModel | None, LLMResponse]:
        """GW-07: ask for JSON in a schema, validate with Pydantic, and give the model one repair turn with the errors. Returns (None, response) when it still fails."""
        schema = {"name": name, "schema": strict_schema(model.model_json_schema())}
        resp = await self.call(role, messages, schema=schema)
        try:
            return model.model_validate_json(_json_text(resp.text)), resp
        except (ValidationError, ValueError) as e:
            repair = [*messages, {"role": "assistant", "content": resp.text[:4000]}, {"role": "user", "content": f"That did not match the schema. Fix these problems and return only the corrected JSON.\n{str(e)[:1500]}"}]
            resp2 = await self.call(role, repair, schema=schema)
            try:
                return model.model_validate_json(_json_text(resp2.text)), resp2
            except (ValidationError, ValueError):
                return None, resp2

    async def _record(self, role: str, messages: list[dict], resp: LLMResponse | None, requested: str | None, error: str | None = None, via: str = "live") -> None:
        if not self.recorder:
            return
        r = config.role(role)
        await self.recorder({"role": role, "model_requested": requested or r["model"], "model_used": (resp.model if resp else None) or ("offline" if via in ("offline",) else None), "provider": resp.provider if resp else None,
                             "prompt_hash": prompt_hash(messages), "request": loggable(messages), "response": {"text": resp.text if resp else None, "tool_calls": [{"name": t["name"], "arguments": t["arguments"]} for t in (resp.tool_calls if resp else [])]},
                             "tokens_in": resp.prompt_tokens if resp else 0, "tokens_out": resp.completion_tokens if resp else 0, "tokens_cached": resp.cached_tokens if resp else 0, "tokens_reasoning": resp.reasoning_tokens if resp else 0,
                             "cost_usd": resp.cost_usd if resp else 0.0, "ttft_ms": resp.ttft_ms if resp else None, "latency_ms": resp.latency_ms if resp else 0, "error": error, "via": via})


def _json_text(t: str) -> str:
    t = (t or "").strip()
    if t.startswith("```"):
        t = re.sub(r"^```(?:json)?\s*|\s*```$", "", t)
    i, j = t.find("{"), t.rfind("}")
    return t[i:j + 1] if i >= 0 and j > i else t


def strict_schema(s: dict) -> dict:
    """OpenAI-style strict mode wants every object closed (additionalProperties false) and every property required. Optional fields become nullable."""
    s = json.loads(json.dumps(s))

    def walk(n: Any) -> None:
        if isinstance(n, dict):
            if n.get("type") == "object" and "properties" in n:
                n["additionalProperties"] = False
                req = set(n.get("required", []))
                for k, v in n["properties"].items():
                    if k not in req and isinstance(v, dict) and "type" in v and isinstance(v["type"], str):
                        v["type"] = [v["type"], "null"]
                n["required"] = list(n["properties"])
            for v in n.values():
                walk(v)
        elif isinstance(n, list):
            for v in n:
                walk(v)
    walk(s)
    return s


def tool_schema(name: str, description: str, params: dict) -> dict:
    return {"type": "function", "function": {"name": name, "description": description, "parameters": params}}

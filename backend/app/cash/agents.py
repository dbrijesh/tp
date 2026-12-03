"""Cash agents (SPEC_CASH_PROJECTION section 6) on the Agents 3.0 runtime: the gateway, budgets, fact tokens, cassettes and the offline provider are shared.

- CFA-02 Scenario Simulator: plain English -> typed levers (the "fast" model, or the rule parser offline) -> engine -> a short note with fact chips.
- CFA-01 Cash Navigator: question -> one of the engine's answers (low point, breach, week drivers, invoiced share, tightest entity, what changed, outlook).
- CFA-03 Liquidity Guardian: deterministic checks after each refresh; at most one bundled alert a day, with an optimiser proposal when it helps.
- CFA-04 Forecast Coach: reads accuracy and recent payment behaviour; suggests assumption changes as proposals.

The engine computes every number. Models only choose levers or an intent and write words around fact tokens; their text goes through the number linter and
claim checker, with the template as the fallback. Counterparty names are replaced by codes (CP_014) before anything reaches a model."""
from __future__ import annotations

import json
import re
from datetime import date, timedelta
from decimal import Decimal

import numpy as np
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai import config as ai_config
from app.ai.agents import common
from app.ai.facts import FactStore
from app.ai.gateway import LLMError, LLMResponse
from app.ai.prompts import load
from app.ai.runtime import RunState, ask_user, make_gateway
from app.cash import catalog
from app.cash import service as S
from app.cash.engine import core
from app.cash.engine import levers as L
from app.core.clock import clock
from app.core.db import read_session

AGENTS = ("cash_simulator", "cash_navigator")
NUM_WORDS = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12,
             "thirteen": 13, "a couple of": 2, "a few": 3, "a fortnight": 2}
STOP = {"the", "and", "inc", "llc", "pty", "ltd", "co", "group", "holdings", "partners", "trading", "supply", "services", "materials", "components", "transport", "systems",
        "industries", "logistics", "retail", "foods", "health", "energy", "customer", "customers", "supplier", "suppliers", "receipts", "pays", "late", "week", "weeks"}
CCY_WORDS = {"eur": "EUR", "euro": "EUR", "euros": "EUR", "gbp": "GBP", "sterling": "GBP", "pound": "GBP", "jpy": "JPY", "yen": "JPY", "cad": "CAD", "sgd": "SGD"}
DOWN = r"(?:drops?|dropped|falls?|fell|weakens?|weaker|down|lower|loses?|slides?|slips?|declines?|less|fewer|shrinks?|cut)"
UP = r"(?:rises?|rose|strengthens?|stronger|up|higher|gains?|increases?|jumps?)"


# ---- names to codes (privacy: the model never sees counterparty names) -------------------------------------------------------------------------------
def _words(s: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", s.lower())


def resolve_names(text: str, names: dict[str, str]) -> dict:
    """Find counterparty names in the text. Full names match exactly; otherwise a distinctive first word, or first two words, can match several.
    Returns {"coded": text with names replaced by codes, "matches": [{phrase, refs}], "unresolved": []}."""
    low = text.lower()
    full = sorted(names.items(), key=lambda kv: -len(kv[1]))
    matches, coded = [], text
    taken: list[tuple[int, int]] = []

    def free(a: int, b: int) -> bool:
        return all(b <= x or a >= y for x, y in taken)
    for ref, nm in full:
        i = low.find(nm.lower())
        if i >= 0 and free(i, i + len(nm)):
            taken.append((i, i + len(nm)))
            matches.append({"phrase": text[i:i + len(nm)], "refs": [ref], "exact": True})
    index: dict[str, set[str]] = {}
    for ref, nm in names.items():
        w = [x for x in _words(nm)]
        if not w:
            continue
        if len(w) >= 2:
            index.setdefault(f"{w[0]} {w[1]}", set()).add(ref)
        if w[0] not in STOP and len(w[0]) >= 4:
            index.setdefault(w[0], set()).add(ref)
    for key in sorted(index, key=lambda k: -len(k)):
        for m in re.finditer(rf"\b{re.escape(key)}\b", low):
            a, b = m.start(), m.end()
            if not free(a, b):
                continue
            taken.append((a, b))
            matches.append({"phrase": text[a:b], "refs": sorted(index[key]), "exact": False})
    for mt in sorted(matches, key=lambda m: -len(m["phrase"])):
        coded = re.sub(re.escape(mt["phrase"]), "/".join(mt["refs"]), coded, count=1, flags=re.I)
    return {"coded": coded, "matches": matches}


def _num(s: str) -> float:
    s = s.strip().lower()
    if s in NUM_WORDS:
        return float(NUM_WORDS[s])
    return float(s)


def _money_words(v: str, unit: str | None) -> int:
    x = float(v.replace(",", ""))
    u = (unit or "").lower()
    if u in ("m", "mn", "mm", "million"):
        x *= 1_000_000
    elif u in ("k", "thousand"):
        x *= 1_000
    elif u in ("b", "bn", "billion"):
        x *= 1_000_000_000
    return int(round(x))


def _week_date(b: S.Base, w: int) -> str:
    starts = core.week_starts(b.as_of, b.inp.horizon)
    d = starts[max(0, min(w - 1, len(starts) - 1))]
    return max(d, b.as_of + timedelta(days=1)).isoformat()


# ---- the rule parser (offline, and the fallback when the model fails) -------------------------------------------------------------------------------
def parse_levers(text: str, b: S.Base, templates: dict, chosen: dict[str, list[str]] | None = None) -> dict:
    """Plain English -> levers, deterministic. `chosen` maps an ambiguous phrase to the codes the user picked."""
    low = " " + text.lower().replace("’", "'") + " "
    out: dict = {"levers": [], "clarify": None, "wants_fix": False, "wants_invest": False, "assumptions": []}
    res = resolve_names(text, b.meta.names)
    cust = [m for m in res["matches"] if any(r.startswith("CP_") for r in m["refs"])]
    supp = [m for m in res["matches"] if any(r.startswith("SP_") for r in m["refs"])]
    wnum = r"(\d+|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|a couple of|a few|a fortnight|a|an)"

    def refs_for(m: dict) -> list[str] | None:
        if (chosen or {}).get(m["phrase"].lower()):
            return chosen[m["phrase"].lower()]
        if len(m["refs"]) == 1:
            return m["refs"]
        due = {r: sum(abs(f.amount) for f in b.inp.flows if f.counterparty == r and f.layer == "L2") for r in m["refs"]}
        tot = sum(due.values()) or 1
        top = max(due, key=lambda r: due[r])
        if due[top] / tot >= 0.8:      # one account is most of the money: take it and say so
            out["assumptions"].append(f"I took “{m['phrase']}” to mean {b.meta.names.get(top, top)}, which has most of the open invoices.")
            return [top]
        out["clarify"] = {"question": f"All {m['phrase']} accounts, or only one of them?", "phrase": m["phrase"],
                          "options": [f"All {m['phrase']} accounts", *[b.meta.names.get(r, r) for r in m["refs"]]], "refs": m["refs"]}
        return None
    # timing: "pays three weeks late", "pays 10 days late", "pays early"
    for mm in re.finditer(rf"{wnum}\s+(?:more\s+|extra\s+)?(weeks?|days?)\s+(late|later|early|earlier|sooner)", low):
        n = _num(mm.group(1))
        weeks = max(1, int(round(n / 7))) if mm.group(2).startswith("day") else int(n)
        typ = "delay_receipts" if mm.group(3) in ("late", "later") else "accelerate_receipts"
        before = low[:mm.start()]
        if "largest customer" in before[-60:] or "biggest customer" in before[-60:]:
            out["levers"].append({"type": typ, "counterparty": "@largest_customer", "weeks": weeks})
            continue
        if re.search(r"top\s*(5|five)\s*customers", before[-60:]):
            out["levers"].append({"type": typ, "counterparty": "@top5_customers", "weeks": weeks})
            continue
        near = [m for m in cust if low.find(m["phrase"].lower()) <= mm.start() + 1]
        near = near[-1:] if near else []
        if near:
            r = refs_for(near[0])
            if r is None:
                continue
            for ref in r:
                out["levers"].append({"type": typ, "counterparty": ref, "weeks": weeks})
        elif re.search(r"(customers|receipts|collections|everyone|all customers)", before[-80:]) and "tax" not in low:
            seg = next((sg for sg in ("logistics", "retail", "manufacturing", "healthcare", "technology", "energy", "food", "construction") if sg in before[-80:]), None)
            lv = {"type": typ, "weeks": weeks}
            if seg:
                lv["segment"] = seg
            out["levers"].append(lv)
    # customer does not pay
    for mm in re.finditer(r"(doesn't|does not|won't|will not|never|fails to|can't|cannot)\s+pay|\bdefaults?\b|goes? bust|bankrupt|insolvent", low):
        near = [m for m in cust if low.find(m["phrase"].lower()) <= mm.start() + 1]
        if near:
            r = refs_for(near[-1])
            if r:
                pm = re.search(r"(\d+(?:\.\d+)?)\s*%\s*of", low)
                for ref in r:
                    out["levers"].append({"type": "customer_default", "counterparty": ref, "pct": float(pm.group(1)) if pm else 100})
    # card or volume shocks before generic receipts
    mm = re.search(rf"card\s+(?:and retail\s+)?(?:receipts|sales|spending|takings)[^%]{{0,40}}?(?:{DOWN}|{UP})?\s*(?:by\s*)?(\d+(?:\.\d+)?)\s*%", low)
    card_span = None
    if mm:
        sign = -1 if re.search(DOWN, mm.group(0)) or not re.search(UP, mm.group(0)) else 1
        lv = {"type": "volume_shock", "category": "card_receipts", "pct": sign * float(mm.group(1))}
        wk = re.search(r"for\s+(\d+|[a-z]+)\s+weeks", low[mm.end():mm.end() + 30])
        if wk:
            lv["weeks"] = int(_num(wk.group(1)))
        out["levers"].append(lv)
        card_span = (mm.start(), mm.end())
    # receipts lower: "receipts come in 5% lower", "receipts down 5%", "5% lower receipts", "collections fall 10%"
    pats = [rf"(?:customer\s+)?(?:receipts|collections|cash in|inflows?)\s+(?:come in\s+|coming in\s+|are\s+|were\s+|)(?:{DOWN}\s+)?(?:by\s+)?(\d+(?:\.\d+)?)\s*%\s*(?:{DOWN})?",
            rf"(\d+(?:\.\d+)?)\s*%\s+(?:{DOWN})\s+(?:customer\s+)?(?:receipts|collections|inflows)",
            rf"(?:receipts|collections)\s+(?:{DOWN})\s+(?:by\s+)?(\d+(?:\.\d+)?)\s*%"]
    for p in pats:
        mm = re.search(p, low)
        if mm and not (card_span and card_span[0] <= mm.start() < card_span[1]) and "card" not in low[max(0, mm.start() - 12):mm.start()]:
            lv = {"type": "receipts_haircut", "pct": float(mm.group(1))}
            wk = re.search(r"for\s+(\d+|[a-z]+)\s+weeks", low[mm.end():mm.end() + 30])
            if wk:
                lv["weeks"] = int(_num(wk.group(1)))
            if not any(x["type"] == "receipts_haircut" for x in out["levers"]):
                out["levers"].append(lv)
            break
    # FX
    for mm in re.finditer(rf"\b(eur|euro|euros|gbp|sterling|pound|jpy|yen)\b[^%]{{0,30}}?({DOWN}|{UP})[^%\d]{{0,12}}(\d+(?:\.\d+)?)\s*%", low):
        sign = 1 if re.fullmatch(UP, mm.group(2)) else -1
        out["levers"].append({"type": "fx_shock", "currency": CCY_WORDS[mm.group(1)], "pct": sign * float(mm.group(3))})
    for mm in re.finditer(rf"(\d+(?:\.\d+)?)\s*%\s+(weaker|stronger|drop|fall|rise)\s+(?:in\s+(?:the\s+)?)?(eur|euro|gbp|sterling|pound|jpy|yen)", low):
        sign = 1 if mm.group(2) in ("stronger", "rise") else -1
        out["levers"].append({"type": "fx_shock", "currency": CCY_WORDS[mm.group(3)], "pct": sign * float(mm.group(1))})
    # rates
    mm = re.search(rf"(?:rates?|sofr|interest)[^.]{{0,25}}?(?:({DOWN}|{UP})\s*)?(?:by\s*)?([+-]?\d+)\s*(?:bps|bp|basis points)", low) or re.search(r"([+-])\s*(\d+)\s*(?:bps|bp|basis points)", low)
    if mm:
        g1, g2 = mm.group(1), mm.group(2)
        sign = -1 if (g1 and (g1 == "-" or re.fullmatch(DOWN, g1))) else 1
        out["levers"].append({"type": "rate_shock", "bps": sign * abs(int(g2))})
    # revolver draw
    mm = re.search(r"(?:draw(?:\s+down)?|drawdown|borrow|use)\s+(?:on\s+the\s+revolver\s+|from\s+the\s+revolver\s+)?(?:of\s+)?\$?\s*(\d+(?:[.,]\d+)?)\s*(m|mn|mm|million|k|thousand|bn|billion)?\b", low)
    if mm and re.search(r"revolver|facility|credit line|borrow|draw", low):
        amt = _money_words(mm.group(1), mm.group(2) or "m")
        wk = re.search(r"(?:in|from)\s+week\s+(\d+)", low[mm.start():mm.start() + 80])
        out["levers"].append({"type": "facility_draw", "amount": str(amt), "date": _week_date(b, int(wk.group(1))) if wk else (b.as_of + timedelta(days=1)).isoformat()})
    if re.search(r"revolver (?:is |was )?(?:unavailable|frozen|not available)|can't draw|cannot draw|facility (?:is )?frozen|lose the revolver", low):
        out["levers"].append({"type": "facility_freeze"})
    # defer capex / a deferrable payment
    if re.search(r"\b(defer|delay|postpone|push(?:\s+back)?|move)\b[^.]{0,40}\bcapex\b|\bcapex\b[^.]{0,20}\b(deferred|delayed|postponed|later)\b", low):
        cands = sorted([f for f in b.inp.flows if f.category == "capex" and f.deferrable and 0 <= f.day < b.inp.horizon], key=lambda f: f.amount)
        kw = next((k for k in ("plant", "equipment", "it ", "data centre", "warehouse", "packaging") if k in low), None)
        wkm = re.search(r"week\s+(\d+)\s+capex|capex\s+(?:in|from)\s+week\s+(\d+)", low)
        pick = None
        if wkm:
            w = int(wkm.group(1) or wkm.group(2))
            wi = core.week_index(b.as_of, b.inp.horizon)
            pick = next((f for f in cands if int(wi[f.day]) + 1 == w), None)
        if pick is None and kw:
            pick = next((f for f in cands if kw.strip() in f.label.lower()), None)
        pick = pick or (cands[0] if cands else None)
        if pick:
            to = re.search(r"to\s+week\s+(\d+)", low)
            nd = _week_date(b, int(to.group(1))) if to else (b.as_of + timedelta(days=pick.latest if pick.latest is not None else b.inp.horizon - 1)).isoformat()
            out["levers"].append({"type": "defer_payment", "flow_key": pick.key, "new_date": nd, "label": pick.label})
    # pay tax early
    if re.search(r"\btax\b[^.]{0,30}\b(early|earlier|forward|sooner|ahead)\b|\b(prepay|bring forward|pay early)\b[^.]{0,30}\btax\b", low):
        tax = sorted([f for f in b.inp.flows if f.category == "corporate_tax" and 7 <= f.day < b.inp.horizon], key=lambda f: (0 if (f.source_type == "series" and "tax" in f.label.lower()) else 1, f.day))
        if tax:
            wk = re.search(rf"{wnum}\s+weeks?\s+(?:early|earlier)", low)
            out["levers"].append({"type": "prepay_payment", "flow_key": tax[0].key, "weeks": int(_num(wk.group(1))) if wk else 2, "label": tax[0].label})
    # payroll
    mm = re.search(rf"payroll[^.%]{{0,20}}?(?:{UP}|{DOWN})?\s*(?:by\s*)?(\d+(?:\.\d+)?)\s*%", low)
    if mm:
        sign = -1 if re.search(DOWN, mm.group(0)) else 1
        out["levers"].append({"type": "payroll_change", "pct": sign * float(mm.group(1))})
    # one-off item
    mm = re.search(r"(one[- ]off|extra|unexpected|unplanned|additional)\s+(payment|outflow|bill|receipt|inflow)\s+of\s+\$?\s*(\d+(?:[.,]\d+)?)\s*(m|mn|million|k|thousand|bn)?", low)
    if mm:
        direction = "in" if mm.group(2) in ("receipt", "inflow") else "out"
        wk = re.search(r"in\s+week\s+(\d+)", low[mm.end():mm.end() + 40])
        out["levers"].append({"type": "one_off_flow", "amount": str(_money_words(mm.group(3), mm.group(4) or "m")), "direction": direction,
                              "date": _week_date(b, int(wk.group(1))) if wk else (b.as_of + timedelta(days=7)).isoformat()})
    # stress templates by name
    for code, t in templates.items():
        nm = t["name"].lower()
        hit = nm in low or (code == "severe_30d" and "severe" in low and "stress" in low) or (code == "revolver_unavailable" and "stress" in low and "revolver" in low)
        if not hit or any(lv.get("template") == code for lv in out["levers"]):
            continue
        same = {x["type"] for x in t["levers"]} | ({"facility_freeze"} if code in ("revolver_unavailable", "severe_30d") else set())
        if re.search(r"stress|template|scenario", low):            # asked for the named test: it replaces the levers it already covers
            out["levers"] = [lv for lv in out["levers"] if lv["type"] not in same]
            out["levers"].append({"type": "stress_template", "template": code})
        elif not any(lv["type"] in same for lv in out["levers"]):
            out["levers"].append({"type": "stress_template", "template": code})
    out["wants_fix"] = bool(re.search(r"smallest fix|find (?:a |the )?fix|what (?:should|can|could) (?:we|i) do|how (?:do|can|could) (?:we|i) (?:stay|keep|avoid|fix)|fix (?:it|this|that)|cheapest (?:way|fix)", low))
    out["wants_invest"] = bool(re.search(r"how much (?:can|could|should) (?:we|i) invest|invest (?:the |any |our )?(?:idle|spare|surplus|extra)|put (?:to work|on deposit)|place .{0,20}deposit", low))
    seen, uniq = set(), []
    for lv in out["levers"]:
        k = json.dumps(lv, sort_keys=True)
        if k not in seen:
            seen.add(k)
            uniq.append(lv)
    out["levers"] = uniq
    return out


# ---- the offline provider: the same protocol a model would follow ----------------------------------------------------------------------------------------------
class SimOut(BaseModel):
    levers: list[dict] = Field(default_factory=list)
    clarify: dict | None = None
    wants_fix: bool = False
    wants_invest: bool = False


class NavOut(BaseModel):
    intent: str
    week: int | None = None
    scope: str | None = None


class CashOffline:
    """Answers the 'fast' role with the rule parser's JSON; declines the writer so the agents use their templates."""

    def __init__(self, parsed: dict | None = None, intent: dict | None = None):
        self.parsed, self.intent = parsed, intent

    async def complete(self, role: str, messages: list[dict], tools: list[dict] | None, schema: dict | None) -> LLMResponse:
        if role == "fast" and schema and schema.get("name") == "cash_levers" and self.parsed is not None:
            return LLMResponse(text=json.dumps({k: self.parsed[k] for k in ("levers", "clarify", "wants_fix", "wants_invest")}), model="offline")
        if role == "fast" and schema and schema.get("name") == "cash_intent" and self.intent is not None:
            return LLMResponse(text=json.dumps(self.intent), model="offline")
        raise LLMError("No offline writer: the template text is used.")


def classify(text: str) -> dict:
    """CFA-01 intent, deterministic."""
    low = text.lower()
    wk = re.search(r"week\s+(\d{1,2})", low)
    week = int(wk.group(1)) if wk else None
    if re.search(r"chang|than (?:on )?(?:friday|monday|last week|yesterday)|since (?:friday|monday|last week|yesterday)|(?:friday|last week)'?s? (?:view|forecast|projection)|differ", low):
        intent = "what_changed"
    elif re.search(r"invoiced|already billed|already in (?:the )?(?:ledger|invoices)|open invoices", low):
        intent = "invoiced_share"
    elif re.search(r"tightest|which entity|which currency|weakest entity|lowest entity", low):
        intent = "tightest_entity"
    elif week and re.search(r"driv|what(?:'s| is) (?:in|happening|coming)|in and out|comes? in|goes? out|why is week|explain week", low):
        intent = "week_drivers"
    elif re.search(r"outlook|summary|summar|overview|brief me|weekly", low):
        intent = "outlook"
    elif re.search(r"chance|probab|likel|risk|breach|below (?:the )?buffer|dip below", low):
        intent = "breach"
    elif re.search(r"lowest|low point|bottom|headroom|days of cash|how low|tight", low):
        intent = "low_point"
    else:
        intent = "other"
    return {"intent": intent, "week": week, "scope": None}


# ---- facts and words ----------------------------------------------------------------------------------------------------------------------------------------
def fmoney(fs: FactStore, cents: float, label: str, delta: float | None = None, desc: str = "Cash engine, expected path") -> str:
    f = fs.add(Decimal(int(round(cents))) / 100, unit="currency", currency="USD", label=label, delta=(Decimal(int(round(delta))) / 100) if delta is not None else None,
               source={"tool": "cash_engine", "description": desc})
    return f.id


def fpct(fs: FactStore, bps_: int, label: str, desc: str = "Cash engine, Monte Carlo") -> str:
    return fs.add(Decimal(bps_) / 100, unit="percent", label=label, source={"tool": "cash_engine", "description": desc}).id


def ftext(fs: FactStore, text: str, label: str) -> str:
    return fs.add(text, unit="text", label=label, source={"tool": "cash_engine"}).id


def fcount(fs: FactStore, n: int, label: str) -> str:
    return fs.add(int(n), unit="count", label=label, source={"tool": "cash_engine"}).id


def week_words(weeks: list[date], i: int) -> str:
    w = weeks[i]
    return f"week {i + 1} (w/c {w.day} {w.strftime('%b')})"


def code_names(text: str, names: dict[str, str]) -> str:
    """Replace counterparty names with their codes before text goes to a model (GW-17); restore_names puts them back for display."""
    for ref, nm in sorted(names.items(), key=lambda kv: -len(kv[1])):
        if nm and nm.lower() in text.lower():
            text = re.sub(re.escape(nm), ref, text, flags=re.I)
    return text


async def words(st: RunState | None, kind: str, question: str, fs: FactStore, template: str, ids: list[str], assumptions: list[str],
                names: dict[str, str] | None = None) -> tuple[str, str]:
    """The writer's version if it passes the linter and claim checker; otherwise the template. Returns (text, by). Nothing sent carries a counterparty name."""
    if st is None or not common.writer_available(st) or st.gateway is None:
        return template, "template"
    body, _ = load("cash/writer")
    st.facts = fs
    nm = names or {}
    facts = []
    for i in ids:
        f = fs.get(i)
        if f:
            d = f.for_model()
            d["label"] = code_names(d.get("label", ""), nm)
            if isinstance(d.get("value"), str) and f.unit == "text":
                d["value"] = code_names(d["value"], nm)
            facts.append(d)
    payload = {"kind": kind, "question": resolve_names(question, nm)["coded"] if nm else question, "facts": facts,
               "assumptions": [code_names(a, nm) for a in assumptions], "template": code_names(template, nm)}
    data = await common.write_json(st, body, payload, lambda d: [d.get("text", ""), *(d.get("next_steps") or [])])
    if not data or not data.get("text"):
        return template, "template"
    return str(data["text"]), "model"


def restore_names(text: str, names: dict[str, str]) -> str:
    return re.sub(r"\b(CP|SP|LS)_[A-Z0-9]{3,4}\b", lambda m: names.get(m.group(0), m.group(0)), text)


def segments(fs: FactStore, text: str, names: dict[str, str]) -> list[dict]:
    segs = fs.segments(text)
    for sg in segs:
        if sg["t"] == "text":
            sg["v"] = restore_names(sg["v"], names)
    return segs


# ---- CFA-02 Scenario Simulator ---------------------------------------------------------------------------------------------------------------------------------
async def simulate_text(b: S.Base, text: str, templates: dict, st: RunState | None = None, chosen: dict | None = None, current: list[dict] | None = None) -> dict:
    parsed = parse_levers(text, b, templates, chosen)
    by = "rules"
    if parsed["clarify"] and st is not None:
        c = parsed["clarify"]
        ans = await ask_user(st, c["question"], c["options"])
        pick = c["refs"] if ans.lower().startswith("all") else [r for r in c["refs"] if b.meta.names.get(r, r) == ans] or c["refs"]
        parsed = parse_levers(text, b, templates, {**(chosen or {}), c["phrase"].lower(): pick})
    if st is not None and st.gateway is not None and ai_config.mode() != "offline" and not parsed["clarify"]:
        res = resolve_names(text, b.meta.names)
        body, _ = load("cash/simulator")
        cal = {f"week {i + 1}": w.isoformat() for i, w in enumerate(core.week_starts(b.as_of, b.inp.horizon))}
        cat = {k: {"params": v["params"]} for k, v in catalog.levers().items()}
        flows = [{"flow_key": f.key, "label": f.label, "category": f.category, "date": (b.as_of + timedelta(days=f.day)).isoformat()} for f in b.inp.flows
                 if f.deferrable and f.category == "capex" or f.category == "corporate_tax"][:12]
        msgs = [{"role": "system", "content": body}, {"role": "user", "content": json.dumps({"question": res["coded"], "lever_catalogue": cat, "calendar": cal,
                                                                                             "deferrable_or_tax_items": flows, "stress_templates": list(templates),
                                                                                             "matched_names": [{"words": m["phrase"], "codes": m["refs"]} for m in res["matches"]]})}]
        try:
            out, _ = await st.gateway.structured("fast", msgs, SimOut, "cash_levers")
            if out is not None and (out.levers or out.wants_fix or out.wants_invest):
                good = []
                for lv in out.levers:
                    if lv.get("type") in catalog.levers() and (not lv.get("counterparty") or lv["counterparty"].startswith("@") or lv["counterparty"] in b.meta.names):
                        good.append(lv)
                if good or out.wants_fix or out.wants_invest:
                    parsed = {**parsed, "levers": good, "wants_fix": out.wants_fix or parsed["wants_fix"], "wants_invest": out.wants_invest or parsed["wants_invest"]}
                    by = "model"
        except LLMError:
            pass
    levers = list(current or []) + parsed["levers"]
    if not parsed["levers"] and not parsed["wants_fix"] and not parsed["wants_invest"]:
        return {"kind": "simulator", "levers": current or [], "text": "I could not find a change to make in that. Try something like “Pacific Freight pays three weeks late” or "
                "“EUR falls 8% and we defer the plant capex”.", "segments": [], "facts": {}, "by": "template", "parsed_by": by, "understood": False}
    try:
        r = S.evaluate(b, "company", levers, templates, paths=int(b.meta.settings.get("interactive_paths", 500)))
    except L.LeverError as e:
        return {"kind": "simulator", "levers": current or [], "text": str(e), "segments": [], "facts": {}, "by": "template", "parsed_by": by, "understood": False}
    base = b.stored.get("company") or S._metrics_json(b.inp, S.evaluate(b, "company", [], templates)["m"], b.inp.buffer)
    m = r["m"]
    weeks = core.week_starts(b.as_of, b.inp.horizon)
    comfort = int(b.meta.settings.get("comfort_bps", 1500))
    fs = FactStore()
    low = fmoney(fs, m["low"], "Lowest expected cash with these changes", m["low"] - base["low"])
    lw = ftext(fs, week_words(weeks, m["low_week"]), "Week of the low point")
    pk = fpct(fs, S.bps(m["peak_breach"]), "Peak chance of going below the buffer")
    pw = ftext(fs, week_words(weeks, m["peak_week"]), "Week of peak risk")
    labels = [L.label(lv, b.meta.names, catalog.category_names()) for lv in parsed["levers"]]
    assume = parsed["assumptions"] + [f"Assumed: {x}." for x in labels]
    tmpl = (f"With {'these changes' if len(labels) > 1 else 'this change'}, the expected low point is {{{{{low}}}}} in {{{{{lw}}}}}, {{{{{low}|delta}}}} against the base case. "
            f"The chance of dropping below the buffer peaks at {{{{{pk}}}}} in {{{{{pw}}}}}"
            + (", above the comfort level." if S.bps(m["peak_breach"]) > comfort else ", within the comfort level."))
    fix = inv = None
    if parsed["wants_fix"] or S.bps(m["peak_breach"]) > comfort and parsed["wants_fix"]:
        fix = S.find_fix(b, levers, templates)
        if fix.get("needed") and fix.get("actions"):
            cost = fmoney(fs, float(fix["cost"]) * 100, "Cost of the smallest fix", desc="Optimiser, cost model in actions.yaml")
            after = fpct(fs, fix["after"]["peak_bps"], "Peak chance of going below the buffer after the fix")
            tmpl += f" The smallest fix costs about {{{{{cost}}}}} and brings the peak risk to {{{{{after}}}}}: " + "; ".join(a["label"] for a in fix["actions"]) + "."
        elif not fix.get("needed"):
            tmpl += " No fix is needed."
        else:
            tmpl += " The revolver and the deferrable items together cannot bring the risk under the comfort level; this needs a funding decision."
    if parsed["wants_invest"]:
        inv = S.invest(b, levers, templates)
        best = max((o for o in inv["options"] if o.get("verified")), key=lambda o: float(o["amount"]) * o["weeks"], default=None)
        if inv.get("blocked") or not best or float(best["amount"]) <= 0:
            tmpl += " There is no room to invest without breaking the comfort level."
        else:
            amt = fmoney(fs, float(best["amount"]) * 100, "Largest deposit that keeps the risk within the comfort level", desc="Optimiser (OPT-05), verified by simulation")
            tw = ftext(fs, f"{best['weeks']}-week", "Deposit term")
            tmpl += f" You could place about {{{{{amt}}}}} in a {{{{{tw}}}}} deposit and stay within the comfort level."
    if parsed["assumptions"]:
        tmpl = parsed["assumptions"][0] + " " + tmpl
    text, wby = await words(st, "simulator", text, fs, tmpl, [low, lw, pk, pw], assume, b.meta.names)
    return {"kind": "simulator", "levers": levers, "new_levers": parsed["levers"], "labels": labels, "text": restore_names(text, b.meta.names), "segments": segments(fs, text, b.meta.names),
            "facts": {k: f.public() for k, f in fs.facts.items()}, "by": wby, "parsed_by": by, "fix": fix, "invest": inv, "understood": True,
            "kpis": {"low": S.money(m["low"]), "low_week": m["low_week"] + 1, "peak_bps": S.bps(m["peak_breach"]), "peak_week": m["peak_week"] + 1}, "notes": r["notes"]}


# ---- CFA-01 Cash Navigator --------------------------------------------------------------------------------------------------------------------------------------
async def navigate(s: AsyncSession, b: S.Base, text: str, templates: dict, st: RunState | None = None) -> dict:
    intent = classify(text)
    by = "rules"
    if st is not None and st.gateway is not None and ai_config.mode() != "offline":
        body, _ = load("cash/navigator")
        ents = {f"ENTITY_{i + 1}": e for i, e in enumerate(sorted({c.split('|')[0] for c in b.inp.cells}))}
        msgs = [{"role": "system", "content": body}, {"role": "user", "content": json.dumps({"question": resolve_names(text, b.meta.names)["coded"], "entities": list(ents)})}]
        try:
            out, _ = await st.gateway.structured("fast", msgs, NavOut, "cash_intent")
            if out is not None and out.intent in ("low_point", "breach", "week_drivers", "invoiced_share", "tightest_entity", "what_changed", "outlook", "other"):
                intent = {"intent": out.intent, "week": out.week if out.week and 1 <= out.week <= 13 else intent["week"], "scope": None}
                by = "model"
        except LLMError:
            pass
    fs = FactStore()
    weeks = core.week_starts(b.as_of, b.inp.horizon)
    base = b.stored.get("company") or S._metrics_json(b.inp, S.evaluate(b, "company", [], templates)["m"], b.inp.buffer)
    comfort = int(b.meta.settings.get("comfort_bps", 1500))
    blocks: list[dict] = []
    ids: list[str] = []
    it = intent["intent"]
    if it == "what_changed":
        prev = await S.prior_snapshot(s, b.company_id, b.as_of)
        if prev is None or b.snapshot_id is None:
            tmpl = "There is no earlier projection to compare with yet. Run the backtest on the Accuracy page, then ask again."
        else:
            w = await S.what_changed(s, b.company_id, prev.id, b.snapshot_id, intent["week"])
            tot = fmoney(fs, float(w["total"]) * 100, "Change in the expected balance at that week", float(w["total"]) * 100, desc="Snapshot comparison")
            wk = ftext(fs, week_words(weeks, w["week"] - 1), "Week compared")
            when = ftext(fs, date.fromisoformat(w["from_snapshot"]["as_of"]).strftime("%A %d %b").replace(" 0", " "), "Earlier projection")
            big = sorted([c for c in w["causes"] if abs(float(c["delta"])) >= 1], key=lambda c: -abs(float(c["delta"])))[:2]
            parts = []
            for it_ in w["items"][:2]:
                fid = fmoney(fs, float(it_["delta"]) * 100, it_["label"], float(it_["delta"]) * 100, desc=f"Snapshot comparison: {it_['cause']}")
                ids.append(fid)
                parts.append(f"{it_['label']} ({it_['cause']}, {{{{{fid}|delta}}}})")
            tmpl = (f"{{{{{wk}}}}} is {{{{{tot}|delta}}}} against the view from {{{{{when}}}}}. The biggest changes: " + "; ".join(parts) + "." if parts else
                    f"{{{{{wk}}}}} is {{{{{tot}|delta}}}} against the view from {{{{{when}}}}}, mostly from " + (big[0]["label"].lower() if big else "small changes") + ".")
            ids += [tot, wk, when]
            blocks.append({"type": "waterfall", "title": "What changed", "data": w})
    elif it == "week_drivers":
        w = (intent["week"] or (base["low_week"] + 1)) - 1
        wi = core.week_index(b.as_of, b.inp.horizon)
        items, tin, tout = [], 0.0, 0.0
        for f in b.inp.flows:
            if 0 <= f.expected_day < b.inp.horizon and int(wi[f.expected_day]) == w:
                v = f.amount * f.prob * (b.inp.fx_spot.get(f.currency, 1.0) if f.currency != "USD" else 1.0)
                items.append((v, f))
                tin += max(v, 0)
                tout += min(v, 0)
        for p in b.inp.patterns:
            v = float(p.mean[: b.inp.horizon][wi == w].sum())
            tin += max(v, 0)
            tout += min(v, 0)
        fin = fmoney(fs, tin, "Expected inflows that week")
        fout = fmoney(fs, -tout, "Expected outflows that week")
        net = fmoney(fs, tin + tout, "Net flow that week", tin + tout)
        wk = ftext(fs, week_words(weeks, w), "Week")
        top = sorted(items, key=lambda x: -abs(x[0]))[:3]
        parts = []
        for v, f in top:
            fid = fmoney(fs, v, f.label, v)
            parts.append(f"{restore_names(f.label, {})} ({{{{{fid}|delta}}}})")
            ids.append(fid)
        tmpl = f"In {{{{{wk}}}}} about {{{{{fin}}}}} is expected in and {{{{{fout}}}}} out, a net {{{{{net}|delta}}}}. The biggest items: " + "; ".join(parts) + "."
        ids += [fin, fout, net, wk]
        blocks.append({"type": "bars", "title": "Biggest items that week", "data": [{"label": restore_names(f.label, b.meta.names), "amount": S.money(v), "certainty": f.certainty} for v, f in top]})
    elif it == "invoiced_share":
        H = min(35, b.inp.horizon)
        inv = sum(f.amount * f.prob * (b.inp.fx_spot.get(f.currency, 1.0)) * (sum(w for o, w in zip(f.offsets, f.weights) if f.day + o < H) / sum(f.weights) if f.offsets else (1 if f.day < H else 0))
                  for f in b.inp.flows if f.layer == "L2" and f.amount > 0)
        rr = sum(float(p.mean[:H].sum()) for p in b.inp.patterns if p.source == "runrate" and p.category == "customer_receipts")
        other = sum(float(p.mean[:H].sum()) for p in b.inp.patterns if p.source == "baseline" and p.mean[:H].sum() > 0)
        tot = inv + rr + other
        fi = fmoney(fs, inv, "Receipts in the next five weeks from invoices already issued")
        fr = fmoney(fs, rr, "Receipts expected from invoices not yet issued (run rate)")
        fp = fpct(fs, int(round(10000 * inv / tot)) if tot else 0, "Share of expected receipts already invoiced", desc="Cash engine, expected path")
        tmpl = f"Over the next five weeks {{{{{fp}}}}} of expected receipts are already invoiced ({{{{{fi}}}}}). Another {{{{{fr}}}}} is expected from invoices not yet issued, based on the recent run rate."
        ids += [fi, fr, fp]
    elif it == "tightest_entity":
        rows = []
        for sc in S.scopes(b.inp, b.meta):
            if not sc.startswith("entity:"):
                continue
            m = b.stored.get(sc) or S._metrics_json(b.inp, S.evaluate(b, sc, [], templates)["m"], S.scope_buffer(b.inp, b.meta, sc))
            rows.append((m["low"] - (m["buffer"] or 0), sc, m))
        rows.sort(key=lambda r: r[0])
        if not rows:
            tmpl = "There is only one entity in this projection."
        else:
            room, sc, m = rows[0]
            nm = ftext(fs, S.scope_label(b.meta, sc), "Tightest entity")
            lo = fmoney(fs, m["low"], "Its lowest expected cash")
            rm = fmoney(fs, room, "Room above its buffer at the low point", room)
            wk = ftext(fs, week_words(weeks, m["low_week"]), "Week")
            tmpl = f"{{{{{nm}}}}} is the tightest: its expected low is {{{{{lo}}}}} in {{{{{wk}}}}}, leaving {{{{{rm}|delta}}}} above its buffer."
            ids += [nm, lo, rm, wk]
            blocks.append({"type": "table", "title": "Entities by room above buffer", "data": [{"entity": S.scope_label(b.meta, s_), "low": S.money(m_["low"]), "room": S.money(r_)}
                                                                                                for r_, s_, m_ in rows]})
    elif it == "breach":
        pk = fpct(fs, base["peak_bps"], "Peak chance of going below the buffer")
        pw = ftext(fs, week_words(weeks, base["peak_week"]), "Week of peak risk")
        n = sum(1 for x in base["breach_bps"] if x > comfort)
        nw = fcount(fs, n, "Weeks above the comfort level")
        tmpl = f"The chance of dropping below the buffer peaks at {{{{{pk}}}}} in {{{{{pw}}}}}. {{{{{nw}}}}} of the next thirteen weeks are above the comfort level."
        ids += [pk, pw, nw]
    else:   # low_point, outlook, other
        lo = fmoney(fs, base["low"], "Lowest expected cash")
        wk = ftext(fs, week_words(weeks, base["low_week"]), "Week of the low point")
        undrawn = b.inp.facility_undrawn
        hd = fmoney(fs, base["low"] + undrawn - b.inp.buffer, "Headroom at the low point (cash + undrawn revolver − buffer)")
        p10 = fmoney(fs, base["p10_low"], "Low point in a bad case (P10)", desc="Monte Carlo")
        tmpl = f"Cash is expected to bottom out at {{{{{lo}}}}} in {{{{{wk}}}}}, with headroom of {{{{{hd}}}}}. In a bad case (one in ten) it could go as low as {{{{{p10}}}}}."
        ids += [lo, wk, hd, p10]
        if it == "outlook":
            pk = fpct(fs, base["peak_bps"], "Peak chance of going below the buffer")
            cash = fmoney(fs, float(S.scope_series(b.inp, {c: np.array([v]) for c, v in b.inp.opening.items()}, "company")[0]), "Cash today")
            tmpl = f"Cash today is {{{{{cash}}}}}. " + tmpl + f" The chance of dropping below the buffer peaks at {{{{{pk}}}}}" + (", above the comfort level." if base["peak_bps"] > comfort else ".")
            ids += [pk, cash]
            acc = await S.accuracy_summary(s, b.company_id)
            if acc.get("coverage_bps") is not None:
                cv = fpct(fs, acc["coverage_bps"], "Share of actual balances inside the forecast range (backtest)", desc="Accuracy, ACC-01")
                tmpl += f" Over recent weeks {{{{{cv}}}}} of actual balances landed inside the forecast range."
                ids.append(cv)
    text, wby = await words(st, "navigator", text, fs, tmpl, ids, [], b.meta.names)
    return {"kind": "navigator", "intent": it, "intent_by": by, "text": restore_names(fs.render(text), b.meta.names), "segments": segments(fs, text, b.meta.names),
            "facts": {k: f.public() for k, f in fs.facts.items()}, "blocks": blocks, "by": wby}


# ---- runtime entry points (wired into the AI router) ------------------------------------------------------------------------------------------------------------
async def run(st: RunState, text: str) -> dict:
    """Both cash agents in one entry: the Simulator when the context says so (the Studio card), otherwise the Navigator."""
    agent = st.agent
    await st.emit("run.started", {"agent": agent})
    async with read_session() as s:
        if not await S.has_data(s, st.company_id):
            await st.emit("notice", {"kind": "failed", "text": "There is no cash data for this company yet. Upload invoices and bills on the Data inputs page."})
            return {"summary": "No cash data."}
        b = await S.get_base(s, st.company_id)
        templates = S.templates_for(await S.stress_rows(s, st.company_id))
        offline = CashOffline(parse_levers(text, b, templates), classify(text))
        make_gateway(st, offline, cassette="cash")
        st.plan = [{"id": "p1", "label": "Reading the question", "status": "running"}, {"id": "p2", "label": "Running the cash engine", "status": "pending"},
                   {"id": "p3", "label": "Writing the note", "status": "pending"}]
        await st.emit("plan.updated", {"steps": st.plan})
        if agent == "cash_simulator":
            out = await simulate_text(b, text, templates, st, current=st.context.get("levers") or [])
        else:
            out = await navigate(s, b, text, templates, st)
    for p in st.plan:
        p["status"] = "done"
    await st.emit("plan.updated", {"steps": st.plan})
    st.facts.drain_new()
    await st.emit("cash.answer", out)
    return {"summary": out.get("text", "")[:300]}


# ---- CFA-03 Liquidity Guardian --------------------------------------------------------------------------------------------------------------------------------------
async def guardian(s: AsyncSession, company_id: str, send: bool = True) -> dict:
    """Deterministic checks first; the note is a template (a model may reword it in live mode). One alert per day at most (dedupe key per day)."""
    from app.domain.alerts.service import emit
    from app.entitlements.admin import who_can
    from app.models.cash import CashAccuracy, CashOpenItem, CashSnapshot

    b = await S.get_base(s, company_id)
    templates = S.templates_for(await S.stress_rows(s, company_id))
    st = b.meta.settings
    comfort = int(st.get("comfort_bps", 1500))
    cur = b.stored.get("company")
    weeks = core.week_starts(b.as_of, b.inp.horizon)
    fs = FactStore()
    findings: list[dict] = []
    if cur and cur["peak_bps"] > comfort:
        pk = fpct(fs, cur["peak_bps"], "Peak chance of going below the buffer")
        findings.append({"check": "breach_risk", "text": f"The chance of going below the buffer peaks at {{{{{pk}}}}} in {week_words(weeks, cur['peak_week'])}."})
    cov = next((x for x in b.meta.buffers if x["kind"] == "covenant"), None)
    if cur and cov and cur["p10_low"] < cov["amount"]:
        p10 = fmoney(fs, cur["p10_low"], "Bad-case (P10) low point")
        findings.append({"check": "covenant", "text": f"In a bad case cash falls to {{{{{p10}}}}}, under the {cov['label'].lower()}."})
    prev = await s.scalar(select(CashSnapshot).where(CashSnapshot.company_id == company_id, CashSnapshot.as_of < b.as_of.isoformat()).order_by(CashSnapshot.as_of.desc()).limit(1))
    if prev and cur:
        pm = ((prev.metrics_json or {}).get("scopes") or {}).get("company") or {}
        if pm.get("low"):
            moved = cur["low"] - pm["low"]
            if abs(moved) >= max(0.05 * abs(pm["low"]), 500_000_00):
                mv = fmoney(fs, cur["low"], "Lowest expected cash now", moved)
                findings.append({"check": "low_point_moved", "text": f"The expected low point moved {{{{{mv}|delta}}}} since the last projection, to {{{{{mv}}}}}."})
    od = sorted([f for f in b.inp.flows if f.overdue and f.amount > 0], key=lambda f: -f.amount)
    if od and od[0].amount >= 1_000_000_00:
        f = od[0]
        v = fmoney(fs, f.amount * b.inp.fx_spot.get(f.currency, 1.0), f"{b.meta.names.get(f.counterparty or '', 'A customer')} overdue invoice")
        findings.append({"check": "overdue_receipt", "text": f"{b.meta.names.get(f.counterparty or '', 'A customer')} is late on {{{{{v}}}}}."})
    accs = (await s.scalars(select(CashAccuracy).where(CashAccuracy.company_id == company_id, CashAccuracy.horizon == "5d").order_by(CashAccuracy.as_of.desc()).limit(9))).all()
    if len(accs) >= 4:
        last, usual = accs[0].wape_bps, float(np.median([a.wape_bps for a in accs[1:]]))
        if usual > 0 and last > 2 * usual:
            findings.append({"check": "error_spike", "text": "Last week's forecast error was more than twice its usual size. The Forecast Coach has the details."})
    ceil = next((x for x in b.meta.buffers if x["kind"] == "ceiling"), None)
    if cur and ceil:
        above = sum(1 for v in cur["expected"] if v > ceil["amount"])
        if above >= 3:
            n = fcount(fs, above, "Weeks above the idle cash ceiling")
            findings.append({"check": "idle_cash", "text": f"Expected cash is above the idle cash ceiling for {{{{{n}}}}} weeks; some could be invested."})
    proposal = None
    if any(x["check"] in ("breach_risk", "covenant") for x in findings):
        fix = S.find_fix(b, [], templates)
        if fix.get("actions"):
            proposal = fix
            findings.append({"check": "fix", "text": "The smallest fix: " + "; ".join(a["label"] for a in fix["actions"]) + "."})
    out = {"findings": findings, "fix": proposal, "sent": 0}
    if not findings or not send:
        out["text"] = fs.render(" ".join(x["text"] for x in findings)) if findings else "Nothing important changed."
        return out
    body = fs.render(" ".join(x["text"] for x in findings))
    title = "Cash outlook needs a look" if any(x["check"] in ("breach_risk", "covenant") for x in findings) else "Cash outlook changed"
    users = [u["user_id"] for u in await who_can(s, company_id, "liquidity.forecast.edit")]
    alerts = await emit(s, "liq.guardian", company_id, title=title, body=body, link="/liquidity/forecast", user_ids=users, severity="warning",
                        dedupe_key=f"liq.guardian:{company_id}:{b.as_of.isoformat()}")
    out.update({"text": body, "sent": len(alerts), "title": title})
    return out


# ---- CFA-04 Forecast Coach ---------------------------------------------------------------------------------------------------------------------------------------------
async def coach(s: AsyncSession, ctx, make_proposals: bool = True) -> dict:  # noqa: ANN001
    """Where the forecast was wrong and why, with assumption changes as proposals. Reads accuracy and payment history; changes nothing itself."""
    from app.cash import proposals as P
    from app.cash.engine import timing
    from app.models.cash import CashActual, CashOpenItem
    from app.models.enh22 import AgentProposal

    cid = ctx.company_id
    b = await S.get_base(s, cid)
    today = clock.today()
    fs = FactStore()
    notes: list[dict] = []
    proposals: list[str] = []
    pending = {(p.payload_json or {}).get("ref") or (p.payload_json or {}).get("label") for p in (await s.scalars(
        select(AgentProposal).where(AgentProposal.company_id == cid, AgentProposal.kind == "cash_assumption", AgentProposal.status == "pending"))).all()}
    # 1) customers paying later than their profile lately (timing error)
    since = (today - timedelta(days=35)).isoformat()
    recent = (await s.execute(select(CashOpenItem.counterparty_ref, CashOpenItem.segment, CashOpenItem.due_date, CashOpenItem.paid_date, CashOpenItem.amount, CashOpenItem.currency).where(
        CashOpenItem.company_id == cid, CashOpenItem.kind == "ar", CashOpenItem.paid_date >= since, CashOpenItem.paid_date < today.isoformat()))).all()
    by: dict[str, list[tuple[int, float]]] = {}
    for ref, seg, due, paid, amt, ccy in recent:
        by.setdefault(ref, []).append((timing.bd_diff(date.fromisoformat(due), date.fromisoformat(paid)), float(amt) * b.inp.fx_spot.get(ccy, 1.0)))
    # profiles as fitted before the recent window (what the forecast assumed)
    items = (await s.scalars(select(CashOpenItem).where(CashOpenItem.company_id == cid, CashOpenItem.kind == "ar"))).all()
    hist = [{"ref": i.counterparty_ref, "segment": i.segment, "due_date": i.due_date, "paid_date": i.paid_date, "status": i.status} for i in items]
    old = timing.fit_profiles(hist, date.fromisoformat(since))
    slips = slipping({k: p.mean for k, p in old.items() if p.basis == "own"}, by)
    if slips:
        seg = {i.counterparty_ref: i.segment for i in items}
        segs = {seg.get(r) for r, *_ in slips}
        moved = fmoney(fs, sum(x[3] for x in slips) * 100, "Receipts from customers who paid later than usual (last five weeks)", desc="Payment history")
        n = fcount(fs, len(slips), "Customers paying later than their history")
        notes.append({"kind": "timing", "text": f"{{{{{n}}}}} customers{' in the ' + next(iter(segs)) + ' segment' if len(segs) == 1 and None not in segs else ''} "
                                               f"paid later than their history in the last five weeks, on {{{{{moved}}}}} of receipts. That is timing, not lost money."})
        for ref, m0, m1, amt in slips[:5]:
            if ref in pending:
                continue
            if make_proposals:
                p = await P.propose_assumption(s, ctx, {"type": "profile_override", "ref": ref, "mean_days": round(m1, 1), "previous_mean_days": round(m0, 1)},
                                               f"Assume {b.meta.names.get(ref, ref)} pays about {round(m1)} business days after the due date (it was {round(m0)})",
                                               [{"tool": "payment_history", "summary": f"{len(by[ref])} payments in the last five weeks", "data": {"recent_mean": round(m1, 1), "profile_mean": round(m0, 1)}}], 75)
                proposals.append(p.id)
    # 2) a recurring payment in history that no schedule or plan covers
    rows = (await s.execute(select(CashActual.counterparty_ref, CashActual.date, CashActual.amount, CashActual.category).where(
        CashActual.company_id == cid, CashActual.layer == "L3", CashActual.counterparty_ref.is_not(None), CashActual.date >= (today - timedelta(days=200)).isoformat()))).all()
    grp: dict[str, list] = {}
    for ref, d, amt, cat in rows:
        grp.setdefault(ref, []).append((d, float(amt), cat))
    planned = {f.label for f in b.inp.flows if f.layer in ("L1", "L4")}
    for ref, xs in grp.items():
        if not is_recurring(xs):
            continue
        amts = [abs(a) for _, a, _ in xs]
        days = [int(d[8:10]) for d, _, _ in xs]
        if True:
            label = f"Monthly payment to {b.meta.names.get(ref, 'a lessor')}"
            if label in planned or label in pending:
                continue
            amt = fmoney(fs, -np.mean(amts) * 100, label, desc="Cash history (unexplained, L3)")
            notes.append({"kind": "missing", "text": f"A payment of about {{{{{amt}}}}} goes to the same lessor around the same day each month but is not in any schedule. "
                                                    "Adding it as a recurring item makes the forecast steadier."})
            nd = date(today.year + (today.month // 12), today.month % 12 + 1, int(np.median(days)))
            if make_proposals:
                p = await P.propose_assumption(s, ctx, {"type": "recurring_item", "label": label, "ref": label, "amount": str(round(float(np.mean(amts)), 2)), "next_date": nd.isoformat(),
                                                        "category": xs[0][2], "months": 6}, f"Add {label} as a recurring outflow for the next six months",
                                               [{"tool": "cash_history", "summary": f"{len(xs)} payments of the same size around day {int(np.median(days))}"}], 70)
                proposals.append(p.id)
    # 3) data gaps
    latest = dict((await s.execute(select(CashOpenItem.kind, func.max(CashOpenItem.issue_date)).where(CashOpenItem.company_id == cid).group_by(CashOpenItem.kind))).all())
    for kind, nm in (("ar", "customer invoices"), ("ap", "supplier bills")):
        if latest.get(kind) and latest[kind] < (today - timedelta(days=8)).isoformat():
            notes.append({"kind": "data_gap", "text": f"No new {nm} have been loaded for more than a week. Upload this week's file on the Data inputs page."})
    acc = await S.accuracy_summary(s, cid)
    if acc.get("coverage_bps") is not None:
        cv = fpct(fs, acc["coverage_bps"], "Share of actual balances inside the forecast range", desc="Backtest, ACC-01")
        notes.insert(0, {"kind": "coverage", "text": f"Over the backtest {{{{{cv}}}}} of actual week-end balances landed inside the forecast range (the target is about eight in ten)."})
    for n_ in notes:
        n_["segments"] = segments(fs, n_["text"], b.meta.names)
        n_["plain"] = restore_names(fs.render(n_["text"]), b.meta.names)
    return {"notes": notes, "proposals": proposals, "facts": {k: f.public() for k, f in fs.facts.items()}}


def slipping(profile_mean: dict[str, float], recent: dict[str, list[tuple[int, float]]], min_items: int = 3, threshold: float = 4.0) -> list[tuple[str, float, float, float]]:
    """Counterparties whose recent payments (business days after due) run at least `threshold` days later than the profile the forecast used.
    Returns (ref, profile mean, recent mean, amount) by amount. Pure, for the Coach's golden set."""
    out = []
    for ref, xs in recent.items():
        m0 = profile_mean.get(ref)
        if m0 is None or len(xs) < min_items:
            continue
        m1 = float(np.mean([x[0] for x in xs]))
        if m1 - m0 >= threshold:
            out.append((ref, m0, m1, float(sum(x[1] for x in xs))))
    return sorted(out, key=lambda x: -x[3])


def is_recurring(xs: list[tuple[str, float, str]]) -> bool:
    """At least four payments of nearly the same size on nearly the same day of the month."""
    if len(xs) < 4:
        return False
    amts = [abs(a) for _, a, _ in xs]
    days = [int(d[8:10]) for d, _, _ in xs]
    return float(np.std(amts)) / max(float(np.mean(amts)), 1.0) < 0.05 and max(days) - min(days) <= 3


# ---- jobs (BJ-27..32) ------------------------------------------------------------------------------------------------------------------------------------------------------
async def _companies(s: AsyncSession) -> list[str]:
    from app.models.cash import CashOpenItem

    return list((await s.scalars(select(CashOpenItem.company_id).distinct())).all())


async def bj_27(s: AsyncSession) -> dict:
    n = 0
    for cid in await _companies(s):
        from app.models.cash import CashBaselineModel
        from sqlalchemy import delete

        await s.execute(delete(CashBaselineModel).where(CashBaselineModel.company_id == cid))
        await S.refresh(s, cid)
        r = await S.backtest(s, cid)
        n += r["snapshots"]
    return {"backtests": n}


async def bj_28(s: AsyncSession) -> dict:
    n = 0
    for cid in await _companies(s):
        await S.refresh(s, cid)
        n += 1
    return {"refreshed": n}


async def bj_30(s: AsyncSession) -> dict:
    return {"scored": sum([await S.score_accuracy(s, cid) for cid in await _companies(s)])}


async def bj_31(s: AsyncSession) -> dict:
    sent = 0
    for cid in await _companies(s):
        sent += (await guardian(s, cid))["sent"]
    return {"alerts": sent}


async def bj_32(s: AsyncSession) -> dict:
    """Weekly Cash Outlook: the Navigator's outlook answer as a recipe (template only, no model call), kept on the snapshot and sent as an in-app note."""
    from app.domain.alerts.service import emit
    from app.entitlements.admin import who_can
    from app.models.cash import CashSnapshot

    n = 0
    for cid in await _companies(s):
        b = await S.get_base(s, cid)
        out = await navigate(s, b, "weekly outlook", S.templates_for(await S.stress_rows(s, cid)))
        if b.snapshot_id:
            snap = await s.get(CashSnapshot, b.snapshot_id)
            if snap:
                snap.metrics_json = {**(snap.metrics_json or {}), "outlook": {"text": out["text"], "segments": out["segments"], "facts": out["facts"]}}
        users = [u["user_id"] for u in await who_can(s, cid, "liquidity.view")]
        await emit(s, "liq.guardian", cid, title="Weekly Cash Outlook", body=out["text"], link="/liquidity/forecast", user_ids=users, severity="info",
                   dedupe_key=f"liq.outlook:{cid}:{b.as_of.isoformat()}")
        n += 1
    return {"outlooks": n}


HANDLERS = {"BJ-27": bj_27, "BJ-28": bj_28, "BJ-29": bj_28, "BJ-30": bj_30, "BJ-31": bj_31, "BJ-32": bj_32}

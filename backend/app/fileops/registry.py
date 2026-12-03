"""FileOps catalogue loader: validates FI-*.yaml, BJ-*.yaml, layouts and partners against schemas at startup and seeds them into SQLite (FOPS-05, SPEC_ENHANCEMENTS 9)."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import jsonschema
import yaml
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.types import uuid7
from app.fileops import codec
from app.models.fileops import Channel, Interface, JobDef, JobDependency, Layout, LayoutVersion, Partner, PartnerContact

BASE = Path(__file__).parent

INTERFACE_SCHEMA = {
    "type": "object", "required": ["id", "name", "partner", "direction", "format", "layout", "schedule"],
    "properties": {"id": {"pattern": r"^FI-\d{3}$"}, "direction": {"enum": ["in", "out", "both"]}, "schedule": {"type": "object", "required": ["kind"], "properties": {
        "kind": {"enum": ["daily", "intraday", "windows", "monthly", "weekly", "event"]}}}, "depends_on": {"type": "array"}}}
JOB_SCHEMA = {"type": "object", "required": ["id", "name", "schedule"], "properties": {"id": {"pattern": r"^(BJ|PJ)-\d{2}$"}}}
LAYOUT_SCHEMA = {"type": "object", "required": ["code", "kind"], "properties": {"kind": {"enum": ["fixed", "delimited", "ebcdic", "bai2", "nacha", "xml", "json", "swift"]}}}
PARTNER_SCHEMA = {"type": "object", "required": ["code", "name", "kind"]}

CHANNELS = [("local", "Local folder"), ("sftp", "Simulated SFTP"), ("tibco", "Simulated TIBCO EMS"), ("mq", "Simulated MQ"), ("http", "HTTP API")]


class CatalogError(RuntimeError):
    pass


def _load(path: Path, schema: dict) -> dict:
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        jsonschema.validate(data, schema)
    except (yaml.YAMLError, jsonschema.ValidationError) as e:
        raise CatalogError(f"{path.relative_to(BASE.parent.parent)}: {getattr(e, 'message', e)}") from e
    return data


@lru_cache(maxsize=1)
def interfaces() -> dict[str, dict]:
    return {d["id"]: d for d in (_load(p, INTERFACE_SCHEMA) for p in sorted((BASE / "catalog").glob("FI-*.yaml")))}


@lru_cache(maxsize=1)
def jobs() -> dict[str, dict]:
    return {d["id"]: d for d in (_load(p, JOB_SCHEMA) for p in sorted([*(BASE / "jobs").glob("BJ-*.yaml"), *(BASE / "jobs").glob("PJ-*.yaml")]))}


@lru_cache(maxsize=1)
def layouts() -> dict[str, dict]:
    return {d["code"]: d for d in (_load(p, LAYOUT_SCHEMA) for p in sorted((BASE / "layouts").glob("*.yaml")))}


@lru_cache(maxsize=1)
def partners() -> dict[str, dict]:
    raw = yaml.safe_load((BASE / "partners.yaml").read_text(encoding="utf-8"))["partners"]
    for p in raw:
        jsonschema.validate(p, PARTNER_SCHEMA)
    return {p["code"]: p for p in raw}


def validate_all() -> dict[str, int]:
    """Startup check: every file parses, every reference resolves, the dependency graph has no cycle."""
    ifs, js, ls, ps = interfaces(), jobs(), layouts(), partners()
    for i in ifs.values():
        if i["partner"] not in ps:
            raise CatalogError(f"{i['id']}: unknown partner {i['partner']}.")
        if i["layout"] not in ls:
            raise CatalogError(f"{i['id']}: unknown layout {i['layout']}.")
        for dep in i.get("depends_on", []):
            if dep not in ifs and dep not in js:
                raise CatalogError(f"{i['id']}: unknown dependency {dep}.")
    for j in js.values():
        for dep in j.get("depends_on", []):
            if dep not in ifs and dep not in js:
                raise CatalogError(f"{j['id']}: unknown dependency {dep}.")
    graph = {**{k: list(v.get("depends_on", [])) for k, v in ifs.items()}, **{k: list(v.get("depends_on", [])) for k, v in js.items()}}
    state: dict[str, int] = {}

    def visit(n: str, trail: list[str]) -> None:
        if state.get(n) == 2:
            return
        if state.get(n) == 1:
            raise CatalogError("Dependency cycle: " + " -> ".join([*trail, n]))
        state[n] = 1
        for m in graph.get(n, []):
            visit(m, [*trail, n])
        state[n] = 2

    for n in graph:
        visit(n, [])
    return {"interfaces": len(ifs), "jobs": len(js), "layouts": len(ls), "partners": len(ps)}


def get_layout(code: str) -> codec.Layout | None:
    d = layouts().get(code)
    if not d or d.get("builtin"):
        return None
    return codec.Layout.from_dict(d)


def dag_edges() -> list[tuple[str, str]]:
    """(upstream, downstream) pairs, including event triggers ("after FI-001") and ack links."""
    edges = set()
    for coll in (interfaces(), jobs()):
        for k, v in coll.items():
            for d in v.get("depends_on", []):
                edges.add((d, k))
            for d in v.get("schedule", {}).get("after", []):
                edges.add((d, k))
    return sorted(edges)


async def seed(s: AsyncSession) -> dict[str, int]:
    """Idempotent: creates missing rows, leaves operator edits alone."""
    validate_all()
    n = {"partners": 0, "interfaces": 0, "jobs": 0, "layouts": 0}
    for code, name in CHANNELS:
        if await s.scalar(select(Channel.id).where(Channel.code == code)) is None:
            s.add(Channel(id=uuid7(), code=code, name=name))
    existing = {p.code: p for p in (await s.scalars(select(Partner))).all()}
    for code, p in partners().items():
        if code in existing:
            continue
        row = Partner(id=uuid7(), code=code, name=p["name"], kind=p["kind"], channel_code=p.get("channel", "local"), max_parallel=p.get("max_parallel", 2),
                      escalation_json=p.get("escalation", []), maintenance_json=p.get("maintenance", []))
        s.add(row)
        for c in p.get("contacts", []):
            s.add(PartnerContact(id=uuid7(), partner_id=row.id, name=c["name"], role=c.get("role", "primary"), email=c.get("email")))
        n["partners"] += 1
    have = set((await s.scalars(select(Interface.code))).all())
    for code, i in interfaces().items():
        if code in have:
            continue
        s.add(Interface(id=uuid7(), code=code, name=i["name"], partner_code=i["partner"], direction=i["direction"], format=i["format"], layout_code=i["layout"],
                        handler=i.get("handler", "generic"), owner_team=i.get("owner_team", "FileOps"), config_json=i, effective_from="2026-01-01"))
        n["interfaces"] += 1
    have_l = set((await s.scalars(select(Layout.code))).all())
    for code, d in layouts().items():
        if code in have_l:
            continue
        lay = Layout(id=uuid7(), code=code, name=d.get("name", code), kind=d["kind"])
        s.add(lay)
        s.add(LayoutVersion(id=uuid7(), layout_id=lay.id, layout_version=1, definition_json=d))
        n["layouts"] += 1
    have_j = set((await s.scalars(select(JobDef.code))).all())
    for code, j in {**{k: {**v, "kind": "interface"} for k, v in interfaces().items()}, **jobs()}.items():
        if code in have_j:
            continue
        s.add(JobDef(id=uuid7(), code=code, name=j["name"], kind=j.get("kind", "batch"), schedule_json=j["schedule"], handler=j.get("handler", "noop")))
        n["jobs"] += 1
        for d in j.get("depends_on", []):
            s.add(JobDependency(job_code=code, depends_on_code=d))
    await s.flush()
    return n

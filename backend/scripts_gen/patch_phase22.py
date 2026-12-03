"""One-off: wire phase 22 (agent platform) into startup, routers and models. Safe to rerun."""
p = "app/core/bootstrap.py"
s = open(p, encoding="utf-8").read()
if "validate_registry" not in s:
    a = '    out["reports"] = len(report_runner.catalog())\n'
    s = s.replace(a, a + '''    import app.agents.impl  # noqa: F401  (registers the agent handlers and proposal kinds)
    from app.agents import platform as agent_platform

    bad = agent_platform.validate_registry()
    if bad:
        raise RuntimeError("Agent registry is invalid: " + "; ".join(bad[:10]))
    out["agents"] = len(agent_platform.registry())
''', 1)
    open(p, "w", encoding="utf-8").write(s)

p = "app/api.py"
s = open(p, encoding="utf-8").read()
if "domain.agents.router" not in s:
    s = s.replace('    ("app.domain.sam.governance", ("router",)),', '    ("app.domain.sam.governance", ("router",)),\n    ("app.domain.agents.router", ("router",)),', 1)
    open(p, "w", encoding="utf-8").write(s)

q = "app/models/__init__.py"
t = open(q, encoding="utf-8").read()
if "enh22" not in t:
    open(q, "a", encoding="utf-8").write("from app.models.enh22 import *  # noqa: F401,F403\n")

# the router imports implementations so handlers are registered even when bootstrap did not run (tests)
p = "app/domain/agents/router.py"
s = open(p, encoding="utf-8").read()
if "import app.agents.impl" not in s:
    s = s.replace("from app.agents import platform as P\n", "import app.agents.impl  # noqa: F401\nfrom app.agents import platform as P\n", 1)
    open(p, "w", encoding="utf-8").write(s)
print("ok")

def sub(p, old, new, count=1):
    s = open(p, encoding="utf-8").read()
    assert old in s, (p, old)
    open(p, "w", encoding="utf-8").write(s.replace(old, new, count))


# model
p = "app/models/sam.py"
s = open(p, encoding="utf-8").read()
if "class SystemParam" not in s:
    s += '''

class SystemParam(Mixin, Base):
    """SAM-103: a global setting that has been changed from its default. Settings nobody changed have no row."""
    __tablename__ = "system_param"
    key: Mapped[str] = mapped_column(String(80), unique=True)
    value_json: Mapped[dict] = mapped_column(JSON, default=dict)  # {"v": value}
'''
    open(p, "w", encoding="utf-8").write(s)

# router
p = "app/domain/sam/router.py"
s = open(p, encoding="utf-8").read()
if "system_params" not in s:
    s = s.replace("from fastapi import APIRouter, Depends\n", "import os\n\nfrom fastapi import APIRouter, Depends\n", 1) if "\nimport os\n" not in s else s
    s = s.replace("ProductEnrollment, Personnel, TxnCodeMap\n", "ProductEnrollment, Personnel, SystemParam, TxnCodeMap\n", 1)
    s = s.replace("from app.sam import personnel as pers\n", "from app.sam import params\nfrom app.sam import personnel as pers\n", 1)
    s = s.replace('"txn_mapping", "staff_limit")', '"txn_mapping", "staff_limit", "system_param")', 1)
    s += open("scripts_gen/sys_routes.txt", encoding="utf-8").read()
    open(p, "w", encoding="utf-8").write(s)

# startup
sub("app/main.py", "            await load_overrides(s)\n", "            await load_overrides(s)\n            from app.sam import params as sam_params\n\n            await sam_params.load(s)\n")

# wiring: idle timeout and agent tool-call cap
sub("app/auth/router.py", '"idle_timeout_seconds": 900, "warning_seconds": 120,', '"idle_timeout_seconds": sam_params.get("session.idle_timeout_seconds"), "warning_seconds": sam_params.get("session.warning_seconds"),')
sub("app/agents/platform.py", 'if self.calls >= int(a.get("max_tool_calls", 20)):', 'if self.calls >= min(int(a.get("max_tool_calls", 20)), int(sam_params.get("agents.max_tool_calls"))):')

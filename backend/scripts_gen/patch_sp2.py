import yaml
def sub(p, old, new, count=1):
    s = open(p, encoding="utf-8").read()
    assert old in s, (p, old[:60])
    open(p, "w", encoding="utf-8").write(s.replace(old, new, count))

sub("app/entitlements/service.py", 'perm.startswith("transactions.") or perm.startswith("statements"):', 'perm.startswith("transactions.") or perm.startswith("statements") or perm.startswith("reports.special."):')
sub("app/entitlements/catalog.py", '"accounts.view", "transactions.view", "statements.view", "documents.view", "reports.view", "reports.run", "exports.run"]', '"accounts.view", "transactions.view", "statements.view", "documents.view", "reports.view", "reports.run", "exports.run", "reports.special.*"]')
sub("app/domain/alerts/catalog.py", '    ("report.ready", "Reports", "Report or export ready",', '    ("report.special", "Reports", "Special report available", "A new special report (for example ACH returns or an account analysis statement) is available.", "info", {}, False, None),\n    ("report.ready", "Reports", "Report or export ready",')
sub("app/fileops/sim.py", '    elif handler == "ach_rules_ack":', '    elif handler == "special_report_in":\n        from app.fileops import special\n        prod = next((c for c, p in special.products().items() if p["interface"] == code and p["format"] == "print_image"), "MISC")\n        fname, data = await special.demo_report(s, prod, companies=[c for c in [company_id] if c] or None)\n    elif handler == "ach_rules_ack":')
sub("app/fileops/pipeline.py", '    if restart_from is not None:\n        run = restart_from\n        run.status, run.error', '    if iface.get("handler") == "special_report_in" and restart_from is None:  # print-image reports are split by company, not loaded through a record layout (SRP-03)\n        from app.fileops import special\n        return await special.ingest(s, iface_code, name, data, trigger=trigger, sandbox=sandbox, requested_by=requested_by, test_reason=test_reason)\n    if restart_from is not None:\n        run = restart_from\n        run.status, run.error')
sub("app/core/bootstrap.py", '        out["workflows"] = await workflows.seed(s)\n', '        out["workflows"] = await workflows.seed(s)\n        from app.fileops import special\n\n        out["special_reports"] = await special.seed(s)\n')

# permissions: base + one per product
from importlib import import_module
import sys
sys.path.insert(0, ".")
sp = import_module("app.fileops.special")
p = "app/entitlements/permissions.yaml"
d = yaml.safe_load(open(p, encoding="utf-8"))
have = {x["code"] for x in d["permissions"]}
add = [("reports.special.view", "Special reports - view"), ("reports.special.export", "Special reports - download and print")] + [(sp.perm_code(c), f"Special report - {pr['name']} - view") for c, pr in sp.products().items()]
n = 0
with open(p, "a", encoding="utf-8") as f:
    for code, desc in add:
        if code in have:
            continue
        f.write(f"- code: {code}\n  description: {desc}\n  module: reports\n  action: {code.rsplit('.', 1)[1]}\n  grantable: true\n  sensitive: false\n")
        n += 1
print("permissions added", n)

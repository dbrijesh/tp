import re

routes = open("../frontend/src/app/routes.tsx", encoding="utf-8").read().split("\n")
nav_p = "../frontend/src/app/nav.ts"
nav = open(nav_p, encoding="utf-8").read()

# group -> [(path, label)]
PLAN = {
    "Dashboard": [("/dashboard/widgets", "Widget gallery")],
    "Accounts": [("/transactions/saved", "Saved searches"), ("/transactions/images", "Check images")],
    "Payments": [("/payments/history", "Payment history"), ("/payments/batches", "Batches"), ("/payments/tax", "Tax payment"), ("/payments/child-support", "Child support"), ("/payments/template-groups", "Template groups"),
                 ("/transfers/multi", "Multiple transfers"), ("/transfers/templates", "Transfer templates"), ("/transfers/scheduled", "Scheduled transfers"),
                 ("/payees/new", "Add a payee"), ("/payees/bank-directory", "Bank directory"), ("/payees/approvals", "Payee approvals"), ("/approvals/delegation", "Delegations")],
    "Fraud and positive pay": [("/positive-pay/ach", "ACH exceptions"), ("/positive-pay/decisions", "Decision history"), ("/positive-pay/reports", "Positive pay reports"), ("/positive-pay/issues/new", "Add a check issue"), ("/checks/returned", "Returned deposits")],
    "Liquidity": [("/liquidity/structures", "Concentration structures")],
    "Receivables": [("/receivables/collections", "Collections")],
    "Credit": [("/credit/cards/virtual", "Virtual cards")],
    "Messages and alerts": [("/messages/new", "New message"), ("/messages/call", "Request a call"), ("/alerts/settings", "Alert settings"), ("/alerts/contacts", "Contact points"), ("/alerts/guide", "Alerts guide")],
    "Learn": [("/assistant", "Help assistant")],
    "Administration": [("/admin/users/new", "New user")],
    "Clients": [("/backoffice/clients/onboard", "Onboard a client")],
}
PROFILE = [("/profile", "My profile"), ("/profile/devices", "Devices and sign-ins")]


def item(path, label):
    line = next(x for x in routes if f'path: "{path}"' in x)
    screen = re.search(r'screen: "([^"]+)"', line).group(1)
    anys = re.search(r"any: (\[[^\]]*\])", line)
    return f'{{ label: "{label}", path: "{path}", ' + (f"any: {anys.group(1)}, " if anys else "") + f'screen: "{screen}" }}'


for group, items in PLAN.items():
    start = nav.index(f'{{ label: "{group}", icon:')
    end = nav.index("] },", start)
    add = ", ".join(item(p, l) for p, l in items if f'path: "{p}"' not in nav)
    if add:
        nav = nav[:end] + (", " if not nav[:end].rstrip().endswith(",") else " ") + add + nav[end:]

if 'label: "My profile"' not in nav:
    grp = '  { label: "My profile", icon: Users, items: [' + ", ".join(item(p, l) for p, l in PROFILE) + "] },\n"
    nav = nav.replace('  { label: "Administration", icon: Settings,', grp + '  { label: "Administration", icon: Settings,', 1)
open(nav_p, "w", encoding="utf-8").write(nav)

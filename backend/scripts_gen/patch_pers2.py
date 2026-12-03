p = "app/domain/sam/router.py"
s = open(p, encoding="utf-8").read()
if "personnel_list" not in s:
    s = s.replace("ProductEnrollment, TxnCodeMap\n", "ProductEnrollment, Personnel, TxnCodeMap\n", 1)
    s = s.replace("from app.sam import admin\n", "from app.sam import admin\nfrom app.sam import personnel as pers\n", 1)
    s = s.replace('"holding_move", "txn_mapping")', '"holding_move", "txn_mapping", "staff_limit")', 1)
    s += open("scripts_gen/personnel_routes.txt", encoding="utf-8").read()
    open(p, "w", encoding="utf-8").write(s)

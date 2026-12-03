def sub(p, old, new):
    s = open(p, encoding="utf-8").read()
    assert old in s, (p, old[:60])
    open(p, "w", encoding="utf-8").write(s.replace(old, new, 1))
sub("app/fileops/extracts.py", 'Payment.status.notin_(["Draft", "Rejected", "Cancelled"])', 'Payment.status.in_(BILLABLE)')
sub("app/fileops/extracts.py", "async def billing_service(", '''# Payments that reached the bank are billable. R-BIL-03 uses this same list, so the count file and the report agree.
BILLABLE = ["AWAITING_TRANSMISSION", "TRANSMITTED", "ACKNOWLEDGED", "COMPLETED", "RETURNED", "REVERSED"]


async def billing_service(''')
sub("app/reports/catalog/bil.yaml", '''  status: ok
  data_source: payments
  variants:
    summary:
      group_by:
      - rail
      measures:
      - count''', '''  status: ok
  data_source: payments
  fixed_filters:
    status:
    - AWAITING_TRANSMISSION
    - TRANSMITTED
    - ACKNOWLEDGED
    - COMPLETED
    - RETURNED
    - REVERSED
  variants:
    summary:
      group_by:
      - rail
      measures:
      - count''')

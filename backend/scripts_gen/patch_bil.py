p = "app/reports/catalog/bil.yaml"
s = open(p, encoding="utf-8").read()
old = '''  description: Service usage counts
  status: no_source
  data_source: null
  note: Service usage counts are not part of this demo.
  variants:
    summary: &id003 {}
    detail: *id003
'''
new = '''  description: Service usage counts
  status: ok
  data_source: payments
  variants:
    summary:
      group_by:
      - rail
      measures:
      - count
    detail:
      fields:
      - reference
      - value_date
      - rail
      - status
      - amount
      - currency
      - account_name
'''
assert old in s
open(p, "w", encoding="utf-8").write(s.replace(old, new, 1))

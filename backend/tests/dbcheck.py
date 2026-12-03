"""Developer helper: quick data sanity report against backend/data/etreasury.db  (python tests/dbcheck.py)"""
import os
import sqlite3

c = sqlite3.connect("data/etreasury.db")


def q(s):
    return c.execute(s).fetchall()


print("accounts", q("select count(*) from account"), q("select co.short_code, count(*) from account a join company co on co.id=a.company_id group by 1"))
print("txns", q('select count(*) from "transaction"'), "snaps", q("select count(*) from balance_snapshot"), "stmts", q("select count(*) from statement"))
print("status", q('select status,count(*) from "transaction" group by 1'))
print("rails", len(q('select distinct rail from "transaction"')), "bai", len(q('select distinct bai_type_code from "transaction"')),
      "sec", len(q('select distinct sec_code from "transaction" where sec_code is not null')))
print("subtypes", len(q("select distinct account_subtype from account")))
print("min/max date", q('select min(posted_date), max(posted_date) from "transaction"'))
print("negative avail", q("select count(*) from account_balance where current_available<0"))
print("fts payroll", q("select count(*) from txn_fts where txn_fts match 'payroll'"))
print("db MB", os.path.getsize("data/etreasury.db") / 1e6)

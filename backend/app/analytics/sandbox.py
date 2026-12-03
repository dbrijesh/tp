"""The SQL sandbox (SPEC_BANK_ADMIN SAM-233..236). SQL from staff runs only here, on a separate read-only SQLite connection.

How it is held shut:
  - the file is opened with mode=ro, and an authorizer allows reads only through `sbx_*` views: a top-level read of any other table is refused, and so are ATTACH, PRAGMA, writes and any function not on the allow list;
  - the views mask account numbers, names and tax ids with registered functions, so a raw value is never returned;
  - every view joins a temporary table `sbx_scope(company_id)` filled when the connection opens from the staff member's data scope;
  - a statement stops after 30 seconds and the screen gets 1,000 rows; an export is larger, watermarked and recorded as an export."""
from __future__ import annotations

import asyncio
import hashlib
import re
import sqlite3
import time
from datetime import datetime, timezone

from app.core.config import settings
from app.core.errors import AppError

SCREEN_ROWS = 1000
EXPORT_ROWS = 100_000
TIMEOUT_S = 30
SENSITIVE_VIEWS = ("sbx_accounts", "sbx_payments", "sbx_users")
FUNCS = {"count", "sum", "avg", "min", "max", "total", "round", "abs", "length", "lower", "upper", "substr", "coalesce", "ifnull", "nullif", "date", "datetime", "strftime", "printf", "group_concat", "trim", "ltrim", "rtrim",
         "replace", "instr", "iif", "typeof", "mask_acct", "mask_tin", "mask_name", "like", "glob", "julianday", "row_number", "rank", "dense_rank", "lag", "lead", "cast", "time", "unixepoch", "sign"}

VIEWS = {
    "sbx_companies": ("SELECT c.id AS company_id, c.name AS name, c.segment AS segment, c.status AS status, c.cos_code AS cos_code, c.base_currency AS base_currency, c.created_at AS created_at "
                      "FROM company c JOIN sbx_scope s ON s.company_id = c.id"),
    "sbx_accounts": ("SELECT a.company_id AS company_id, a.id AS account_id, mask_acct(a.account_number_last4) AS account, mask_name(a.nickname) AS nickname, a.account_type AS account_type, a.account_subtype AS account_subtype, "
                     "a.currency AS currency, a.country AS country, a.status AS status, a.role AS role FROM account a JOIN sbx_scope s ON s.company_id = a.company_id"),
    "sbx_payments": ("SELECT p.company_id AS company_id, p.id AS payment_id, p.reference AS reference, p.rail AS rail, p.status AS status, p.currency AS currency, p.amount AS amount_e4, "
                     "printf('%d.%04d', p.amount / 10000, p.amount % 10000) AS amount, p.value_date AS value_date, p.entry_mode AS entry_mode, mask_name(p.payee_name) AS payee, p.created_at AS created_at "
                     "FROM payment p JOIN sbx_scope s ON s.company_id = p.company_id"),
    "sbx_users": ("SELECT u.company_id AS company_id, u.id AS user_id, mask_name(u.display_name) AS name, u.status AS status, u.last_login_at AS last_login_at, u.created_at AS created_at "
                  "FROM \"user\" u JOIN sbx_scope s ON s.company_id = u.company_id WHERE u.user_type = 'client'"),
    "sbx_usage": ("SELECT g.company_id AS company_id, g.period AS period, g.metric AS metric, g.qty AS qty FROM usage_counter g JOIN sbx_scope s ON s.company_id = g.company_id"),
}
DOC = {"sbx_companies": "Companies in your scope.", "sbx_accounts": "Accounts with masked numbers and nicknames.", "sbx_payments": "Payments. amount_e4 is the amount in ten-thousandths, amount is the same as text. Payee names are masked.",
       "sbx_users": "Client users with masked names.", "sbx_usage": "Monthly metered usage per company."}


def mask_acct(v):
    s = "" if v is None else str(v)
    return "****" + s[-4:] if s else None


def mask_tin(v):
    s = re.sub(r"\D", "", "" if v is None else str(v))
    return "***-**-" + s[-4:] if s else None


def mask_name(v):
    s = "" if v is None else str(v).strip()
    return None if not s else " ".join(w[0] + "***" for w in s.split())


def _authorizer(action, a1, a2, dbname, source):  # noqa: ANN001
    if action == sqlite3.SQLITE_SELECT:
        return sqlite3.SQLITE_OK
    if action == sqlite3.SQLITE_READ:
        if dbname is None:  # a WITH-clause name or a sub-select: not a stored table, which always has a database name
            return sqlite3.SQLITE_OK
        if source is not None and source.startswith("sbx_"):  # a read made on behalf of one of our views
            return sqlite3.SQLITE_OK
        if source is None and a1 and a1.startswith("sbx_") and a1 != "sbx_scope":  # a top-level read of a view
            return sqlite3.SQLITE_OK
        return sqlite3.SQLITE_DENY
    if action == sqlite3.SQLITE_FUNCTION:
        return sqlite3.SQLITE_OK if (a2 or "").lower() in FUNCS else sqlite3.SQLITE_DENY
    if action == getattr(sqlite3, "SQLITE_RECURSIVE", -1):
        return sqlite3.SQLITE_OK
    return sqlite3.SQLITE_DENY


def open_sandbox(company_ids: list[str]) -> sqlite3.Connection:
    path = settings.db_path.resolve().as_posix()
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=5, check_same_thread=False)
    for name, fn in (("mask_acct", mask_acct), ("mask_tin", mask_tin), ("mask_name", mask_name)):
        conn.create_function(name, 1, fn, deterministic=True)
    conn.execute("CREATE TEMP TABLE sbx_scope (company_id TEXT PRIMARY KEY)")
    conn.executemany("INSERT INTO sbx_scope VALUES (?)", [(c,) for c in company_ids])
    for v, sql in VIEWS.items():
        conn.execute(f"CREATE TEMP VIEW {v} AS {sql}")
    conn.set_authorizer(_authorizer)  # from here on, only what the authorizer allows
    return conn


def views_used(sql: str) -> list[str]:
    return sorted(set(re.findall(r"\bsbx_[a-z_]+\b", sql.lower())))


def needs_reason(sql: str) -> bool:
    return any(v in SENSITIVE_VIEWS for v in views_used(sql))


def check(sql: str) -> str:
    s = (sql or "").strip().rstrip(";").strip()
    if not s:
        raise AppError("VALIDATION_ERROR", "Type a query first.")
    if not re.match(r"(?is)^(select|with)\b", s):
        raise AppError("VALIDATION_ERROR", "Only SELECT queries are allowed here.")
    return s


def _run_sync(company_ids: list[str], sql: str, limit: int) -> dict:
    conn = open_sandbox(company_ids)
    t0 = time.monotonic()

    def stop() -> int:
        return 1 if time.monotonic() - t0 > TIMEOUT_S else 0

    conn.set_progress_handler(stop, 20000)
    try:
        cur = conn.execute(sql)
        cols = [d[0] for d in cur.description or []]
        rows = cur.fetchmany(limit + 1)
        return {"columns": cols, "rows": [list(r) for r in rows[:limit]], "truncated": len(rows) > limit, "ms": int((time.monotonic() - t0) * 1000)}
    except sqlite3.OperationalError as e:
        msg = str(e)
        if "interrupted" in msg:
            raise AppError("TIMEOUT", f"The query ran for more than {TIMEOUT_S} seconds and was stopped. Narrow it and try again.") from None
        if "not authorized" in msg or "prohibited" in msg:
            raise AppError("FORBIDDEN", "That query reads something the sandbox does not allow. Use the sbx_ views only.") from None
        raise AppError("VALIDATION_ERROR", f"The query did not run: {msg}.") from None
    except sqlite3.DatabaseError as e:
        raise AppError("VALIDATION_ERROR", f"The query did not run: {e}.") from None
    finally:
        conn.close()


async def execute(company_ids: list[str], sql: str, limit: int = SCREEN_ROWS) -> dict:
    return await asyncio.to_thread(_run_sync, company_ids, check(sql), limit)


def sql_hash(sql: str) -> str:
    return hashlib.sha256(re.sub(r"\s+", " ", sql.strip().lower()).encode()).hexdigest()


def watermark(login: str) -> str:
    return f"# Exported by {login} on {datetime.now(timezone.utc).isoformat(timespec='seconds')} from the SAM sandbox. Values are masked. Do not share outside the bank."

"""ISO 20022 message builders, parsers and XSD validation (PAY-05, PAY-09, PAY-10, RPT-06).
pain.001.001.09, pain.002.001.10, pacs.008.001.08, pacs.002.001.10, camt.052/053/054.001.08, camt.056.001.08."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from decimal import Decimal
from functools import lru_cache
from pathlib import Path

from lxml import etree

from app.formats import validators

XSD_DIR = Path(__file__).parent / "xsd"
NS = {"pain.001.001.09": "urn:iso:std:iso:20022:tech:xsd:pain.001.001.09", "pain.002.001.10": "urn:iso:std:iso:20022:tech:xsd:pain.002.001.10",
      "pacs.008.001.08": "urn:iso:std:iso:20022:tech:xsd:pacs.008.001.08", "pacs.002.001.10": "urn:iso:std:iso:20022:tech:xsd:pacs.002.001.10",
      "camt.052.001.08": "urn:iso:std:iso:20022:tech:xsd:camt.052.001.08", "camt.053.001.08": "urn:iso:std:iso:20022:tech:xsd:camt.053.001.08",
      "camt.054.001.08": "urn:iso:std:iso:20022:tech:xsd:camt.054.001.08", "camt.056.001.08": "urn:iso:std:iso:20022:tech:xsd:camt.056.001.08"}
CHARGES = {"OUR": "DEBT", "SHA": "SHAR", "BEN": "CRED"}
CHARGES_REV = {v: k for k, v in CHARGES.items()}


@dataclass
class Party:
    name: str
    lines: list[str] = field(default_factory=list)
    town: str | None = None
    country: str | None = None


@dataclass
class Acct:
    iban: str | None = None
    other: str | None = None
    currency: str | None = None


@dataclass
class Agent:
    bic: str | None = None
    aba: str | None = None
    name: str | None = None


@dataclass
class CreditTransfer:
    end_to_end_id: str
    amount: Decimal
    currency: str
    creditor: Party
    creditor_account: Acct
    creditor_agent: Agent | None = None
    intermediary: Agent | None = None
    instr_id: str | None = None
    uetr: str | None = None
    remittance: list[str] = field(default_factory=list)
    purpose: str | None = None
    charge_bearer: str | None = None  # OUR|SHA|BEN
    regulatory: list[dict] = field(default_factory=list)
    fx_rate: Decimal | None = None
    fx_contract: str | None = None
    service_level: str | None = None
    local_instrument: str | None = None
    debtor: Party | None = None
    debtor_account: Acct | None = None
    debtor_agent: Agent | None = None


@dataclass
class PaymentInstruction:
    pmt_inf_id: str
    exec_date: date
    debtor: Party
    debtor_account: Acct
    debtor_agent: Agent
    transfers: list[CreditTransfer]
    charge_bearer: str | None = None
    service_level: str | None = None


def _e(parent: etree._Element, tag: str, text: str | None = None, **attrs: str) -> etree._Element:
    el = etree.SubElement(parent, f"{{{parent.nsmap[None]}}}{tag}" if parent.nsmap.get(None) else tag)
    if text is not None:
        el.text = str(text)
    for k, v in attrs.items():
        el.set(k, v)
    return el


def _root(msg: str, top: str) -> tuple[etree._Element, etree._Element]:
    ns = NS[msg]
    doc = etree.Element(f"{{{ns}}}Document", nsmap={None: ns})
    return doc, etree.SubElement(doc, f"{{{ns}}}{top}")


def _dt(d: datetime | None = None) -> str:
    return (d or datetime.now(timezone.utc)).strftime("%Y-%m-%dT%H:%M:%S")


def _amt(v: Decimal) -> str:
    return format(v.quantize(Decimal("0.01")) if v == v.quantize(Decimal("0.01")) else v, "f")


def _party(parent: etree._Element, tag: str, p: Party) -> None:
    el = _e(parent, tag)
    _e(el, "Nm", p.name[:140])
    if p.lines or p.town or p.country:
        a = _e(el, "PstlAdr")
        if p.town:
            _e(a, "TwnNm", p.town[:35])
        if p.country:
            _e(a, "Ctry", p.country)
        for line in p.lines[:7]:
            _e(a, "AdrLine", line[:70])


def _acct(parent: etree._Element, tag: str, a: Acct) -> None:
    el = _e(parent, tag)
    i = _e(el, "Id")
    if a.iban:
        _e(i, "IBAN", a.iban)
    else:
        _e(_e(i, "Othr"), "Id", a.other or "")
    if a.currency:
        _e(el, "Ccy", a.currency)


def _agent(parent: etree._Element, tag: str, ag: Agent) -> None:
    el = _e(parent, tag)
    fi = _e(el, "FinInstnId")
    if ag.bic:
        _e(fi, "BICFI", ag.bic)
    elif ag.aba:
        c = _e(fi, "ClrSysMmbId")
        _e(_e(c, "ClrSysId"), "Cd", "USABA")
        _e(c, "MmbId", ag.aba)
    if ag.name and not ag.bic:
        _e(fi, "Nm", ag.name[:140])


def _regulatory(parent: etree._Element, items: list[dict]) -> None:
    for r in items[:10]:
        rr = _e(parent, "RgltryRptg")
        d = _e(rr, "Dtls")
        if r.get("code"):
            _e(d, "Cd", r["code"][:35])
        for inf in r.get("info", [])[:5]:
            _e(d, "Inf", inf[:35])
        if r.get("country"):
            _e(d, "Ctry", r["country"])


def build_pain001(msg_id: str, initiating_party: str, instructions: list[PaymentInstruction], created: datetime | None = None) -> bytes:
    doc, root = _root("pain.001.001.09", "CstmrCdtTrfInitn")
    n = sum(len(i.transfers) for i in instructions)
    ctrl = sum((t.amount for i in instructions for t in i.transfers), Decimal(0))
    h = _e(root, "GrpHdr")
    _e(h, "MsgId", msg_id)
    _e(h, "CreDtTm", _dt(created))
    _e(h, "NbOfTxs", str(n))
    _e(h, "CtrlSum", _amt(ctrl))
    _e(_e(h, "InitgPty"), "Nm", initiating_party[:140])
    for ins in instructions:
        p = _e(root, "PmtInf")
        _e(p, "PmtInfId", ins.pmt_inf_id)
        _e(p, "PmtMtd", "TRF")
        _e(p, "NbOfTxs", str(len(ins.transfers)))
        _e(p, "CtrlSum", _amt(sum((t.amount for t in ins.transfers), Decimal(0))))
        if ins.service_level:
            _e(_e(_e(p, "PmtTpInf"), "SvcLvl"), "Cd", ins.service_level)
        _e(_e(p, "ReqdExctnDt"), "Dt", ins.exec_date.isoformat())
        _party(p, "Dbtr", ins.debtor)
        _acct(p, "DbtrAcct", ins.debtor_account)
        _agent(p, "DbtrAgt", ins.debtor_agent)
        if ins.charge_bearer:
            _e(p, "ChrgBr", CHARGES.get(ins.charge_bearer, ins.charge_bearer))
        for t in ins.transfers:
            x = _e(p, "CdtTrfTxInf")
            pid = _e(x, "PmtId")
            if t.instr_id:
                _e(pid, "InstrId", t.instr_id[:35])
            _e(pid, "EndToEndId", t.end_to_end_id[:35])
            if t.uetr:
                _e(pid, "UETR", t.uetr)
            _e(_e(x, "Amt"), "InstdAmt", _amt(t.amount), Ccy=t.currency)
            if t.fx_rate:
                fx = _e(x, "XchgRateInf")
                _e(fx, "XchgRate", format(t.fx_rate, "f"))
                _e(fx, "RateTp", "AGRD" if t.fx_contract else "SPOT")
                if t.fx_contract:
                    _e(fx, "CtrctId", t.fx_contract[:35])
            if t.charge_bearer:
                pass  # charge bearer sits on the PmtInf level in this subset
            if t.intermediary:
                _agent(x, "IntrmyAgt1", t.intermediary)
            if t.creditor_agent:
                _agent(x, "CdtrAgt", t.creditor_agent)
            _party(x, "Cdtr", t.creditor)
            _acct(x, "CdtrAcct", t.creditor_account)
            if t.purpose:
                _e(_e(x, "Purp"), "Cd", t.purpose[:4])
            _regulatory(x, t.regulatory)
            if t.remittance:
                r = _e(x, "RmtInf")
                for line in t.remittance:
                    _e(r, "Ustrd", line[:140])
    return etree.tostring(doc, xml_declaration=True, encoding="UTF-8", pretty_print=True)


def build_pacs008(msg_id: str, transfers: list[CreditTransfer], settlement_date: date, instructing_agent: Agent, instructed_agent: Agent, created: datetime | None = None,
                  settlement_method: str = "INDA") -> bytes:
    doc, root = _root("pacs.008.001.08", "FIToFICstmrCdtTrf")
    h = _e(root, "GrpHdr")
    _e(h, "MsgId", msg_id)
    _e(h, "CreDtTm", _dt(created))
    _e(h, "NbOfTxs", str(len(transfers)))
    _e(_e(h, "SttlmInf"), "SttlmMtd", settlement_method)
    for t in transfers:
        x = _e(root, "CdtTrfTxInf")
        pid = _e(x, "PmtId")
        if t.instr_id:
            _e(pid, "InstrId", t.instr_id[:35])
        _e(pid, "EndToEndId", t.end_to_end_id[:35])
        _e(pid, "TxId", (t.instr_id or t.end_to_end_id)[:35])
        _e(pid, "UETR", t.uetr or "")
        if t.service_level or t.local_instrument:
            pt = _e(x, "PmtTpInf")
            if t.service_level:
                _e(_e(pt, "SvcLvl"), "Cd", t.service_level)
            if t.local_instrument:
                _e(_e(pt, "LclInstrm"), "Cd", t.local_instrument)
        _e(x, "IntrBkSttlmAmt", _amt(t.amount), Ccy=t.currency)
        _e(x, "IntrBkSttlmDt", settlement_date.isoformat())
        if t.fx_rate:
            _e(x, "XchgRate", format(t.fx_rate, "f"))
        _e(x, "ChrgBr", CHARGES.get(t.charge_bearer or "SHA", "SHAR"))
        _agent(x, "InstgAgt", instructing_agent)
        _agent(x, "InstdAgt", instructed_agent)
        if t.intermediary:
            _agent(x, "IntrmyAgt1", t.intermediary)
        _party(x, "Dbtr", t.debtor or Party("Debtor"))
        if t.debtor_account:
            _acct(x, "DbtrAcct", t.debtor_account)
        _agent(x, "DbtrAgt", t.debtor_agent or instructing_agent)
        _agent(x, "CdtrAgt", t.creditor_agent or instructed_agent)
        _party(x, "Cdtr", t.creditor)
        _acct(x, "CdtrAcct", t.creditor_account)
        if t.purpose:
            _e(_e(x, "Purp"), "Cd", t.purpose[:4])
        _regulatory(x, t.regulatory)
        if t.remittance:
            r = _e(x, "RmtInf")
            for line in t.remittance:
                _e(r, "Ustrd", line[:140])
    return etree.tostring(doc, xml_declaration=True, encoding="UTF-8", pretty_print=True)


def build_pacs002(msg_id: str, orig_msg_id: str, orig_msg_name: str, items: list[dict], created: datetime | None = None) -> bytes:
    """items: [{end_to_end_id, uetr, status (ACSC|RJCT|...), reason_code?, info?}]"""
    doc, root = _root("pacs.002.001.10", "FIToFIPmtStsRpt")
    h = _e(root, "GrpHdr")
    _e(h, "MsgId", msg_id)
    _e(h, "CreDtTm", _dt(created))
    o = _e(root, "OrgnlGrpInfAndSts")
    _e(o, "OrgnlMsgId", orig_msg_id)
    _e(o, "OrgnlMsgNmId", orig_msg_name)
    for it in items:
        t = _e(root, "TxInfAndSts")
        if it.get("end_to_end_id"):
            _e(t, "OrgnlEndToEndId", it["end_to_end_id"])
        if it.get("uetr"):
            _e(t, "OrgnlUETR", it["uetr"])
        _e(t, "TxSts", it["status"])
        if it.get("reason_code"):
            r = _e(t, "StsRsnInf")
            _e(_e(r, "Rsn"), "Cd", it["reason_code"])
            if it.get("info"):
                _e(r, "AddtlInf", it["info"][:105])
    return etree.tostring(doc, xml_declaration=True, encoding="UTF-8", pretty_print=True)


def build_pain002(msg_id: str, orig_msg_id: str, group_status: str, pmt_infs: list[dict], created: datetime | None = None) -> bytes:
    """pmt_infs: [{pmt_inf_id, status, txs: [{end_to_end_id, status, reason_code?, info?}]}]"""
    doc, root = _root("pain.002.001.10", "CstmrPmtStsRpt")
    h = _e(root, "GrpHdr")
    _e(h, "MsgId", msg_id)
    _e(h, "CreDtTm", _dt(created))
    o = _e(root, "OrgnlGrpInfAndSts")
    _e(o, "OrgnlMsgId", orig_msg_id)
    _e(o, "OrgnlMsgNmId", "pain.001.001.09")
    _e(o, "GrpSts", group_status)
    for p in pmt_infs:
        pi = _e(root, "OrgnlPmtInfAndSts")
        _e(pi, "OrgnlPmtInfId", p["pmt_inf_id"])
        if p.get("status"):
            _e(pi, "PmtInfSts", p["status"])
        for t in p.get("txs", []):
            tx = _e(pi, "TxInfAndSts")
            _e(tx, "OrgnlEndToEndId", t["end_to_end_id"])
            _e(tx, "TxSts", t["status"])
            if t.get("reason_code"):
                r = _e(tx, "StsRsnInf")
                _e(_e(r, "Rsn"), "Cd", t["reason_code"])
                if t.get("info"):
                    _e(r, "AddtlInf", t["info"][:105])
    return etree.tostring(doc, xml_declaration=True, encoding="UTF-8", pretty_print=True)


def build_camt056(msg_id: str, assigner_bic: str, assignee_bic: str, uetr: str, e2e: str | None, reason: str = "DUPL", created: datetime | None = None) -> bytes:
    doc, root = _root("camt.056.001.08", "FIToFIPmtCxlReq")
    a = _e(root, "Assgnmt")
    _e(a, "Id", msg_id)
    for tag, bic in (("Assgnr", assigner_bic), ("Assgne", assignee_bic)):
        _agent(_e(a, tag), "Agt", Agent(bic=bic))
    _e(a, "CreDtTm", _dt(created))
    u = _e(root, "Undrlyg")
    t = _e(u, "TxInf")
    if e2e:
        _e(t, "OrgnlEndToEndId", e2e)
    _e(t, "OrgnlUETR", uetr)
    _e(_e(_e(t, "CxlRsnInf"), "Rsn"), "Cd", reason)
    return etree.tostring(doc, xml_declaration=True, encoding="UTF-8", pretty_print=True)


# ---- camt reporting ------------------------------------------------------------------------------------------------
@dataclass
class CamtEntry:
    amount: Decimal
    currency: str
    credit: bool
    booking_date: date
    value_date: date
    status: str = "BOOK"
    reference: str | None = None
    bank_tx_code: tuple[str, str, str] | None = None  # domain, family, sub-family
    end_to_end_id: str | None = None
    uetr: str | None = None
    counterparty: str | None = None
    remittance: list[str] = field(default_factory=list)
    info: str | None = None
    reversal: bool = False


@dataclass
class CamtStatement:
    stmt_id: str
    account_iban: str | None
    account_other: str | None
    currency: str
    owner: str
    opening: Decimal
    closing: Decimal
    from_date: date
    to_date: date
    entries: list[CamtEntry]
    servicer_bic: str | None = "DEMOUS33"
    available_closing: Decimal | None = None


def _balance(parent: etree._Element, code: str, amount: Decimal, ccy: str, on: date) -> None:
    b = _e(parent, "Bal")
    _e(_e(_e(b, "Tp"), "CdOrPrtry"), "Cd", code)
    _e(b, "Amt", _amt(abs(amount)), Ccy=ccy)
    _e(b, "CdtDbtInd", "CRDT" if amount >= 0 else "DBIT")
    _e(_e(b, "Dt"), "Dt", on.isoformat())


def _entry(parent: etree._Element, e: CamtEntry) -> None:
    n = _e(parent, "Ntry")
    if e.reference:
        _e(n, "NtryRef", e.reference[:35])
    _e(n, "Amt", _amt(e.amount), Ccy=e.currency)
    _e(n, "CdtDbtInd", "CRDT" if e.credit else "DBIT")
    if e.reversal:
        _e(n, "RvslInd", "true")
    _e(_e(n, "Sts"), "Cd", e.status)
    _e(_e(n, "BookgDt"), "Dt", e.booking_date.isoformat())
    _e(_e(n, "ValDt"), "Dt", e.value_date.isoformat())
    if e.reference:
        _e(n, "AcctSvcrRef", e.reference[:35])
    if e.bank_tx_code:
        d, f, sf = e.bank_tx_code
        dm = _e(_e(n, "BkTxCd"), "Domn")
        _e(dm, "Cd", d)
        fm = _e(dm, "Fmly")
        _e(fm, "Cd", f)
        _e(fm, "SubFmlyCd", sf)
    if e.end_to_end_id or e.uetr or e.counterparty or e.remittance:
        tx = _e(_e(n, "NtryDtls"), "TxDtls")
        if e.end_to_end_id or e.uetr or e.reference:
            r = _e(tx, "Refs")
            if e.end_to_end_id:
                _e(r, "EndToEndId", e.end_to_end_id[:35])
            if e.uetr:
                _e(r, "UETR", e.uetr)
        if e.counterparty:
            _e(_e(_e(_e(tx, "RltdPties"), "Dbtr" if e.credit else "Cdtr"), "Pty"), "Nm", e.counterparty[:140])
        if e.remittance:
            rm = _e(tx, "RmtInf")
            for line in e.remittance[:4]:
                _e(rm, "Ustrd", line[:140])
        if e.info:
            _e(tx, "AddtlTxInf", e.info[:105])


def _xml_escape(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _acct39(parent: etree._Element, s: CamtStatement) -> None:
    a = _e(parent, "Acct")
    i = _e(a, "Id")
    if s.account_iban:
        _e(i, "IBAN", s.account_iban)
    else:
        _e(_e(i, "Othr"), "Id", s.account_other or "")
    _e(a, "Ccy", s.currency)
    _e(_e(a, "Ownr"), "Nm", s.owner[:140])
    if s.servicer_bic:
        _e(_e(_e(a, "Svcr"), "FinInstnId"), "BICFI", s.servicer_bic)


def build_camt(kind: str, msg_id: str, statements: list[CamtStatement], created: datetime | None = None) -> bytes:
    """kind: camt.053.001.08 (statement), camt.052.001.08 (intraday report), camt.054.001.08 (debit/credit notification)."""
    top, grp = {"camt.053.001.08": ("BkToCstmrStmt", "Stmt"), "camt.052.001.08": ("BkToCstmrAcctRpt", "Rpt"), "camt.054.001.08": ("BkToCstmrDbtCdtNtfctn", "Ntfctn")}[kind]
    doc, root = _root(kind, top)
    h = _e(root, "GrpHdr")
    _e(h, "MsgId", msg_id)
    _e(h, "CreDtTm", _dt(created))
    for s in statements:
        st = _e(root, grp)
        _e(st, "Id", s.stmt_id[:35])
        _e(st, "CreDtTm", _dt(created))
        if kind == "camt.053.001.08":
            fr = _e(st, "FrToDt")
            _e(fr, "FrDtTm", f"{s.from_date.isoformat()}T00:00:00")
            _e(fr, "ToDtTm", f"{s.to_date.isoformat()}T23:59:59")
        _acct39(st, s)
        if kind != "camt.054.001.08":
            _balance(st, "OPBD", s.opening, s.currency, s.from_date)
            _balance(st, "CLBD", s.closing, s.currency, s.to_date)
            if s.available_closing is not None:
                _balance(st, "CLAV", s.available_closing, s.currency, s.to_date)
        for e in s.entries:
            _entry(st, e)
    return etree.tostring(doc, xml_declaration=True, encoding="UTF-8", pretty_print=True)


# ---- validation (PAY-09) -------------------------------------------------------------------------------------------
@lru_cache(maxsize=16)
def _schema(msg: str) -> etree.XMLSchema:
    return etree.XMLSchema(etree.parse(str(XSD_DIR / f"{msg}.xsd")))


FIELD_LABELS = {("BICFI", "InstdAgt"): "Creditor agent BIC", ("BICFI", "InstgAgt"): "Instructing agent BIC", ("BICFI", "CdtrAgt"): "Creditor agent BIC", ("BICFI", "DbtrAgt"): "Debtor agent BIC", ("BICFI", "IntrmyAgt1"): "Intermediary agent BIC",
                ("IBAN", "CdtrAcct"): "Creditor IBAN", ("IBAN", "DbtrAcct"): "Debtor IBAN", ("Ccy", "InstdAmt"): "Currency", ("InstdAmt", "Amt"): "Amount",
                ("UETR", "PmtId"): "UETR", ("Nm", "Cdtr"): "Creditor name", ("Nm", "Dbtr"): "Debtor name", ("Ctry", "PstlAdr"): "Country code",
                ("EndToEndId", "PmtId"): "End-to-end ID", ("Cd", "Purp"): "Purpose code", ("Ustrd", "RmtInf"): "Remittance information", ("MsgId", "GrpHdr"): "Message ID",
                ("ReqdExctnDt", "PmtInf"): "Requested execution date", ("Dt", "ReqdExctnDt"): "Requested execution date", ("Ccy", "IntrBkSttlmAmt"): "Settlement currency",
                ("IntrBkSttlmAmt", "CdtTrfTxInf"): "Settlement amount", ("Id", "Othr"): "Account number"}


def _label(path: str, tag: str) -> str:
    parts = [p.split("}")[-1].split("[")[0] for p in path.split("/") if p]
    parent = parts[-2] if len(parts) >= 2 else ""
    gp = parts[-3] if len(parts) >= 3 else ""
    return FIELD_LABELS.get((tag, parent)) or FIELD_LABELS.get((tag, gp)) or tag


def explain(msg: str, err: etree._LogEntry, doc: etree._Element | None = None) -> dict:
    """Turn an XSD error into the exact field and a plain-English fix hint ('Creditor agent BIC must be 8 or 11 characters; you entered 9')."""
    text = err.message
    m_el = re.search(r"Element '\{[^}]*\}(\w+)'", text)
    tag = m_el.group(1) if m_el else ""
    m_val = re.search(r"'([^']*)' is not (?:accepted|a valid)", text)
    value = m_val.group(1) if m_val else None
    path = err.path or ""
    if doc is not None and path:
        try:
            hit = doc.xpath(path)
            if hit:
                names = [etree.QName(hit[0]).localname] + [etree.QName(a).localname for a in hit[0].iterancestors()]
                path = "/" + "/".join(reversed(names))
        except Exception:  # noqa: BLE001
            pass
    label = _label(path, tag)
    hint = text
    if tag == "BICFI" and value is not None:
        hint = validators.bic_hint(value) or hint
        hint = hint.replace("Creditor agent BIC", label)
    elif tag == "IBAN" and value is not None:
        hint = f"{label} must start with a 2-letter country code and 2 check digits, then letters or digits only. You entered '{value}'."
    elif tag == "Ccy" or "ActiveOrHistoricCurrencyCode" in text:
        hint = f"{label} must be a 3-letter ISO currency code such as USD. You entered '{value}'."
    elif "UUIDv4Identifier" in text:
        hint = f"{label} must be a version 4 UUID like 3f2b8c1e-4d5a-4b6c-8d7e-9f0a1b2c3d4e. You entered '{value}'."
    elif "maxLength" in text or "Max35Text" in text or "Max140Text" in text or "Max70Text" in text:
        mx = re.search(r"maximum length of '?(\d+)", text)
        hint = f"{label} is too long ({len(value or '')} characters)." + (f" The maximum is {mx.group(1)}." if mx else "")
    elif "minLength" in text:
        hint = f"{label} cannot be empty."
    elif "Missing child element" in text or "Expected is" in text:
        exp = re.search(r"Expected is \( ?\{[^}]*\}(\w+)", text) or re.search(r"Expected is one of \( ?\{[^}]*\}(\w+)", text)
        hint = f"A required element is missing: {exp.group(1) if exp else 'see message'}. Add it before this one ({label})."
    elif "CountryCode" in text:
        hint = f"{label} must be a 2-letter ISO country code. You entered '{value}'."
    elif "AmountValue" in text or "decimal" in text.lower():
        hint = f"{label} must be a positive number with at most 5 decimals. You entered '{value}'."
    return {"field": label, "path": re.sub(r"\{[^}]*\}", "", path), "line": err.line, "value": value, "message": hint, "code": "FORMAT"}


def validate(xml: bytes, msg: str) -> list[dict]:
    """Validate against the bundled XSD. Returns [] when valid."""
    try:
        doc = etree.fromstring(xml)
    except etree.XMLSyntaxError as e:
        return [{"field": "XML", "path": "", "line": e.lineno, "value": None, "message": f"The XML is not well formed: {e.msg}", "code": "XML"}]
    schema = _schema(msg)
    if schema.validate(doc):
        return []
    seen: set[tuple] = set()
    out: list[dict] = []
    for e in schema.error_log:
        x = explain(msg, e, doc)
        k = (x["field"], x["message"])
        if k not in seen:  # the same bad BIC is often reported under both the instructed and creditor agent
            seen.add(k)
            out.append(x)
    return out[:50]


# ---- parsing --------------------------------------------------------------------------------------------------------
def _t(el: etree._Element | None, path: str, ns: dict) -> str | None:
    if el is None:
        return None
    r = el.find(path, ns)
    return r.text.strip() if r is not None and r.text else None


def parse_pain001(xml: bytes) -> dict:
    """Parse a pain.001.001.09 into payment rows (PAY-05 import). Returns {rows: [...], errors: [...]} - XSD errors carry the exact field and hint."""
    errors = validate(xml, "pain.001.001.09")
    doc = etree.fromstring(xml)
    ns = {"p": NS["pain.001.001.09"]}
    rows = []
    for pi in doc.iterfind(".//p:PmtInf", ns):
        base = {"pmt_inf_id": _t(pi, "p:PmtInfId", ns), "exec_date": _t(pi, "p:ReqdExctnDt/p:Dt", ns), "debtor": _t(pi, "p:Dbtr/p:Nm", ns),
                "debtor_account": _t(pi, "p:DbtrAcct/p:Id/p:IBAN", ns) or _t(pi, "p:DbtrAcct/p:Id/p:Othr/p:Id", ns), "charge_bearer": CHARGES_REV.get(_t(pi, "p:ChrgBr", ns) or "")}
        for tx in pi.iterfind("p:CdtTrfTxInf", ns):
            amt = tx.find("p:Amt/p:InstdAmt", ns)
            rows.append({**base, "end_to_end_id": _t(tx, "p:PmtId/p:EndToEndId", ns), "uetr": _t(tx, "p:PmtId/p:UETR", ns),
                         "amount": amt.text if amt is not None else None, "currency": amt.get("Ccy") if amt is not None else None, "creditor": _t(tx, "p:Cdtr/p:Nm", ns),
                         "creditor_iban": _t(tx, "p:CdtrAcct/p:Id/p:IBAN", ns), "creditor_account": _t(tx, "p:CdtrAcct/p:Id/p:Othr/p:Id", ns),
                         "creditor_bic": _t(tx, "p:CdtrAgt/p:FinInstnId/p:BICFI", ns), "creditor_aba": _t(tx, "p:CdtrAgt/p:FinInstnId/p:ClrSysMmbId/p:MmbId", ns),
                         "creditor_country": _t(tx, "p:Cdtr/p:PstlAdr/p:Ctry", ns), "purpose": _t(tx, "p:Purp/p:Cd", ns),
                         "remittance": " ".join(r.text for r in tx.iterfind("p:RmtInf/p:Ustrd", ns) if r.text)})
    return {"rows": rows, "errors": errors}


def parse_camt(xml: bytes) -> list[CamtStatement]:
    """Parse camt.052/053/054 into statements (multi-bank reporting, ACCT-10)."""
    root = etree.fromstring(xml)
    ns_uri = etree.QName(root).namespace
    ns = {"c": ns_uri}
    out = []
    for st in list(root.iterfind(".//c:Stmt", ns)) + list(root.iterfind(".//c:Rpt", ns)) + list(root.iterfind(".//c:Ntfctn", ns)):
        iban = _t(st, "c:Acct/c:Id/c:IBAN", ns)
        other = _t(st, "c:Acct/c:Id/c:Othr/c:Id", ns)
        ccy = _t(st, "c:Acct/c:Ccy", ns) or "USD"
        bal = {}
        for b in st.iterfind("c:Bal", ns):
            code = _t(b, "c:Tp/c:CdOrPrtry/c:Cd", ns)
            amt = Decimal(_t(b, "c:Amt", ns) or "0")
            bal[code] = amt if _t(b, "c:CdtDbtInd", ns) == "CRDT" else -amt
        entries = []
        for n in st.iterfind("c:Ntry", ns):
            a = n.find("c:Amt", ns)
            tx = n.find("c:NtryDtls/c:TxDtls", ns)
            entries.append(CamtEntry(amount=Decimal(a.text), currency=a.get("Ccy"), credit=_t(n, "c:CdtDbtInd", ns) == "CRDT",
                                     booking_date=date.fromisoformat(_t(n, "c:BookgDt/c:Dt", ns) or date.today().isoformat()),
                                     value_date=date.fromisoformat(_t(n, "c:ValDt/c:Dt", ns) or date.today().isoformat()), status=_t(n, "c:Sts/c:Cd", ns) or "BOOK",
                                     reference=_t(n, "c:AcctSvcrRef", ns), end_to_end_id=_t(tx, "c:Refs/c:EndToEndId", ns), uetr=_t(tx, "c:Refs/c:UETR", ns),
                                     counterparty=_t(tx, "c:RltdPties/c:Cdtr/c:Pty/c:Nm", ns) or _t(tx, "c:RltdPties/c:Dbtr/c:Pty/c:Nm", ns),
                                     remittance=[r.text for r in (tx.iterfind("c:RmtInf/c:Ustrd", ns) if tx is not None else []) if r.text],
                                     info=_t(tx, "c:AddtlTxInf", ns), bank_tx_code=(_t(n, "c:BkTxCd/c:Domn/c:Cd", ns) or "", _t(n, "c:BkTxCd/c:Domn/c:Fmly/c:Cd", ns) or "",
                                                                                  _t(n, "c:BkTxCd/c:Domn/c:Fmly/c:SubFmlyCd", ns) or "")))
        fr = _t(st, "c:FrToDt/c:FrDtTm", ns)
        to = _t(st, "c:FrToDt/c:ToDtTm", ns)
        out.append(CamtStatement(stmt_id=_t(st, "c:Id", ns) or "", account_iban=iban, account_other=other, currency=ccy, owner=_t(st, "c:Acct/c:Ownr/c:Nm", ns) or "",
                                 opening=bal.get("OPBD", Decimal(0)), closing=bal.get("CLBD", Decimal(0)), from_date=date.fromisoformat((fr or "2000-01-01")[:10]),
                                 to_date=date.fromisoformat((to or "2000-01-01")[:10]), entries=entries, available_closing=bal.get("CLAV")))
    return out


def parse_status(xml: bytes) -> list[dict]:
    """pacs.002 / pain.002 -> [{end_to_end_id, uetr, status, reason_code}]"""
    root = etree.fromstring(xml)
    ns = {"s": etree.QName(root).namespace}
    out = []
    for t in root.iterfind(".//s:TxInfAndSts", ns):
        out.append({"end_to_end_id": _t(t, "s:OrgnlEndToEndId", ns), "uetr": _t(t, "s:OrgnlUETR", ns), "status": _t(t, "s:TxSts", ns), "reason_code": _t(t, "s:StsRsnInf/s:Rsn/s:Cd", ns)})
    return out

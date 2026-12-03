"""Generates the bundled ISO 20022 subset schemas (python -m app.formats.xsd._gen).

DECISION: the XSDs bundled here are structurally faithful *subset* schemas: they use the real namespaces, element names, element order, occurrence
rules and code/pattern restrictions for every element this platform emits or accepts. They are not the full ISO 20022 / CBPR+ catalogue
(which cannot be redistributed in this repository). Replace the files with the official XSDs from iso20022.org without code changes."""
from __future__ import annotations

from pathlib import Path

OUT = Path(__file__).parent

SIMPLE = """
  <xs:simpleType name="Max16Text"><xs:restriction base="xs:string"><xs:minLength value="1"/><xs:maxLength value="16"/></xs:restriction></xs:simpleType>
  <xs:simpleType name="Max34Text"><xs:restriction base="xs:string"><xs:minLength value="1"/><xs:maxLength value="34"/></xs:restriction></xs:simpleType>
  <xs:simpleType name="Max35Text"><xs:restriction base="xs:string"><xs:minLength value="1"/><xs:maxLength value="35"/></xs:restriction></xs:simpleType>
  <xs:simpleType name="Max70Text"><xs:restriction base="xs:string"><xs:minLength value="1"/><xs:maxLength value="70"/></xs:restriction></xs:simpleType>
  <xs:simpleType name="Max105Text"><xs:restriction base="xs:string"><xs:minLength value="1"/><xs:maxLength value="105"/></xs:restriction></xs:simpleType>
  <xs:simpleType name="Max140Text"><xs:restriction base="xs:string"><xs:minLength value="1"/><xs:maxLength value="140"/></xs:restriction></xs:simpleType>
  <xs:simpleType name="Max35NumericText"><xs:restriction base="xs:string"><xs:pattern value="[0-9]{1,35}"/></xs:restriction></xs:simpleType>
  <xs:simpleType name="Max15NumericText"><xs:restriction base="xs:string"><xs:pattern value="[0-9]{1,15}"/></xs:restriction></xs:simpleType>
  <xs:simpleType name="Code4"><xs:restriction base="xs:string"><xs:minLength value="1"/><xs:maxLength value="4"/></xs:restriction></xs:simpleType>
  <xs:simpleType name="Code35"><xs:restriction base="xs:string"><xs:minLength value="1"/><xs:maxLength value="35"/></xs:restriction></xs:simpleType>
  <xs:simpleType name="ISODateTime"><xs:restriction base="xs:dateTime"/></xs:simpleType>
  <xs:simpleType name="ISODate"><xs:restriction base="xs:date"/></xs:simpleType>
  <xs:simpleType name="DecimalNumber"><xs:restriction base="xs:decimal"><xs:fractionDigits value="17"/><xs:totalDigits value="18"/></xs:restriction></xs:simpleType>
  <xs:simpleType name="ActiveOrHistoricCurrencyCode"><xs:restriction base="xs:string"><xs:pattern value="[A-Z]{3,3}"/></xs:restriction></xs:simpleType>
  <xs:simpleType name="CountryCode"><xs:restriction base="xs:string"><xs:pattern value="[A-Z]{2,2}"/></xs:restriction></xs:simpleType>
  <xs:simpleType name="BICFIDec2014Identifier"><xs:restriction base="xs:string"><xs:pattern value="[A-Z0-9]{4,4}[A-Z]{2,2}[A-Z0-9]{2,2}([A-Z0-9]{3,3}){0,1}"/></xs:restriction></xs:simpleType>
  <xs:simpleType name="IBAN2007Identifier"><xs:restriction base="xs:string"><xs:pattern value="[A-Z]{2,2}[0-9]{2,2}[a-zA-Z0-9]{1,30}"/></xs:restriction></xs:simpleType>
  <xs:simpleType name="UUIDv4Identifier"><xs:restriction base="xs:string"><xs:pattern value="[a-f0-9]{8}-[a-f0-9]{4}-4[a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}"/></xs:restriction></xs:simpleType>
  <xs:simpleType name="CreditDebitCode"><xs:restriction base="xs:string"><xs:enumeration value="CRDT"/><xs:enumeration value="DBIT"/></xs:restriction></xs:simpleType>
  <xs:simpleType name="ChargeBearerType1Code"><xs:restriction base="xs:string"><xs:enumeration value="DEBT"/><xs:enumeration value="CRED"/><xs:enumeration value="SHAR"/><xs:enumeration value="SLEV"/></xs:restriction></xs:simpleType>
  <xs:simpleType name="PaymentMethod3Code"><xs:restriction base="xs:string"><xs:enumeration value="TRF"/><xs:enumeration value="CHK"/><xs:enumeration value="TRA"/></xs:restriction></xs:simpleType>
  <xs:simpleType name="SettlementMethod1Code"><xs:restriction base="xs:string"><xs:enumeration value="INDA"/><xs:enumeration value="INGA"/><xs:enumeration value="COVE"/><xs:enumeration value="CLRG"/></xs:restriction></xs:simpleType>
  <xs:simpleType name="StatusCode"><xs:restriction base="xs:string"><xs:enumeration value="ACTC"/><xs:enumeration value="ACCP"/><xs:enumeration value="ACSP"/><xs:enumeration value="ACSC"/><xs:enumeration value="ACCC"/><xs:enumeration value="ACWC"/><xs:enumeration value="PDNG"/><xs:enumeration value="RJCT"/></xs:restriction></xs:simpleType>
  <xs:simpleType name="EntryStatusCode"><xs:restriction base="xs:string"><xs:enumeration value="BOOK"/><xs:enumeration value="PDNG"/><xs:enumeration value="INFO"/></xs:restriction></xs:simpleType>
  <xs:simpleType name="BalanceTypeCode"><xs:restriction base="xs:string"><xs:enumeration value="OPBD"/><xs:enumeration value="CLBD"/><xs:enumeration value="ITBD"/><xs:enumeration value="OPAV"/><xs:enumeration value="CLAV"/><xs:enumeration value="FWAV"/><xs:enumeration value="PRCD"/></xs:restriction></xs:simpleType>
  <xs:complexType name="ActiveOrHistoricCurrencyAndAmount"><xs:simpleContent><xs:extension base="AmountValue"><xs:attribute name="Ccy" type="ActiveOrHistoricCurrencyCode" use="required"/></xs:extension></xs:simpleContent></xs:complexType>
  <xs:simpleType name="AmountValue"><xs:restriction base="xs:decimal"><xs:minInclusive value="0"/><xs:fractionDigits value="5"/><xs:totalDigits value="18"/></xs:restriction></xs:simpleType>
"""


def el(name: str, typ: str, mn: str = "1", mx: str = "1") -> str:
    occ = ""
    if mn != "1":
        occ += f' minOccurs="{mn}"'
    if mx != "1":
        occ += f' maxOccurs="{mx}"'
    return f'<xs:element name="{name}" type="{typ}"{occ}/>'


def ct(name: str, children: list[str]) -> str:
    return f'  <xs:complexType name="{name}"><xs:sequence>{"".join(children)}</xs:sequence></xs:complexType>\n'


def choice(name: str, options: list[str]) -> str:
    return f'  <xs:complexType name="{name}"><xs:choice>{"".join(options)}</xs:choice></xs:complexType>\n'


COMMON_TYPES = (
    ct("PostalAddress24", [el("StrtNm", "Max70Text", "0"), el("BldgNb", "Max16Text", "0"), el("PstCd", "Max16Text", "0"), el("TwnNm", "Max35Text", "0"), el("CtrySubDvsn", "Max35Text", "0"),
                           el("Ctry", "CountryCode", "0"), el("AdrLine", "Max70Text", "0", "7")])
    + ct("PartyIdentification135", [el("Nm", "Max140Text", "0"), el("PstlAdr", "PostalAddress24", "0")])
    + ct("GenericAccountIdentification1", [el("Id", "Max34Text")])
    + choice("AccountIdentification4Choice", [el("IBAN", "IBAN2007Identifier"), el("Othr", "GenericAccountIdentification1")])
    + ct("CashAccount38", [el("Id", "AccountIdentification4Choice"), el("Ccy", "ActiveOrHistoricCurrencyCode", "0"), el("Nm", "Max70Text", "0")])
    + ct("ClearingSystemIdentification2Choice", [el("Cd", "Code35")])
    + ct("ClearingSystemMemberIdentification2", [el("ClrSysId", "ClearingSystemIdentification2Choice", "0"), el("MmbId", "Max35Text")])
    + ct("FinancialInstitutionIdentification18", [el("BICFI", "BICFIDec2014Identifier", "0"), el("ClrSysMmbId", "ClearingSystemMemberIdentification2", "0"), el("Nm", "Max140Text", "0"),
                                                  el("PstlAdr", "PostalAddress24", "0")])
    + ct("BranchAndFinancialInstitutionIdentification6", [el("FinInstnId", "FinancialInstitutionIdentification18")])
    + ct("Purpose2Choice", [el("Cd", "Code4")])
    + ct("RemittanceInformation16", [el("Ustrd", "Max140Text", "0", "unbounded")])
    + ct("RegulatoryReportingDetails", [el("Cd", "Max35Text", "0"), el("Inf", "Max35Text", "0", "unbounded"), el("Ctry", "CountryCode", "0")])
    + ct("RegulatoryReporting3", [el("Dtls", "RegulatoryReportingDetails", "0", "unbounded")])
    + ct("ExchangeRate1", [el("XchgRate", "DecimalNumber", "0"), el("RateTp", "Code4", "0"), el("CtrctId", "Max35Text", "0")])
    + ct("Identification", [el("Cd", "Code4")])
)


def schema(ns: str, root: str, root_type: str, body: str) -> str:
    return (f'<?xml version="1.0" encoding="UTF-8"?>\n<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema" xmlns="{ns}" targetNamespace="{ns}" elementFormDefault="qualified">\n'
            f'  <xs:element name="{root}" type="{root}"/>\n  <xs:complexType name="{root}"><xs:sequence><xs:element name="{root_type}" type="{root_type}Type"/></xs:sequence></xs:complexType>\n'
            f'{SIMPLE}{COMMON_TYPES}{body}</xs:schema>\n')


def pain001() -> str:
    body = (
        ct("GroupHeader85", [el("MsgId", "Max35Text"), el("CreDtTm", "ISODateTime"), el("NbOfTxs", "Max15NumericText"), el("CtrlSum", "DecimalNumber", "0"), el("InitgPty", "PartyIdentification135")])
        + ct("ServiceLevel8Choice", [el("Cd", "Code4")])
        + ct("LocalInstrument2Choice", [el("Cd", "Code35")])
        + ct("PaymentTypeInformation26", [el("SvcLvl", "ServiceLevel8Choice", "0"), el("LclInstrm", "LocalInstrument2Choice", "0"), el("CtgyPurp", "Purpose2Choice", "0")])
        + choice("DateAndDateTime2Choice", [el("Dt", "ISODate"), el("DtTm", "ISODateTime")])
        + choice("AmountType4Choice", [el("InstdAmt", "ActiveOrHistoricCurrencyAndAmount")])
        + ct("PaymentIdentification6", [el("InstrId", "Max35Text", "0"), el("EndToEndId", "Max35Text"), el("UETR", "UUIDv4Identifier", "0")])
        + ct("CreditTransferTransaction34", [el("PmtId", "PaymentIdentification6"), el("PmtTpInf", "PaymentTypeInformation26", "0"), el("Amt", "AmountType4Choice"),
                                             el("XchgRateInf", "ExchangeRate1", "0"), el("ChrgBr", "ChargeBearerType1Code", "0"), el("IntrmyAgt1", "BranchAndFinancialInstitutionIdentification6", "0"),
                                             el("CdtrAgt", "BranchAndFinancialInstitutionIdentification6", "0"), el("Cdtr", "PartyIdentification135"), el("CdtrAcct", "CashAccount38"),
                                             el("Purp", "Purpose2Choice", "0"), el("RgltryRptg", "RegulatoryReporting3", "0", "10"), el("RmtInf", "RemittanceInformation16", "0")])
        + ct("PaymentInstruction30", [el("PmtInfId", "Max35Text"), el("PmtMtd", "PaymentMethod3Code"), el("BtchBookg", "xs:boolean", "0"), el("NbOfTxs", "Max15NumericText", "0"),
                                      el("CtrlSum", "DecimalNumber", "0"), el("PmtTpInf", "PaymentTypeInformation26", "0"), el("ReqdExctnDt", "DateAndDateTime2Choice"),
                                      el("Dbtr", "PartyIdentification135"), el("DbtrAcct", "CashAccount38"), el("DbtrAgt", "BranchAndFinancialInstitutionIdentification6"),
                                      el("ChrgBr", "ChargeBearerType1Code", "0"), el("CdtTrfTxInf", "CreditTransferTransaction34", "1", "unbounded")])
        + ct("CustomerCreditTransferInitiationV09", [el("GrpHdr", "GroupHeader85"), el("PmtInf", "PaymentInstruction30", "1", "unbounded")])
    )
    return schema("urn:iso:std:iso:20022:tech:xsd:pain.001.001.09", "Document", "CstmrCdtTrfInitn", body).replace('type="CstmrCdtTrfInitnType"', 'type="CustomerCreditTransferInitiationV09"')


def pacs008() -> str:
    body = (
        ct("SettlementInstruction7", [el("SttlmMtd", "SettlementMethod1Code")])
        + ct("GroupHeader93", [el("MsgId", "Max35Text"), el("CreDtTm", "ISODateTime"), el("NbOfTxs", "Max15NumericText"), el("SttlmInf", "SettlementInstruction7")])
        + ct("PaymentIdentification7", [el("InstrId", "Max35Text", "0"), el("EndToEndId", "Max35Text"), el("TxId", "Max35Text", "0"), el("UETR", "UUIDv4Identifier"),
                                        el("ClrSysRef", "Max35Text", "0")])
        + ct("PaymentTypeInformation28", [el("InstrPrty", "Code4", "0"), el("SvcLvl", "ServiceLevel8Choice", "0"), el("LclInstrm", "LocalInstrument2Choice", "0")])
        + ct("ServiceLevel8Choice", [el("Cd", "Code4")]).replace("ServiceLevel8Choice", "ServiceLevel8Choice") * 0
        + ct("CreditTransferTransaction39", [el("PmtId", "PaymentIdentification7"), el("PmtTpInf", "PaymentTypeInformation28", "0"), el("IntrBkSttlmAmt", "ActiveOrHistoricCurrencyAndAmount"),
                                             el("IntrBkSttlmDt", "ISODate", "0"), el("InstdAmt", "ActiveOrHistoricCurrencyAndAmount", "0"), el("XchgRate", "DecimalNumber", "0"),
                                             el("ChrgBr", "ChargeBearerType1Code"), el("InstgAgt", "BranchAndFinancialInstitutionIdentification6", "0"),
                                             el("InstdAgt", "BranchAndFinancialInstitutionIdentification6", "0"), el("IntrmyAgt1", "BranchAndFinancialInstitutionIdentification6", "0"),
                                             el("Dbtr", "PartyIdentification135"), el("DbtrAcct", "CashAccount38", "0"), el("DbtrAgt", "BranchAndFinancialInstitutionIdentification6"),
                                             el("CdtrAgt", "BranchAndFinancialInstitutionIdentification6"), el("Cdtr", "PartyIdentification135"), el("CdtrAcct", "CashAccount38", "0"),
                                             el("Purp", "Purpose2Choice", "0"), el("RgltryRptg", "RegulatoryReporting3", "0", "10"), el("RmtInf", "RemittanceInformation16", "0")])
        + ct("FIToFICustomerCreditTransferV08", [el("GrpHdr", "GroupHeader93"), el("CdtTrfTxInf", "CreditTransferTransaction39", "1", "unbounded")])
    )
    body = body.replace(ct("ServiceLevel8Choice", [el("Cd", "Code4")]), "")
    body = ct("ServiceLevel8Choice", [el("Cd", "Code4")]) + ct("LocalInstrument2Choice", [el("Cd", "Code35")]) + body
    return schema("urn:iso:std:iso:20022:tech:xsd:pacs.008.001.08", "Document", "FIToFICstmrCdtTrf", body).replace('type="FIToFICstmrCdtTrfType"', 'type="FIToFICustomerCreditTransferV08"')


def status_rsn() -> str:
    return (ct("StatusReason6Choice", [el("Cd", "Code4")]) + ct("StatusReasonInformation12", [el("Rsn", "StatusReason6Choice", "0"), el("AddtlInf", "Max105Text", "0", "unbounded")]))


def pacs002() -> str:
    body = (status_rsn()
            + ct("GroupHeader91", [el("MsgId", "Max35Text"), el("CreDtTm", "ISODateTime")])
            + ct("OriginalGroupHeader17", [el("OrgnlMsgId", "Max35Text"), el("OrgnlMsgNmId", "Max35Text"), el("GrpSts", "StatusCode", "0")])
            + ct("PaymentTransaction110", [el("StsId", "Max35Text", "0"), el("OrgnlInstrId", "Max35Text", "0"), el("OrgnlEndToEndId", "Max35Text", "0"), el("OrgnlUETR", "UUIDv4Identifier", "0"),
                                           el("TxSts", "StatusCode"), el("StsRsnInf", "StatusReasonInformation12", "0", "unbounded")])
            + ct("FIToFIPaymentStatusReportV10", [el("GrpHdr", "GroupHeader91"), el("OrgnlGrpInfAndSts", "OriginalGroupHeader17", "0", "unbounded"),
                                                  el("TxInfAndSts", "PaymentTransaction110", "0", "unbounded")]))
    return schema("urn:iso:std:iso:20022:tech:xsd:pacs.002.001.10", "Document", "FIToFIPmtStsRpt", body).replace('type="FIToFIPmtStsRptType"', 'type="FIToFIPaymentStatusReportV10"')


def pain002() -> str:
    body = (status_rsn()
            + ct("GroupHeader86", [el("MsgId", "Max35Text"), el("CreDtTm", "ISODateTime"), el("InitgPty", "PartyIdentification135", "0")])
            + ct("OriginalGroupHeader17", [el("OrgnlMsgId", "Max35Text"), el("OrgnlMsgNmId", "Max35Text"), el("OrgnlNbOfTxs", "Max15NumericText", "0"), el("GrpSts", "StatusCode", "0"),
                                           el("StsRsnInf", "StatusReasonInformation12", "0", "unbounded")])
            + ct("PaymentTransaction113", [el("StsId", "Max35Text", "0"), el("OrgnlEndToEndId", "Max35Text", "0"), el("TxSts", "StatusCode"), el("StsRsnInf", "StatusReasonInformation12", "0", "unbounded")])
            + ct("OriginalPaymentInstruction44", [el("OrgnlPmtInfId", "Max35Text"), el("PmtInfSts", "StatusCode", "0"), el("TxInfAndSts", "PaymentTransaction113", "0", "unbounded")])
            + ct("CustomerPaymentStatusReportV10", [el("GrpHdr", "GroupHeader86"), el("OrgnlGrpInfAndSts", "OriginalGroupHeader17"), el("OrgnlPmtInfAndSts", "OriginalPaymentInstruction44", "0", "unbounded")]))
    return schema("urn:iso:std:iso:20022:tech:xsd:pain.002.001.10", "Document", "CstmrPmtStsRpt", body).replace('type="CstmrPmtStsRptType"', 'type="CustomerPaymentStatusReportV10"')


def camt_common() -> str:
    return (
        ct("GroupHeader81", [el("MsgId", "Max35Text"), el("CreDtTm", "ISODateTime")])
        + ct("ServicerAgent", [el("FinInstnId", "FinancialInstitutionIdentification18")])
        + ct("AccountOwner", [el("Nm", "Max140Text", "0")])
        + ct("CashAccount39", [el("Id", "AccountIdentification4Choice"), el("Ccy", "ActiveOrHistoricCurrencyCode", "0"), el("Nm", "Max70Text", "0"), el("Ownr", "AccountOwner", "0"), el("Svcr", "ServicerAgent", "0")])
        + ct("BalanceTypeChoice", [el("Cd", "BalanceTypeCode")])
        + ct("BalanceType13", [el("CdOrPrtry", "BalanceTypeChoice")])
        + ct("DateAndDateTimeChoice", [el("Dt", "ISODate")])
        + ct("CashBalance8", [el("Tp", "BalanceType13"), el("Amt", "ActiveOrHistoricCurrencyAndAmount"), el("CdtDbtInd", "CreditDebitCode"), el("Dt", "DateAndDateTimeChoice")])
        + ct("DateChoice", [el("Dt", "ISODate")])
        + ct("StatusChoice", [el("Cd", "EntryStatusCode")])
        + ct("BankTransactionCodeStructure6", [el("Cd", "Code4"), el("SubFmlyCd", "Code4")])
        + ct("BankTransactionCodeStructure5", [el("Cd", "Code4"), el("Fmly", "BankTransactionCodeStructure6")])
        + ct("ProprietaryBankTransactionCodeStructure1", [el("Cd", "Code35"), el("Issr", "Max35Text", "0")])
        + ct("BankTransactionCodeStructure4", [el("Domn", "BankTransactionCodeStructure5", "0"), el("Prtry", "ProprietaryBankTransactionCodeStructure1", "0")])
        + ct("TransactionReferences6", [el("MsgId", "Max35Text", "0"), el("AcctSvcrRef", "Max35Text", "0"), el("EndToEndId", "Max35Text", "0"), el("TxId", "Max35Text", "0"),
                                       el("UETR", "UUIDv4Identifier", "0"), el("ClrSysRef", "Max35Text", "0")])
        + ct("PartyChoice", [el("Pty", "PartyIdentification135")])
        + ct("TransactionParties6", [el("Dbtr", "PartyChoice", "0"), el("Cdtr", "PartyChoice", "0")])
        + ct("EntryTransaction10", [el("Refs", "TransactionReferences6", "0"), el("RltdPties", "TransactionParties6", "0"), el("RmtInf", "RemittanceInformation16", "0"),
                                    el("AddtlTxInf", "Max105Text", "0")])
        + ct("EntryDetails9", [el("TxDtls", "EntryTransaction10", "0", "unbounded")])
        + ct("ReportEntry10", [el("NtryRef", "Max35Text", "0"), el("Amt", "ActiveOrHistoricCurrencyAndAmount"), el("CdtDbtInd", "CreditDebitCode"), el("RvslInd", "xs:boolean", "0"),
                               el("Sts", "StatusChoice"), el("BookgDt", "DateChoice", "0"), el("ValDt", "DateChoice", "0"), el("AcctSvcrRef", "Max35Text", "0"),
                               el("BkTxCd", "BankTransactionCodeStructure4", "0"), el("NtryDtls", "EntryDetails9", "0", "unbounded"), el("AddtlNtryInf", "Max105Text", "0")])
    )


def camt053() -> str:
    body = (camt_common()
            + ct("FromToDate", [el("FrDtTm", "ISODateTime"), el("ToDtTm", "ISODateTime")])
            + ct("AccountStatement9", [el("Id", "Max35Text"), el("CreDtTm", "ISODateTime"), el("FrToDt", "FromToDate", "0"), el("Acct", "CashAccount39"), el("Bal", "CashBalance8", "1", "unbounded"),
                                       el("Ntry", "ReportEntry10", "0", "unbounded")])
            + ct("BankToCustomerStatementV08", [el("GrpHdr", "GroupHeader81"), el("Stmt", "AccountStatement9", "1", "unbounded")]))
    return schema("urn:iso:std:iso:20022:tech:xsd:camt.053.001.08", "Document", "BkToCstmrStmt", body).replace('type="BkToCstmrStmtType"', 'type="BankToCustomerStatementV08"')


def camt052() -> str:
    body = (camt_common()
            + ct("AccountReport25", [el("Id", "Max35Text"), el("CreDtTm", "ISODateTime"), el("Acct", "CashAccount39"), el("Bal", "CashBalance8", "0", "unbounded"), el("Ntry", "ReportEntry10", "0", "unbounded")])
            + ct("BankToCustomerAccountReportV08", [el("GrpHdr", "GroupHeader81"), el("Rpt", "AccountReport25", "1", "unbounded")]))
    return schema("urn:iso:std:iso:20022:tech:xsd:camt.052.001.08", "Document", "BkToCstmrAcctRpt", body).replace('type="BkToCstmrAcctRptType"', 'type="BankToCustomerAccountReportV08"')


def camt054() -> str:
    body = (camt_common()
            + ct("AccountNotification17", [el("Id", "Max35Text"), el("CreDtTm", "ISODateTime"), el("Acct", "CashAccount39"), el("Ntry", "ReportEntry10", "0", "unbounded")])
            + ct("BankToCustomerDebitCreditNotificationV08", [el("GrpHdr", "GroupHeader81"), el("Ntfctn", "AccountNotification17", "1", "unbounded")]))
    return schema("urn:iso:std:iso:20022:tech:xsd:camt.054.001.08", "Document", "BkToCstmrDbtCdtNtfctn", body).replace('type="BkToCstmrDbtCdtNtfctnType"', 'type="BankToCustomerDebitCreditNotificationV08"')


def camt056() -> str:
    body = (ct("Party40Choice", [el("Agt", "BranchAndFinancialInstitutionIdentification6")])
            + ct("Assignment8", [el("Id", "Max35Text"), el("Assgnr", "Party40Choice"), el("Assgne", "Party40Choice"), el("CreDtTm", "ISODateTime")])
            + ct("CancellationReason", [el("Cd", "Code4")])
            + ct("CancellationReasonInformation", [el("Rsn", "CancellationReason")])
            + ct("UnderlyingTransaction", [el("OrgnlInstrId", "Max35Text", "0"), el("OrgnlEndToEndId", "Max35Text", "0"), el("OrgnlUETR", "UUIDv4Identifier"),
                                           el("CxlRsnInf", "CancellationReasonInformation", "0")])
            + ct("UnderlyingGroup", [el("TxInf", "UnderlyingTransaction", "1", "unbounded")])
            + ct("FIToFIPaymentCancellationRequestV08", [el("Assgnmt", "Assignment8"), el("Undrlyg", "UnderlyingGroup", "1", "unbounded")]))
    return schema("urn:iso:std:iso:20022:tech:xsd:camt.056.001.08", "Document", "FIToFIPmtCxlReq", body).replace('type="FIToFIPmtCxlReqType"', 'type="FIToFIPaymentCancellationRequestV08"')


def main() -> None:
    for name, fn in (("pain.001.001.09", pain001), ("pacs.008.001.08", pacs008), ("pacs.002.001.10", pacs002), ("pain.002.001.10", pain002), ("camt.053.001.08", camt053),
                     ("camt.052.001.08", camt052), ("camt.054.001.08", camt054), ("camt.056.001.08", camt056)):
        (OUT / f"{name}.xsd").write_text(fn(), encoding="utf-8")
    from lxml import etree

    for f in sorted(OUT.glob("*.xsd")):
        etree.XMLSchema(etree.parse(str(f)))
        print("OK", f.name)


if __name__ == "__main__":
    main()

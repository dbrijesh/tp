"""Static reference data for seeding (SPEC 11): ISO country/currency lists, ISO 20022 reason codes, ACH return/NOC codes,
tax type codes, purpose codes, MCC. Fictional or best-effort where noted."""
from __future__ import annotations

COUNTRIES = """AF:Afghanistan|AX:Aland Islands|AL:Albania|DZ:Algeria|AS:American Samoa|AD:Andorra|AO:Angola|AI:Anguilla|AQ:Antarctica|AG:Antigua and Barbuda|AR:Argentina|AM:Armenia|AW:Aruba|AU:Australia|AT:Austria|AZ:Azerbaijan|BS:Bahamas|BH:Bahrain|BD:Bangladesh|BB:Barbados|BY:Belarus|BE:Belgium|BZ:Belize|BJ:Benin|BM:Bermuda|BT:Bhutan|BO:Bolivia|BQ:Bonaire|BA:Bosnia and Herzegovina|BW:Botswana|BV:Bouvet Island|BR:Brazil|IO:British Indian Ocean Territory|BN:Brunei|BG:Bulgaria|BF:Burkina Faso|BI:Burundi|CV:Cabo Verde|KH:Cambodia|CM:Cameroon|CA:Canada|KY:Cayman Islands|CF:Central African Republic|TD:Chad|CL:Chile|CN:China|CX:Christmas Island|CC:Cocos Islands|CO:Colombia|KM:Comoros|CG:Congo|CD:Congo (DRC)|CK:Cook Islands|CR:Costa Rica|CI:Cote d'Ivoire|HR:Croatia|CU:Cuba|CW:Curacao|CY:Cyprus|CZ:Czechia|DK:Denmark|DJ:Djibouti|DM:Dominica|DO:Dominican Republic|EC:Ecuador|EG:Egypt|SV:El Salvador|GQ:Equatorial Guinea|ER:Eritrea|EE:Estonia|SZ:Eswatini|ET:Ethiopia|FK:Falkland Islands|FO:Faroe Islands|FJ:Fiji|FI:Finland|FR:France|GF:French Guiana|PF:French Polynesia|TF:French Southern Territories|GA:Gabon|GM:Gambia|GE:Georgia|DE:Germany|GH:Ghana|GI:Gibraltar|GR:Greece|GL:Greenland|GD:Grenada|GP:Guadeloupe|GU:Guam|GT:Guatemala|GG:Guernsey|GN:Guinea|GW:Guinea-Bissau|GY:Guyana|HT:Haiti|HM:Heard Island|VA:Holy See|HN:Honduras|HK:Hong Kong|HU:Hungary|IS:Iceland|IN:India|ID:Indonesia|IR:Iran|IQ:Iraq|IE:Ireland|IM:Isle of Man|IL:Israel|IT:Italy|JM:Jamaica|JP:Japan|JE:Jersey|JO:Jordan|KZ:Kazakhstan|KE:Kenya|KI:Kiribati|KP:North Korea|KR:South Korea|KW:Kuwait|KG:Kyrgyzstan|LA:Laos|LV:Latvia|LB:Lebanon|LS:Lesotho|LR:Liberia|LY:Libya|LI:Liechtenstein|LT:Lithuania|LU:Luxembourg|MO:Macao|MG:Madagascar|MW:Malawi|MY:Malaysia|MV:Maldives|ML:Mali|MT:Malta|MH:Marshall Islands|MQ:Martinique|MR:Mauritania|MU:Mauritius|YT:Mayotte|MX:Mexico|FM:Micronesia|MD:Moldova|MC:Monaco|MN:Mongolia|ME:Montenegro|MS:Montserrat|MA:Morocco|MZ:Mozambique|MM:Myanmar|NA:Namibia|NR:Nauru|NP:Nepal|NL:Netherlands|NC:New Caledonia|NZ:New Zealand|NI:Nicaragua|NE:Niger|NG:Nigeria|NU:Niue|NF:Norfolk Island|MK:North Macedonia|MP:Northern Mariana Islands|NO:Norway|OM:Oman|PK:Pakistan|PW:Palau|PS:Palestine|PA:Panama|PG:Papua New Guinea|PY:Paraguay|PE:Peru|PH:Philippines|PN:Pitcairn|PL:Poland|PT:Portugal|PR:Puerto Rico|QA:Qatar|RE:Reunion|RO:Romania|RU:Russia|RW:Rwanda|BL:Saint Barthelemy|SH:Saint Helena|KN:Saint Kitts and Nevis|LC:Saint Lucia|MF:Saint Martin|PM:Saint Pierre and Miquelon|VC:Saint Vincent|WS:Samoa|SM:San Marino|ST:Sao Tome and Principe|SA:Saudi Arabia|SN:Senegal|RS:Serbia|SC:Seychelles|SL:Sierra Leone|SG:Singapore|SX:Sint Maarten|SK:Slovakia|SI:Slovenia|SB:Solomon Islands|SO:Somalia|ZA:South Africa|GS:South Georgia|SS:South Sudan|ES:Spain|LK:Sri Lanka|SD:Sudan|SR:Suriname|SJ:Svalbard|SE:Sweden|CH:Switzerland|SY:Syria|TW:Taiwan|TJ:Tajikistan|TZ:Tanzania|TH:Thailand|TL:Timor-Leste|TG:Togo|TK:Tokelau|TO:Tonga|TT:Trinidad and Tobago|TN:Tunisia|TR:Turkey|TM:Turkmenistan|TC:Turks and Caicos|TV:Tuvalu|UG:Uganda|UA:Ukraine|AE:United Arab Emirates|GB:United Kingdom|US:United States|UM:US Minor Outlying Islands|UY:Uruguay|UZ:Uzbekistan|VU:Vanuatu|VE:Venezuela|VN:Viet Nam|VG:Virgin Islands (British)|VI:Virgin Islands (US)|WF:Wallis and Futuna|EH:Western Sahara|YE:Yemen|ZM:Zambia|ZW:Zimbabwe"""
COUNTRY_LIST = [tuple(x.split(":", 1)) for x in COUNTRIES.split("|")]

CURRENCIES = """USD:US Dollar:2|EUR:Euro:2|GBP:Pound Sterling:2|CAD:Canadian Dollar:2|INR:Indian Rupee:2|JPY:Japanese Yen:0|AUD:Australian Dollar:2|CHF:Swiss Franc:2|SGD:Singapore Dollar:2|CNY:Chinese Yuan:2|MXN:Mexican Peso:2|AED:UAE Dirham:2|ARS:Argentine Peso:2|BDT:Bangladeshi Taka:2|BGN:Bulgarian Lev:2|BHD:Bahraini Dinar:3|BRL:Brazilian Real:2|CLP:Chilean Peso:0|COP:Colombian Peso:2|CZK:Czech Koruna:2|DKK:Danish Krone:2|EGP:Egyptian Pound:2|HKD:Hong Kong Dollar:2|HUF:Hungarian Forint:2|IDR:Indonesian Rupiah:2|ILS:Israeli Shekel:2|ISK:Icelandic Krona:0|JOD:Jordanian Dinar:3|KES:Kenyan Shilling:2|KRW:South Korean Won:0|KWD:Kuwaiti Dinar:3|LKR:Sri Lankan Rupee:2|MAD:Moroccan Dirham:2|MYR:Malaysian Ringgit:2|NGN:Nigerian Naira:2|NOK:Norwegian Krone:2|NZD:New Zealand Dollar:2|OMR:Omani Rial:3|PEN:Peruvian Sol:2|PHP:Philippine Peso:2|PKR:Pakistani Rupee:2|PLN:Polish Zloty:2|QAR:Qatari Riyal:2|RON:Romanian Leu:2|RSD:Serbian Dinar:2|RUB:Russian Ruble:2|SAR:Saudi Riyal:2|SEK:Swedish Krona:2|THB:Thai Baht:2|TND:Tunisian Dinar:3|TRY:Turkish Lira:2|TWD:New Taiwan Dollar:2|UAH:Ukrainian Hryvnia:2|UGX:Ugandan Shilling:0|VND:Vietnamese Dong:0|ZAR:South African Rand:2|ZMW:Zambian Kwacha:2"""
CURRENCY_LIST = [tuple(x.split(":")) for x in CURRENCIES.split("|")]

# ISO 20022 external status/reason codes (subset)
ISO_REASONS = {
    "AC01": "Incorrect account number", "AC02": "Debtor account number invalid or missing", "AC03": "Creditor account number invalid or missing",
    "AC04": "Closed account number", "AC05": "Closed debtor account number", "AC06": "Blocked account", "AC07": "Closed creditor account number",
    "AG01": "Transaction forbidden", "AG02": "Invalid bank operation code", "AM01": "Zero amount", "AM02": "Not allowed amount",
    "AM03": "Not allowed currency", "AM04": "Insufficient funds", "AM05": "Duplication", "AM06": "Too low amount", "AM07": "Blocked amount",
    "AM09": "Wrong amount", "AM10": "Invalid control sum", "BE01": "Inconsistent with end customer", "BE04": "Missing creditor address",
    "BE05": "Unrecognised initiating party", "BE06": "Unknown end customer", "BE07": "Missing debtor address", "CNOR": "Creditor bank is not registered",
    "CURR": "Incorrect currency", "CUST": "Requested by customer", "DNOR": "Debtor bank is not registered", "DT01": "Invalid date",
    "DUPL": "Duplicate payment", "ED01": "Correspondent bank not possible", "ED03": "Balance info requested", "FF01": "Invalid file format",
    "FF05": "Invalid local instrument code", "FRAD": "Fraudulent origin", "MD01": "No mandate", "MD02": "Missing mandatory information in mandate",
    "MD06": "Refund request by end customer", "MD07": "End customer deceased", "MS02": "Not specified reason customer generated",
    "MS03": "Not specified reason agent generated", "NARR": "Narrative", "NOAS": "No answer from customer", "NOCM": "Not compliant",
    "RC01": "Bank identifier incorrect", "RC03": "Debtor bank identifier invalid or missing", "RC04": "Creditor bank identifier invalid or missing",
    "RC07": "Incorrect BIC of the beneficiary bank", "RR01": "Missing debtor account or identification", "RR02": "Missing debtor name or address",
    "RR03": "Missing creditor name or address", "RR04": "Regulatory reason", "RR07": "Remittance information structure not fulfilling requirements",
    "SL01": "Specific service offered by debtor agent", "TM01": "Cut-off time", "TD01": "Transaction not eligible for direct debit",
    "UPAY": "Undue payment", "BLNK": "Blocked by compliance screening",
}

ACH_RETURNS = {
    "R01": "Insufficient funds", "R02": "Account closed", "R03": "No account / unable to locate account", "R04": "Invalid account number structure",
    "R05": "Unauthorized debit to consumer account using corporate SEC code", "R06": "Returned per ODFI request", "R07": "Authorization revoked by customer",
    "R08": "Payment stopped", "R09": "Uncollected funds", "R10": "Customer advises not authorized", "R11": "Check truncation entry return",
    "R12": "Branch sold to another DFI", "R13": "Invalid ACH routing number", "R14": "Representative payee deceased or unable to continue",
    "R15": "Beneficiary or account holder deceased", "R16": "Account frozen / returned per OFAC instruction", "R17": "File record edit criteria",
    "R20": "Non-transaction account", "R21": "Invalid company identification", "R22": "Invalid individual ID number", "R23": "Credit entry refused by receiver",
    "R24": "Duplicate entry", "R29": "Corporate customer advises not authorized", "R31": "Permissible return entry (CCD/CTX)",
    "R33": "Return of XCK entry", "R34": "Limited participation DFI", "R35": "Return of improper debit entry", "R36": "Return of improper credit entry",
    "R37": "Source document presented for payment", "R38": "Stop payment on source document", "R39": "Improper source document",
    "R40": "Return of ENR entry by federal government agency", "R41": "Invalid transaction code", "R42": "Routing number / check digit error",
    "R43": "Invalid DFI account number", "R44": "Invalid individual ID number", "R45": "Invalid individual name", "R46": "Invalid representative payee indicator",
    "R47": "Duplicate enrollment", "R50": "State law affecting RCK acceptance", "R51": "Item related to RCK entry ineligible", "R52": "Stop pay on item related to RCK entry",
    "R53": "Item and RCK entry presented for payment", "R61": "Misrouted return", "R62": "Return of erroneous or reversing debit",
    "R67": "Duplicate return", "R68": "Untimely return", "R69": "Field errors", "R70": "Permissible return entry not accepted", "R71": "Misrouted dishonored return",
    "R72": "Untimely dishonored return", "R73": "Timely original return", "R74": "Corrected return", "R75": "Return not a duplicate",
    "R76": "No errors found", "R77": "Non-acceptance of R62 dishonored return", "R80": "IAT entry coding error", "R81": "Non-participant in IAT program",
    "R82": "Invalid foreign receiving DFI identification", "R83": "Foreign receiving DFI unable to settle", "R84": "Entry not processed by gateway",
    "R85": "Incorrectly coded outbound international payment",
}
NOC_CODES = {
    "C01": "Incorrect DFI account number", "C02": "Incorrect routing number", "C03": "Incorrect routing number and DFI account number",
    "C04": "Incorrect individual name / receiving company name", "C05": "Incorrect transaction code", "C06": "Incorrect DFI account number and transaction code",
    "C07": "Incorrect routing number, DFI account number and transaction code", "C08": "Incorrect receiving DFI identification (IAT)",
    "C09": "Incorrect individual identification number", "C10": "Incorrect company name", "C11": "Incorrect company identification",
    "C12": "Incorrect company name and company identification", "C13": "Addenda format error",
}
TAX_TYPES = {
    "94105": "941 Employer's Quarterly Federal Tax", "94107": "941 Payment Employer's Quarterly Federal Tax - Penalty", "94009": "940 Federal Unemployment (FUTA)",
    "94505": "945 Annual Return of Withheld Federal Income Tax", "11205": "1120 Corporation Income Tax", "10405": "1040 Individual Income Tax",
    "72005": "720 Quarterly Federal Excise Tax", "09905": "990-PF Excise Tax on Private Foundations", "10425": "1042 Annual Withholding Tax (foreign persons)",
    "CT941": "State: Withholding (941-equivalent)", "SUTA": "State unemployment tax", "SALES": "State sales and use tax", "PROP": "Local property tax", "CORP": "State corporate income tax",
}
TAX_SUBCATEGORIES = {"1": "Income tax", "2": "Social Security", "3": "Medicare", "4": "Penalty", "5": "Interest"}
STATES = {"NY": "New York", "CA": "California", "TX": "Texas", "FL": "Florida", "IL": "Illinois"}
MCCS = {"5411": "Grocery stores", "5812": "Restaurants", "4511": "Airlines", "7011": "Hotels", "5541": "Service stations", "5942": "Book stores", "5734": "Software",
        "7372": "Computer programming", "5200": "Home supply", "4111": "Local transport", "4814": "Telecommunication", "5999": "Miscellaneous retail",
        "7995": "Gambling", "5967": "Direct marketing - inbound teleservices", "5912": "Drug stores", "8999": "Professional services"}
BLOCKED_MCC = ["7995", "5967"]

PURPOSE_CODES = {  # country -> {code: description}
    "IN": {"P0802": "Software services", "P0804": "Consultancy", "P1006": "Import of goods", "P0101": "Travel", "P1301": "Dividends"},
    "AE": {"SAL": "Salary", "GDS": "Purchase of goods", "SVC": "Services", "INV": "Investment", "FAM": "Family support"},
    "CN": {"121010": "Goods trade", "122010": "Service trade", "221010": "Dividends", "519060": "Other transfers", "125020": "Software royalties"},
    "BR": {"10101": "Import of goods", "20203": "Services", "30303": "Royalties", "40404": "Capital transfer", "50505": "Other"},
    "MX": {"P01": "Goods", "P02": "Services", "P03": "Loan repayment", "P04": "Dividend", "P05": "Other"},
    "GB": {"GDDS": "Purchase of goods", "SUPP": "Supplier payment", "SALA": "Salary", "TRAD": "Trade", "INTC": "Intra-company"},
    "DE": {"GDDS": "Goods", "SERV": "Services", "TRAD": "Trade", "LOAN": "Loan", "DIVI": "Dividend"},
    "SG": {"GDDS": "Goods", "SERV": "Services", "INTC": "Intra-company", "LOAN": "Loan", "SALA": "Salary"},
    "JP": {"GDDS": "Goods", "SERV": "Services", "LOAN": "Loan", "INTC": "Intra-company", "COMM": "Commission"},
    "AU": {"GDDS": "Goods", "SERV": "Services", "SALA": "Salary", "INTC": "Intra-company", "LOAN": "Loan"},
}
HIGH_RISK_COUNTRIES = {"KP": "embargoed", "IR": "sanctioned", "SY": "sanctioned", "CU": "sanctioned", "RU": "high", "BY": "high", "MM": "high",
                       "VE": "high", "AF": "high", "YE": "high", "LY": "high", "SO": "high", "SD": "high", "SS": "high", "NG": "elevated",
                       "PK": "elevated", "HT": "elevated", "LB": "elevated", "IQ": "elevated", "ZW": "elevated"}

# fictional sanctions entries (names are invented)
SANCTIONS = [
    ("OFAC", "Viktor Alexeyevich Doranov", ["V. Doranov", "Victor Doranoff"], "RU", "person"),
    ("OFAC", "Northern Meridian Trading LLC", ["Meridian Northern Trading", "NM Trading"], "RU", "entity"),
    ("OFAC", "Al-Qamar Holdings Ltd", ["Alqamar Holdings", "Al Qamar Holding"], "IR", "entity"),
    ("OFAC", "Kestrel Shipping Co", ["Kestrel Shipping Company"], "KP", "entity"),
    ("OFAC", "Banco Rivera del Sur", ["Rivera del Sur Bank"], "VE", "bank"),
    ("OFAC", "Marcus Velden Okonkwo", ["M. V. Okonkwo"], "NG", "person"),
    ("EU", "Zorvex Petrochemicals AG", ["Zorvex Petro AG"], "BY", "entity"),
    ("EU", "Ilya Sergeyevich Marchenko", ["Ilia Marchenko", "I. S. Marchenko"], "BY", "person"),
    ("EU", "Syrian Arab Meridian Bank", ["SAM Bank"], "SY", "bank"),
    ("UN", "Hadrian Volkov", ["H. Volkov"], "LY", "person"),
    ("UN", "Black Lantern Logistics", ["Blacklantern Logistics FZE"], "SO", "entity"),
    ("UK", "Pavel Dmitrievich Kornilov", ["Pavel Kornilov", "P. Kornilov"], "RU", "person"),
    ("UK", "Silvergate Offshore Services", ["Silver Gate Offshore"], "MM", "entity"),
    ("OFAC", "Samir Haddad Tannous", ["Sameer Haddad"], "LB", "person"),
    ("OFAC", "Orion Gate Capital", ["Orion-Gate Capital Partners"], "RU", "entity"),
    ("EU", "Volga Star Metals", ["Volga-Star Metals JSC"], "RU", "entity"),
    ("UK", "Emerald Crescent Trading", ["Emerald Crescent Co"], "IR", "entity"),
    ("OFAC", "Anton Brevik", ["A. Brevik"], "RU", "person"),
]
# innocent names deliberately close to the entries above (for false-positive demos)
NEAR_MATCH_PAYEES = ["Northern Meridian Trading Inc", "Kestrel Shipping Supplies", "Viktor Doran", "Orion Gate Consulting", "Marcus Veldon Okoro"]

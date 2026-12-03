"""Fictional counterparty names used by the seed and the simulators."""
from __future__ import annotations

VENDORS = ["Apex Industrial Supply", "BlueRiver Packaging", "Cobalt Office Solutions", "Delta Freight Services", "Evergreen Energy Co", "Falcon Steel Works",
           "Granite Peak Construction", "Horizon Staffing Group", "Ironclad Security Services", "Juniper Software Ltd", "Keystone Chemicals", "Lumen Electric Utility",
           "Meridian Insurance Brokers", "Nimbus Cloud Hosting", "Oakridge Property Management", "Pinnacle Equipment Leasing", "Quartz Telecom", "Redwood Paper Mills",
           "Summit Legal LLP", "Trident Marine Logistics", "Union Water Authority", "Vector Analytics Inc", "Westbrook Facilities", "Xenon Plastics", "Yellowstone Fuel Supply",
           "Zenith Maintenance Corp", "Atlas Components GmbH", "Bright Path Consulting", "Crescent Tool & Die", "Driftwood Printing", "Ember Lighting Co", "Foxglove Catering",
           "Greystone Accounting", "Harbor Light Marketing", "Indigo Testing Labs", "Jasper Rail Services", "Kite Aviation Parts", "Lakeshore Pallets", "Mosaic Interiors", "Northgate Tires"]
CUSTOMERS = ["Aurora Retail Group", "Bayside Hospitals Network", "Cascade Foods Inc", "Dunmore Hardware", "Eastwind Distribution", "Fairmont Hotels Co", "Glenview School District",
             "Highland Pharmacies", "Islander Cruise Lines", "Jetstream Airlines", "Kingsley Motors", "Lakeland Dairy", "Metro Transit Authority", "Northshore Builders",
             "Orchard Grocers", "Prairie Farm Co-op", "Quincy Medical Center", "Riverside University", "Silverline Electronics", "Tidewater Shipping", "Uptown Apparel",
             "Valley Home Goods", "Willow Creek Resorts", "Yardley Outfitters", "Zephyr Wireless", "Ashford Auto Parts", "Brookfield Pharmacy", "Clearwater Spas",
             "Dover Office Systems", "Elmwood Furniture"]
ORIGINATORS = [("UTILITY CO", "1234567890", "UTILITY"), ("STATE TAX BOARD", "2345678901", "TAX PYMT"), ("INSURANCE PREMIUM CO", "3456789012", "PREMIUM"),
               ("EQUIPMENT LEASE FIN", "4567890123", "LEASE"), ("TELECOM SERVICES", "5678901234", "TELECOM"), ("PAYROLL PROCESSOR INC", "6789012345", "PAYROLL"),
               ("IRS USATAXPYMT", "2220000001", "USATAXPYMT"), ("MERCHANT SERVICES", "7890123456", "MERCH SETT"), ("PENSION TRUST", "8901234567", "PENSION"),
               ("UNKNOWN ORIGINATOR LLC", "9999999999", "DEBIT"), ("FAST CASH FUNDING", "9988776655", "ADVANCE")]
BANK_NAMES = ["First Union Bank", "Pioneer Savings", "Harbor Trust Company", "Liberty National", "Meridian Bank"]
EXTERNAL_BANKS = [("Transatlantic Bank", "TABKUS33", "026009593"), ("Pacific Commerce Bank", "PCBKUS6S", "121000248"), ("Continental Trust", "CTRUUS44", "071000013")]
PAYEES_INTL = [("Müller Maschinenbau GmbH", "DE"), ("Thames Valley Components Ltd", "GB"), ("Sakura Precision KK", "JP"), ("Mumbai Textiles Pvt Ltd", "IN"),
               ("Lion City Electronics Pte", "SG"), ("Maple Leaf Lumber Inc", "CA"), ("Outback Minerals Pty", "AU"), ("Alpine Instruments AG", "CH"),
               ("Shanghai Rapid Logistics", "CN"), ("Sonora Agro SA de CV", "MX"), ("Rhine Chemical BV", "NL"), ("Iberia Solar SL", "ES")]
FIRST_NAMES = ["Olivia", "Liam", "Emma", "Noah", "Ava", "Elijah", "Sophia", "James", "Isabella", "Lucas", "Mia", "Mason", "Amelia", "Ethan", "Harper", "Logan"]
LAST_NAMES = ["Anderson", "Brooks", "Carter", "Dawson", "Ellis", "Foster", "Grant", "Hughes", "Irwin", "Jensen", "Keller", "Lopez", "Mercer", "Nash", "Ortiz", "Pierce"]
CARD_MERCHANTS = [("DELTA AIR LINES", "4511"), ("MARRIOTT HOTELS", "7011"), ("STAPLES", "5943"), ("SHELL OIL", "5541"), ("UBER TRIP", "4121"), ("AMAZON WEB SERVICES", "7372"),
                  ("OFFICE DEPOT", "5111"), ("CHIPOTLE", "5812"), ("SOUTHWEST AIRLINES", "4511"), ("HILTON", "7011"), ("FEDEX OFFICE", "7338"), ("ZOOM VIDEO", "5734"),
                  ("CASINO ROYALE ONLINE", "7995"), ("TELEMARKETING DIRECT", "5967")]
MEMOS = ["INV PYMT", "PAYMENT FOR INVOICE", "SERVICES RENDERED", "MONTHLY RETAINER", "PO REFERENCE", "FREIGHT", "SUPPLIES", "SUBSCRIPTION", "REFUND", "DEPOSIT", "PROGRESS PAYMENT"]


def person(rng) -> str:  # noqa: ANN001
    return f"{rng.choice(FIRST_NAMES)} {rng.choice(LAST_NAMES)}"

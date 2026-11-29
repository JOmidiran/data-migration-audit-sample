#!/usr/bin/env python3
"""
Generate the synthetic legacy extract used by the sample audit.

Everything is fictional: company names, addresses, e-mail domains (.example),
VAT numbers and phone numbers (UK numbers use Ofcom's ranges reserved for drama).
Typical legacy data problems are injected at fixed rates so the audit has
realistic things to find. Seeded, so every run writes identical files.

Writes data/legacy/customers.csv, open_items.csv and aged_debtors_control.csv.
"""
import csv
import os
import random
import re
from datetime import date, timedelta
from decimal import Decimal

import audit_lib as L

SEED = 20261127
CUTOFF = date(2026, 10, 31)
N_CUSTOMERS = int(os.environ.get("N_CUSTOMERS", 560))  # raise it to test on a large file
HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.environ.get("OUT_DIR") or os.path.join(HERE, "data", "legacy")
rng = random.Random(SEED)

# ---------------------------------------------------------------- reference lists
GB_TOWNS = [  # town, postcode area, fictional phone prefix
    ("Leeds", "LS", "0113 496 0"), ("Leeds", "LS", "0113 496 0"), ("Sheffield", "S", "0114 496 0"),
    ("Nottingham", "NG", "0115 496 0"), ("Bristol", "BS", "0117 496 0"), ("Birmingham", "B", "0121 496 0"),
    ("Glasgow", "G", "0141 496 0"), ("Manchester", "M", "0161 496 0"), ("Newcastle upon Tyne", "NE", "0191 498 0"),
    ("London", "SE", "020 7946 0"), ("London", "N", "020 7946 0"), ("Bradford", "BD", "01632 960"),
    ("Wakefield", "WF", "01632 960"), ("York", "YO", "01632 960"), ("Hull", "HU", "01632 960"),
    ("Derby", "DE", "01632 960"), ("Harrogate", "HG", "01632 960"),
]
FR_TOWNS = [("Lyon", "6900{}"), ("Paris", "750{:02d}"), ("Lille", "59000"), ("Bordeaux", "33000"),
            ("Toulouse", "31000"), ("Nantes", "44000"), ("Bourg-en-Bresse", "01000"), ("Laon", "02000"),
            ("Nice", "06000"), ("Grenoble", "38000")]
DE_TOWNS = [("Berlin", "10115"), ("Hamburg", "20095"), ("München", "80331"), ("Köln", "50667"),
            ("Frankfurt am Main", "60311"), ("Dresden", "01067")]
IE_TOWNS = [("Dublin", "D02"), ("Dublin", "D04"), ("Cork", "T12"), ("Galway", "H91"), ("Limerick", "V94")]

GB_STEMS = ["Harrow", "Kirkgate", "Pennine", "Calder", "Wharfe", "Bramley", "Ridings", "Holbeck", "Thornbury",
            "Ashdown", "Greystone", "Larkfield", "Copperbeck", "Oakhurst", "Millbank", "Aire Valley", "Rowan",
            "Hartley", "Fernside", "Blackmoor", "Westgate", "Elmfield", "Sandal", "Kestrel", "Halton", "Brook",
            "Northfield", "Garforth", "Ilkley", "Castleford", "Meanwood", "Saltaire", "Otley", "Cobalt", "Granite",
            "Linden", "Marsden", "Pickering", "Ravensworth", "Skelton", "Tanfield", "Underwood", "Whitcliffe",
            "Yeadon", "Ainsty", "Beckwith", "Carlton", "Denholme", "Eastburn", "Finch", "Gildersome", "Hawksworth"]
GB_TRADES = ["Engineering", "Fabrications", "Foods", "Packaging", "Joinery", "Electrical", "Hydraulics", "Print",
             "Logistics", "Plastics", "Textiles", "Builders Merchants", "Fasteners", "Coatings", "Catering Supplies",
             "Office Supplies", "Signs", "Precision", "Timber", "Plumbing Supplies"]
GB_SUFFIX = ["Ltd", "Ltd", "Ltd", "Limited", "Ltd.", "LLP", "& Co", "Group Ltd"]
FR_TRADES = ["Ateliers", "Transports", "Emballages", "Menuiserie", "Fonderie", "Imprimerie", "Plastiques",
             "Usinage", "Électricité", "Distribution", "Métallerie", "Équipements"]
FR_PLACES = ["du Rhône", "de la Garonne", "Lyonnais", "du Nord", "de Savoie", "de l'Atlantique", "de Bourgogne",
             "Picards", "de l'Ain", "de Provence", "Bretons", "de la Loire"]
FR_SUFFIX = ["SARL", "SAS", "SA"]
DE_STEMS = ["Nord", "Hansa", "Rhein", "Alpen", "Elb", "Spree", "Main", "Isar", "Weser", "Harz"]
DE_TRADES = ["werk", "technik", " Logistik", " Metallbau", " Verpackung", " Elektro"]
IE_STEMS = ["Liffey", "Shannon", "Corrib", "Boyne", "Slaney", "Lee Valley", "Wicklow", "Burren", "Barrow", "Suir"]
GB_STREETS = ["Station Road", "Mill Lane", "Park Row", "Victoria Road", "Albion Street", "Church Lane", "Bridge Street",
              "Hope Street", "Commercial Road", "Canal Wharf", "Wellington Street", "Kings Road", "Foundry Lane"]
GB_ESTATES = ["Riverside Industrial Estate", "Ring Road Business Park", "Canal Side Trading Estate", "Moor Lane Works"]
FR_STREETS = ["rue des Lilas", "rue de la République", "avenue Victor Hugo", "rue du Commerce", "rue des Artisans",
              "boulevard Pasteur"]
DE_STREETS = ["Hauptstraße", "Industriestraße", "Bahnhofstraße", "Hafenstraße", "Lindenstraße", "Gartenweg"]
FIRST = ["sam", "alex", "priya", "tom", "maria", "chris", "aisha", "dan", "elena", "josh", "lucy", "omar"]
LAST = ["walker", "shaw", "patel", "hughes", "lopez", "dixon", "khan", "reid", "martin", "fox", "moss", "hall"]

INWARD = "ABDEFGHJLNPQRSTUWXYZ"
EIR = "ACDEFHKNPRTVWXY0123456789"


def pick(seq):
    return rng.choice(seq)


def chance(p):
    return rng.random() < p


def rand_date(start, end):
    return start + timedelta(days=rng.randint(0, max(0, (end - start).days)))


def fmt_date(d):
    r = rng.random()
    if r < 0.85:
        return d.strftime("%d/%m/%Y")
    if r < 0.94:
        return d.isoformat()
    return d.strftime("%d-%m-%y")


def slug(name):
    words = re.sub(r"[^a-z ]", "", L.clean_text(name).lower().encode("ascii", "ignore").decode()).split()
    return "".join(w for w in words if w not in {"ltd", "limited", "llp", "co", "group", "sarl", "sas", "sa", "gmbh"})[:22]


# ---------------------------------------------------------------- one customer
def make_name(country, used):
    for _ in range(500):
        if country == "GB":
            r = rng.random()
            if r < 0.6:
                name = f"{pick(GB_STEMS)} {pick(GB_TRADES)} {pick(GB_SUFFIX)}"
            elif r < 0.9:
                a, b = rng.sample(GB_STEMS, 2)
                name = f"{a} & {b} {pick(GB_TRADES)} {pick(GB_SUFFIX)}"
            else:
                name = f"{pick(GB_STEMS)} {pick(GB_TRADES)}"
        elif country == "FR":
            name = f"{pick(FR_TRADES)} {pick(FR_PLACES)} {pick(FR_SUFFIX)}"
        elif country == "DE":
            name = f"{pick(DE_STEMS)}{pick(DE_TRADES)} GmbH"
        else:
            name = f"{pick(IE_STEMS)} {pick(GB_TRADES)} Ltd"
        key = L.norm_name(name)
        if key not in used:
            used.add(key)
            return name
    raise RuntimeError("ran out of names")


def gb_postcode(area):
    district = rng.randint(1, 30 if len(area) == 1 else 20)
    return f"{area}{district} {rng.randint(1, 9)}{pick(INWARD)}{pick(INWARD)}"


def phone_for(country, prefix):
    if country == "GB":
        base = prefix + f"{rng.randint(0, 999):03d}"
        r = rng.random()
        if r < 0.5:
            return base
        if r < 0.7:
            return base.replace(" ", "")
        if r < 0.85:
            return "+44 " + base[1:]
        if r < 0.95:
            first, rest = base.split(" ", 1)
            return f"({first}) {rest}"
        return pick(["TBC", "0", "01134", "n/a"])
    if country == "FR":
        return f"0{rng.randint(1, 5)} 99 00 {rng.randint(10, 99)} {rng.randint(10, 99)}"
    if country == "DE":
        return f"030 23125 {rng.randint(0, 999):03d}"
    return f"01 555 {rng.randint(1000, 9999)}"


def vat_for(country):
    if chance(0.22):
        return ""
    if country == "GB":
        n = gb_vat_digits()
        r = rng.random()
        if r < 0.75:
            return "GB" + n
        if r < 0.85:
            return f"GB {n[:3]} {n[3:7]} {n[7:]}"
        if r < 0.92:
            return n
        if r < 0.97:
            return pick(["N/A", "TBC", "none", "-"])
        return "GB" + n[:5]
    if country == "FR":
        return "FR" + f"{rng.randint(10, 99)}" + "".join(str(rng.randint(0, 9)) for _ in range(9))
    if country == "DE":
        return "DE" + "".join(str(rng.randint(0, 9)) for _ in range(9))
    return "IE" + "".join(str(rng.randint(0, 9)) for _ in range(7)) + pick("ABCDEFHW")


def gb_vat_digits():
    """Nine digits that pass the HMRC check-digit test (still fictional)."""
    first = [rng.randint(0, 9) for _ in range(7)]
    total = sum(d * w for d, w in zip(first, range(8, 1, -1)))
    return "".join(map(str, first)) + f"{97 - total % 97:02d}"


COUNTRY_SPELLINGS = {
    "GB": [("GB", 55), ("UK", 20), ("United Kingdom", 12), ("England", 6), ("U.K.", 2), ("", 1.5), ("Great Britian", 1)],
    "FR": [("FR", 60), ("France", 37), ("", 3)],
    "IE": [("IE", 60), ("Ireland", 35), ("Eire", 5)],
    "DE": [("DE", 55), ("Germany", 40), ("Deutschland", 5)],
}
TERMS_BY_COUNTRY = {
    "GB": [("30 DAYS", 40), ("30D", 15), ("NET30", 10), ("Net 30", 5), ("60 DAYS", 8), ("14 DAYS", 8), ("14D", 3),
           ("7 DAYS", 2), ("COD", 3), ("CASH", 1), ("EOM", 3), ("30EOM", 2)],
    "FR": [("60 DAYS", 45), ("30EOM", 30), ("30 DAYS", 25)],
    "IE": [("30 DAYS", 70), ("30D", 30)],
    "DE": [("30 DAYS", 60), ("14 DAYS", 40)],
}
TERM_DAYS = {"7 DAYS": 7, "14 DAYS": 14, "30 DAYS": 30, "60 DAYS": 60, "COD": 0, "EOM": 20, "30 EOM": 45}


def weighted(pairs):
    values, weights = zip(*pairs)
    return rng.choices(values, weights=weights)[0]


def make_customer(country, used_names):
    name = make_name(country, used_names)
    if country == "GB":
        town, area, phone_prefix = pick(GB_TOWNS)
        postcode = gb_postcode(area)
        addr1 = f"{rng.randint(1, 240)} {pick(GB_STREETS)}"
        addr2 = pick(GB_ESTATES) if chance(0.3) else ""
        if addr2:
            addr1 = f"Unit {rng.randint(1, 40)}"
    elif country == "FR":
        town, pc = pick(FR_TOWNS)
        postcode = pc.format(rng.randint(1, 9)) if town == "Lyon" else pc.format(rng.randint(1, 20)) if town == "Paris" else pc
        addr1, addr2, phone_prefix = f"{rng.randint(1, 120)} {pick(FR_STREETS)}", "", ""
    elif country == "DE":
        town, postcode = pick(DE_TOWNS)
        addr1, addr2, phone_prefix = f"{pick(DE_STREETS)} {rng.randint(1, 90)}", "", ""
    else:
        town, key = pick(IE_TOWNS)
        postcode = key + " " + "".join(pick(EIR) for _ in range(4))
        addr1, addr2, phone_prefix = f"{rng.randint(1, 80)} {pick(['Main Street', 'Quay Road', 'Mill Street'])}", "", ""

    domain = slug(name) + ".example"
    email = f"{pick(['accounts', 'info', 'sales', 'finance', 'purchasing'])}@{domain}" if chance(0.7) \
        else f"{pick(FIRST)}.{pick(LAST)}@{domain}"

    status = weighted([("A", 80), ("H", 5), ("C", 15)])
    created = rand_date(date(2008, 1, 1), date(2025, 12, 31))
    if status == "C" and chance(0.75):
        last = rand_date(created, min(CUTOFF - timedelta(days=3 * 366 + 30), CUTOFF))
    else:
        last = rand_date(max(created, CUTOFF - timedelta(days=700)), CUTOFF)
    last = max(last, created)

    currency = L.DEFAULT_CURRENCY[country]
    if country == "GB" and chance(0.02):
        currency = "EUR"

    return {
        "country_true": country,
        "ACCT_REF": None,
        "CUST_NAME": name,
        "ADDR1": addr1,
        "ADDR2": addr2,
        "TOWN": town,
        "POSTCODE": postcode,
        "COUNTRY": weighted(COUNTRY_SPELLINGS[country]),
        "TEL": phone_for(country, phone_prefix),
        "EMAIL": email,
        "VAT_NO": vat_for(country),
        "TERMS": weighted(TERMS_BY_COUNTRY[country]),
        "CREDIT_LIM": str(rng.choice([1000, 2500, 5000, 5000, 10000, 15000, 25000, 50000])) + pick(["", ".00"]),
        "CURRENCY": currency,
        "CREATED": fmt_date(created),
        "LAST_TXN": fmt_date(last),
        "STATUS": status,
        "_created": created,
        "_last": last,
    }


ref_counter = {}


def make_ref(name):
    letters = re.sub(r"[^A-Z]", "", L.clean_text(name).upper().encode("ascii", "ignore").decode())[:3].ljust(3, "X")
    ref_counter[letters] = ref_counter.get(letters, 0) + 1
    return f"{letters}{ref_counter[letters]:03d}"


def name_variant(name):
    """Same company keyed differently, as happens when a second account is opened."""
    options = []
    if name.endswith(" Ltd") or name.endswith(" Ltd."):
        options.append(re.sub(r" Ltd\.?$", " Limited", name))
    if name.endswith(" Limited"):
        options.append(name[: -len(" Limited")] + " Ltd")
    if " & " in name:
        options.append(name.replace(" & ", " and "))
    options.append(name.upper())
    options.append("The " + name)
    return pick(options)


# ---------------------------------------------------------------- build customers
def build_customers():
    used = set()
    countries = rng.choices(["GB", "FR", "IE", "DE"], weights=[78, 12, 5, 5], k=N_CUSTOMERS)
    customers = [make_customer(c, used) for c in countries]
    for c in customers:
        c["ACCT_REF"] = make_ref(c["CUST_NAME"])

    # probable duplicates: same business opened twice, same postcode
    gb_live = [c for c in customers if c["country_true"] == "GB" and c["STATUS"] != "C"]
    for orig in rng.sample(gb_live, 12):
        dup = dict(orig)
        dup["CUST_NAME"] = name_variant(orig["CUST_NAME"])
        dup["ACCT_REF"] = make_ref(orig["CUST_NAME"])
        dup["POSTCODE"] = orig["POSTCODE"].lower() if chance(0.4) else orig["POSTCODE"]
        dup["EMAIL"] = f"{pick(FIRST)}.{pick(LAST)}@{slug(orig['CUST_NAME'])}.example"
        dup["_created"] = rand_date(orig["_created"], date(2025, 12, 31))
        dup["CREATED"] = fmt_date(dup["_created"])
        dup["STATUS"] = "A"
        customers.append(dup)

    # account reference reused by a different customer (two numbering schemes merged)
    for victim in rng.sample([c for c in customers if c["STATUS"] == "A"], 2):
        other = make_customer("GB", used)
        other["ACCT_REF"] = victim["ACCT_REF"]
        other["STATUS"] = "A"
        customers.append(other)

    # same VAT number under a different name: a group company, a branch, or a duplicate the name match misses
    with_vat = [c for c in customers if c["country_true"] == "GB" and L.norm_vat(c["VAT_NO"], "GB")
                and L.gb_vat_check(L.norm_vat(c["VAT_NO"], "GB"))]
    for orig in rng.sample(with_vat, 4):
        other = make_customer("GB", used)
        other["ACCT_REF"] = make_ref(other["CUST_NAME"])
        other["VAT_NO"] = orig["VAT_NO"]
        customers.append(other)

    pool = list(range(len(customers)))
    rng.shuffle(pool)

    def take(n, cond=lambda c: True):
        out = []
        for i in list(pool):
            if len(out) == n:
                break
            if cond(customers[i]):
                out.append(customers[i])
                pool.remove(i)
        return out

    for c in take(3, lambda c: c["STATUS"] == "A"):
        c["CUST_NAME"] = ""
    for c in take(8):
        c["CREDIT_LIM"] = "-" + c["CREDIT_LIM"]
    for c in take(22):
        c["CREDIT_LIM"] = pick(["", "", "TBC"])
    for c in take(12, lambda c: c["STATUS"] != "C"):
        c["TERMS"] = pick(["SPECIAL", "45D", "TBA", "90 DAYS", "As agreed"])
    for c in take(3, lambda c: c["country_true"] == "FR" and re.search(r"[^\x00-\x7f]", c["CUST_NAME"])):
        c["CUST_NAME"] = c["CUST_NAME"].encode("utf-8").decode("cp1252", errors="replace")
    for c in take(50):
        field = pick(["CUST_NAME", "ADDR1", "TOWN"])
        if c[field]:
            c[field] = pick([" " + c[field], c[field] + "  ", c[field].replace(" ", "  ", 1)])
    for c in take(55):
        c["EMAIL"] = ""
    for c in take(24):
        local, domain = c["EMAIL"].split("@") if "@" in c["EMAIL"] else ("info", "unknown.example")
        c["EMAIL"] = pick([f"{local}@", f"{local}.{domain}", f"{local}@@{domain}", f"{local} {pick(LAST)}@{domain}",
                           f"{local}@{domain}.", "n/a"])
    for c in take(30):
        c["EMAIL"] = pick([c["EMAIL"].upper(), " " + c["EMAIL"], c["EMAIL"] + " "]) if c["EMAIL"] else c["EMAIL"]
    for c in take(40, lambda c: c["country_true"] == "GB"):
        c["POSTCODE"] = pick([c["POSTCODE"].lower(), c["POSTCODE"].replace(" ", ""), c["POSTCODE"].replace(" ", "  ")])
    for c in take(14, lambda c: c["country_true"] == "GB"):
        pc = c["POSTCODE"]
        c["POSTCODE"] = pick(["TBC", "", pc.split(" ")[0], pc[:-1]])
    for c in take(12, lambda c: c["country_true"] in ("FR", "DE") and c["POSTCODE"].startswith("0")):
        c["POSTCODE"] = c["POSTCODE"].lstrip("0")
    for c in take(6, lambda c: c["country_true"] == "GB" and re.fullmatch(r"GB\d{9}", c["VAT_NO"])):
        c["VAT_NO"] = c["VAT_NO"][:-2] + f"{(int(c['VAT_NO'][-2:]) + rng.randint(1, 40)) % 97:02d}"  # mistyped
    for c, town in zip(take(3, lambda c: c["country_true"] == "GB"),
                       ["Kingston upon Hull, East Riding of Yorkshire", "Sutton Coldfield, Birmingham, West Midlands",
                        "Stocksbridge, Sheffield, South Yorkshire"]):
        c["TOWN"] = town
    for c in take(8):
        c["CURRENCY"] = ""
    for c in take(6):
        c["LAST_TXN"] = pick(["00/00/0000", "31/02/2019", "", "TBC"])

    rows = sorted(customers, key=lambda c: c["ACCT_REF"])
    # exact copies: the same records exported twice
    for c in rng.sample(rows, 4):
        rows.insert(rows.index(c) + 1, dict(c))
    return rows


# ---------------------------------------------------------------- build open items
def money(lo, hi):
    return Decimal(rng.uniform(lo, hi)).quantize(Decimal("0.01"))


def build_items(customers):
    items = []
    seen = set()
    inv_no, crn_no = 104200, 20400
    for c in customers:
        ref = c["ACCT_REF"]
        if (ref, c["CUST_NAME"]) in seen:
            continue
        seen.add((ref, c["CUST_NAME"]))
        if c["STATUS"] == "C":
            dormant = L.parse_date(c["LAST_TXN"]) and c["_last"] < CUTOFF - timedelta(days=3 * 365 + 1)
            n = 1 if (not dormant and chance(0.3)) or (dormant and chance(0.04)) else 0
        elif c["STATUS"] == "H":
            n = rng.randint(1, 5)
        else:
            n = rng.choices(range(7), weights=[30, 20, 16, 13, 9, 7, 5])[0]
        term_code = L.norm_terms(c["TERMS"]) or "30 DAYS"
        currency = c["CURRENCY"] or L.DEFAULT_CURRENCY[c["country_true"]]
        for _ in range(n):
            is_credit = chance(0.08)
            if chance(0.86):
                inv_date = rand_date(CUTOFF - timedelta(days=120), CUTOFF)
            else:
                inv_date = rand_date(CUTOFF - timedelta(days=640), CUTOFF - timedelta(days=121))
            gross = money(60, 1800) if chance(0.85) else money(1800, 24000)
            if is_credit:
                crn_no += 1
                doc, typ = f"SC{crn_no}", "CRN"
                gross = -money(20, 900)
                outstanding = gross
            else:
                inv_no += 1
                doc, typ = f"SI{inv_no}", "INV"
                outstanding = gross if chance(0.7) else (gross * Decimal(rng.uniform(0.1, 0.9))).quantize(Decimal("0.01"))
            items.append({
                "INV_NO": doc, "ACCT_REF": ref, "TYPE": typ,
                "_inv": inv_date, "_due": inv_date + timedelta(days=TERM_DAYS[term_code]),
                "CURRENCY": currency, "_gross": gross, "_out": outstanding,
            })

    rng.shuffle(items)
    pool = list(range(len(items)))

    def take(n, cond=lambda i: True):
        out = []
        for idx in list(pool):
            if len(out) == n:
                break
            if cond(items[idx]):
                out.append(items[idx])
                pool.remove(idx)
        return out

    refs = {c["ACCT_REF"] for c in customers}
    for it in take(7):  # customer record deleted in the old system, ledger entries left behind
        ref = it["ACCT_REF"][:3] + f"{rng.randint(900, 999)}"
        while ref in refs:
            ref = it["ACCT_REF"][:3] + f"{rng.randint(900, 999)}"
        it["ACCT_REF"] = ref
    for it in take(6, lambda i: i["TYPE"] == "INV"):
        it["_due"] = it["_inv"] - timedelta(days=rng.choice([15, 30, 45]))
    for it in take(4, lambda i: i["TYPE"] == "INV"):
        it["_out"] = -money(50, 600)
    for it in take(2, lambda i: i["TYPE"] == "INV"):
        it["_out"] = it["_gross"] + money(100, 500)
    for it in take(int(len(items) * 0.015)):
        it["CURRENCY"] = "EUR" if it["CURRENCY"] == "GBP" else "GBP"
    for it in take(10):
        it["_out"] = Decimal("0.00")

    rows = []
    for it in items:
        rows.append({
            "INV_NO": it["INV_NO"], "ACCT_REF": it["ACCT_REF"], "TYPE": it["TYPE"],
            "INV_DATE": it["_inv"].strftime("%d/%m/%Y"), "DUE_DATE": it["_due"].strftime("%d/%m/%Y"),
            "CURRENCY": it["CURRENCY"],
            "GROSS": fmt_amount(it["_gross"]), "OUTSTANDING": fmt_amount(it["_out"]),
        })
    for r in rng.sample(rows, 3):
        r["INV_DATE"] = pick(["31/09/2026", "", "TBC"])
    # same document number used twice for different documents
    for r in rng.sample(rows, 2):
        other = pick([x for x in rows if x["ACCT_REF"] != r["ACCT_REF"]])
        clash = dict(other)
        clash["INV_NO"] = r["INV_NO"]
        clash["GROSS"] = clash["OUTSTANDING"] = fmt_amount(money(100, 2000))
        rows.append(clash)

    rows.sort(key=lambda r: (r["ACCT_REF"], r["INV_NO"]))

    # control total from the legacy aged debtors report (before the extract duplicated rows)
    control = {}
    for r in rows:
        control[r["CURRENCY"]] = control.get(r["CURRENCY"], Decimal("0")) + L.parse_amount(r["OUTSTANDING"])

    for r in rng.sample(rows, 3):
        rows.insert(rows.index(r) + 1, dict(r))

    # the extract was taken a few days after the report, so it also contains:
    # invoices raised after cut-off ...
    for n, base in enumerate(rng.sample([r for r in rows if r["TYPE"] == "INV"], 3)):
        late = dict(base)
        late["INV_NO"] = f"SI{105900 + n}"
        d = CUTOFF + timedelta(days=rng.randint(1, 4))
        late["INV_DATE"], late["DUE_DATE"] = d.strftime("%d/%m/%Y"), (d + timedelta(days=30)).strftime("%d/%m/%Y")
        late["GROSS"] = late["OUTSTANDING"] = f"{money(150, 2500):.2f}"
        rows.append(late)
    # ... and one receipt posted after cut-off, which the extract alone cannot show
    clean = [r for r in rows if r["TYPE"] == "INV" and r["CURRENCY"] == "GBP" and "," not in r["OUTSTANDING"]
             and L.parse_date(r["INV_DATE"]) and L.parse_amount(r["OUTSTANDING"]) == L.parse_amount(r["GROSS"])
             and L.parse_amount(r["GROSS"]) > 900 and sum(1 for x in rows if x["INV_NO"] == r["INV_NO"]) == 1
             and r["ACCT_REF"] in {c["ACCT_REF"] for c in customers}]
    paid = rng.choice(clean)
    paid["OUTSTANDING"] = f"{L.parse_amount(paid['OUTSTANDING']) - Decimal('412.50'):.2f}"
    rows.sort(key=lambda r: (r["ACCT_REF"], r["INV_NO"]))
    return rows, control


def fmt_amount(d):
    if chance(0.03) and abs(d) >= 1000:
        return f"{d:,.2f}"
    return f"{d:.2f}"


def write(name, fields, rows):
    with open(os.path.join(OUT, name), "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)


def main():
    os.makedirs(OUT, exist_ok=True)
    customers = build_customers()
    items, control = build_items(customers)
    write("customers.csv", ["ACCT_REF", "CUST_NAME", "ADDR1", "ADDR2", "TOWN", "POSTCODE", "COUNTRY", "TEL", "EMAIL",
                            "VAT_NO", "TERMS", "CREDIT_LIM", "CURRENCY", "CREATED", "LAST_TXN", "STATUS"], customers)
    write("open_items.csv", ["INV_NO", "ACCT_REF", "TYPE", "INV_DATE", "DUE_DATE", "CURRENCY", "GROSS", "OUTSTANDING"],
          items)
    write("aged_debtors_control.csv", ["REPORT", "AS_AT", "CURRENCY", "TOTAL_OUTSTANDING"],
          [{"REPORT": "Aged Debtors Summary", "AS_AT": CUTOFF.strftime("%d/%m/%Y"), "CURRENCY": cur,
            "TOTAL_OUTSTANDING": f"{tot:.2f}"} for cur, tot in sorted(control.items())])
    print(f"customers.csv: {len(customers)} rows; open_items.csv: {len(items)} rows; control: "
          + ", ".join(f"{k} {v:,.2f}" for k, v in sorted(control.items())))


if __name__ == "__main__":
    main()

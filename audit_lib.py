"""
Shared cleaning and validation rules for the data quality audit.

The same functions are used three ways:
  1. registered as SQLite functions so the checks in sql/checks.sql can call them,
  2. by the transformation step that builds the load files,
  3. by the sample data generator (so the injected problems are realistic).

Keeping one copy of each rule means the audit and the load never disagree.
Standard library only.
"""
import csv
import os
import re
from datetime import datetime
from decimal import Decimal, InvalidOperation

HERE = os.path.dirname(os.path.abspath(__file__))
MAPPING_DIR = os.path.join(HERE, "mapping")

LOCAL_CURRENCY = "GBP"
DEFAULT_CURRENCY = {"GB": "GBP", "FR": "EUR", "IE": "EUR", "DE": "EUR"}
DIAL_CODES = {"GB": "44", "FR": "33", "IE": "353", "DE": "49"}
# allowed length of the national number after the leading 0 is dropped
NATIONAL_LENGTH = {"GB": (10, 10), "FR": (9, 9), "IE": (8, 9), "DE": (9, 11)}

GB_POSTCODE = re.compile(r"^[A-Z]{1,2}[0-9][0-9A-Z]? [0-9][A-Z]{2}$")
IE_EIRCODE = re.compile(r"^[A-Z][0-9][0-9W][0-9A-Z]{4}$")  # routing key + 4-character unique identifier
EMAIL = re.compile(r"^[a-z0-9._%+-]+@[a-z0-9-]+(\.[a-z0-9-]+)+$")
VAT_PATTERNS = {
    "GB": re.compile(r"^GB\d{9}$"),
    "XI": re.compile(r"^XI\d{9}$"),  # Northern Ireland, for EU goods trade
    "FR": re.compile(r"^FR[0-9A-Z]{2}\d{9}$"),
    "IE": re.compile(r"^IE(\d{7}[A-Z]{1,2}|\d[A-Z+*]\d{5}[A-Z])$"),  # current and pre-2013 formats
    "DE": re.compile(r"^DE\d{9}$"),
}
VAT_PLACEHOLDERS = {"", "NA", "N/A", "TBC", "TBA", "NONE", "NIL", "0"}
POSTCODE_PLACEHOLDERS = {"TBC", "TBA", "NA", "N/A", "NONE", "UNKNOWN", "-", "X", "XXX"}
NAME_SUFFIXES = {"LTD", "LIMITED", "LLP", "PLC", "SARL", "SAS", "SA", "GMBH", "CO"}
DATE_FORMATS = ("%d/%m/%Y", "%Y-%m-%d", "%d-%m-%y", "%d.%m.%Y")


def _rows(filename):
    with open(os.path.join(MAPPING_DIR, filename), newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def _load_map(filename):
    return {_key(r["legacy_value"]): r["target_code"] for r in _rows(filename)}


def _key(value):
    return re.sub(r"\s+", " ", (value or "").strip().upper())


COUNTRY_MAP = _load_map("country_map.csv")
TERMS_MAP = _load_map("payment_terms_map.csv")
STATUS_MAP = _load_map("status_map.csv")
# rate to local currency at cut-off, agreed with finance; used for values the target holds in LCY
RATES_TO_LCY = {r["currency"].strip().upper(): Decimal(r["rate_to_lcy"]) for r in _rows("exchange_rates.csv")}
TARGET_LENGTHS = {r["legacy_field"]: int(r["max_length"]) for r in _rows("customer_mapping.csv") if r.get("max_length")}


# ---------- text ----------
def clean_text(value):
    """Trim and collapse internal runs of whitespace."""
    return re.sub(r"\s+", " ", (value or "").strip())


def has_ws_issue(value):
    return 1 if value is not None and value != clean_text(value) else 0


def has_mojibake(value):
    """UTF-8 text that was decoded as Windows-1252 somewhere upstream (e.g. 'Ã©' for 'é')."""
    return 1 if value and re.search(r"Ã.|â€", value) else 0


def norm_name(value):
    """Matching key for duplicate detection: case, punctuation, '&', 'The' and legal suffixes ignored."""
    s = clean_text(value).upper().replace("&", " AND ")
    s = re.sub(r"[^\w\s]", " ", s)
    tokens = s.split()
    if tokens[:1] == ["THE"]:
        tokens = tokens[1:]
    while tokens and (tokens[-1] in NAME_SUFFIXES or tokens[-1] == "AND"):
        tokens.pop()
    return " ".join(tokens) or None


# ---------- codes ----------
def norm_country(value):
    return COUNTRY_MAP.get(_key(value))


def default_currency(country_raw):
    return DEFAULT_CURRENCY.get(norm_country(country_raw))


def norm_terms(value):
    return TERMS_MAP.get(_key(value))


# ---------- contact details ----------
def norm_postcode(value, country_raw):
    cc = norm_country(country_raw)
    s = re.sub(r"\s+", "", (value or "").upper())
    if not s:
        return None
    if cc == "GB":
        if len(s) < 5:
            return None
        s = s[:-3] + " " + s[-3:]
        return s if GB_POSTCODE.match(s) else None
    if cc in ("FR", "DE"):
        if re.fullmatch(r"\d{4}", s):  # leading zero lost, usually after opening the file in Excel
            s = "0" + s
        return s if re.fullmatch(r"\d{5}", s) else None
    if cc == "IE":
        return s[:3] + " " + s[3:] if IE_EIRCODE.match(s) else None
    return None


def norm_phone(value, country_raw):
    """International (E.164-style) format, or None if the number cannot be used."""
    s = (value or "").strip()
    digits = re.sub(r"\D", "", s)
    if not digits:
        return None
    if s.startswith("+"):
        return "+" + digits if 10 <= len(digits) <= 15 else None
    cc = norm_country(country_raw)
    if cc in DIAL_CODES and digits.startswith("0"):
        national = digits[1:]
        lo, hi = NATIONAL_LENGTH[cc]
        if lo <= len(national) <= hi:
            return "+" + DIAL_CODES[cc] + national
    return None


def norm_email(value):
    s = (value or "").strip().lower()
    return s if EMAIL.match(s) else None


def norm_vat(value, country_raw):
    """'' = blank or placeholder, None = present but invalid, otherwise the cleaned number."""
    s = re.sub(r"[\s.\-]", "", (value or "").upper())
    if s in VAT_PLACEHOLDERS:
        return ""
    cc = norm_country(country_raw)
    if s.isdigit() and cc in VAT_PATTERNS:
        s = cc + s
    for pattern in VAT_PATTERNS.values():
        if pattern.match(s):
            return s
    return None


def postcode_for_load(value, country_raw):
    """Formatted postcode; invalid values load as provided, placeholders load blank."""
    good = norm_postcode(value, country_raw)
    if good:
        return good
    raw = clean_text(value).upper()
    return "" if raw in POSTCODE_PLACEHOLDERS else raw


def gb_vat_check(vat):
    """HMRC check-digit test for a cleaned GB/XI number. 1 = passes, 0 = fails, None = not a GB number."""
    m = re.fullmatch(r"(?:GB|XI)(\d{7})(\d{2})", vat or "")
    if not m:
        return None
    total = sum(int(d) * w for d, w in zip(m.group(1), range(8, 1, -1))) + int(m.group(2))
    return 1 if total % 97 == 0 or (total + 55) % 97 == 0 else 0


# ---------- numbers and dates ----------
def parse_amount(value):
    """Decimal from the ways legacy systems write money: 1,234.50  1.234,50  1234,50  160.62-  (160.62)  £1,200."""
    s = re.sub(r"[£€$\s]", "", (value or ""))
    if not s:
        return None
    negative = False
    if s.startswith("(") and s.endswith(")"):
        negative, s = True, s[1:-1]
    if s.endswith("-"):
        negative, s = True, s[:-1]
    if s.startswith("-"):
        negative, s = not negative, s[1:]
    if "," in s and "." in s:
        if s.rfind(",") > s.rfind("."):   # 1.234,50
            s = s.replace(".", "").replace(",", ".")
        else:                              # 1,234.50
            s = s.replace(",", "")
    elif "," in s:
        if re.fullmatch(r"\d{1,3}(,\d{3})+", s):   # 1,234 or 12,345,678
            s = s.replace(",", "")
        elif re.fullmatch(r"\d+,\d{1,2}", s):       # 1234,5 or 1234,50
            s = s.replace(",", ".")
        else:
            return None
    if not re.fullmatch(r"\d+(\.\d+)?", s):
        return None
    try:
        d = Decimal(s)
    except InvalidOperation:
        return None
    return -d if negative else d


def to_lcy(amount, currency):
    """Convert to local currency at the agreed cut-off rate. None if the rate is missing."""
    cur = (currency or "").strip().upper() or LOCAL_CURRENCY
    if amount is None:
        return None
    if cur == LOCAL_CURRENCY:
        return Decimal(amount)
    rate = RATES_TO_LCY.get(cur)
    return (Decimal(amount) * rate).quantize(Decimal("0.01")) if rate is not None else None


def norm_status(value):
    return STATUS_MAP.get(_key(value))


def read_text(path):
    """Read an extract whatever it was saved as: UTF-8 (with or without BOM) or Windows-1252."""
    with open(path, "rb") as f:
        raw = f.read()
    for enc in ("utf-8-sig", "cp1252"):
        try:
            return raw.decode(enc), enc
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1"), "latin-1"


def parse_amount_float(value):
    d = parse_amount(value)
    return float(d) if d is not None else None


def parse_date(value):
    s = (value or "").strip()
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(s, fmt).date().isoformat()
        except ValueError:
            continue
    return None


SQL_FUNCTIONS = {
    "clean_text": (1, clean_text),
    "has_ws_issue": (1, has_ws_issue),
    "has_mojibake": (1, has_mojibake),
    "norm_name": (1, norm_name),
    "norm_country": (1, norm_country),
    "default_currency": (1, default_currency),
    "norm_terms": (1, norm_terms),
    "norm_postcode": (2, norm_postcode),
    "norm_phone": (2, norm_phone),
    "norm_email": (1, norm_email),
    "norm_vat": (2, norm_vat),
    "parse_amount": (1, parse_amount_float),
    "gb_vat_check": (1, gb_vat_check),
    "postcode_for_load": (2, postcode_for_load),
    "target_length": (1, lambda field: TARGET_LENGTHS.get(field)),
    "rate_to_lcy": (1, lambda cur: float(RATES_TO_LCY[cur.strip().upper()]) if (cur or "").strip().upper() in RATES_TO_LCY else None),
    "parse_date": (1, parse_date),
}


def register(conn):
    for name, (nargs, fn) in SQL_FUNCTIONS.items():
        conn.create_function(name, nargs, fn, deterministic=True)

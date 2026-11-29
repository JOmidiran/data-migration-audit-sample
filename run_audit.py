#!/usr/bin/env python3
"""
Data quality audit: customer master and open receivables, legacy system -> new ERP.

  python3 run_audit.py                      # uses data/legacy, writes output/
  python3 run_audit.py --legacy DIR --out DIR --cutoff 2026-10-31

Steps: load the extract into SQLite -> profile every field -> run the checks in
sql/checks.sql -> decide a status for every record -> build load files with the
automatic fixes applied -> reconcile balances to the legacy aged debtors report
-> write the exceptions list, a transformation log and the client report.
Standard library only.
"""
import argparse
import csv
import hashlib
import io
import os
import re
import sqlite3
from collections import Counter, defaultdict
from datetime import date
from decimal import Decimal

import audit_lib as L
import report

HERE = os.path.dirname(os.path.abspath(__file__))
SEVERITY_ORDER = ["Critical", "High", "Medium", "Low", "Info"]
READY = ("ready", "fixed")
HELD = ("blocked", "held_dep")
STATUS_LABEL = {
    "ready": "Ready",
    "fixed": "Ready after automatic fixes",
    "blocked": "Held for a decision",
    "held_dep": "Held (customer held)",
    "excluded": "Excluded",
}
ZERO = Decimal("0.00")


# ---------------------------------------------------------------- load and check
def read_csv(path):
    """Rows as dicts, whatever the file's encoding. Header names are trimmed."""
    text, encoding = L.read_text(path)
    reader = csv.DictReader(io.StringIO(text, newline=""))
    reader.fieldnames = [(f or "").strip() for f in reader.fieldnames]
    rows = [{k: (v or "") for k, v in r.items() if k is not None} for r in reader]
    return reader.fieldnames, rows, encoding


def require(fields, needed, filename):
    missing = [f for f in needed if f not in fields]
    if missing:
        raise SystemExit(f"{filename}: missing column(s) {', '.join(missing)}. Found: {', '.join(fields)}")


def load_table(conn, table, fields, rows, doc_field=None):
    cols = ", ".join(f'"{c}" TEXT' for c in fields)
    conn.execute(f"CREATE TABLE {table} ({cols}, _row INTEGER PRIMARY KEY, _hash TEXT, _copy_of INTEGER, "
                 f"_ref TEXT, _doc TEXT)")
    placeholders = ", ".join("?" for _ in range(len(fields) + 5))
    first_seen = {}
    batch = []
    for line, r in enumerate(rows, start=2):  # line 1 of the CSV is the header
        h = hashlib.sha1("\x1f".join(r[c] for c in fields).encode()).hexdigest()
        r["_row"] = line
        r["_copy_of"] = first_seen.get(h)
        first_seen.setdefault(h, line)
        batch.append([r[c] for c in fields] + [line, h, r["_copy_of"], r["ACCT_REF"].strip().upper(),
                                               r[doc_field].strip() if doc_field else None])
    conn.executemany(f"INSERT INTO {table} VALUES ({placeholders})", batch)
    for col in ("_hash", "_ref", "_doc"):
        conn.execute(f"CREATE INDEX ix_{table}{col} ON {table} ({col})")


def parse_checks(path):
    with open(path, encoding="utf-8") as f:
        text = f.read()
    parts = re.split(r"^-- @check\s+", text, flags=re.M)
    checks = []
    for part in parts[1:]:
        header, _, body = part.partition("\n")
        cid, sev, table, action, title, resolution, owner = [x.strip() for x in header.split("|")]
        sql = re.split(r";\s*(?:\n|$)", body.strip(), maxsplit=1)[0]
        checks.append(dict(id=cid, severity=sev, table=table, action=action, title=title,
                           resolution=resolution, owner=owner, sql=sql))
    setup = [s for s in re.split(r";\s*\n", parts[0]) if re.sub(r"--[^\n]*", "", s).strip()]
    return setup, checks


def run_checks(conn, setup, checks, cutoff):
    params = {"cutoff": cutoff.isoformat(), "lcy": L.LOCAL_CURRENCY}
    for stmt in setup:
        conn.execute(stmt, params)
    findings = []
    for chk in checks:
        before = len(findings)
        for _row, ref, field, value, detail in conn.execute(chk["sql"], params):
            findings.append(dict(check=chk, table=chk["table"], row=_row, ref=(ref or "").strip(),
                                 field=field, value="" if value is None else str(value), detail=detail or ""))
        chk["count"] = len(findings) - before
    return findings


def profile(fields, rows):
    out = []
    n = len(rows)
    for fld in fields:
        filled = [v for v in ((r[fld] or "").strip() for r in rows) if v]
        common = Counter(filled).most_common(3)
        out.append(dict(field=fld, filled=len(filled), fill_pct=100 * len(filled) / n if n else 0,
                        distinct=len(set(filled)), max_len=max((len(v) for v in filled), default=0),
                        examples=", ".join(v for v, _ in common)))
    return out


# ---------------------------------------------------------------- statuses
def assign_status(rows, findings, table):
    by_row = defaultdict(list)
    for f in findings:
        if f["table"] == table:
            by_row[f["row"]].append(f)
    for r in rows:
        r["_findings"] = by_row[r["_row"]]
        r["_checks"] = {f["check"]["id"] for f in r["_findings"]}
        actions = {f["check"]["action"] for f in r["_findings"]}
        if "exclude" in actions:
            r["_status"] = "excluded"
        elif "block" in actions:
            r["_status"] = "blocked"
        elif any(f["check"]["action"] == "fix" and f["check"]["severity"] != "Info" for f in r["_findings"]):
            r["_status"] = "fixed"  # Info-level fixes are routine formatting and do not change the status
        else:
            r["_status"] = "ready"


def apply_customer_dependency(customers, items):
    """An open item can only load if its customer loads."""
    ref_status = defaultdict(set)
    for c in customers:
        if c["_copy_of"] is None:
            ref_status[c["ACCT_REF"].strip().upper()].add(c["_status"])
    for it in items:
        if it["_status"] in READY:
            st = ref_status.get(it["ACCT_REF"].strip().upper(), set())
            if "blocked" in st or "excluded" in st:
                it["_status"] = "held_dep"


# ---------------------------------------------------------------- transform
def transform_customer(r):
    out, log = {}, []

    def put(target, legacy_field, after, rule, same=lambda a, b: a == b):
        before = r[legacy_field]
        out[target] = after or ""
        if not same(before, out[target]):
            log.append((legacy_field, target, before, out[target], rule))

    currency = L.clean_text(r["CURRENCY"]).upper() or L.default_currency(r["COUNTRY"]) or ""
    limit = L.to_lcy(L.parse_amount(r["CREDIT_LIM"]) or ZERO, currency)
    is_lcy = currency == L.LOCAL_CURRENCY
    put("No.", "ACCT_REF", L.clean_text(r["ACCT_REF"]).upper(), "Trim, upper-case")
    put("Name", "CUST_NAME", L.clean_text(r["CUST_NAME"]), "Trim spaces")
    put("Address", "ADDR1", L.clean_text(r["ADDR1"]), "Trim spaces")
    put("Address 2", "ADDR2", L.clean_text(r["ADDR2"]), "Trim spaces")
    put("City", "TOWN", L.clean_text(r["TOWN"]), "Trim spaces")
    put("Post Code", "POSTCODE", L.postcode_for_load(r["POSTCODE"], r["COUNTRY"]), "Postcode format")
    put("Country/Region Code", "COUNTRY", L.norm_country(r["COUNTRY"]), "Country map")
    put("Phone No.", "TEL", L.norm_phone(r["TEL"], r["COUNTRY"]), "International phone format")
    put("E-Mail", "EMAIL", L.norm_email(r["EMAIL"]), "E-mail clean-up")
    put("VAT Registration No.", "VAT_NO", L.norm_vat(r["VAT_NO"], r["COUNTRY"]), "VAT format")
    put("Payment Terms Code", "TERMS", L.norm_terms(r["TERMS"]), "Payment terms map")
    put("Credit Limit (LCY)", "CREDIT_LIM", f"{limit:.2f}",
        "Numeric credit limit" if is_lcy else f"Converted from {currency} at cut-off rate",
        same=lambda a, b: L.parse_amount(a) == L.parse_amount(b))
    put("Currency Code", "CURRENCY", "" if is_lcy else currency,
        "Currency from country", same=lambda a, b: a.strip().upper() == (b or L.LOCAL_CURRENCY))
    put("Blocked", "STATUS", L.norm_status(r["STATUS"]), "Status map", same=lambda a, b: True)
    return out, log


def transform_item(r, cutoff):
    amount = L.parse_amount(r["OUTSTANDING"])
    currency = L.clean_text(r["CURRENCY"]).upper()
    out = {
        "Document Type": "Credit Memo" if L.clean_text(r["TYPE"]).upper() == "CRN" else "Invoice",
        "Document No.": L.clean_text(r["INV_NO"]),
        "Customer No.": L.clean_text(r["ACCT_REF"]).upper(),
        "Document Date": L.parse_date(r["INV_DATE"]),
        "Posting Date": cutoff.isoformat(),
        "Due Date": L.parse_date(r["DUE_DATE"]),
        "Currency Code": "" if currency == L.LOCAL_CURRENCY else currency,
        "Amount": f"{amount:.2f}",
    }
    log = []
    if r["OUTSTANDING"].strip() != out["Amount"]:
        log.append(("OUTSTANDING", "Amount", r["OUTSTANDING"], out["Amount"], "Text amount to number"))
    return out, log


# ---------------------------------------------------------------- reconciliation
def reconcile(items, control_rows):
    """Agree the extract to the legacy aged debtors report, per currency, and account for every item."""
    control = {r["CURRENCY"].strip().upper(): L.parse_amount(r["TOTAL_OUTSTANDING"]) or ZERO for r in control_rows}
    amt = lambda subset: sum((L.parse_amount(i["OUTSTANDING"]) or ZERO for i in subset), ZERO)
    recs = []
    for cur in sorted(set(control) | {L.clean_text(i["CURRENCY"]).upper() for i in items}):
        rows = [i for i in items if L.clean_text(i["CURRENCY"]).upper() == cur]
        copies = [i for i in rows if "I01" in i["_checks"]]
        late = [i for i in rows if "I13" in i["_checks"] and "I01" not in i["_checks"]]
        in_scope = [i for i in rows if not ({"I01", "I13"} & i["_checks"])]
        ready = [i for i in in_scope if i["_status"] in READY]
        held = [i for i in in_scope if i["_status"] in HELD]
        paid = [i for i in in_scope if i["_status"] == "excluded"]
        ctl = control.get(cur, ZERO)
        recs.append(dict(
            currency=cur, control=ctl, extract=amt(rows),
            copies=amt(copies), n_copies=len(copies), late=amt(late), n_late=len(late),
            comparable=amt(in_scope), difference=amt(in_scope) - ctl,
            ready=amt(ready), n_ready=len(ready), held=amt(held), n_held=len(held), paid=amt(paid), n_paid=len(paid),
            unaccounted=amt(in_scope) - amt(ready) - amt(held) - amt(paid),
            n_unreadable=sum(1 for i in in_scope if L.parse_amount(i["OUTSTANDING"]) is None),
        ))
    return recs


# ---------------------------------------------------------------- outputs
def write_csv(path, fields, rows):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(fields)
        w.writerows(rows)


def run(legacy_dir, out_dir, cutoff, quiet=False):
    c_fields, customers, c_enc = read_csv(os.path.join(legacy_dir, "customers.csv"))
    i_fields, items, i_enc = read_csv(os.path.join(legacy_dir, "open_items.csv"))
    _, control_rows, _ = read_csv(os.path.join(legacy_dir, "aged_debtors_control.csv"))
    require(c_fields, ["ACCT_REF", "CUST_NAME", "ADDR1", "ADDR2", "TOWN", "POSTCODE", "COUNTRY", "TEL", "EMAIL",
                       "VAT_NO", "TERMS", "CREDIT_LIM", "CURRENCY", "LAST_TXN", "STATUS"], "customers.csv")
    require(i_fields, ["INV_NO", "ACCT_REF", "TYPE", "INV_DATE", "DUE_DATE", "CURRENCY", "GROSS", "OUTSTANDING"],
            "open_items.csv")

    conn = sqlite3.connect(":memory:")
    L.register(conn)
    load_table(conn, "legacy_customers", c_fields, customers)
    load_table(conn, "legacy_items", i_fields, items, doc_field="INV_NO")
    setup, checks = parse_checks(os.path.join(HERE, "sql", "checks.sql"))
    findings = run_checks(conn, setup, checks, cutoff)

    assign_status(customers, findings, "customers")
    assign_status(items, findings, "items")
    apply_customer_dependency(customers, items)

    cust_load, item_load, tlog = [], [], []
    for r in customers:
        if r["_status"] in READY:
            out, log = transform_customer(r)
            cust_load.append(out)
            tlog += [("Customer", r["_row"], out["No."], *x) for x in log]
    for r in items:
        if r["_status"] in READY:
            out, log = transform_item(r, cutoff)
            item_load.append(out)
            tlog += [("Open item", r["_row"], out["Document No."], *x) for x in log]

    cust_fields = ["No.", "Name", "Address", "Address 2", "City", "Post Code", "Country/Region Code", "Phone No.",
                   "E-Mail", "VAT Registration No.", "Payment Terms Code", "Credit Limit (LCY)", "Currency Code",
                   "Blocked"]
    item_fields = ["Document Type", "Document No.", "Customer No.", "Document Date", "Posting Date", "Due Date",
                   "Currency Code", "Amount"]
    write_csv(os.path.join(out_dir, "load_ready", "customers_load.csv"), cust_fields,
              [[r[k] for k in cust_fields] for r in cust_load])
    write_csv(os.path.join(out_dir, "load_ready", "open_entries_load.csv"), item_fields,
              [[r[k] for k in item_fields] for r in item_load])
    write_csv(os.path.join(out_dir, "transformation_log.csv"),
              ["Record type", "Source line", "Reference", "Legacy field", "Target field", "Before", "After", "Rule"], tlog)

    exc = []
    action_label = {"block": "Held: decision needed", "warn": "Loads: fix after go-live", "exclude": "Excluded"}
    for kind, rows in (("Customer", customers), ("Open item", items)):
        for r in rows:
            for f in r["_findings"]:
                c = f["check"]
                if c["action"] != "fix":
                    exc.append((kind, r["_row"], f["ref"], c["id"], c["severity"], action_label[c["action"]],
                                c["title"], f["field"], f["value"], f["detail"], c["resolution"], c["owner"]))
            if r["_status"] == "held_dep":
                exc.append((kind, r["_row"], r["INV_NO"], "DEP", "High", "Held: waits on its customer",
                            "Customer is held, so its open items wait too", "ACCT_REF", r["ACCT_REF"],
                            "No issue of its own", "Clears when the customer's issue is decided", "Credit control"))
    sev_rank = {s: i for i, s in enumerate(SEVERITY_ORDER)}
    act_rank = {"Held: decision needed": 0, "Held: waits on its customer": 1, "Excluded": 2, "Loads: fix after go-live": 3}
    exc.sort(key=lambda e: (act_rank[e[5]], sev_rank[e[4]], e[3], e[1]))
    write_csv(os.path.join(out_dir, "exceptions.csv"),
              ["Record type", "Source line", "Reference", "Check", "Severity", "Action", "Issue", "Field",
               "Value", "Detail", "Resolution", "Owner"], exc)

    recs = reconcile(items, control_rows)
    stats = dict(
        cutoff=cutoff, checks=checks, findings=findings, customers=customers, items=items, recs=recs,
        cust_profile=profile(c_fields, customers), item_profile=profile(i_fields, items),
        encodings={"customers.csv": c_enc, "open_items.csv": i_enc},
        n_exceptions=len(exc), n_tlog=len(tlog), n_cust_load=len(cust_load), n_item_load=len(item_load),
    )
    report.write(os.path.join(out_dir, "audit_report.html"), stats)

    if not quiet:
        print("Customers: ", dict(Counter(STATUS_LABEL[r["_status"]] for r in customers)))
        print("Open items:", dict(Counter(STATUS_LABEL[r["_status"]] for r in items)))
        for r in recs:
            print(f"{r['currency']}: report {r['control']:,.2f}  extract (comparable) {r['comparable']:,.2f}  "
                  f"difference {r['difference']:,.2f}  ready {r['ready']:,.2f}  held {r['held']:,.2f}")
        print(f"Wrote {out_dir}: audit_report.html, exceptions.csv ({len(exc)} lines), transformation_log.csv "
              f"({len(tlog)} changes), load_ready/ ({len(cust_load)} customers, {len(item_load)} open entries)")
    return stats


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--legacy", default=os.path.join(HERE, "data", "legacy"))
    ap.add_argument("--out", default=os.path.join(HERE, "output"))
    ap.add_argument("--cutoff", default="2026-10-31", help="migration cut-off date (YYYY-MM-DD)")
    args = ap.parse_args()
    run(args.legacy, args.out, date.fromisoformat(args.cutoff))


if __name__ == "__main__":
    main()

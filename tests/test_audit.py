"""
Tests for the cleaning rules and for the audit end to end.

    python3 -m unittest discover -s tests -v
"""
import csv
import os
import shutil
import sys
import tempfile
import unittest
from datetime import date
from decimal import Decimal

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import audit_lib as L  # noqa: E402
import run_audit  # noqa: E402

LEGACY = os.path.join(ROOT, "data", "legacy")
CUTOFF = date(2026, 10, 31)


def read(path):
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


class Rules(unittest.TestCase):
    def test_amounts(self):
        cases = {
            "1234.50": "1234.50", "1,234.50": "1234.50", "1.234,50": "1234.50", "1234,50": "1234.50",
            "160.62-": "-160.62", "(160.62)": "-160.62", "-45.10": "-45.10", "£1,200": "1200", " 12 ": "12",
        }
        for raw, want in cases.items():
            self.assertEqual(L.parse_amount(raw), Decimal(want), raw)
        for raw in ["", "abc", "#VALUE!", "12,34,5", "1.2.3", None]:
            self.assertIsNone(L.parse_amount(raw), raw)

    def test_dates(self):
        self.assertEqual(L.parse_date("31/10/2026"), "2026-10-31")
        self.assertEqual(L.parse_date("2026-10-31"), "2026-10-31")
        self.assertEqual(L.parse_date("31-10-26"), "2026-10-31")
        for raw in ["31/02/2019", "00/00/0000", "TBC", "", None]:
            self.assertIsNone(L.parse_date(raw), raw)

    def test_postcodes(self):
        self.assertEqual(L.norm_postcode("ls11ab", "UK"), "LS1 1AB")
        self.assertEqual(L.norm_postcode("N13  3RB", "England"), "N13 3RB")
        self.assertEqual(L.norm_postcode("1000", "France"), "01000")      # leading zero lost in Excel
        self.assertEqual(L.norm_postcode("d02x285", "IE"), "D02 X285")
        self.assertEqual(L.norm_postcode("D6W XY12", "Ireland"), "D6W XY12")
        for raw in ["TBC", "LS1", "LS1 1A", ""]:
            self.assertIsNone(L.norm_postcode(raw, "GB"), raw)
        self.assertEqual(L.postcode_for_load("tbc", "GB"), "")             # placeholder never reaches the load
        self.assertEqual(L.postcode_for_load("LS1 1A", "GB"), "LS1 1A")    # invalid loads as provided

    def test_vat(self):
        self.assertEqual(L.norm_vat("GB 123 4567 82", "UK"), "GB123456782")
        self.assertEqual(L.norm_vat("123456782", "GB"), "GB123456782")     # prefix added
        self.assertEqual(L.norm_vat("XI123456782", "GB"), "XI123456782")   # Northern Ireland
        self.assertEqual(L.norm_vat("N/A", "GB"), "")
        self.assertIsNone(L.norm_vat("GB12345", "GB"))
        self.assertEqual(L.gb_vat_check("GB123456782"), 1)
        self.assertEqual(L.gb_vat_check("GB123456789"), 0)
        self.assertIsNone(L.gb_vat_check("FR12123456789"))

    def test_phone_email_name(self):
        self.assertEqual(L.norm_phone("(0113) 496 0123", "UK"), "+441134960123")
        self.assertEqual(L.norm_phone("+44 113 496 0123", "UK"), "+441134960123")
        self.assertIsNone(L.norm_phone("TBC", "UK"))
        self.assertEqual(L.norm_email(" Accounts@Example.COM "), "accounts@example.com")
        self.assertIsNone(L.norm_email("accounts@@example.com"))
        self.assertEqual(L.norm_name("The Calder & Wharfe Packaging Ltd."), L.norm_name("CALDER AND WHARFE PACKAGING LIMITED"))
        self.assertNotEqual(L.norm_name("Calder Packaging Ltd"), L.norm_name("Calder Print Ltd"))

    def test_currency(self):
        self.assertEqual(L.to_lcy(Decimal("5000"), "GBP"), Decimal("5000"))
        self.assertEqual(L.to_lcy(Decimal("5000"), "EUR"), (Decimal("5000") * L.RATES_TO_LCY["EUR"]).quantize(Decimal("0.01")))
        self.assertIsNone(L.to_lcy(Decimal("5000"), "USD"))                # no rate: flagged, never guessed


class EndToEnd(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.out = tempfile.mkdtemp()
        cls.stats = run_audit.run(LEGACY, cls.out, CUTOFF, quiet=True)
        cls.cust = read(os.path.join(cls.out, "load_ready", "customers_load.csv"))
        cls.items = read(os.path.join(cls.out, "load_ready", "open_entries_load.csv"))

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.out, ignore_errors=True)

    def test_customer_load_is_clean(self):
        numbers = [c["No."] for c in self.cust]
        self.assertEqual(len(numbers), len(set(numbers)), "duplicate customer numbers")
        for c in self.cust:
            self.assertTrue(c["Name"] and c["Country/Region Code"] and c["Payment Terms Code"], c["No."])
            self.assertGreaterEqual(Decimal(c["Credit Limit (LCY)"]), 0, c["No."])
            self.assertLessEqual(len(c["City"]), L.TARGET_LENGTHS["TOWN"], c["No."])
            self.assertNotIn(c["Post Code"], L.POSTCODE_PLACEHOLDERS, c["No."])

    def test_open_entries_are_clean(self):
        customers = {c["No."] for c in self.cust}
        docs = [i["Document No."] for i in self.items]
        self.assertEqual(len(docs), len(set(docs)), "duplicate document numbers")
        for i in self.items:
            self.assertIn(i["Customer No."], customers, i["Document No."])
            self.assertLessEqual(i["Document Date"], CUTOFF.isoformat(), i["Document No."])
            self.assertLessEqual(i["Document Date"], i["Due Date"], i["Document No."])
            self.assertNotEqual(Decimal(i["Amount"]), 0, i["Document No."])

    def test_every_item_is_accounted_for(self):
        for r in self.stats["recs"]:
            self.assertEqual(r["unaccounted"], 0, r["currency"])
            self.assertEqual(r["ready"] + r["held"] + r["paid"] + r["copies"] + r["late"], r["extract"], r["currency"])

    def test_load_file_total_matches_reconciliation(self):
        for r in self.stats["recs"]:
            code = "" if r["currency"] == L.LOCAL_CURRENCY else r["currency"]
            total = sum(Decimal(i["Amount"]) for i in self.items if i["Currency Code"] == code)
            self.assertEqual(total, r["ready"], r["currency"])

    def test_seeded_difference_is_found(self):
        by_cur = {r["currency"]: r for r in self.stats["recs"]}
        self.assertEqual(by_cur["EUR"]["difference"], 0)
        self.assertEqual(by_cur["GBP"]["difference"], Decimal("-412.50"))   # receipt posted after the report

    def test_every_check_has_an_effort_allowance(self):
        with open(os.path.join(ROOT, "mapping", "effort_assumptions.csv"), newline="") as f:
            covered = {r["check"] for r in csv.DictReader(f)}
        blocking = {c["id"] for c in self.stats["checks"] if c["action"] == "block"}
        self.assertTrue(blocking <= covered | {"C31"}, blocking - covered)


class AwkwardFiles(unittest.TestCase):
    """The same extract saved the ways legacy systems and Excel actually save it."""

    def run_with(self, mutate):
        src = tempfile.mkdtemp()
        out = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, src, True)
        self.addCleanup(shutil.rmtree, out, True)
        for name in os.listdir(LEGACY):
            shutil.copy(os.path.join(LEGACY, name), src)
        mutate(src)
        return run_audit.run(src, out, CUTOFF, quiet=True), out

    def baseline(self):
        stats, out = self.run_with(lambda src: None)
        return len(read(os.path.join(out, "load_ready", "customers_load.csv")))

    def test_utf8_with_bom(self):
        def mutate(src):
            p = os.path.join(src, "customers.csv")
            with open(p, encoding="utf-8") as f:
                text = f.read()
            with open(p, "w", encoding="utf-8-sig") as f:
                f.write(text)
        stats, out = self.run_with(mutate)
        self.assertEqual(len(read(os.path.join(out, "load_ready", "customers_load.csv"))), self.baseline())

    def test_windows_1252(self):
        def mutate(src):
            p = os.path.join(src, "customers.csv")
            with open(p, encoding="utf-8") as f:
                text = f.read()
            with open(p, "w", encoding="cp1252", errors="replace") as f:
                f.write(text)
        stats, out = self.run_with(mutate)
        self.assertEqual(stats["encodings"]["customers.csv"], "cp1252")
        names = [c["Name"] for c in read(os.path.join(out, "load_ready", "customers_load.csv"))]
        self.assertTrue(any("é" in n or "É" in n or "ô" in n for n in names), "accents lost")

    def test_unreadable_and_odd_amounts(self):
        def mutate(src):
            p = os.path.join(src, "open_items.csv")
            rows = read(p)
            rows[0]["OUTSTANDING"] = "#VALUE!"
            rows[1]["OUTSTANDING"] = rows[1]["GROSS"] = "160.62-"
            with open(p, "w", newline="", encoding="utf-8") as f:
                w = csv.DictWriter(f, fieldnames=rows[0].keys())
                w.writeheader()
                w.writerows(rows)
        stats, out = self.run_with(mutate)
        counts = {c["id"]: c["count"] for c in stats["checks"]}
        self.assertEqual(counts["I12"], 1)                                   # held, not a crash
        self.assertEqual(sum(r["n_unreadable"] for r in stats["recs"]), 1)

    def test_missing_column_is_a_clear_error(self):
        def mutate(src):
            p = os.path.join(src, "customers.csv")
            rows = read(p)
            with open(p, "w", newline="", encoding="utf-8") as f:
                w = csv.DictWriter(f, fieldnames=[k for k in rows[0] if k != "POSTCODE"], extrasaction="ignore")
                w.writeheader()
                w.writerows(rows)
        with self.assertRaises(SystemExit) as e:
            self.run_with(mutate)
        self.assertIn("POSTCODE", str(e.exception))


if __name__ == "__main__":
    unittest.main()

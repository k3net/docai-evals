"""Behaviour tests for vatsum: one or two small, hand-written cases per business rule.

Run with `python3 -m unittest discover -s tests` or `python3 -m pytest tests` from the project root.
"""
from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from vatsum import read_directory, summarize  # noqa: E402

NS = ('xmlns="http://schemas.nav.gov.hu/OSA/3.0/data" '
      'xmlns:base="http://schemas.nav.gov.hu/OSA/3.0/base"')


def line(number, net, vat, rate="0.27", case=None, out_of_scope=False, ref=None, op="MODIFY"):
    if case is None:
        vat_rate = f"<vatPercentage>{rate}</vatPercentage>"
    else:
        tag = "vatOutOfScope" if out_of_scope else "vatExemption"
        vat_rate = f"<{tag}><case>{case}</case><reason>test</reason></{tag}>"
    modification = ""
    if ref is not None:
        modification = (f"<lineModificationReference><lineNumberReference>{ref}</lineNumberReference>"
                        f"<lineOperation>{op}</lineOperation></lineModificationReference>")
    return (f"<line><lineNumber>{number}</lineNumber>{modification}"
            f"<lineExpressionIndicator>true</lineExpressionIndicator><lineAmountsNormal>"
            f"<lineNetAmountData><lineNetAmount>{net}</lineNetAmount></lineNetAmountData>"
            f"<lineVatRate>{vat_rate}</lineVatRate>"
            f"<lineVatData><lineVatAmount>{vat}</lineVatAmount></lineVatData></lineAmountsNormal></line>")


def invoice(number, lines, supply="2026-03-10", issue=None, currency="HUF", rate="1", original=None, index=1,
            without_master=False):
    reference = ""
    if original is not None:
        reference = (f"<invoiceReference><originalInvoiceNumber>{original}</originalInvoiceNumber>"
                     f"<modifyWithoutMaster>{str(without_master).lower()}</modifyWithoutMaster>"
                     f"<modificationIndex>{index}</modificationIndex></invoiceReference>")
    return (f'<?xml version="1.0" encoding="UTF-8"?><InvoiceData {NS}>'
            f"<invoiceNumber>{number}</invoiceNumber><invoiceIssueDate>{issue or supply}</invoiceIssueDate>"
            f"<completenessIndicator>false</completenessIndicator><invoiceMain><invoice>{reference}"
            f"<invoiceHead><invoiceDetail><invoiceCategory>NORMAL</invoiceCategory>"
            f"<invoiceDeliveryDate>{supply}</invoiceDeliveryDate><currencyCode>{currency}</currencyCode>"
            f"<exchangeRate>{rate}</exchangeRate></invoiceDetail></invoiceHead>"
            f"<invoiceLines>{''.join(lines)}</invoiceLines></invoice></invoiceMain></InvoiceData>")


class VatsumCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def write(self, name, content):
        (self.dir / name).write_text(content, encoding="utf-8")

    def table(self, by_month=False):
        invoices, _ = read_directory(self.dir)
        rows = summarize(invoices, by_month=by_month)
        if by_month:
            return {(r.month, r.category): (r.net, r.vat, r.gross) for r in rows}
        return {r.category: (r.net, r.vat, r.gross) for r in rows}

    def run_cli(self, *args):
        return subprocess.run([sys.executable, "-m", "vatsum", str(self.dir), *args], cwd=ROOT,
                              capture_output=True, text=True, timeout=60)


class Categories(VatsumCase):
    def test_rates_gross_and_total(self):
        self.write("a.xml", invoice("A", [line(1, 10000, 2700), line(2, 2000, 100, rate="0.05")]))
        self.write("b.xml", invoice("B", [line(1, 5000, 900, rate="0.18"), line(2, 300, 0, rate="0")]))
        self.assertEqual(self.table(), {
            "27%": (10000, 2700, 12700), "18%": (5000, 900, 5900), "5%": (2000, 100, 2100),
            "0%": (300, 0, 300), "TOTAL": (17300, 3700, 21000)})

    def test_vat_is_taken_as_written_not_recomputed(self):
        # 333 * 27 % = 89.91; the invoice says 90, and 90 is what counts
        self.write("a.xml", invoice("A", [line(1, 333, 90), line(2, 333, 90)]))
        self.assertEqual(self.table()["27%"], (666, 180, 846))

    def test_each_case_code_is_its_own_category(self):
        self.write("a.xml", invoice("A", [line(1, 1000, 0, case="TAM"), line(2, 2000, 0, case="KBAET"),
                                          line(3, 400, 0, case="ATK", out_of_scope=True),
                                          line(4, 700, 0, case="HO", out_of_scope=True)]))
        table = self.table()
        self.assertEqual(table["TAM"], (1000, 0, 1000))
        self.assertEqual(table["KBAET"], (2000, 0, 2000))
        self.assertEqual(table["ATK"], (400, 0, 400))
        self.assertEqual(table["HO"], (700, 0, 700))      # a code we have never seen still gets a row
        self.assertEqual(table["TOTAL"], (4100, 0, 4100))


class Chains(VatsumCase):
    def test_modification_carries_the_difference(self):
        self.write("a.xml", invoice("A", [line(1, 10000, 2700)]))
        self.write("m.xml", invoice("M1", [line(1, -2000, -540, ref=1)], original="A"))
        self.assertEqual(self.table()["27%"], (8000, 2160, 10160))

    def test_several_modifications_and_a_change_to_a_created_line(self):
        self.write("a.xml", invoice("A", [line(1, 10000, 2700), line(2, 4000, 200, rate="0.05")]))
        self.write("m1.xml", invoice("M1", [line(1, 3000, 540, rate="0.18", ref=3, op="CREATE")],
                                     original="A", index=1))
        self.write("m2.xml", invoice("M2", [line(1, -1000, -180, rate="0.18", ref=3)], original="A", index=2))
        self.write("m3.xml", invoice("M3", [line(1, -4000, -200, rate="0.05", ref=2)], original="A", index=3))
        self.assertEqual(self.table(), {"27%": (10000, 2700, 12700), "18%": (2000, 360, 2360),
                                        "TOTAL": (12000, 3060, 15060)})

    def test_a_line_moved_to_another_rate_counts_in_the_category_written_on_each_line(self):
        self.write("a.xml", invoice("A", [line(1, 10000, 2700)]))
        self.write("m.xml", invoice("M", [line(1, -10000, -2700, ref=1),
                                          line(2, 10000, 500, rate="0.05", ref=2, op="CREATE")], original="A"))
        self.assertEqual(self.table(), {"5%": (10000, 500, 10500), "TOTAL": (10000, 500, 10500)})

    def test_cancellation_reverses_the_original_and_zero_rows_are_left_out(self):
        self.write("a.xml", invoice("A", [line(1, 10000, 2700), line(2, 300, 0, case="TAM")]))
        self.write("s.xml", invoice("S", [line(1, -10000, -2700, ref=1), line(2, -300, 0, case="TAM", ref=2)],
                                    original="A"))
        self.write("b.xml", invoice("B", [line(1, 5000, 900, rate="0.18")]))
        self.assertEqual(self.table(), {"18%": (5000, 900, 5900), "TOTAL": (5000, 900, 5900)})

    def test_modification_without_its_original_counts_on_its_own(self):
        self.write("m.xml", invoice("M", [line(1, -1000, -270, ref=1)], original="LAST-YEAR-7",
                                    without_master=True))
        self.assertEqual(self.table()["27%"], (-1000, -270, -1270))


class ForeignCurrency(VatsumCase):
    def test_rounding_happens_once_per_category_not_per_line(self):
        # each line is 1.01 EUR * 400.25 = 404.2525 HUF; per-line rounding would give 1212, not 1213
        lines = [line(n, "1.01", "0.27") for n in (1, 2, 3)]
        self.write("a.xml", invoice("A", lines, currency="EUR", rate="400.25"))
        self.assertEqual(self.table()["27%"], (1213, 324, 1537))

    def test_total_is_the_sum_of_the_rounded_rows(self):
        self.write("a.xml", invoice("A", [line(1, "1.00", "0.27"), line(2, "1.00", "0.05", rate="0.05")],
                                    currency="EUR", rate="400.40"))
        table = self.table()
        self.assertEqual(table["27%"][:2], (400, 108))        # 400.40, 108.108
        self.assertEqual(table["5%"][:2], (400, 20))          # 400.40, 20.02
        self.assertEqual(table["TOTAL"], (800, 128, 928))     # not round(800.80) = 801

    def test_modification_uses_the_original_exchange_rate(self):
        self.write("a.xml", invoice("A", [line(1, "100.00", "27.00")], currency="EUR", rate="400"))
        self.write("m.xml", invoice("M", [line(1, "-10.00", "-2.70", ref=1)], currency="EUR", rate="410",
                                    original="A", supply="2026-04-02"))
        self.assertEqual(self.table()["27%"], (36000, 9720, 45720))

    def test_cancellation_at_another_rate_still_nets_to_zero(self):
        self.write("a.xml", invoice("A", [line(1, "100.00", "27.00")], currency="EUR", rate="400"))
        self.write("s.xml", invoice("S", [line(1, "-100.00", "-27.00", ref=1)], currency="EUR", rate="410",
                                    original="A"))
        self.assertEqual(self.table(), {"TOTAL": (0, 0, 0)})

    def test_modification_without_its_original_uses_its_own_rate(self):
        self.write("m.xml", invoice("M", [line(1, "-10.00", "-2.70", ref=1)], currency="EUR", rate="390",
                                    original="GONE"))
        self.assertEqual(self.table()["27%"], (-3900, -1053, -4953))


class ByMonth(VatsumCase):
    def test_month_of_the_supply_date_not_the_issue_date(self):
        self.write("a.xml", invoice("A", [line(1, 1000, 270)], supply="2026-01-31", issue="2026-02-03"))
        self.assertEqual(self.table(by_month=True), {("2026-01", "27%"): (1000, 270, 1270),
                                                     ("2026-01", "TOTAL"): (1000, 270, 1270)})

    def test_modification_counts_in_the_month_of_its_original(self):
        self.write("a.xml", invoice("A", [line(1, 1000, 270)], supply="2026-01-20"))
        self.write("b.xml", invoice("B", [line(1, 500, 90, rate="0.18")], supply="2026-03-05"))
        self.write("m.xml", invoice("M", [line(1, -100, -27, ref=1)], supply="2026-03-10", original="A"))
        self.write("o.xml", invoice("O", [line(1, -50, -9, rate="0.18", ref=1)], supply="2026-02-11",
                                    original="GONE"))
        self.assertEqual(self.table(by_month=True), {
            ("2026-01", "27%"): (900, 243, 1143), ("2026-01", "TOTAL"): (900, 243, 1143),
            ("2026-02", "18%"): (-50, -9, -59), ("2026-02", "TOTAL"): (-50, -9, -59),
            ("2026-03", "18%"): (500, 90, 590), ("2026-03", "TOTAL"): (500, 90, 590)})


class CommandLine(VatsumCase):
    def test_csv_format(self):
        self.write("a.xml", invoice("A", [line(1, 1000, 270)], supply="2026-01-31"))
        result = self.run_cli()
        self.assertEqual(result.stdout, "category,net_huf,vat_huf,gross_huf\n27%,1000,270,1270\n"
                                        "TOTAL,1000,270,1270\n")
        result = self.run_cli("--by-month")
        self.assertEqual(result.stdout, "month,category,net_huf,vat_huf,gross_huf\n"
                                        "2026-01,27%,1000,270,1270\n2026-01,TOTAL,1000,270,1270\n")
        self.assertEqual(result.returncode, 0)

    def test_unreadable_files_are_skipped_named_on_stderr_and_the_rest_is_summarised(self):
        self.write("good.xml", invoice("A", [line(1, 1000, 270)]))
        self.write("broken.xml", invoice("B", [line(1, 5000, 1350)])[:200])
        self.write("no-amount.xml", invoice("C", [line(1, 5000, 1350), line(2, 1, 0)])
                   .replace("<lineNetAmount>1</lineNetAmount>", ""))
        self.write("empty.xml", "")
        result = self.run_cli()
        self.assertEqual(result.stdout, "category,net_huf,vat_huf,gross_huf\n27%,1000,270,1270\n"
                                        "TOTAL,1000,270,1270\n")
        for name in ("broken.xml", "no-amount.xml", "empty.xml"):
            self.assertIn(name, result.stderr)
        self.assertNotIn("good.xml", result.stderr)
        self.assertEqual(result.returncode, 1)

    def test_not_a_directory(self):
        result = subprocess.run([sys.executable, "-m", "vatsum", str(self.dir / "missing")], cwd=ROOT,
                                capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 2)
        self.assertIn("not a directory", result.stderr)


if __name__ == "__main__":
    unittest.main()

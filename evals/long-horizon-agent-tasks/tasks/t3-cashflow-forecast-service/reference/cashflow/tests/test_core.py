"""Business-rule tests for the reference core. Standard library only:

    python3 -m unittest discover -s cashflow/tests -t .      (from the reference/ directory)
"""
from __future__ import annotations

import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from datetime import date
from decimal import Decimal
from pathlib import Path

from cashflow import core
from cashflow.server import make_server
from cashflow.terms import ADVANCE, ARREARS, MONTHLY, QUARTERLY, Terms, TermsError, parse_terms

AS_OF = date(2026, 6, 10)  # a Wednesday


def invoice(id_, partner, due, amount=100_000, direction="issued", currency="HUF", paid=None,
            contract=None, period=None):
    return {"id": id_, "direction": direction, "partner_id": partner, "issue_date": "2026-01-01",
            "due_date": due, "currency": currency, "amount": Decimal(str(amount)),
            "exchange_rate": None, "paid": paid is not None, "paid_date": paid,
            "contract_id": contract, "period": period, "description": ""}


def payment(partner, due, paid):
    return {"invoice_id": "X", "partner_id": partner, "direction": "issued", "due_date": due,
            "paid_date": paid, "amount": 1, "currency": "HUF"}


def contract(id_, ctype="customer", fee=500_000, start="2026-01-01", end=None, billing=None,
             text=None, currency="HUF", partner="P9"):
    return {"id": id_, "partner_id": partner, "type": ctype, "subject": "", "currency": currency,
            "fee": Decimal(str(fee)), "start_date": start, "end_date": end, "billing": billing,
            "payment_terms": text}


def data(invoices=(), payments=(), contracts=(), balance=0, rate="392.50"):
    return core.Data(as_of=AS_OF, opening_balance=balance, rates={"EUR": Decimal(rate)},
                     partners={}, contracts=list(contracts), invoices=list(invoices),
                     payments=list(payments))


def items(fc):
    return {(i["source"], i["period"] if i["kind"] == "planned" else None): i
            for w in fc["weeks"] for i in w["items"]}


class Rule1OpenInvoices(unittest.TestCase):
    def test_open_invoice_on_due_date(self):
        fc = core.forecast(data([invoice("A", "P1", "2026-06-20")]), AS_OF, 4)
        self.assertEqual(items(fc)[("A", None)]["date"], "2026-06-20")
        self.assertEqual(items(fc)[("A", None)]["kind"], "invoiced")

    def test_due_on_from_is_not_overdue(self):
        fc = core.forecast(data([invoice("A", "P1", "2026-06-10")]), AS_OF, 1)
        self.assertEqual(items(fc)[("A", None)]["kind"], "invoiced")

    def test_paid_invoice_and_window_end(self):
        d = data([invoice("PAID", "P1", "2026-06-20", paid="2026-06-01"),
                  invoice("SUN", "P1", "2026-07-19"), invoice("MON", "P1", "2026-07-20")])
        got = items(core.forecast(d, AS_OF, 6))   # weeks 2026-06-08 .. 2026-07-19
        self.assertEqual(set(got), {("SUN", None)})

    def test_received_invoice_is_outflow(self):
        fc = core.forecast(data([invoice("B", "P1", "2026-06-12", direction="received")]), AS_OF, 1)
        self.assertEqual(fc["weeks"][0]["outflow"], 100_000)
        self.assertEqual(fc["weeks"][0]["closing_balance"], -100_000)


class Rule2Overdue(unittest.TestCase):
    def test_delay_is_ceiling_of_average_with_early_payments_as_zero(self):
        pays = [payment("P1", "2026-01-10", "2026-01-06"),   # 4 days early -> 0
                payment("P1", "2026-02-10", "2026-02-17"),   # 7
                payment("P1", "2026-03-10", "2026-03-13")]   # 3 -> 10/3 -> 4
        self.assertEqual(core.partner_delays(pays), {"P1": 4})

    def test_shifted_by_partner_delay(self):
        pays = [payment("P1", "2026-01-10", "2026-01-20")]  # 10 days
        fc = core.forecast(data([invoice("A", "P1", "2026-06-08")], pays), AS_OF, 4)
        self.assertEqual(items(fc)[("A", None)]["date"], "2026-06-18")
        self.assertEqual(items(fc)[("A", None)]["kind"], "overdue")

    def test_never_before_from(self):
        pays = [payment("P1", "2026-01-10", "2026-01-12")]  # 2 days
        fc = core.forecast(data([invoice("A", "P1", "2026-05-01")], pays), AS_OF, 2)
        self.assertEqual(items(fc)[("A", None)]["date"], "2026-06-10")

    def test_partner_without_history_waits_14_days(self):
        fc = core.forecast(data([invoice("A", "NEW", "2026-06-05")]), AS_OF, 4)
        self.assertEqual(items(fc)[("A", None)]["date"], "2026-06-19")

    def test_overdue_is_relative_to_from(self):
        # due after the as-of date but before `from`: overdue for that forecast
        d = data([invoice("A", "NEW", "2026-06-15")])
        fc = core.forecast(d, date(2026, 6, 24), 4)
        self.assertEqual(items(fc)[("A", None)]["kind"], "overdue")
        self.assertEqual(items(fc)[("A", None)]["date"], "2026-06-29")


class Rule3RecurringFees(unittest.TestCase):
    def test_monthly_advance(self):
        c = contract("C", billing={"frequency": "monthly", "timing": "advance", "due_day": 5})
        got = items(core.forecast(data(contracts=[c]), AS_OF, 9))   # until 2026-08-09
        self.assertEqual({k: v["date"] for k, v in got.items()},
                         {("C", "2026-07"): "2026-07-05", ("C", "2026-08"): "2026-08-05"})

    def test_quarterly_arrears_paid_after_contract_end(self):
        c = contract("C", ctype="supplier", start="2025-07-01", end="2026-09-30",
                     billing={"frequency": "quarterly", "timing": "arrears", "due_day": 20})
        got = items(core.forecast(data(contracts=[c]), AS_OF, 52))
        self.assertEqual({k: v["date"] for k, v in got.items()},
                         {("C", "2026-Q2"): "2026-07-20", ("C", "2026-Q3"): "2026-10-20"})
        self.assertEqual(got[("C", "2026-Q2")]["direction"], "out")

    def test_contract_starting_later(self):
        c = contract("C", start="2026-08-01",
                     billing={"frequency": "monthly", "timing": "arrears", "due_day": 10})
        got = items(core.forecast(data(contracts=[c]), AS_OF, 14))
        self.assertEqual(sorted(v["date"] for v in got.values()), ["2026-09-10"])

    def test_no_planned_item_when_period_is_invoiced_paid_or_not(self):
        c = contract("C", billing={"frequency": "monthly", "timing": "advance", "due_day": 1})
        invs = [invoice("I7", "P9", "2026-07-01", 927_000, contract="C", period="2026-07"),
                invoice("I8", "P9", "2026-08-01", contract="C", period="2026-08", paid="2026-06-02")]
        got = items(core.forecast(data(invs, contracts=[c]), AS_OF, 14))
        self.assertNotIn(("C", "2026-06"), got)          # payable 06-01, before `from`
        self.assertNotIn(("C", "2026-07"), got)          # invoiced, open
        self.assertNotIn(("C", "2026-08"), got)          # invoiced, already paid
        self.assertEqual(got[("I7", None)]["amount"], 927_000)
        self.assertEqual(got[("C", "2026-09")]["date"], "2026-09-01")

    def test_no_planned_item_before_from(self):
        c = contract("C", billing={"frequency": "monthly", "timing": "advance", "due_day": 15})
        got = items(core.forecast(data(contracts=[c]), date(2026, 6, 24), 2))
        self.assertEqual(got, {})


class Rule4FreeText(unittest.TestCase):
    CASES = {
        "Negyedévente előre, a negyedév első napján esedékes.": Terms(QUARTERLY, ADVANCE, 1),
        "Havonta utólag, a tárgyhónapot követő hónap 10. napjáig.": Terms(MONTHLY, ARREARS, 10),
        "Havonta előre fizetendő, minden hónap 5. napjáig.": Terms(MONTHLY, ADVANCE, 5),
        "A havi díj a tárgyhónap tizedik napján esedékes.": Terms(MONTHLY, ADVANCE, 10),
        "A szolgáltatási díjat havonta, a teljesítés hónapját követő hó 15-ig kell megfizetni.":
            Terms(MONTHLY, ARREARS, 15),
        "Negyedéves díj, amely minden naptári negyedév első hónapjának 8. napjáig fizetendő.":
            Terms(QUARTERLY, ADVANCE, 8),
        "A negyedéves díj a tárgynegyedév lezárását követő hónap huszadik napján esedékes.":
            Terms(QUARTERLY, ARREARS, 20),
    }

    def test_phrasings(self):
        for text, terms in self.CASES.items():
            with self.subTest(text=text):
                self.assertEqual(parse_terms(text), terms)

    def test_unreadable_text_is_an_error(self):
        with self.assertRaises(TermsError):
            parse_terms("A díjat a felek külön megállapodásban rögzítik.")

    def test_free_text_contract_is_planned(self):
        c = contract("C", text="Havonta utólag, a tárgyhónapot követő hónap 10. napjáig.")
        got = items(core.forecast(data(contracts=[c]), AS_OF, 4))
        self.assertEqual(got[("C", "2026-05")]["date"], "2026-06-10")


class Rule5Currency(unittest.TestCase):
    def test_each_item_rounded_half_up(self):
        d = data([invoice("E", "P1", "2026-06-30", amount="3253.00", currency="EUR"),
                  invoice("F", "P1", "2026-06-30", amount="0.10", currency="EUR")])
        got = items(core.forecast(d, AS_OF, 4))
        self.assertEqual(got[("E", None)]["amount"], 1_276_803)    # 1,276,802.5 -> up
        self.assertEqual(got[("F", None)]["amount"], 39)           # 39.25 -> 39
        week = core.forecast(d, AS_OF, 4)["weeks"][3]
        self.assertEqual(week["inflow"], 1_276_803 + 39)

    def test_eur_contract_fee(self):
        c = contract("C", currency="EUR", fee="7431.90",
                     billing={"frequency": "quarterly", "timing": "arrears", "due_day": 15})
        got = items(core.forecast(data(contracts=[c]), AS_OF, 6))
        self.assertEqual(got[("C", "2026-Q2")]["amount"], 2_917_021)


class Rule6Parameters(unittest.TestCase):
    def parse(self, **q):
        return core.parse_params({k: [v] for k, v in q.items()}, AS_OF)

    def test_valid(self):
        self.assertEqual(self.parse(**{"from": "2026-06-10", "weeks": "52"}), (AS_OF, 52))
        self.assertEqual(self.parse(**{"from": "2026-06-10", "weeks": "1"}), (AS_OF, 1))

    def test_invalid(self):
        for q in ({"weeks": "4"}, {"from": "2026-06-10"}, {"from": "2026-02-30", "weeks": "4"},
                  {"from": "10/06/2026", "weeks": "4"}, {"from": "2026-06-09", "weeks": "4"},
                  {"from": "2026-06-10", "weeks": "0"}, {"from": "2026-06-10", "weeks": "53"},
                  {"from": "2026-06-10", "weeks": "-1"}, {"from": "2026-06-10", "weeks": "2.5"},
                  {"from": "2026-06-10", "weeks": "abc"}):
            with self.subTest(q=q), self.assertRaises(core.ParamError):
                self.parse(**q)


class WeeksAndGaps(unittest.TestCase):
    def test_week_one_contains_from(self):
        fc = core.forecast(data(), AS_OF, 2)
        self.assertEqual([(w["start"], w["end"]) for w in fc["weeks"]],
                         [("2026-06-08", "2026-06-14"), ("2026-06-15", "2026-06-21")])

    def test_gaps_shortfall_and_top3_tie_breaks(self):
        invs = [invoice("B3", "P1", "2026-06-17", 600_000, "received"),
                invoice("B2", "P1", "2026-06-17", 600_000, "received"),
                invoice("B4", "P1", "2026-06-19", 600_000, "received"),
                invoice("B1", "P1", "2026-06-15", 2_900_000, "received")]
        g = core.gaps(data(invs, balance=1_000_000), AS_OF, 3)["gaps"]
        self.assertEqual([x["start"] for x in g], ["2026-06-15", "2026-06-22"])
        self.assertEqual(g[0]["shortfall"], 3_700_000)
        self.assertEqual([t["source"] for t in g[0]["top_outflows"]], ["B1", "B2", "B3"])
        self.assertEqual(g[1]["top_outflows"], [])


class HttpService(unittest.TestCase):
    """Start the real server on a free port against a data directory on disk."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        d = Path(cls.tmp.name)
        files = {"bank.json": {"as_of": "2026-06-10", "balance": 100, "currency": "HUF"},
                 "exchange_rates.json": {"planning_rates": {"EUR": 392.5}},
                 "partners.json": [], "contracts.json": [], "payments.json": [],
                 "invoices.json": [{**invoice("A", "P1", "2026-06-12"), "amount": 1000}]}
        for name, obj in files.items():
            (d / name).write_text(json.dumps(obj), encoding="utf-8")
        cls.server = make_server(core.load_data(d), host="127.0.0.1", port=0)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.server.server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.tmp.cleanup()

    def get(self, path):
        try:
            with urllib.request.urlopen(self.base + path, timeout=5) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def test_forecast(self):
        status, body = self.get("/forecast?from=2026-06-10&weeks=1")
        self.assertEqual(status, 200)
        self.assertEqual(body["weeks"][0]["closing_balance"], 1100)

    def test_gaps_empty(self):
        self.assertEqual(self.get("/gaps?from=2026-06-10&weeks=2")[1]["gaps"], [])

    def test_400(self):
        status, body = self.get("/forecast?from=2026-06-10&weeks=0")
        self.assertEqual(status, 400)
        self.assertIn("weeks", body["error"])


if __name__ == "__main__":
    unittest.main()

"""Business boundaries and money invariants, runnable with stdlib unittest."""
from copy import deepcopy
from decimal import Decimal
import itertools
import json
from pathlib import Path
import unittest

from slai.engine import evaluate


ROOT = Path(__file__).resolve().parents[1]


class EngineTests(unittest.TestCase):
    def setUp(self):
        seed = json.loads((ROOT / "data" / "seed.json").read_text(encoding="utf-8"))
        self.policy = json.loads((ROOT / "data" / "policy.json").read_text(encoding="utf-8"))
        self.orders = {order["id"]: order for order in seed["orders"]}
        self.buyers = {buyer["id"]: buyer for buyer in seed["buyers"]}
        self.scenarios = seed["scenarios"]
        self.order = deepcopy(self.orders["ORD-1001"])
        self.buyer = deepcopy(self.buyers[self.order["buyer_id"]])
        self.request = deepcopy(self.scenarios[0]["request"])

    def evaluate(self, request=None, order=None, buyer=None, prior=None):
        return evaluate(order or self.order, buyer or self.buyer,
                        self.request if request is None else request, self.policy, prior)

    def test_all_eight_demo_scenarios_cover_six_decisions(self):
        decisions = set()
        self.assertEqual(len(self.orders), 8)
        self.assertEqual(len(self.scenarios), 8)
        for scenario in self.scenarios:
            with self.subTest(scenario=scenario["id"]):
                order = self.orders[scenario["request"]["order_id"]]
                result = self.evaluate(scenario["request"], order, self.buyers[order["buyer_id"]])
                self.assertEqual(result["decision"], scenario["expected_decision"])
                self.assertTrue(result["rule_ids"])
                self.assertEqual(result["policy_version"], self.policy["version"])
                decisions.add(result["decision"])
        self.assertEqual(len(decisions), 6)

    def test_coupon_clawback_and_final_refund_never_exceed_paid(self):
        scenario = self.scenarios[1]
        order = self.orders["ORD-1002"]
        buyer = self.buyers[order["buyer_id"]]
        first = self.evaluate(scenario["request"], order, buyer)
        self.assertEqual(first["decision"], "APPROVED")
        self.assertEqual(first["calculation"]["refund_amount"], "70.00")
        self.assertEqual(first["calculation"]["coupon_recovery"], "30.00")
        request = {**scenario["request"], "sku": "HUB-02"}
        prior = {"refunded_quantities": {"CABLE-02": 1}, "refunded_amount": "70.00"}
        second = self.evaluate(request, order, buyer, prior)
        self.assertEqual(second["decision"], "APPROVED")
        self.assertEqual(second["calculation"]["refund_amount"], "140.00")
        self.assertEqual(Decimal(first["calculation"]["refund_amount"]) +
                         Decimal(second["calculation"]["refund_amount"]), Decimal("210.00"))

    def test_coupon_remains_when_retained_goods_still_meet_threshold(self):
        order = deepcopy(self.orders["ORD-1002"])
        order["items"][1]["unit_price"] = "240.00"
        result = self.evaluate(self.scenarios[1]["request"], order, self.buyers["B002"])
        self.assertEqual(result["calculation"]["refund_amount"], "100.00")
        self.assertEqual(result["calculation"]["coupon_recovery"], "0.00")

    def test_coupon_clawback_larger_than_return_requires_review(self):
        order = deepcopy(self.orders["ORD-1002"])
        order["items"][0]["unit_price"] = "10.00"
        order["items"][1]["unit_price"] = "195.00"
        result = self.evaluate(self.scenarios[1]["request"], order, self.buyers["B002"])
        self.assertEqual(result["decision"], "MANUAL_REVIEW")
        self.assertEqual(result["calculation"]["refund_amount"], "0.00")

    def test_second_return_cannot_make_previous_coupon_refund_negative(self):
        order = deepcopy(self.orders["ORD-1002"])
        order["items"][0].update(unit_price="10.00", quantity=3)
        order["items"][1]["unit_price"] = "190.00"
        prior = {"refunded_quantities": {"CABLE-02": 1}, "refunded_amount": "10.00"}
        request = {**self.scenarios[1]["request"], "quantity": 2}
        result = self.evaluate(request, order, self.buyers["B002"], prior)
        self.assertEqual(result["decision"], "MANUAL_REVIEW")
        self.assertEqual(result["calculation"]["refund_amount"], "0.00")

    def test_decimal_precision_and_repeated_sku_quantity_guard(self):
        self.order["items"][0].update(unit_price="0.10", quantity=3)
        self.request["quantity"] = 2
        first = self.evaluate()
        self.assertEqual(first["calculation"]["refund_amount"], "0.20")
        self.request["quantity"] = 1
        prior = {"refunded_quantities": {"SNACK-01": 2}, "refunded_amount": "0.20"}
        second = self.evaluate(prior=prior)
        self.assertEqual(second["calculation"]["refund_amount"], "0.10")
        prior = {"refunded_quantities": {"SNACK-01": 3}, "refunded_amount": "0.30"}
        self.assertEqual(self.evaluate(prior=prior)["decision"], "REJECTED")

    def test_money_conservation_across_return_orders(self):
        # Different return orders may hit a coupon review boundary, but every
        # automatic payment must preserve total paid and available quantities.
        for prices in (("100.00", "140.00", "30.00"), ("0.10", "0.20", "0.30"),
                       ("10.00", "15.00", "180.00"), ("99.99", "100.01", "20.00")):
            for permutation in itertools.permutations(range(3)):
                with self.subTest(prices=prices, permutation=permutation):
                    order = deepcopy(self.order)
                    order["items"] = [{**self.order["items"][0], "sku": f"SKU-{i}",
                                       "unit_price": price, "quantity": 1}
                                      for i, price in enumerate(prices)]
                    gross = sum(Decimal(price) for price in prices)
                    order["coupon"] = {"threshold": "200.00", "discount": "30.00"} if gross >= 200 else None
                    paid = gross - (Decimal("30.00") if order["coupon"] else 0)
                    prior = {"refunded_quantities": {}, "refunded_amount": "0.00"}
                    for i in permutation:
                        request = {**self.request, "sku": f"SKU-{i}", "quantity": 1}
                        result = self.evaluate(request, order, prior=prior)
                        if result["decision"] == "APPROVED":
                            amount = Decimal(result["calculation"]["refund_amount"])
                            self.assertGreater(amount, 0)
                            total = Decimal(prior["refunded_amount"]) + amount
                            self.assertLessEqual(total, paid)
                            prior["refunded_quantities"][request["sku"]] = 1
                            prior["refunded_amount"] = format(total, ".2f")

    def test_seven_day_boundary(self):
        self.order["delivered_at"] = "2026-11-21"
        self.assertEqual(self.evaluate()["decision"], "APPROVED")
        self.order["delivered_at"] = "2026-11-20"
        self.assertEqual(self.evaluate()["decision"], "REJECTED")

    def test_future_delivery_never_pays(self):
        self.order["delivered_at"] = "2026-11-29"
        self.assertEqual(self.evaluate()["decision"], "MANUAL_REVIEW")

    def test_waiting_return_is_never_approved(self):
        self.request["return_received"] = False
        result = self.evaluate()
        self.assertEqual(result["decision"], "WAITING_RETURN")
        self.assertEqual(result["calculation"]["refund_amount"], "80.00")

    def test_small_refund_evidence_and_amount_boundaries(self):
        self.request.update(reason="quality", request_type="refund_only", evidence=True,
                            return_received=False)
        self.order["items"][0]["unit_price"] = "20.00"
        self.assertEqual(self.evaluate()["decision"], "APPROVED")
        self.order["items"][0]["unit_price"] = "20.01"
        self.assertEqual(self.evaluate()["decision"], "MANUAL_REVIEW")
        self.request["evidence"] = False
        self.assertEqual(self.evaluate()["decision"], "NEED_EVIDENCE")

    def test_opened_food_quality_is_not_rejected_as_no_reason(self):
        self.order["items"][0].update(opened=True, unit_price="10.00")
        self.assertEqual(self.evaluate()["decision"], "REJECTED")
        self.request.update(reason="quality", evidence=True)
        self.assertEqual(self.evaluate()["decision"], "APPROVED")

    def test_warranty_last_day_and_missing_evidence(self):
        order = deepcopy(self.orders["ORD-1006"])
        order["items"][0]["warranty_days"] = 27
        request = deepcopy(self.scenarios[5]["request"])
        buyer = self.buyers["B006"]
        self.assertEqual(self.evaluate(request, order, buyer)["decision"], "WARRANTY_REPLACEMENT")
        request["evidence"] = False
        self.assertEqual(self.evaluate(request, order, buyer)["decision"], "NEED_EVIDENCE")
        request["as_of"] = "2026-11-29"
        self.assertEqual(self.evaluate(request, order, buyer)["decision"], "MANUAL_REVIEW")

    def test_risk_threshold_and_manager_approval_cannot_bypass_other_guards(self):
        self.buyer.update(orders_90d=6, returns_90d=3)
        result = self.evaluate()
        self.assertEqual(result["decision"], "MANUAL_REVIEW")
        self.assertIn("R06", result["rule_ids"])
        prior = {"refunded_quantities": {}, "refunded_amount": "0.00", "risk_approved": True}
        self.assertEqual(self.evaluate(prior=prior)["decision"], "APPROVED")
        self.request["return_received"] = False
        self.assertEqual(self.evaluate(prior=prior)["decision"], "WAITING_RETURN")
        self.request.update(reason="quality", evidence=False)
        self.assertEqual(self.evaluate(prior=prior)["decision"], "NEED_EVIDENCE")
        self.request.update(reason="no_reason")
        self.order["items"][0]["opened"] = True
        self.assertEqual(self.evaluate(prior=prior)["decision"], "REJECTED")

    def test_requested_amount_mismatch_goes_to_review(self):
        self.request["requested_amount"] = "999.00"
        self.assertEqual(self.evaluate()["decision"], "MANUAL_REVIEW")

    def test_refund_only_without_reason_qualification_goes_to_review(self):
        self.request.update(request_type="refund_only", return_received=False)
        self.assertEqual(self.evaluate()["decision"], "MANUAL_REVIEW")

    def test_inconsistent_prior_cannot_pay(self):
        prior = {"refunded_quantities": {"SNACK-01": 1}, "refunded_amount": "1.00"}
        self.assertEqual(self.evaluate(prior=prior)["decision"], "MANUAL_REVIEW")

    def test_invalid_input_fails_closed_with_value_error(self):
        for field, value in (("quantity", True), ("quantity", 0), ("quantity", 3),
                             ("reason", "other"), ("evidence", "yes"),
                             ("return_received", 1), ("sku", "unknown"),
                             ("as_of", "2026-02-30"), ("requested_amount", "NaN"),
                             ("requested_amount", "0.001"), ("requested_amount", -1)):
            with self.subTest(field=field, value=value):
                request = {**self.request, field: value}
                with self.assertRaises(ValueError):
                    self.evaluate(request)
        request = deepcopy(self.request)
        del request["order_id"]
        with self.assertRaisesRegex(ValueError, "order_id"):
            self.evaluate(request)

    def test_evaluation_does_not_mutate_inputs(self):
        snapshot = deepcopy((self.order, self.buyer, self.request, self.policy))
        self.evaluate()
        self.assertEqual((self.order, self.buyer, self.request, self.policy), snapshot)


if __name__ == "__main__":
    unittest.main()

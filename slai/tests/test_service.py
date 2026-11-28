"""Integration checks for durable, idempotent simulated payouts."""
import copy
import json
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from pathlib import Path

from slai.config import ROOT
from slai.llm import ModelError
from slai.service import Service


class ServiceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="slai-service-")
        self.addCleanup(self.temp.cleanup)
        self.db = Path(self.temp.name) / "state.sqlite3"
        self.service = Service(self.db, offline=True)
        self.seed = json.loads((ROOT / "data" / "seed.json").read_text(encoding="utf-8-sig"))

    def request(self, scenario):
        return copy.deepcopy(next(s["request"] for s in self.seed["scenarios"] if s["id"] == scenario))

    def state(self, order_id):
        return self.service.bootstrap()["states"][order_id]

    def test_all_sample_decisions_and_nonpayment_branches(self):
        expected = {
            "normal": "APPROVED", "coupon": "APPROVED", "risk": "MANUAL_REVIEW",
            "evidence": "NEED_EVIDENCE", "opened": "REJECTED",
            "warranty": "WARRANTY_REPLACEMENT", "return": "WAITING_RETURN", "small": "APPROVED",
        }
        for scenario, decision in expected.items():
            with self.subTest(scenario=scenario):
                result = self.service.process(self.request(scenario))
                self.assertEqual(result["decision"], decision)
                self.assertTrue(result["rule_ids"])
                self.assertEqual(result["trace"][-1]["tool"], "write_order_state")
                self.assertEqual(result["after"]["revision"], result["before"]["revision"] + 1)
                if decision != "APPROVED":
                    self.assertEqual(result["after"]["refunded_amount"], "0.00")
                    self.assertEqual(result["after"]["refunded_quantities"], {})

    def test_same_id_is_idempotent_and_survives_reopen(self):
        request = self.request("small")
        first = self.service.process(request, "stable-id")
        same = Service(self.db, offline=True).process(request, "stable-id")
        self.assertEqual(same, first)
        self.assertEqual(len(self.service.history()), 1)
        self.assertEqual(self.state(request["order_id"])["refunded_amount"], "12.50")

    def test_same_id_with_different_payload_is_rejected_atomically(self):
        request = self.request("normal")
        self.service.process(request, "stable-id")
        before = self.state(request["order_id"])
        request["message"] = "changed payload"
        with self.assertRaises(ValueError):
            self.service.process(request, "stable-id")
        self.assertEqual(self.state(request["order_id"]), before)
        self.assertEqual(len(self.service.history()), 1)

    def test_new_ids_cannot_repeat_a_fully_refunded_item(self):
        request = self.request("small")
        self.service.process(request, "first")
        second = self.service.process(request, "second")
        self.assertEqual(second["decision"], "REJECTED")
        self.assertEqual(second["after"]["refunded_amount"], "12.50")
        self.assertEqual(second["after"]["refunded_quantities"][request["sku"]], 1)

    def test_coupon_sequential_partial_returns_do_not_overpay(self):
        first_request = self.request("coupon")
        first = self.service.process(first_request)
        self.assertEqual(first["calculation"]["refund_amount"], "70.00")
        remaining_request = dict(first_request, sku="HUB-02")
        second = self.service.process(remaining_request)
        self.assertEqual(second["calculation"]["refund_amount"], "140.00")
        self.assertEqual(second["after"]["refunded_amount"], "210.00")

        reverse = Service(Path(self.temp.name) / "reverse.sqlite3", offline=True)
        a = reverse.process(remaining_request)
        b = reverse.process(first_request)
        self.assertEqual(a["calculation"]["refund_amount"], "110.00")
        self.assertEqual(b["after"]["refunded_amount"], second["after"]["refunded_amount"])
        self.assertEqual(b["after"]["refunded_quantities"], second["after"]["refunded_quantities"])

    def test_return_receipt_and_evidence_can_resume_a_case(self):
        for scenario, field, expected_amount in (("return", "return_received", "69.00"),
                                                  ("evidence", "evidence", "15.00")):
            with self.subTest(scenario=scenario):
                request = self.request(scenario)
                waiting = self.service.process(request)
                self.assertNotEqual(waiting["decision"], "APPROVED")
                request[field] = True
                completed = self.service.process(request)
                self.assertEqual(completed["decision"], "APPROVED")
                self.assertEqual(completed["after"]["refunded_amount"], expected_amount)

    def test_manager_approval_is_appended_and_cannot_repeat(self):
        pending = self.service.process(self.request("risk"))
        approved = self.service.review(pending["case_id"], "approve", "退件完整，历史订单已核验")
        self.assertEqual(approved["decision"], "APPROVED")
        self.assertEqual(approved["after"]["refunded_amount"], "89.00")
        history = self.service.history()
        self.assertEqual(len(history), 2)
        original = next(c for c in history if c["case_id"] == pending["case_id"])
        self.assertEqual(original["decision"], "MANUAL_REVIEW")
        self.assertEqual(original["after"]["refunded_amount"], "0.00")
        self.assertEqual(original["review"]["case_id"], approved["case_id"])
        with self.assertRaises(ValueError):
            self.service.review(pending["case_id"], "approve", "重复点击")
        self.assertEqual(self.state(pending["request"]["order_id"])["refunded_amount"], "89.00")

    def test_stale_manager_case_cannot_refund_again(self):
        request = self.request("risk")
        pending_one = self.service.process(request, "pending-one")
        pending_two = self.service.process(request, "pending-two")
        self.service.review(pending_one["case_id"], "approve", "核验完成")
        stale_review = self.service.review(pending_two["case_id"], "approve", "并行工单复核")
        self.assertEqual(stale_review["decision"], "REJECTED")
        self.assertEqual(stale_review["after"]["refunded_amount"], "89.00")
        self.assertEqual(stale_review["after"]["refunded_quantities"][request["sku"]], 1)

    def test_manager_rejection_and_invalid_approval_have_no_payout(self):
        pending = self.service.process(self.request("risk"))
        with self.assertRaises(ValueError):
            self.service.review(pending["case_id"], "approve", " ")
        rejected = self.service.review(pending["case_id"], "reject", "待进一步申诉")
        self.assertEqual(rejected["decision"], "REJECTED")
        self.assertEqual(rejected["after"]["refunded_amount"], "0.00")
        completed = self.service.process(self.request("normal"))
        with self.assertRaises(ValueError):
            self.service.review(completed["case_id"], "approve", "不能审核已结算工单")

    def test_manager_cannot_bypass_future_delivery_conflict(self):
        request = dict(self.request("normal"), as_of="2026-11-01")
        pending = self.service.process(request)
        reviewed = self.service.review(pending["case_id"], "approve", "人工检查")
        self.assertNotEqual(reviewed["decision"], "APPROVED")
        self.assertEqual(reviewed["after"]["refunded_amount"], "0.00")

    def test_invalid_request_does_not_leave_history_or_state(self):
        request = dict(self.request("small"), quantity=True)
        before = self.service.bootstrap()["states"]
        with self.assertRaises(ValueError):
            self.service.process(request)
        self.assertEqual(self.service.history(), [])
        self.assertEqual(self.service.bootstrap()["states"], before)

    def test_invalid_dataset_import_preserves_active_data_and_audit(self):
        self.service.process(self.request("normal"))
        before_data, before_history = self.service.bootstrap(), self.service.history()
        invalid_datasets = []
        bad = copy.deepcopy(self.seed)
        bad["orders"][0]["buyer_id"] = "DOES-NOT-EXIST"
        invalid_datasets.append(bad)
        bad = copy.deepcopy(self.seed)
        bad["orders"][0]["items"][0]["quantity"] = True
        invalid_datasets.append(bad)
        bad = copy.deepcopy(self.seed)
        bad["scenarios"][0]["request"]["sku"] = "DOES-NOT-EXIST"
        invalid_datasets.append(bad)
        bad = copy.deepcopy(self.seed)
        bad["buyers"][0]["refund_only_90d"] = 999
        invalid_datasets.append(bad)
        for index, dataset in enumerate(invalid_datasets):
            with self.subTest(index=index):
                path = Path(self.temp.name) / "invalid.json"
                path.write_text(json.dumps(dataset), encoding="utf-8")
                with self.assertRaises(ValueError):
                    self.service.import_dataset(path)
                self.assertEqual(self.service.bootstrap(), before_data)
                self.assertEqual(self.service.history(), before_history)

    def test_simultaneous_connections_share_one_idempotent_payout(self):
        workers = 6
        services = [Service(self.db, offline=True) for _ in range(workers)]
        barrier = threading.Barrier(workers)
        request = self.request("small")

        def submit(service):
            barrier.wait(timeout=10)
            return service.process(request, "same-concurrent-id")

        with ThreadPoolExecutor(max_workers=workers) as pool:
            results = list(pool.map(submit, services))
        self.assertEqual(len({r["case_id"] for r in results}), 1)
        self.assertEqual(len(self.service.history()), 1)
        self.assertEqual(self.state(request["order_id"])["refunded_amount"], "12.50")

    def test_model_failure_falls_back_without_losing_guarded_workflow(self):
        class FailingModel:
            def run(self, request, invoke):
                raise ModelError("测试服务不可用")

        self.service.client = FailingModel()
        result = self.service.process(self.request("coupon"))
        self.assertEqual(result["mode"], "offline_fallback")
        self.assertEqual(result["decision"], "APPROVED")
        self.assertEqual(result["after"]["refunded_amount"], "70.00")
        self.assertIn("测试服务不可用", result["model_note"])

    def test_model_cannot_replace_calculated_decision_or_amount(self):
        class WrongModel:
            def run(self, request, invoke):
                return {"decision": "APPROVED", "explanation": "直接退款", "refund_amount": "99999.00"}

        self.service.client = WrongModel()
        result = self.service.process(self.request("risk"))
        self.assertEqual(result["decision"], "MANUAL_REVIEW")
        self.assertEqual(result["mode"], "offline_fallback")
        self.assertEqual(result["after"]["refunded_amount"], "0.00")

        class SameDecisionWrongMoney:
            def run(self, request, invoke):
                return {"decision": "APPROVED", "explanation": "工具已核验", "refund_amount": "99999.00"}

        self.service.client = SameDecisionWrongMoney()
        safe = self.service.process(self.request("small"))
        self.assertEqual(Decimal(safe["after"]["refunded_amount"]), Decimal("12.50"))
        self.assertEqual(safe["calculation"]["refund_amount"], "12.50")


if __name__ == "__main__":
    unittest.main()

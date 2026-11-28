"""Cross-connection and failure-path invariants for the SQLite payout ledger."""
import copy
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest

from slai.service import Service


class LedgerInvariantTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="slai-invariants-")
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "ledger.sqlite3"
        self.service = Service(self.path, offline=True)
        self.request = copy.deepcopy(next(
            item["request"] for item in self.service.bootstrap()["scenarios"]
            if item["id"] == "small"))

    def test_audit_write_failure_rolls_back_already_written_payment_state(self):
        # The payout state is written before the case INSERT. A database-level
        # failure at that INSERT must undo both parts, including the revision.
        with self.service.store.transaction() as connection:
            connection.execute("""
                CREATE TRIGGER simulate_audit_failure BEFORE INSERT ON cases
                BEGIN SELECT RAISE(ABORT, 'simulated audit storage failure'); END
            """)
        original_states = self.service.bootstrap()["states"]
        with self.assertRaises(sqlite3.IntegrityError):
            self.service.process(self.request, "atomic-payment")
        reopened = Service(self.path, offline=True)
        self.assertEqual(reopened.bootstrap()["states"], original_states)
        self.assertEqual(reopened.history(), [])

    def test_distinct_concurrent_claim_ids_cannot_spend_same_remaining_unit(self):
        workers = 6
        services = [Service(self.path, offline=True) for _ in range(workers)]
        barrier = threading.Barrier(workers)

        def submit(index):
            barrier.wait(timeout=10)
            return services[index].process(self.request, f"independent-claim-{index}")

        with ThreadPoolExecutor(max_workers=workers) as executor:
            results = list(executor.map(submit, range(workers)))
        self.assertEqual(sum(item["decision"] == "APPROVED" for item in results), 1)
        self.assertEqual(sum(item["decision"] == "REJECTED" for item in results), workers - 1)
        history = self.service.history()
        self.assertEqual(len(history), workers)
        state = self.service.bootstrap()["states"][self.request["order_id"]]
        self.assertEqual(state["refunded_amount"], "12.50")
        self.assertEqual(state["refunded_quantities"], {self.request["sku"]: 1})
        # Each audit event connects exactly to its predecessor despite calls
        # originating from independent service locks and SQLite connections.
        chronological = sorted(history, key=lambda item: item["after"]["revision"])
        for preceding, following in zip(chronological, chronological[1:]):
            self.assertEqual(preceding["after"], following["before"])
        self.assertEqual(chronological[-1]["after"], state)


if __name__ == "__main__":
    unittest.main()

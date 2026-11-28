"""Application use cases shared by the desktop and command line interfaces."""
import copy
import hashlib
import json
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

from .config import ROOT, model_config
from .engine import evaluate
from .llm import ModelClient, ModelError
from .store import Store, dumps, validate_dataset


class Service:
    def __init__(self, db_path=None, offline=False):
        self.store = Store(db_path or ROOT / "runtime" / "slai.sqlite3", ROOT / "data" / "seed.json")
        self.policy = json.loads((ROOT / "data" / "policy.json").read_text(encoding="utf-8-sig"))
        cfg = model_config()
        self.client = ModelClient(**cfg) if not offline and cfg["api_key"] and cfg["model"] else None
        self.mode = "llm" if self.client else "offline"

    def bootstrap(self):
        with self.store.transaction() as con:
            data = self.store.dataset(con)
            data["states"] = {o["id"]: self.store.state(con, o["id"]) for o in data["orders"]}
        data.update(policy=copy.deepcopy(self.policy), mode=self.mode)
        return data

    def history(self):
        with self.store.transaction() as con:
            return self.store.history(con)

    @staticmethod
    def _lookup(data, request):
        order = next((o for o in data["orders"] if o["id"] == request.get("order_id")), None)
        if order is None:
            raise ValueError("订单不存在，请检查 order_id")
        buyer = next(b for b in data["buyers"] if b["id"] == order["buyer_id"])
        return order, buyer

    @staticmethod
    def _fingerprint(request):
        return hashlib.sha256(dumps(request).encode("utf-8")).hexdigest()

    def process(self, request, request_id=None):
        if not isinstance(request, dict):
            raise ValueError("申请必须是 JSON 对象")
        request = copy.deepcopy(request)
        request_id = request_id or str(uuid.uuid4())
        if not isinstance(request_id, str) or not 1 <= len(request_id) <= 200:
            raise ValueError("request_id 须为 1-200 字符")
        fingerprint = self._fingerprint(request)
        with self.store.transaction() as con:
            existing = con.execute("SELECT fingerprint,payload FROM cases WHERE request_id=?", (request_id,)).fetchone()
            if existing:
                if existing[0] != fingerprint:
                    raise ValueError("相同 request_id 不能用于不同的申请")
                return json.loads(existing[1])
            data = self.store.dataset(con)
            order, buyer = self._lookup(data, request)
            before = self.store.state(con, order["id"])
            trace = []

            def invoke(name, arguments, source="workflow"):
                values = {"get_order": order, "get_buyer": buyer, "get_policy": self.policy,
                          "get_refund_state": before}
                if name == "calculate_refund":
                    value = evaluate(order, buyer, request, self.policy, before)
                else:
                    value = values[name]
                trace.append({"tool": name, "arguments": arguments, "result": copy.deepcopy(value), "source": source})
                return copy.deepcopy(value)

            # This required read/calculate chain always runs, independent of the model.
            for name in ("get_order", "get_buyer", "get_policy", "get_refund_state"):
                invoke(name, {})
            verdict = invoke("calculate_refund", {})
            result = copy.deepcopy(verdict)
            result.update(mode="offline", model_note="离线演示：本地工作流调用确定性规则工具，未调用大模型。")
            if self.client:
                try:
                    proposal = self.client.run(request, invoke)
                    if proposal.get("decision") != verdict["decision"]:
                        raise ModelError("模型结论与规则计算不一致，已拦截并使用本地判定")
                    result.update(mode="llm", model_note="大模型已调用工具；最终结果经本地规则独立核验。",
                                  model_explanation=proposal["explanation"][:2000])
                except ModelError as exc:
                    result.update(mode="offline_fallback", model_note=str(exc))
            after = self._apply(before, request, result)
            result.update(case_id="CASE-" + uuid.uuid4().hex[:12].upper(), request_id=request_id,
                          request=request, created_at=datetime.now(timezone.utc).isoformat(),
                          before=before, after=after, trace=trace, simulated=True,
                          policy_version=self.policy["version"], policy_snapshot=copy.deepcopy(self.policy))
            trace.append({"tool": "write_order_state", "arguments": {"order_id": order["id"]},
                          "result": copy.deepcopy(after), "source": "workflow"})
            self.store.save_state(con, order["id"], after)
            con.execute("INSERT INTO cases VALUES (?,?,?,?)", (result["case_id"], request_id, fingerprint, dumps(result)))
            return result

    @staticmethod
    def _apply(before, request, verdict):
        after = copy.deepcopy(before)
        after["status"] = verdict["decision"]
        after["revision"] += 1
        if verdict["decision"] == "APPROVED":
            amount = Decimal(verdict["calculation"]["refund_amount"])
            if not amount.is_finite() or amount < 0:
                raise ValueError("退款计算异常，未写入状态")
            after["refunded_amount"] = format(Decimal(before["refunded_amount"]) + amount, ".2f")
            sku = request["sku"]
            after["refunded_quantities"][sku] = before["refunded_quantities"].get(sku, 0) + request["quantity"]
        return after

    def review(self, case_id, action, note):
        if action not in ("approve", "reject") or not isinstance(note, str) or not note.strip():
            raise ValueError("复核需要 approve/reject 和非空审核说明")
        with self.store.transaction() as con:
            row = con.execute("SELECT payload FROM cases WHERE case_id=?", (case_id,)).fetchone()
            if not row:
                raise ValueError("审核记录不存在")
            original = json.loads(row[0])
            if original["decision"] != "MANUAL_REVIEW":
                raise ValueError("仅人工复核状态可执行店长审核")
            if original.get("review"):
                raise ValueError("该记录已完成审核，请勿重复操作")
            request = original["request"]
            order, buyer = self._lookup(self.store.dataset(con), request)
            before = self.store.state(con, order["id"])
            checked_prior = copy.deepcopy(before)
            checked_prior["risk_approved"] = True
            verdict = evaluate(order, buyer, request, self.policy, checked_prior)
            if action == "reject":
                verdict.update(decision="REJECTED", reason="店长复核驳回：" + note.strip(), next_action="告知买家复核结论及申诉渠道。")
            else:
                verdict["reason"] = "店长已复核风险，重新校验当前可退数量与金额。" + verdict["reason"]
            if "R06" in original["rule_ids"] and "R06" not in verdict["rule_ids"]:
                verdict["rule_ids"].append("R06")
            after = self._apply(before, request, verdict)
            result = copy.deepcopy(verdict)
            result.update(case_id="CASE-" + uuid.uuid4().hex[:12].upper(), request_id="review:" + case_id,
                          request=request, created_at=datetime.now(timezone.utc).isoformat(), before=before,
                          after=after, mode="manager", simulated=True, policy_version=self.policy["version"],
                          policy_snapshot=copy.deepcopy(self.policy),
                          parent_case_id=case_id, review_note=note.strip(),
                          trace=[{"tool": "recheck_current_state", "arguments": {"case_id": case_id}, "result": verdict},
                                 {"tool": "write_order_state", "arguments": {"order_id": order["id"]}, "result": after}])
            # Original verdict and its before/after are retained; review is an appended event.
            original["review"] = {"case_id": result["case_id"], "action": action, "note": note.strip()}
            con.execute("UPDATE cases SET payload=? WHERE case_id=?", (dumps(original), case_id))
            con.execute("INSERT INTO cases VALUES (?,?,?,?)", (result["case_id"], result["request_id"], self._fingerprint(request), dumps(result)))
            self.store.save_state(con, order["id"], after)
            return result

    def import_dataset(self, path):
        path = Path(path)
        if path.stat().st_size > 5_000_000:
            raise ValueError("演示数据集不得超过 5 MB")
        data = validate_dataset(json.loads(path.read_text(encoding="utf-8-sig")))
        buyers = {b["id"]: b for b in data["buyers"]}
        for order in data["orders"]:
            probe = {"order_id": order["id"], "sku": order["items"][0]["sku"], "quantity": 1,
                     "reason": "no_reason", "request_type": "return_refund", "evidence": False,
                     "return_received": False, "as_of": order["delivered_at"]}
            evaluate(order, buyers[order["buyer_id"]], probe, self.policy)
        for scenario in data["scenarios"]:
            order, buyer = self._lookup(data, scenario["request"])
            evaluate(order, buyer, scenario["request"], self.policy)
        self.store.replace_dataset(data)

    def reset_demo(self):
        self.import_dataset(ROOT / "data" / "seed.json")

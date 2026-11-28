"""SQLite transactions keep simulated payouts and the audit record together."""
import copy
import json
import sqlite3
import threading
from contextlib import contextmanager
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path


def dumps(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def _validate_dataset(dataset):
    """Reject malformed imports before replacing any active demo data."""
    if not isinstance(dataset, dict):
        raise ValueError("数据集必须是 JSON 对象")
    for name in ("orders", "buyers", "scenarios"):
        if not isinstance(dataset.get(name), list):
            raise ValueError(f"数据集缺少数组 {name}")
    orders, buyers = dataset["orders"], dataset["buyers"]
    if not orders or not buyers:
        raise ValueError("至少需要一条订单和买家记录")

    def ids(rows, label):
        values = [r.get("id") if isinstance(r, dict) else None for r in rows]
        if any(not isinstance(v, str) or not v.strip() for v in values) or len(set(values)) != len(values):
            raise ValueError(f"{label} id 必须是唯一的非空字符串")
        return set(values)

    order_ids, buyer_ids = ids(orders, "订单"), ids(buyers, "买家")
    ids(dataset["scenarios"], "场景")

    def money(value):
        try:
            if isinstance(value, bool):
                raise ValueError()
            amount = Decimal(str(value))
            if not amount.is_finite() or amount < 0 or amount > 100000000 or amount.as_tuple().exponent < -2:
                raise ValueError()
            return amount
        except (InvalidOperation, ValueError, TypeError):
            raise ValueError("金额须为非负、最多两位小数的有限数值") from None

    for buyer in buyers:
        for key in ("orders_90d", "returns_90d", "refund_only_90d"):
            if type(buyer.get(key)) is not int or buyer[key] < 0:
                raise ValueError(f"买家 {key} 必须为非负整数")
        if buyer["returns_90d"] > buyer["orders_90d"]:
            raise ValueError("退货订单数不能大于总订单数")
    for order in orders:
        if order.get("buyer_id") not in buyer_ids:
            raise ValueError("订单关联的买家不存在")
        try:
            date.fromisoformat(order["delivered_at"])
        except (KeyError, ValueError, TypeError):
            raise ValueError("delivered_at 必须是 YYYY-MM-DD") from None
        items = order.get("items")
        if not isinstance(items, list) or not items:
            raise ValueError("订单必须包含商品")
        seen, gross = set(), Decimal("0")
        for item in items:
            sku = item.get("sku")
            if not isinstance(sku, str) or not sku or sku in seen:
                raise ValueError("同一订单内 sku 必须唯一")
            seen.add(sku)
            if type(item.get("quantity")) is not int or not 1 <= item["quantity"] <= 100000:
                raise ValueError("商品 quantity 必须是正整数")
            if item.get("category") not in ("food", "electronics") or type(item.get("opened")) is not bool:
                raise ValueError("category 应为 food/electronics，opened 应为布尔值")
            if type(item.get("warranty_days")) is not int or item["warranty_days"] < 0:
                raise ValueError("warranty_days 必须是非负整数")
            gross += money(item["unit_price"]) * item["quantity"]
        coupon = order.get("coupon")
        if coupon:
            threshold, discount = money(coupon["threshold"]), money(coupon["discount"])
            if gross < threshold or discount > gross:
                raise ValueError("原订单必须达到优惠门槛，优惠不得超过商品总额")
    for scenario in dataset["scenarios"]:
        request = scenario.get("request", {})
        if request.get("order_id") not in order_ids:
            raise ValueError("场景引用了不存在的订单")
    return copy.deepcopy(dataset)


def validate_dataset(dataset):
    try:
        return _validate_dataset(dataset)
    except (KeyError, TypeError, AttributeError) as exc:
        raise ValueError("数据集字段缺失或结构无效，请参考 data/seed.json") from exc


class Store:
    def __init__(self, path, seed_path):
        self.path = Path(path)
        self.seed_path = Path(seed_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        with self.transaction() as con:
            con.executescript("""
                CREATE TABLE IF NOT EXISTS metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS order_state (order_id TEXT PRIMARY KEY, payload TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS cases (
                    case_id TEXT PRIMARY KEY, request_id TEXT UNIQUE NOT NULL,
                    fingerprint TEXT NOT NULL, payload TEXT NOT NULL);
            """)
            if con.execute("SELECT value FROM metadata WHERE key='dataset'").fetchone() is None:
                dataset = validate_dataset(json.loads(self.seed_path.read_text(encoding="utf-8-sig")))
                con.execute("INSERT INTO metadata VALUES ('dataset', ?)", (dumps(dataset),))

    @contextmanager
    def transaction(self):
        with self.lock:
            con = sqlite3.connect(self.path, timeout=45)
            try:
                con.execute("PRAGMA foreign_keys=ON")
                con.execute("BEGIN IMMEDIATE")
                yield con
                con.commit()
            except Exception:
                con.rollback()
                raise
            finally:
                con.close()

    def dataset(self, con):
        return json.loads(con.execute("SELECT value FROM metadata WHERE key='dataset'").fetchone()[0])

    def state(self, con, order_id):
        row = con.execute("SELECT payload FROM order_state WHERE order_id=?", (order_id,)).fetchone()
        return json.loads(row[0]) if row else {
            "status": "DELIVERED", "refunded_quantities": {}, "refunded_amount": "0.00", "revision": 0}

    def save_state(self, con, order_id, state):
        con.execute("INSERT OR REPLACE INTO order_state VALUES (?, ?)", (order_id, dumps(state)))

    def history(self, con):
        return [json.loads(row[0]) for row in con.execute("SELECT payload FROM cases ORDER BY rowid DESC")]

    def replace_dataset(self, dataset):
        dataset = validate_dataset(dataset)
        with self.transaction() as con:
            con.execute("UPDATE metadata SET value=? WHERE key='dataset'", (dumps(dataset),))
            con.execute("DELETE FROM cases")
            con.execute("DELETE FROM order_state")

import argparse
import json
import sys
import tempfile
from pathlib import Path

from .config import ROOT, load_env


def show(value):
    print(json.dumps(value, ensure_ascii=False, indent=2))


def main(argv=None):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    load_env()
    parser = argparse.ArgumentParser(description="SLAI · 电商售后退赔判定与风控智能体（模拟系统）")
    parser.add_argument("--db", type=Path, help="SQLite database path; default runtime/slai.sqlite3")
    parser.add_argument("--offline", action="store_true", help="Never call a model API")
    sub = parser.add_subparsers(dest="command")
    sub.add_parser("gui", help="Open desktop workbench (default)")
    sub.add_parser("list", help="List editable demo scenarios")
    sub.add_parser("history", help="Read all recorded cases")
    sub.add_parser("demo", help="Verify all sample scenarios in isolated temporary state")
    process = sub.add_parser("process", help="Execute a request and persist its outcome")
    source = process.add_mutually_exclusive_group(required=True)
    source.add_argument("--scenario", help="Scenario id from list")
    source.add_argument("--file", type=Path, help="UTF-8 request JSON object")
    process.add_argument("--request-id", help="Idempotency key; reuse only with identical input")
    process.add_argument("--output", type=Path, help="Also export complete result JSON")
    review = sub.add_parser("review", help="Manager review (local demonstration role)")
    review.add_argument("case_id")
    review.add_argument("action", choices=("approve", "reject"))
    review.add_argument("--note", required=True)
    imp = sub.add_parser("import", help="Replace data and clear simulated history")
    imp.add_argument("file", type=Path)
    imp.add_argument("--confirm", action="store_true", required=True)
    reset = sub.add_parser("reset", help="Clear simulated history and restore bundled examples")
    reset.add_argument("--confirm", action="store_true", required=True)
    args = parser.parse_args(argv)
    from .service import Service
    try:
        if args.command == "demo":
            failures = 0
            with tempfile.TemporaryDirectory(prefix="slai-demo-") as temp:
                service = Service(Path(temp) / "demo.sqlite3", offline=args.offline)
                for scenario in service.bootstrap()["scenarios"]:
                    result = service.process(scenario["request"], request_id=scenario["id"])
                    expected = scenario.get("expected_decision")
                    ok = expected is None or result["decision"] == expected
                    failures += not ok
                    amount = result["calculation"].get("refund_amount", "0.00")
                    print(f"{'PASS' if ok else 'FAIL'} {scenario['id']} {scenario['title']} → {result['decision']} | ¥{amount}")
                print(f"\n{len(service.history())} cases recorded in isolated demo state; failures={failures}")
            return 1 if failures else 0
        service = Service(args.db, offline=args.offline)
        if args.command in (None, "gui"):
            from .gui import main as gui_main
            gui_main(service)
        elif args.command == "list":
            show(service.bootstrap()["scenarios"])
        elif args.command == "history":
            show(service.history())
        elif args.command == "process":
            if args.file:
                request = json.loads(args.file.read_text(encoding="utf-8-sig"))
            else:
                scenario = next((s for s in service.bootstrap()["scenarios"] if s["id"] == args.scenario), None)
                if scenario is None:
                    raise ValueError("场景不存在；请先运行 python run.py list")
                request = scenario["request"]
            result = service.process(request, args.request_id)
            show(result)
            if args.output:
                args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        elif args.command == "review":
            show(service.review(args.case_id, args.action, args.note))
        elif args.command == "import":
            service.import_dataset(args.file)
            print("已导入数据集并清空模拟历史。")
        elif args.command == "reset":
            service.reset_demo()
            print("已恢复示例数据并清空模拟历史。")
        return 0
    except (ValueError, OSError, KeyError) as exc:
        print(f"SLAI: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())

"""Run the three linked demo photos through a running vision-enabled service."""
import argparse
import json
from urllib.request import Request, urlopen


CASES = [
    ("TB2026102201801", True, ("线", "断")),
    ("TB2026102201802", True, ("外壳", "卡扣")),
    ("TB2026102201803", False, ("完整", "完好")),
]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://127.0.0.1:8017")
    parser.add_argument("--output")
    args = parser.parse_args()
    results = []
    for oid, expected_handoff, visual_terms in CASES:
        body = json.dumps({"user_id": "U1001", "message": f"订单 {oid}，我想退货退款。"},
                          ensure_ascii=False).encode("utf-8")
        request = Request(args.url.rstrip("/") + "/api/chat", body,
                          {"Content-Type": "application/json"}, method="POST")
        with urlopen(request, timeout=80) as response:
            result = json.load(response)
        names = [run["name"] for run in result["tool_runs"]]
        answer = result["answer"]
        passed = (result["model_error"] is None and result["handoff"] == expected_handoff
                  and names[:3] == ["query_order", "assess_damage_images", "check_after_sale_eligibility"]
                  and any(term in answer for term in visual_terms)
                  and "已受理退货退款" not in answer
                  and ("transfer_to_human" in names) == expected_handoff)
        if oid.endswith("1803"):
            passed = passed and not any(term in answer for term in ("剪断", "撬损", "恶意"))
        results.append({"order_id": oid, "passed": passed, "handoff": result["handoff"],
                        "latency_ms": result["metrics"]["latency_ms"], "model_error": result["model_error"],
                        "answer": answer, "tools": names})
        print(f"{oid}: {'PASS' if passed else 'FAIL'} ({result['metrics']['latency_ms']:.0f} ms)", flush=True)
    if args.output:
        from pathlib import Path
        Path(args.output).write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    if not all(item["passed"] for item in results):
        raise SystemExit(1)


if __name__ == "__main__":
    main()

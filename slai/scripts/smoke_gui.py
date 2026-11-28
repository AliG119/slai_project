"""Optional real Tk integration check, run on an unlocked graphical desktop."""
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from slai.gui import AgentApp
from slai.service import Service


def main():
    with tempfile.TemporaryDirectory(prefix="slai-gui-") as temp:
        app = AgentApp(Service(Path(temp) / "smoke.sqlite3", offline=True))
        try:
            app.root.update()
            assert app.result_tabs.index(app.result_tabs.select()) == 0
            app._process()
            deadline = time.monotonic() + 10
            while app.busy and time.monotonic() < deadline:
                app.root.update()
                time.sleep(0.02)
            assert not app.busy and app.current_result["decision"] == "APPROVED"
            first_id = app.current_result["case_id"]
            app._process()
            while app.busy and time.monotonic() < deadline:
                app.root.update()
                time.sleep(0.02)
            assert app.current_result["case_id"] == first_id
            app.scenario_var.set(next(k for k, v in app.scenarios.items() if v["id"] == "coupon"))
            app._load_scenario()
            assert app.current_result is None and app.refund_var.get() == "¥ —"
            app._process()
            while app.busy and time.monotonic() < deadline:
                app.root.update()
                time.sleep(0.02)
            assert app.current_result["calculation"]["refund_amount"] == "70.00"
            assert len(app.service.history()) == 2
            print("GUI PASS: startup, threaded processing, retry idempotency, scene reset, coupon refund, audit refresh")
        finally:
            app.root.destroy()


if __name__ == "__main__":
    main()

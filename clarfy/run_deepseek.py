"""Start the local demo with a temporary DeepSeek API key."""
import getpass
import os
import uvicorn

key = getpass.getpass("DeepSeek API Key（输入时不显示）：").strip()
if not key:
    raise SystemExit("未输入 API Key")
os.environ["DEEPSEEK_API_KEY"] = key
os.environ["CAREPILOT_OFFLINE"] = "0"
del key
print("打开 http://127.0.0.1:8017")
uvicorn.run("app.ui.api:app", host="127.0.0.1", port=8017)

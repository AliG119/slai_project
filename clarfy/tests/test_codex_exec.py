import json
from pathlib import Path
from dataclasses import replace
import pytest
from app.llm.codex_exec import CodexExecLLM, CodexExecError

def fake_cli(monkeypatch,payload,exit_code=0):
    observed={}
    monkeypatch.setattr("app.llm.codex_exec.shutil.which",lambda _:"C:/codex.exe")
    class Process:
        pid=999
        returncode=exit_code
        def __init__(self,command,**kwargs):
            observed.update(command=command,kwargs=kwargs)
            self.output=Path(command[command.index("--output-last-message")+1])
        def communicate(self,prompt=None,timeout=None):
            observed["prompt"]=prompt
            self.output.write_text(json.dumps(payload,ensure_ascii=False),encoding="utf-8")
            return json.dumps({"type":"turn.completed","usage":{"input_tokens":123,"output_tokens":45}}),"CLI failed" if exit_code else ""
    monkeypatch.setattr("app.llm.codex_exec.subprocess.Popen",Process)
    return observed

def test_structured_tool_call_and_no_shell(settings,monkeypatch):
    observed=fake_cli(monkeypatch,{"content":"", "tool_calls":[{"name":"query_order","arguments":'{"order_id":"X"}'}]})
    result=CodexExecLLM(settings).chat([{"role":"user","content":"查订单"}],tools=[{"function":{"name":"query_order"}}])
    assert result.message["tool_calls"][0]["function"]["name"]=="query_order"
    assert result.usage.prompt_tokens==123 and not result.estimated_usage
    assert observed["kwargs"]["shell"] is False
    assert observed["command"][-1]=="-" and "查订单" in observed["prompt"]
    assert "read-only" in observed["command"]
    assert observed["command"][observed["command"].index("--model")+1] == settings.chat_model
    assert 'model_reasoning_effort="low"' in observed["command"]
    assert not Path(observed["command"][observed["command"].index("--output-last-message")+1]).exists()

def test_cli_image_attachment(settings,monkeypatch,tmp_path):
    observed=fake_cli(monkeypatch,{"content":"分析结果","tool_calls":[]})
    image=tmp_path/'image.png';image.write_bytes(b'fixture')
    tokens=[]
    CodexExecLLM(settings).chat([{"role":"user","content":"看图"}],images=[image],on_token=tokens.append)
    assert observed["command"][observed["command"].index("--image")+1]==str(image.resolve())
    assert tokens==["分析结果"]

@pytest.mark.parametrize("payload", [
    {"content":"", "tool_calls":[]},
    {"content":"", "tool_calls":[{"name":"delete_files","arguments":"{}"}]},
    {"content":"", "tool_calls":[{"name":"query_order","arguments":"[]"}]},
    {"content":"", "tool_calls":[{"name":"query_order","arguments":"{"}]},
    {"content":3,"tool_calls":[]},
])
def test_bad_model_results_rejected(settings,monkeypatch,payload):
    fake_cli(monkeypatch,payload)
    with pytest.raises(CodexExecError):
        CodexExecLLM(settings).chat([],tools=[{"function":{"name":"query_order"}}])

def test_nonzero_cli_exit(settings,monkeypatch):
    fake_cli(monkeypatch,{},exit_code=1)
    with pytest.raises(CodexExecError,match="退出码 1"):
        CodexExecLLM(settings).chat([])

def test_codex_is_default_and_mock_explicit(monkeypatch):
    from app.config import load_settings
    from app.llm import build_llm, MockLLM
    monkeypatch.setenv("CAREPILOT_OFFLINE","0")
    settings=load_settings()
    assert isinstance(build_llm(settings),CodexExecLLM)
    assert isinstance(build_llm(replace(settings,offline=True)),MockLLM)


def test_windows_desktop_cli_found_without_path(monkeypatch,tmp_path):
    import os
    from app.llm.codex_exec import find_codex
    if os.name != "nt": pytest.skip("Windows desktop discovery")
    cli=tmp_path/"OpenAI"/"Codex"/"bin"/"test-version"/"codex.exe"
    cli.parent.mkdir(parents=True);cli.write_bytes(b"fixture")
    monkeypatch.setattr("app.llm.codex_exec.shutil.which",lambda _:None)
    monkeypatch.setenv("LOCALAPPDATA",str(tmp_path))
    assert find_codex()==str(cli.resolve())
    assert find_codex("missing-custom-codex.exe") is None

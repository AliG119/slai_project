from dataclasses import replace
from app.llm.workflow import CareAgent
from app.llm.types import ChatResult, Usage


def test_every_policy_file_is_in_first_model_call_without_search(settings):
    seen=[]
    class Capture:
        name="codex-exec"
        def chat(self,messages,tools=None,**kwargs):
            seen.append(messages)
            assert "search_policy" not in {t["function"]["name"] for t in tools}
            for path in (settings.data_dir/"policies").glob("*.md"):
                assert path.read_text(encoding="utf-8") in messages[0]["content"]
            return ChatResult(message={"role":"assistant","content":"生鲜不适用七天无理由【P-RET-002】。"},usage=Usage(),model=self.name,latency_ms=0)
    agent=CareAgent(replace(settings,offline=False),llm=Capture())
    result=agent.run(agent.sessions.get_or_create(None,"U1001"),"生鲜为什么不支持七天无理由？")
    assert not result.model_error and not result.repaired
    assert not result.tool_runs and len(seen)==1
    assert "P-RET-002" in result.answer


def test_policy_without_sections_is_not_silently_omitted(settings):
    from app.rag import PolicyStore
    path=settings.data_dir/"policies"/"P-EXTRA-001.md"
    path.write_text("---\nid: P-EXTRA-001\n---\n完整例外条款，无分节标题。",encoding="utf-8")
    policies=PolicyStore.load(settings.data_dir/"policies")
    assert path.read_text(encoding="utf-8") in policies.full_text
    assert "P-EXTRA-001" in policies.policy_ids

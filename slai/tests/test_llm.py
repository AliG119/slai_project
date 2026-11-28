"""Exercise the optional model protocol with no network or credentials."""
import json
import unittest
from unittest.mock import Mock

from slai.llm import ModelClient, ModelError


TOOLS = ("get_order", "get_buyer", "get_policy", "get_refund_state", "calculate_refund")


def tool_response(names=TOOLS, arguments="{}"):
    return {"choices": [{"message": {"role": "assistant", "content": None, "tool_calls": [
        {"id": "call-" + str(index), "type": "function",
         "function": {"name": name, "arguments": arguments}}
        for index, name in enumerate(names)
    ]}}]}


def final_response(content=None):
    return {"choices": [{"message": {"role": "assistant", "content": content or json.dumps({
        "decision": "APPROVED", "explanation": "按工具判定执行模拟退款。"
    })}}]}


class ModelTests(unittest.TestCase):
    def setUp(self):
        self.client = ModelClient("test-no-network", "https://example.invalid/v1", "test-model")
        self.invocations = []

    def invoke(self, name, args, source="workflow"):
        self.invocations.append((name, args, source))
        return {"decision": "APPROVED", "refund_amount": "12.50"}

    def test_grouped_read_only_tools_and_final_proposal(self):
        self.client._post = Mock(side_effect=[tool_response(), final_response()])
        proposal = self.client.run({"order_id": "ORD-1008"}, self.invoke)
        self.assertEqual(proposal["decision"], "APPROVED")
        self.assertEqual([r[0] for r in self.invocations], list(TOOLS))
        self.assertTrue(all(args == {} and source == "model" for _, args, source in self.invocations))
        second_payload = self.client._post.call_args_list[1].args[0]
        self.assertEqual(sum(m["role"] == "tool" for m in second_payload["messages"]), 5)
        exposed_names = {s["function"]["name"] for s in second_payload["tools"]}
        self.assertEqual(exposed_names, set(TOOLS))
        self.assertNotIn("write_order_state", exposed_names)

    def test_sequential_five_tools_leave_room_for_final_response(self):
        self.client._post = Mock(side_effect=[tool_response([name]) for name in TOOLS] + [final_response()])
        proposal = self.client.run({"order_id": "ORD-1008"}, self.invoke)
        self.assertEqual(proposal["decision"], "APPROVED")
        self.assertEqual(self.client._post.call_count, 6)

    def test_foreign_tool_or_foreign_record_arguments_are_denied(self):
        for name, arguments in (("write_order_state", "{}"),
                                ("get_order", '{"order_id":"OTHER-ORDER"}'),
                                ("calculate_refund", '{"refund_amount":"9999"}'),
                                ("get_order", "[]"), ("get_order", "bad json")):
            with self.subTest(name=name, arguments=arguments):
                self.invocations.clear()
                self.client._post = Mock(return_value=tool_response([name], arguments))
                with self.assertRaises(ModelError):
                    self.client.run({}, self.invoke)
                self.assertEqual(self.invocations, [])

    def test_no_tools_cannot_be_presented_as_model_tool_success(self):
        self.client._post = Mock(return_value=final_response())
        with self.assertRaises(ModelError):
            self.client.run({}, self.invoke)
        self.assertLessEqual(self.client._post.call_count, 10)
        self.assertEqual(self.invocations, [])

    def test_repeated_model_tools_are_bounded(self):
        self.client._post = Mock(return_value=tool_response(["get_order"] * 10))
        with self.assertRaises(ModelError):
            self.client.run({}, self.invoke)
        self.assertLessEqual(len(self.invocations), 20)
        self.assertLessEqual(self.client._post.call_count, 3)

    def test_oversized_tool_batch_rejected_before_invocation(self):
        self.client._post = Mock(return_value=tool_response(["get_order"] * 11))
        with self.assertRaises(ModelError):
            self.client.run({}, self.invoke)
        self.assertEqual(self.invocations, [])

    def test_malformed_messages_are_reported_as_model_errors(self):
        for response in ({}, {"choices": []}, {"choices": [{"message": None}]},
                         {"choices": [{"message": {"tool_calls": "invalid"}}]}):
            with self.subTest(response=response):
                self.client._post = Mock(return_value=response)
                with self.assertRaises(ModelError):
                    self.client.run({}, self.invoke)

    def test_non_json_or_invalid_final_explanation_is_rejected(self):
        for content in ("not JSON", "[]", '{"decision":"APPROVED","explanation":42}'):
            with self.subTest(content=content):
                self.client._post = Mock(side_effect=[tool_response(), final_response(content)])
                with self.assertRaises(ModelError):
                    self.client.run({}, self.invoke)

    def test_remote_plain_http_and_embedded_credentials_rejected(self):
        for url in ("http://example.com/v1", "https://name:secret@example.com/v1",
                    "https://example.com/v1?key=secret", "file:///tmp/model"):
            with self.subTest(url=url):
                with self.assertRaises(ValueError):
                    ModelClient("test", url, "model")
        local = ModelClient("test", "http://127.0.0.1:11434/v1", "local-model")
        self.assertEqual(local.endpoint, "http://127.0.0.1:11434/v1/chat/completions")


if __name__ == "__main__":
    unittest.main()

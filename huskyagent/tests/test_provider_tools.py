"""拼流式 tool_call 碎片；不消耗 API Key。"""

from huskyagent.providers.openai_compat import finalized_tool_calls, merge_tool_call_delta


def test_merge_tool_call_fragments():
    buckets: dict[int, dict[str, str]] = {}
    merge_tool_call_delta(buckets, 0, call_id="call_1", name="read")
    merge_tool_call_delta(buckets, 0, arguments='{"pa')
    merge_tool_call_delta(buckets, 0, arguments='th": "a.py"}')
    merge_tool_call_delta(buckets, 1, call_id="call_2", name="bash", arguments='{"command":')
    merge_tool_call_delta(buckets, 1, arguments=' "ls"}')

    calls = finalized_tool_calls(buckets)
    assert calls == (
        {"id": "call_1", "name": "read", "arguments": '{"path": "a.py"}'},
        {"id": "call_2", "name": "bash", "arguments": '{"command": "ls"}'},
    )

"""The agent loop: parallel tool execution ordering and the time-cap
synthesis fallback (evidence must never be discarded with an apology)."""
import json


def _fake_client(tool_call_specs, final_text="synthesized"):
    """Fake OpenAI client: first call returns the given tool calls, every
    later call returns a plain final message."""
    class FakeFn:
        def __init__(self, name, arguments):
            self.name, self.arguments = name, arguments

    class FakeToolCall:
        def __init__(self, id_, name, arguments):
            self.id = id_
            self.function = FakeFn(name, arguments)

    class FakeMsg:
        def __init__(self, tool_calls=None, content=None):
            self.tool_calls, self.content = tool_calls, content

    class FakeChoice:
        def __init__(self, msg): self.message = msg

    class FakeResp:
        usage = None
        def __init__(self, msg): self.choices = [FakeChoice(msg)]

    calls = {"n": 0}

    class FakeCompletions:
        def create(self, **kwargs):
            calls["n"] += 1
            # The synthesis fallback calls WITHOUT a tools kwarg — always final.
            if "tools" in kwargs and calls["n"] == 1:
                tcs = [FakeToolCall(f"call_{i}", n, a) for i, (n, a) in enumerate(tool_call_specs)]
                return FakeResp(FakeMsg(tool_calls=tcs))
            return FakeResp(FakeMsg(content=final_text))

    class FakeChat:
        completions = FakeCompletions()

    class FakeClient:
        chat = FakeChat()

    return FakeClient(), calls


def test_parallel_tool_results_keep_order(tmp_store, demo_mode, monkeypatch):
    from utils import llm_client

    executed = []

    def fake_execute(name, args, session_state=None, trusted=False):
        executed.append(name)
        return json.dumps({"tool": name})

    monkeypatch.setattr("tools.executor.execute_tool", fake_execute)
    fake, _ = _fake_client([
        ("get_azure_alerts", "{}"),
        ("get_resource_health", json.dumps({"resource_name": "vm1"})),
        ("get_resource_changes", json.dumps({"resource_name": "vm1"})),
    ])
    monkeypatch.setattr(llm_client, "client", fake)

    msgs = [{"role": "user", "content": "vm1 is down"}]
    answer, log_entries = llm_client.chat_with_tools(msgs, tools=[], max_iterations=3)
    assert answer == "synthesized"
    assert sorted(executed) == ["get_azure_alerts", "get_resource_changes", "get_resource_health"]
    # Tool messages must follow the model's original emission order
    tool_msgs = [m for m in msgs if isinstance(m, dict) and m.get("role") == "tool"]
    assert [m["tool_call_id"] for m in tool_msgs] == ["call_0", "call_1", "call_2"]
    assert json.loads(tool_msgs[0]["content"])["tool"] == "get_azure_alerts"


def test_time_cap_synthesizes_instead_of_apologizing(tmp_store, demo_mode, monkeypatch):
    from utils import llm_client

    monkeypatch.setattr("tools.executor.execute_tool",
                        lambda *a, **k: json.dumps({"ok": True}))
    fake, calls = _fake_client([("list_resources", json.dumps({"resource_type": "vm"}))],
                               final_text="here is what I found before the limit")
    monkeypatch.setattr(llm_client, "client", fake)
    monkeypatch.setattr(llm_client, "MAX_TOTAL_TIME", 0)  # expire immediately

    answer, _ = llm_client.chat_with_tools(
        [{"role": "user", "content": "scan"}], tools=[], max_iterations=5,
    )
    # The old behavior returned a canned apology and threw evidence away
    assert "I'm sorry" not in answer
    assert answer == "here is what I found before the limit"


def test_cost_tools_stay_sequential(tmp_store, demo_mode, monkeypatch):
    """Cost-heavy tools must not run in the parallel path (429 protection).
    Real overlap detection: each call holds the 'inside' flag across a real
    sleep, so any parallelism is actually observable."""
    from utils import llm_client
    import threading
    import time as real_time

    inside = {"count": 0, "max": 0}
    lock = threading.Lock()

    def fake_execute(name, args, session_state=None, trusted=False):
        with lock:
            inside["count"] += 1
            inside["max"] = max(inside["max"], inside["count"])
        real_time.sleep(0.08)  # hold the slot long enough for overlap to show
        with lock:
            inside["count"] -= 1
        return json.dumps({"tool": name})

    monkeypatch.setattr("tools.executor.execute_tool", fake_execute)
    monkeypatch.setattr(llm_client.time, "sleep", lambda s: None)  # skip the 3s stagger only
    fake, _ = _fake_client([
        ("query_cost_data", json.dumps({"time_range": "last_7_days", "group_by": "resource"})),
        ("compare_costs", json.dumps({"period1_start": "2026-10-01", "period1_end": "2026-10-31",
                                      "period2_start": "2026-11-01", "period2_end": "2026-11-30",
                                      "group_by": "resource"})),
    ])
    monkeypatch.setattr(llm_client, "client", fake)
    answer, _ = llm_client.chat_with_tools([{"role": "user", "content": "costs"}], tools=[], max_iterations=3)
    assert answer == "synthesized"
    assert inside["max"] == 1  # never parallel for cost tools


def test_parallel_tools_do_overlap(tmp_store, demo_mode, monkeypatch):
    """Sanity inverse: non-cost tools DO run concurrently (proves the
    sequential test could fail if parallelism leaked into the cost path)."""
    from utils import llm_client
    import threading
    import time as real_time

    inside = {"count": 0, "max": 0}
    lock = threading.Lock()

    def fake_execute(name, args, session_state=None, trusted=False):
        with lock:
            inside["count"] += 1
            inside["max"] = max(inside["max"], inside["count"])
        real_time.sleep(0.08)
        with lock:
            inside["count"] -= 1
        return json.dumps({"tool": name})

    monkeypatch.setattr("tools.executor.execute_tool", fake_execute)
    fake, _ = _fake_client([
        ("get_azure_alerts", "{}"),
        ("get_resource_health", json.dumps({"resource_name": "vm1"})),
    ])
    monkeypatch.setattr(llm_client, "client", fake)
    answer, _ = llm_client.chat_with_tools([{"role": "user", "content": "vm1 down"}], tools=[], max_iterations=3)
    assert answer == "synthesized"
    assert inside["max"] >= 2  # genuinely concurrent


def test_parallel_one_failure_does_not_lose_others(tmp_store, demo_mode, monkeypatch):
    from utils import llm_client

    def fake_execute(name, args, session_state=None, trusted=False):
        if name == "get_resource_health":
            raise RuntimeError("boom")
        return json.dumps({"tool": name})

    monkeypatch.setattr("tools.executor.execute_tool", fake_execute)
    fake, _ = _fake_client([
        ("get_azure_alerts", "{}"),
        ("get_resource_health", json.dumps({"resource_name": "vm1"})),
        ("get_resource_changes", json.dumps({"resource_name": "vm1"})),
    ])
    monkeypatch.setattr(llm_client, "client", fake)
    msgs = [{"role": "user", "content": "vm1 down"}]
    answer, _ = llm_client.chat_with_tools(msgs, tools=[], max_iterations=3)
    assert answer == "synthesized"
    tool_msgs = [m for m in msgs if isinstance(m, dict) and m.get("role") == "tool"]
    assert [m["tool_call_id"] for m in tool_msgs] == ["call_0", "call_1", "call_2"]  # order kept
    assert "Tool execution failed" in tool_msgs[1]["content"]  # failure surfaced in place
    assert json.loads(tool_msgs[2]["content"])["tool"] == "get_resource_changes"  # others intact


def test_iteration_cap_synthesizes(tmp_store, demo_mode, monkeypatch):
    from utils import llm_client
    monkeypatch.setattr("tools.executor.execute_tool", lambda *a, **k: json.dumps({"ok": True}))
    fake, _ = _fake_client([("list_resources", json.dumps({"resource_type": "vm"}))],
                           final_text="summary from gathered evidence")
    monkeypatch.setattr(llm_client, "client", fake)
    answer, _ = llm_client.chat_with_tools([{"role": "user", "content": "x"}], tools=[], max_iterations=1)
    assert answer == "summary from gathered evidence"

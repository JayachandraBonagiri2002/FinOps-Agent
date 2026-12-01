"""Per-user token usage feature: cumulative store counters, turn-level
accumulation in the LLM loop (all return paths), and the admin allowlist."""
import json

from backend.security import parse_admin_upns, is_admin_upn


# ---- Store: cumulative counters ---------------------------------------------

def test_token_usage_accumulates_per_user(tmp_store):
    tmp_store.add_token_usage("jay@abb.com", 1000, 200)
    tmp_store.add_token_usage("jay@abb.com", 500, 100)
    tmp_store.add_token_usage("priya@abb.com", 50, 10)
    rows = tmp_store.list_token_usage()
    assert [r["upn"] for r in rows] == ["jay@abb.com", "priya@abb.com"]  # biggest first
    jay = rows[0]
    assert jay["prompt_tokens"] == 1500
    assert jay["completion_tokens"] == 300
    assert jay["created_at"]  # first-seen survives updates ("since" label)


def test_token_usage_created_at_stable_updated_at_moves(tmp_store):
    tmp_store.add_token_usage("u@x.com", 10, 5)
    first = tmp_store.list_token_usage()[0]
    tmp_store.add_token_usage("u@x.com", 10, 5)
    second = tmp_store.list_token_usage()[0]
    assert second["created_at"] == first["created_at"]
    assert second["updated_at"] >= first["updated_at"]


def test_token_usage_ignores_empty_or_zero_writes(tmp_store):
    tmp_store.add_token_usage("", 100, 100)        # no user
    tmp_store.add_token_usage("u@x.com", 0, 0)     # nothing to add
    tmp_store.add_token_usage("u@x.com", None, None)
    assert tmp_store.list_token_usage() == []


def test_token_usage_survives_backup(tmp_store, tmp_path, monkeypatch):
    """Backups keep token_usage (unlike auth_sessions, which is stripped)."""
    import sqlite3
    monkeypatch.setattr(tmp_store, "BACKUP_DIR", str(tmp_path / "backups"))
    tmp_store.add_token_usage("jay@abb.com", 100, 50)
    tmp_store.backup_db()
    backups = list((tmp_path / "backups").glob("finops_*.db"))
    assert backups
    row = sqlite3.connect(backups[0]).execute(
        "SELECT prompt_tokens FROM token_usage WHERE upn='jay@abb.com'").fetchone()
    assert row[0] == 100


# ---- Admin allowlist ---------------------------------------------------------

def test_parse_admin_upns_whitespace_case_and_empty():
    assert parse_admin_upns(" Jay@ABB.com , ops@abb.com ,") == {"jay@abb.com", "ops@abb.com"}
    assert parse_admin_upns("") == set()
    assert parse_admin_upns(None) == set()


def test_is_admin_exact_match_only():
    admins = parse_admin_upns("admin@foo.com")
    assert is_admin_upn("ADMIN@foo.com", admins)
    assert not is_admin_upn("notadmin@foo.com", admins)   # no substring match
    assert not is_admin_upn("admin@foo.com.evil.com", admins)
    assert not is_admin_upn("", admins)
    assert not is_admin_upn(None, admins)


# ---- LLM loop: one summed write per turn, across all return paths -----------

class _Usage:
    def __init__(self, p, c):
        self.prompt_tokens, self.completion_tokens = p, c


def _fake_client_with_usage(tool_call_specs, usages, final_text="done"):
    """Like test_llm_loop._fake_client, but each response carries a usage
    object popped from `usages` (None allowed)."""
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
        def __init__(self, msg, usage): self.choices, self.usage = [FakeChoice(msg)], usage

    calls = {"n": 0}

    class FakeCompletions:
        def create(self, **kwargs):
            usage = usages.pop(0) if usages else None
            calls["n"] += 1
            if "tools" in kwargs and calls["n"] == 1 and tool_call_specs:
                tcs = [FakeToolCall(f"call_{i}", n, a) for i, (n, a) in enumerate(tool_call_specs)]
                return FakeResp(FakeMsg(tool_calls=tcs), usage)
            return FakeResp(FakeMsg(content="done"), usage)

    class FakeChat:
        completions = FakeCompletions()

    class FakeClient:
        chat = FakeChat()

    return FakeClient(), calls


def test_turn_usage_summed_and_written_once(tmp_store, demo_mode, monkeypatch):
    from utils import llm_client

    writes = []
    monkeypatch.setattr(tmp_store, "add_token_usage",
                        lambda upn, p, c: writes.append((upn, p, c)))
    monkeypatch.setattr("tools.executor.execute_tool",
                        lambda name, args, session_state=None, trusted=False: json.dumps({"ok": 1}))
    # Iteration 1 (tool call) uses 100/20; iteration 2 (final answer) 50/30
    fake, _ = _fake_client_with_usage([("list_resources", "{}")],
                                      [_Usage(100, 20), _Usage(50, 30)])
    monkeypatch.setattr(llm_client, "client", fake)

    answer, _log = llm_client.chat_with_tools(
        [{"role": "user", "content": "hi"}], tools=[], max_iterations=3)
    assert answer == "done"
    assert writes == [("local-cli-user", 150, 50)]  # ONE summed write per turn


def test_usage_none_is_safe_and_writes_nothing(tmp_store, demo_mode, monkeypatch):
    from utils import llm_client

    writes = []
    monkeypatch.setattr(tmp_store, "add_token_usage",
                        lambda upn, p, c: writes.append((upn, p, c)))
    fake, _ = _fake_client_with_usage([], [None])  # usage=None like old fakes
    monkeypatch.setattr(llm_client, "client", fake)

    answer, _log = llm_client.chat_with_tools(
        [{"role": "user", "content": "hi"}], tools=[], max_iterations=2)
    assert answer == "done"
    assert writes == []  # zero totals are not written


def test_final_synthesis_usage_counted_on_iteration_cap(tmp_store, demo_mode, monkeypatch):
    from utils import llm_client

    writes = []
    monkeypatch.setattr(tmp_store, "add_token_usage",
                        lambda upn, p, c: writes.append((upn, p, c)))
    monkeypatch.setattr("tools.executor.execute_tool",
                        lambda name, args, session_state=None, trusted=False: json.dumps({"ok": 1}))

    # max_iterations=1: iteration 1 emits a tool call (usage 100/20), the cap
    # hits, and _final_synthesis makes one more call (usage 7/3) — both count.
    class AlwaysToolsCompletions:
        def __init__(self):
            self.n = 0

        def create(self, **kwargs):
            self.n += 1
            if "tools" in kwargs:
                fn = type("F", (), {"name": "list_resources", "arguments": "{}"})()
                tc = type("T", (), {"id": f"c{self.n}", "function": fn})()
                msg = type("M", (), {"tool_calls": [tc], "content": None})()
                usage = _Usage(100, 20)
            else:  # the tools-off synthesis call
                msg = type("M", (), {"tool_calls": None, "content": "synth"})()
                usage = _Usage(7, 3)
            choice = type("C", (), {"message": msg})()
            return type("R", (), {"choices": [choice], "usage": usage})()

    fake = type("Client", (), {})()
    fake.chat = type("Chat", (), {})()
    fake.chat.completions = AlwaysToolsCompletions()
    monkeypatch.setattr(llm_client, "client", fake)

    answer, _log = llm_client.chat_with_tools(
        [{"role": "user", "content": "hi"}], tools=[{"type": "function"}], max_iterations=1)
    assert answer == "synth"
    assert writes == [("local-cli-user", 107, 23)]


def test_usage_write_failure_never_breaks_the_turn(tmp_store, demo_mode, monkeypatch):
    from utils import llm_client

    def boom(upn, p, c):
        raise RuntimeError("db locked")
    monkeypatch.setattr(tmp_store, "add_token_usage", boom)
    fake, _ = _fake_client_with_usage([], [_Usage(10, 5)])
    monkeypatch.setattr(llm_client, "client", fake)

    answer, _log = llm_client.chat_with_tools(
        [{"role": "user", "content": "hi"}], tools=[], max_iterations=2)
    assert answer == "done"  # accounting failure is logged, not raised

"""_truncate_tool_result: the layer that decides what the model actually sees.
Silent data corruption here = confident wrong answers."""
import json

from utils.llm_client import _truncate_tool_result, MAX_TOOL_RESULT_CHARS


def test_small_payload_untouched():
    payload = json.dumps({"status": "ok", "data": [1, 2, 3]})
    assert _truncate_tool_result(payload) == payload


def test_error_key_survives_compression():
    """A big payload containing `error` must NOT lose the error — the model
    would summarize partial data as success."""
    payload = json.dumps({
        "error": "Subscription X timed out",
        "data": [{"ResourceId": f"/subscriptions/x/vm{i}", "Cost": i} for i in range(2000)],
    })
    assert len(payload) > MAX_TOOL_RESULT_CHARS
    out = json.loads(_truncate_tool_result(payload))
    assert out.get("error") == "Subscription X timed out"


def test_summary_and_counts_survive():
    payload = json.dumps({
        "summary": {"total_cost": 12345.67, "currency": "INR"},
        "data": [{"ResourceId": f"/s/vm{i}", "Cost": i, "padding": "y" * 50} for i in range(1000)],
    })
    out = json.loads(_truncate_tool_result(payload))
    assert out["summary"]["total_cost"] == 12345.67
    assert out["data_total_count"] == 1000
    assert len(out["data"]) <= 15


def test_top_increases_dict_does_not_crash():
    """Regression: slicing a non-list top_increases raised TypeError."""
    payload = json.dumps({
        "top_increases": {"not": "a list"},
        "data": [{"x": "y" * 100} for _ in range(500)],
    })
    out = _truncate_tool_result(payload)  # must not raise
    json.loads(out)


def test_non_json_payload_truncated_cleanly():
    payload = "x" * (MAX_TOOL_RESULT_CHARS + 500)
    out = _truncate_tool_result(payload)
    assert len(out) <= MAX_TOOL_RESULT_CHARS
    assert out.endswith("[truncated]")


def test_currency_fields_survive():
    payload = json.dumps({
        "summary": {"total_cost": 1.0, "totals_by_currency": {"INR": 1.0, "USD": 2.0}},
        "currency_warning": "mixed currencies",
        "data": [{"pad": "z" * 80} for _ in range(500)],
    })
    out = json.loads(_truncate_tool_result(payload))
    assert out.get("currency_warning") == "mixed currencies"

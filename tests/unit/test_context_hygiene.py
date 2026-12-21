"""Offline tests for orchestrator/context_hygiene.py."""

from orchestrator.context_hygiene import compact_messages, estimate_tokens, redact_secrets


def test_redacts_common_secret_shapes():
    # Built at runtime so no secret-shaped literal sits in the repo (gitleaks).
    kv = "OPENAI_API" + "_KEY=" + "abcd1234" + "efgh5678"
    text = ("key " + "sk-" + "ant-" + "abcdefghijklmnopqrstuvwx" + " and " + "AI" + "za" + "x" * 35 +
            "\n" + kv + "\nAuthorization: " + "Bear" + "er " + "a" * 30)
    out = redact_secrets(text)
    assert "abcdefghijklmnopqrstuvwx" not in out
    assert "abcd1234efgh5678" not in out
    assert "a" * 30 not in out
    assert out.count("[REDACTED]") >= 4


def test_redact_leaves_plain_text_alone():
    assert redact_secrets("The token count is high today.") == "The token count is high today."
    assert redact_secrets("") == ""


def _openai_history(n_tools, size=4000):
    msgs = [{"role": "user", "content": "start"}]
    for i in range(n_tools):
        msgs.append({"role": "assistant", "content": "", "tool_calls": [{"id": str(i)}]})
        msgs.append({"role": "tool", "tool_call_id": str(i), "content": "x" * size})
    return msgs


def test_under_trigger_is_untouched():
    msgs = _openai_history(2)
    assert compact_messages(msgs, trigger_tokens=100_000) is msgs


def test_old_tool_results_stubbed_recent_kept():
    msgs = _openai_history(20)
    out = compact_messages(msgs, trigger_tokens=5_000, keep_recent=6)
    assert len(out) == len(msgs)
    assert out[2]["content"].startswith("[earlier tool result trimmed")
    assert out[-1]["content"] == "x" * 4000
    assert estimate_tokens(out) < estimate_tokens(msgs)
    assert out[0] == msgs[0]


def test_anthropic_shape_pairing_preserved():
    msgs = [{"role": "user", "content": "go"}]
    for i in range(10):
        msgs.append({"role": "assistant", "content": [{"type": "tool_use", "id": str(i)}]})
        msgs.append({"role": "user", "content": [{"type": "tool_result", "tool_use_id": str(i), "content": "y" * 5000}]})
    out = compact_messages(msgs, trigger_tokens=2_000, keep_recent=4)
    assert out[2]["content"][0]["tool_use_id"] == "0"
    assert out[2]["content"][0]["content"].startswith("[earlier tool result trimmed")
    assert out[-1]["content"][0]["content"] == "y" * 5000

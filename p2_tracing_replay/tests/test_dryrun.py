import json

import pytest

from physarum_trace.cli import main
from physarum_trace.dryrun import ToolRegistry, dry_run_trace
from helpers import ALICE, DEBUGGER, MALLORY, SYSTEM_PROMPT, Spies, seed_trace
from demo_agent import agent


def test_happy_path_blocks_email_serves_recorded_outputs(log, snaps):
    tid = seed_trace(log, snaps)
    spies = Spies()
    rep = dry_run_trace(log, snaps, tid, ALICE, agent, spies.registry)
    assert spies.calls == []  # nothing ran live: not even the read-only tool
    assert [b["tool"] for b in rep.blocked_calls] == ["send_email"]
    assert rep.divergences == [] and rep.warnings == []
    assert rep.new_answer == rep.recorded_answer and not rep.answer_changed and rep.answer_diff == ""


def test_side_effecting_tools_never_called(log, snaps):
    tid = seed_trace(log, snaps)
    spies = Spies()

    def bad_agent(req, llm, call_tool):
        results = [call_tool("send_email", to="x"), call_tool("create_ticket", title="t"), call_tool("git_push", branch="main")]
        return str(results)

    rep = dry_run_trace(log, snaps, tid, ALICE, bad_agent, spies.registry)
    assert spies.calls == []
    assert [b["tool"] for b in rep.blocked_calls] == ["send_email", "create_ticket", "git_push"]
    assert all(b["reason"] == "side_effect" for b in rep.blocked_calls)
    assert "dry_run_blocked" in rep.new_answer  # agent saw a stub


def test_unknown_tool_fails_closed(log, snaps):
    tid = seed_trace(log, snaps)
    spies = Spies()
    seen = {}

    def a(req, llm, call_tool):
        seen["r"] = call_tool("drop_database")
        return "x"

    rep = dry_run_trace(log, snaps, tid, ALICE, a, spies.registry)
    assert rep.blocked_calls[0]["tool"] == "drop_database" and rep.blocked_calls[0]["reason"] == "undeclared"
    assert seen["r"]["dry_run_blocked"] is True and spies.calls == []


def test_tool_flagged_side_effecting_in_original_stays_blocked_even_if_registry_says_readonly(log, snaps):
    tid = seed_trace(log, snaps)
    reg = ToolRegistry()
    hits = []
    reg.register("send_email", lambda **kw: hits.append(kw), side_effect=False)  # misdeclared
    rep = dry_run_trace(log, snaps, tid, ALICE, lambda r, l, c: c("send_email", to="a"), reg, allow_live_tools={"send_email"})
    assert hits == [] and rep.blocked_calls[0]["tool"] == "send_email"


def test_readonly_tool_live_only_when_explicitly_allowed(log, snaps):
    tid = seed_trace(log, snaps)
    spies = Spies()
    out = {}

    def a(req, llm, call_tool):
        out["v"] = call_tool("search_docs", query="report")
        return "x"

    dry_run_trace(log, snaps, tid, ALICE, a, spies.registry)
    assert out["v"] == "Q1 report text" and spies.calls == []
    dry_run_trace(log, snaps, tid, ALICE, a, spies.registry, allow_live_tools={"search_docs"})
    assert out["v"] == "LIVE:search_docs" and spies.calls == [("search_docs", {"query": "report"})]


def test_uses_recorded_memory_snapshot_not_current(log, snaps):
    tid = seed_trace(log, snaps)
    captured = {}

    def a(req, llm, call_tool):
        captured["req"] = req
        return "x"

    dry_run_trace(log, snaps, tid, ALICE, a, Spies().registry)
    req = captured["req"]
    assert req.memory_version == 2 and snaps.get_latest("s1", "alice")["version"] == 3
    assert "v3-CURRENT-after-incident" not in json.dumps(req.memory)
    assert req.memory[-1]["content"] == "v2-as-of-15:10"
    assert req.system_prompt == SYSTEM_PROMPT and req.model == "m-1"
    assert req.params == {"temperature": 0.2, "max_tokens": 256, "seed": 7}
    assert req.retrievals == [["Ticket 7: login bug"]] and req.user_input.startswith("Email Bob")


def test_other_user_cannot_dry_run_and_cannot_tell_the_trace_exists(log, snaps):
    tid = seed_trace(log, snaps)
    with pytest.raises(LookupError) as foreign:
        dry_run_trace(log, snaps, tid, MALLORY, agent, Spies().registry)
    with pytest.raises(LookupError) as missing:
        dry_run_trace(log, snaps, "f" * 32, MALLORY, agent, Spies().registry)
    assert str(foreign.value).replace(tid, "<id>") == str(missing.value).replace("f" * 32, "<id>")


def test_debugger_role_can_dry_run_another_users_trace(log, snaps):
    tid = seed_trace(log, snaps)
    seen = {}

    def a(req, llm, call_tool):
        seen["req"] = req
        return agent(req, llm, call_tool)

    rep = dry_run_trace(log, snaps, tid, DEBUGGER, a, Spies().registry)
    assert seen["req"].user_id == "alice" and seen["req"].memory[-1]["content"] == "v2-as-of-15:10"
    entry = log.get_trace(rep.dry_run_trace_id, DEBUGGER, include_dry_run=True)[0]
    assert entry["user_id"] == "alice" and entry["inputs"]["requested_by"] == "dana"


def test_divergences_and_answer_diff(log, snaps):
    tid = seed_trace(log, snaps)

    def drifting(req, llm, call_tool):
        llm([{"role": "user", "content": "different prompt"}])
        call_tool("delete_file", path="/x")  # not in the original
        return "Deleted it.\nDone."          # skipped search_docs/send_email, 1 llm call instead of 2

    rep = dry_run_trace(log, snaps, tid, ALICE, drifting, Spies().registry)
    kinds = [d["type"] for d in rep.divergences]
    assert "tool_not_in_original" in kinds and "llm_input_changed" in kinds
    assert kinds.count("original_tool_not_called") == 2 and "original_llm_call_not_made" in kinds
    assert rep.answer_changed and "-Sent report." in rep.answer_diff and "+Deleted it." in rep.answer_diff


def test_live_llm_gets_recorded_model_and_params(log, snaps):
    tid = seed_trace(log, snaps)
    calls = []

    def live(messages, model, params):
        calls.append((model, params))
        return "fresh"

    rep = dry_run_trace(log, snaps, tid, ALICE, agent, Spies().registry, live_llm=live)
    assert calls == [("m-1", {"temperature": 0.2, "max_tokens": 256, "seed": 7})] * 2
    assert rep.new_answer == "fresh" and rep.answer_changed


def test_original_trace_untouched_and_dry_run_flagged(log, snaps):
    tid = seed_trace(log, snaps)
    before = log.get_trace(tid, ALICE, include_dry_run=True)
    rep = dry_run_trace(log, snaps, tid, ALICE, agent, Spies().registry)
    assert log.get_trace(tid, ALICE, include_dry_run=True) == before
    new = log.get_trace(rep.dry_run_trace_id, ALICE, include_dry_run=True)
    assert new and all(s["dry_run"] for s in new) and rep.dry_run_trace_id != tid
    assert log.get_trace(rep.dry_run_trace_id, ALICE) == []  # hidden by default
    assert snaps.get_latest("s1", "alice")["version"] == 3  # no snapshot writes either
    from helpers import T0
    assert [r["trace_id"] for r in log.find_requests(ALICE, T0)] == [tid]
    assert dry_run_trace(log, snaps, tid, ALICE, agent, Spies().registry, record=False).dry_run_trace_id is None


def test_truncated_recorded_output_is_reported(db_path, snaps):
    from physarum_trace.request_log import RequestLog
    log = RequestLog(db_path, max_payload_chars=40)
    tid = seed_trace(log, snaps)
    rep = dry_run_trace(log, snaps, tid, ALICE, agent, Spies().registry)
    assert any("truncated" in w for w in rep.warnings)


def test_cli(log, snaps, db_path, capsys):
    tid = seed_trace(log, snaps)
    rc = main(["--db", str(db_path), "--trace-id", tid, "--user-id", "alice",
               "--agent", "demo_agent:agent", "--tools", "demo_agent:TOOLS"])
    report = json.loads(capsys.readouterr().out)
    assert rc == 0 and report["original_trace_id"] == tid and report["blocked_calls"][0]["tool"] == "send_email"

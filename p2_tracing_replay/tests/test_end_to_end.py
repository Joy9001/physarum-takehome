"""Capture through the real middleware chain -> find_requests -> dry_run_trace, with nothing seeded by hand."""
from datetime import datetime, timezone

from physarum_trace.context import annotate_request
from physarum_trace.dryrun import dry_run_trace

from helpers import ALICE, Spies
from test_chain import T, P, build, run


def test_captured_request_is_found_once_and_dry_runs_with_its_inputs(log, snaps):
    snaps.write("s9", "alice", [{"role": "user", "content": "as-of-request"}], "sys", 0)

    def entry():  # the agent endpoint records the business fields of its own request span
        annotate_request(inputs={"user_input": "summarize ticket 7", "session_id": "s9"},
                         outputs={"answer": "ticket 7 is a login bug"})

    resp = run(build(log, on_agent=entry), {"traceparent": f"00-{T}-{P}-01", "Authorization": "Bearer tok-alice"})
    assert resp.status_code == 200
    snaps.write("s9", "alice", [{"role": "user", "content": "CURRENT"}], "sys", 1)  # later write

    found = log.find_requests(ALICE, around=datetime.now(timezone.utc))
    assert [r["trace_id"] for r in found] == [T]  # one row per request, not one per hop
    assert found[0]["service"] == "agent"

    seen = {}

    def agent(req, llm, call_tool):
        seen["req"] = req
        return "ticket 7 is a login bug"

    rep = dry_run_trace(log, snaps, T, ALICE, agent, Spies().registry, record=False)
    req = seen["req"]
    assert req.user_input == "summarize ticket 7"
    assert req.memory_version == 1 and req.memory == [{"role": "user", "content": "as-of-request"}]
    assert rep.recorded_answer == "ticket 7 is a login bug" and not rep.answer_changed

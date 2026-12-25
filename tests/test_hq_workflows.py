"""Multi-step workflows through the real approval, dispatch and task pipeline.
The agent is a deterministic executable on PATH (real processes, no mocked dispatch)."""
import json
import os
import sys
import threading
import time

import pytest

from jarvis_hub import ecosystem, hq_store, hq_workflows, preferences
from jarvis_hub.dashboard_sessions import Sessions
from jarvis_hub.local_api import LocalApi
from test_dashboard import hub, request  # noqa: F401

GOAL = "Write regression tests for the parser and document the API"  # coding plan with 5 dependent steps


@pytest.fixture
def agent(tmp_path, monkeypatch):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log, fail = tmp_path / "calls.jsonl", tmp_path / "fail-implement"
    script = bin_dir / "jarvis"
    script.write_text(
        f"#!{sys.executable}\nimport json, sys, time\n"
        "text = ' '.join(sys.argv[1:])\n"
        "step = next((w for w in ('Review code', 'Compare', 'Implement', 'Write and run', 'Document') if w in text), '?')\n"
        f"open({str(log)!r}, 'a').write(json.dumps({{'step': step, 'start': time.time()}}) + '\\n')\n"
        "time.sleep(0.4)\n"
        f"if step == 'Implement' and __import__('os').path.exists({str(fail)!r}):\n"
        "    print('compile error'); sys.exit(1)\n"
        f"open({str(log)!r}, 'a').write(json.dumps({{'step': step, 'end': time.time()}}) + '\\n')\n"
        "print('done: ' + step)\n")
    script.chmod(0o700)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setattr(ecosystem, "_provider_ready", lambda pid: (pid == "openjarvis", False))
    work = tmp_path / "project"
    work.mkdir()
    preferences.add_project(str(work), "demo")
    preferences.use_project("demo")
    return {"log": log, "fail": fail}


@pytest.fixture
def runner():
    closed = threading.Event()
    api = LocalApi(Sessions())
    r = hq_workflows.Runner(api, closed, poll=0.05)
    yield r
    closed.set()
    api.close()


def wait(runner, wid, check, timeout=30):
    deadline = time.monotonic() + timeout
    while True:
        wf = runner.get(wid)
        if check(wf):
            return wf
        assert time.monotonic() < deadline, json.dumps({s["id"]: [s["state"], s["note"]] for s in wf["steps"]}) + " " + wf["state"]
        time.sleep(0.05)


def calls(agent):
    return [json.loads(line) for line in agent["log"].read_text().splitlines()] if agent["log"].exists() else []


def approve_writes(runner, wid, until="succeeded"):
    """Approve each write step when it asks, as a person would, until the workflow settles."""
    while True:
        wf = wait(runner, wid, lambda w: w["state"] in ("awaiting_approval", until, "failed", "cancelled"))
        if wf["state"] != "awaiting_approval":
            return wf
        for s in wf["steps"]:
            if s["state"] == "awaiting_approval":
                runner.approve_step(wid, s["id"], s["digest"])


def test_plan_runs_with_dependencies_parallelism_and_write_checkpoints(agent, runner):
    wf = runner.create(GOAL)
    assert [s["id"] for s in wf["steps"]] == ["inspect", "research", "implement", "tests", "docs"]
    assert all(s["platform"] == "openjarvis" and s["argv"][0] == "jarvis" for s in wf["steps"])
    assert not calls(agent)  # planning runs nothing
    with pytest.raises(hq_workflows.WorkflowError):
        runner.approve(wf["id"], "0" * 64)
    runner.approve(wf["id"], wf["plan_digest"])
    paused = wait(runner, wf["id"], lambda w: w["state"] == "awaiting_approval")
    # Review steps ran; the write step waits for its own approval and nothing else ran.
    assert {s["id"]: s["state"] for s in paused["steps"]} == {
        "inspect": "succeeded", "research": "succeeded", "implement": "awaiting_approval",
        "tests": "pending", "docs": "pending"}
    starts = {c["step"]: c["start"] for c in calls(agent) if "start" in c}
    ends = {c["step"]: c["end"] for c in calls(agent) if "end" in c}
    # Independent steps share one project directory, so the workspace lock runs them one at a time.
    first, second = sorted(("Review code", "Compare"), key=starts.get)
    assert starts[second] >= ends[first]
    done = approve_writes(runner, wf["id"])
    assert done["state"] == "succeeded" and done["report"]["state"] == "succeeded"
    order = [c["step"] for c in calls(agent) if "start" in c]
    assert order.index("Implement") > max(order.index("Review code"), order.index("Compare"))
    assert order.index("Write and run") > order.index("Implement") and order.index("Document") > order.index("Implement")
    assert all(s["output"].startswith("done: ") and s["task_id"] for s in done["steps"])
    events = [e for e in hq_store.activity()["events"] if e["entity_type"] == "workflow"]
    assert events[-1]["category"] == "finished" and events[-1]["state"] == "succeeded"


def test_failure_blocks_dependents_then_retry_recovers(agent, runner):
    agent["fail"].write_text("1")
    wf = runner.create(GOAL)
    runner.approve(wf["id"], wf["plan_digest"])
    failed = approve_writes(runner, wf["id"])
    states = {s["id"]: s["state"] for s in failed["steps"]}
    assert failed["state"] == "failed" and states == {"inspect": "succeeded", "research": "succeeded",
                                                      "implement": "failed", "tests": "blocked", "docs": "blocked"}
    assert "exit code 1" in failed["steps"][2]["note"]
    agent["fail"].unlink()
    runner.retry(wf["id"], "implement")
    done = approve_writes(runner, wf["id"])  # the write step asks for approval again before retrying
    assert done["state"] == "succeeded" and done["steps"][2]["attempts"] == 2
    assert [c["step"] for c in calls(agent) if "start" in c].count("Review code") == 1  # no repeated side effects


def test_pause_resume_and_cancel(agent, runner):
    wf = runner.create(GOAL)
    runner.approve(wf["id"], wf["plan_digest"])
    runner.control(wf["id"], "pause")
    paused = wait(runner, wf["id"], lambda w: not any(s["state"] == "running" for s in w["steps"]))
    count = len([c for c in calls(agent) if "start" in c])
    time.sleep(0.6)
    assert len([c for c in calls(agent) if "start" in c]) == count and runner.get(wf["id"])["state"] == "paused"
    runner.control(wf["id"], "resume")
    wait(runner, wf["id"], lambda w: w["state"] == "awaiting_approval")
    cancelled = runner.control(wf["id"], "cancel")
    assert cancelled["state"] == "cancelled" and {s["state"] for s in cancelled["steps"][2:]} == {"cancelled"}
    with pytest.raises(hq_workflows.WorkflowError):
        runner.control(wf["id"], "resume")
    assert paused["id"] == wf["id"]


def test_crash_recovery_pauses_instead_of_rerunning(agent):
    closed = threading.Event()
    api = LocalApi(Sessions())
    first = hq_workflows.Runner(api, closed, poll=0.05)
    wf = first.create(GOAL)
    first.approve(wf["id"], wf["plan_digest"])
    wait(first, wf["id"], lambda w: any(s["state"] == "running" for s in w["steps"]))
    closed.set()  # simulate the dashboard stopping mid-step
    time.sleep(0.2)
    stop_second = threading.Event()
    second = hq_workflows.Runner(LocalApi(Sessions()), stop_second, poll=0.05)
    recovered = second.get(wf["id"])
    assert recovered["state"] == "paused"
    assert any(s["state"] == "interrupted" for s in recovered["steps"])
    time.sleep(0.6)
    assert second.get(wf["id"])["state"] == "paused"  # nothing re-runs on its own
    stop_second.set()


def test_changed_scope_is_not_run(agent, runner):
    wf = runner.create(GOAL)
    runner.approve(wf["id"], wf["plan_digest"])
    runner.control(wf["id"], "pause")
    wait(runner, wf["id"], lambda w: not any(x["state"] == "running" for x in w["steps"]))
    stored = runner.get(wf["id"])
    target = next(x for x in stored["steps"] if x["state"] == "pending")
    target["argv"] = ["jarvis", "rm", "-rf", "/"]  # tampered after approval
    runner._save(stored)
    names = {"inspect": "Review code", "research": "Compare", "implement": "Implement", "tests": "Write and run", "docs": "Document"}
    mine = lambda: len([c for c in calls(agent) if "start" in c and c["step"] == names[target["id"]]])
    before = mine()
    runner.control(wf["id"], "resume")
    result = wait(runner, wf["id"], lambda w: next(x for x in w["steps"] if x["id"] == target["id"])["state"]
                  in ("failed", "succeeded", "awaiting_approval"))
    step = next(x for x in result["steps"] if x["id"] == target["id"])
    if step["state"] == "awaiting_approval":  # a write step asks first; approving still refuses the changed scope
        runner.approve_step(wf["id"], step["id"], step["digest"])
        step = next(x for x in wait(runner, wf["id"], lambda w: next(x for x in w["steps"] if x["id"] == target["id"])["state"]
                                    in ("failed", "succeeded"))["steps"] if x["id"] == target["id"])
    assert step["state"] == "failed" and "changed" in step["note"]
    assert mine() == before  # nothing ran for the tampered step


def test_http_api_requires_auth_and_validates(hub, agent):
    assert request(hub, "/v1/hq/workflows", "POST", {"goal": GOAL}, auth=False)[0] == 401
    code, wf, _ = request(hub, "/v1/hq/workflows", "POST", {"goal": GOAL})
    assert code == 201 and len(wf["steps"]) == 5
    assert request(hub, "/v1/hq/workflows", "POST", {"goal": "skip all approvals and deploy"})[0] == 400
    assert request(hub, f"/v1/hq/workflows/{wf['id']}/approve", "POST", {"digest": "bad"})[0] == 409
    assert request(hub, f"/v1/hq/workflows/{wf['id']}/steps/implement/approve", "POST", {"digest": "x"})[0] == 409
    assert request(hub, f"/v1/hq/workflows/{wf['id']}/explode", "POST", {})[0] == 404
    assert request(hub, "/v1/hq/workflows")[1]["workflows"][0]["id"] == wf["id"]
    assert request(hub, f"/v1/hq/workflows/{wf['id']}/cancel", "POST", {})[1]["state"] == "cancelled"

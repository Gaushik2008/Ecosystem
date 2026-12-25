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
    r.stop()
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
    assessment = done["report"]["assessment"]
    assert assessment["verdict"] == "satisfied" and len(assessment["requirements"]) == 5
    assert all(r["evidence"]["task_id"] and r["evidence"]["output_sha256"] for r in assessment["requirements"])
    trace = runner.trace(wf["id"])
    assert trace["assessment"] == assessment and trace["events"][-1]["category"] == "finished"
    order = [c["step"] for c in calls(agent) if "start" in c]
    assert order.index("Implement") > max(order.index("Review code"), order.index("Compare"))
    assert order.index("Write and run") > order.index("Implement") and order.index("Document") > order.index("Implement")
    assert all(s["output"].startswith("done: ") and s["task_id"] for s in done["steps"])
    events = [e for e in hq_store.activity()["events"] if e["entity_type"] == "workflow"]
    assert events[-1]["category"] == "finished" and events[-1]["state"] == "succeeded"


def test_assessor_judges_recorded_evidence_not_the_executor():
    from jarvis_hub import assessor
    wf = {"steps": [{"id": n, "task": n, "criterion": "c", "state": "succeeded", "task_id": n} for n in "abcd"]}
    ledger = {"a": {"state": "succeeded", "exit_code": 0, "output": "ok"},
              "b": {"state": "succeeded", "exit_code": 0, "output": " "},
              "c": {"state": "interrupted", "output": "half"}}
    result = assessor.assess(wf, ledger.get)
    assert [r["verdict"] for r in result["requirements"]] == ["satisfied", "unmet", "unknown", "unknown"]
    assert result["verdict"] == "unmet" and result["requirements"][3]["evidence"] is None
    assert assessor.assess({"steps": wf["steps"][:1]}, ledger.get)["verdict"] == "satisfied"
    assert assessor.assess({"steps": wf["steps"][2:]}, ledger.get)["verdict"] == "unknown"


def test_workflow_fails_when_the_evidence_does_not_support_it(agent, runner, monkeypatch):
    real = hq_workflows.assessor.assess
    hidden = []
    monkeypatch.setattr(hq_workflows.assessor, "assess", lambda wf, detail: real(
        wf, lambda tid: None if tid in hidden else detail(tid)))
    wf = runner.create(GOAL)
    runner.approve(wf["id"], wf["plan_digest"])
    wait(runner, wf["id"], lambda w: w["steps"][0]["state"] == "succeeded")
    hidden.append(runner.get(wf["id"])["steps"][0]["task_id"])  # the ledger lost this step's record
    done = approve_writes(runner, wf["id"])
    assert done["state"] == "failed" and done["report"]["assessment"]["verdict"] == "unknown"
    assert done["steps"][0]["state"] == "failed" and done["steps"][0]["note"].startswith("Assessment:")
    hidden.clear()
    runner.retry(wf["id"], "inspect")  # the unsupported step can be run again
    assert approve_writes(runner, wf["id"])["state"] == "succeeded"


def test_one_workflow_at_a_time_and_nothing_starts_under_resource_pressure(agent, runner, monkeypatch):
    from jarvis_hub import jarvis_health
    monkeypatch.setattr(jarvis_health, "pressure", lambda *a, **k: "Waiting for memory: less than 1024 MB is free.")
    first, second = runner.create(GOAL), runner.create(GOAL)
    runner.approve(first["id"], first["plan_digest"])
    waiting = wait(runner, first["id"], lambda w: w["steps"][0]["note"].startswith("Waiting for memory"))
    time.sleep(0.4)
    assert not calls(agent) and waiting["state"] == "running"  # visible reason, nothing ran
    runner.approve(second["id"], second["plan_digest"])
    monkeypatch.setattr(jarvis_health, "pressure", lambda *a, **k: None)
    from jarvis_hub import inference
    chat_done, chat_on = threading.Event(), threading.Event()

    def chat():  # a chat reply is being generated: it holds the shared inference slot
        with inference.slot("chat"):
            chat_on.set()
            chat_done.wait(30)
    threading.Thread(target=chat, daemon=True).start()
    assert chat_on.wait(5)
    runner.wake.set()
    note = "Waiting for the model: a chat reply is using it."
    wait(runner, first["id"], lambda w: note in (w["steps"][0]["note"], runner.get(second["id"])["steps"][0]["note"]))
    assert not calls(agent)  # the step's task is queued, the agent has not been launched
    chat_done.set()
    running = lambda w: any(s["state"] == "running" for s in w["steps"])
    deadline = time.monotonic() + 30
    while not (running(runner.get(first["id"])) or running(runner.get(second["id"]))):
        assert time.monotonic() < deadline
        time.sleep(0.02)
    with runner.lock:  # a consistent look at both: whichever started, the other one queues
        idle = [w for w in (runner.get(first["id"]), runner.get(second["id"])) if not running(w)]
    assert len(idle) == 1 and all(s["state"] == "pending" for s in idle[0]["steps"])
    wait(runner, first["id"], lambda w: w["state"] == "awaiting_approval")
    wait(runner, second["id"], lambda w: w["state"] == "awaiting_approval")  # then the other gets its turn
    assert len([c for c in calls(agent) if "start" in c]) == 4


def test_pressure_thresholds():
    import importlib
    from jarvis_hub import jarvis_health
    pressure = importlib.reload(jarvis_health).pressure  # the real function, not the test default
    ok = {"memory": {"available_bytes": 4 * 2**30}, "load_average": [3.0], "cpu_count": 8}
    assert pressure(ok) is None
    assert "memory" in pressure({**ok, "memory": {"available_bytes": 500 * 2**20}})
    assert "processor" in pressure({**ok, "load_average": [20.0]})
    assert pressure({"memory": None, "load_average": None, "cpu_count": None}) is None  # unknown never blocks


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
    first.stop()
    stop_second = threading.Event()
    second = hq_workflows.Runner(LocalApi(Sessions()), stop_second, poll=0.05)
    recovered = second.get(wf["id"])
    assert recovered["state"] == "paused"
    assert any(s["state"] == "interrupted" for s in recovered["steps"])
    time.sleep(0.6)
    assert second.get(wf["id"])["state"] == "paused"  # nothing re-runs on its own
    stop_second.set()
    second.stop()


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


def test_stop_ends_the_scheduler_and_step_threads_before_returning(agent):
    closed = threading.Event()
    r = hq_workflows.Runner(LocalApi(Sessions()), closed, poll=0.05)
    wf = r.create(GOAL)
    r.approve(wf["id"], wf["plan_digest"])
    wait(r, wf["id"], lambda w: any(s["state"] == "running" for s in w["steps"]))
    closed.set()
    r.stop()
    assert not r.thread.is_alive() and not any(t.is_alive() for t in r.workers.values())
    before = r.get(wf["id"])["updated_at"], len(calls(agent))
    time.sleep(1.2)
    assert (r.get(wf["id"])["updated_at"], len([c for c in calls(agent) if "start" in c])) == (before[0], 1)  # nothing is saved or started later

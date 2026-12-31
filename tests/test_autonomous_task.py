"""Real loopback API / approval broker / scratch file execution; model and desktop are fixtures."""
import json
import os
import sys
import time
import threading

import pytest
from jarvis_hub import screen
from jarvis_hub.computer_use import autonomy, desktop
from test_dashboard import hub, request, _shot  # noqa: F401


@pytest.fixture(autouse=True)
def _umask_for_private_workspaces():
    # Workspace policy rejects group/world-writable directories; do not depend on
    # the developer's shell umask (0002 on some desktops) for tmp_path fixtures.
    previous = os.umask(0o022)
    try:
        yield
    finally:
        os.umask(previous)


def api(hub, path, data=None):
    code, body, _ = request(hub, "/v1/computer-task" + path, "GET" if data is None else "POST", data)
    assert code < 300, (code, body)
    return body


def planner(hub, *steps):
    calls = []
    pending = iter(steps)
    def reply(goal, catalog, history, observation, stop):
        calls.append((goal, history, observation))
        return json.dumps(next(pending))
    hub.computer_task.planner = reply
    return calls


def action(tool, arguments):
    return {"kind": "action", "tool": tool, "arguments": arguments, "reason": "perform the requested step"}


def wait(hub, task_id):
    for _ in range(200):
        value = api(hub, "/" + task_id)
        if value["state"] != "running":
            return value
        time.sleep(.02)
    pytest.fail("operation did not finish")


def run_step(hub, task_id):
    row = api(hub, "/" + task_id + "/step", {})
    assert row["state"] == "awaiting_approval", row
    api(hub, "/" + task_id + "/approve", {"scope_digest": row["approval"]["scope_digest"]})
    return wait(hub, task_id)


def test_create_verify_and_complete_real_file(hub, tmp_path):
    target = tmp_path / "agent-result.txt"
    calls = planner(hub, action("filesystem.create", {"path": str(target), "content": "verified example"}),
                    action("filesystem.read", {"path": str(target)}),
                    {"kind": "done", "reason": "Read back the expected content."})
    assert request(hub, "/v1/computer-task/start", "POST", {"goal": "write sample"}, auth=False)[0] == 401
    task_id = api(hub, "/start", {"goal": "Create and verify the sample file"})["id"]
    row = api(hub, "/" + task_id + "/step", {})
    assert row["state"] == "awaiting_approval" and not target.exists()
    assert request(hub, "/v1/computer-task/" + task_id + "/approve", "POST", {"scope_digest": "0"*64})[0] == 409
    assert not target.exists()
    api(hub, "/" + task_id + "/approve", {"scope_digest": row["approval"]["scope_digest"]})
    row = wait(hub, task_id)
    assert row["history"][0]["ok"] and target.read_text() == "verified example"
    row = run_step(hub, task_id)
    assert row["history"][-1]["ok"] and "verified example" in row["history"][-1]["observation"]
    result = api(hub, "/" + task_id + "/step", {})
    assert result["state"] == "completed" and result["steps"] == 2
    assert "verified example" in calls[-1][1][-1]["observation"]


def test_failed_command_is_observed_and_never_declared_done(hub, tmp_path):
    planner(hub, action("terminal.exec", {"argv": [sys.executable, "-c", "raise SystemExit(7)"], "cwd": str(tmp_path)}),
            {"kind": "done", "reason": "pretend success"})
    tid = api(hub, "/start", {"goal": "Run a harmless failing command"})["id"]
    row = run_step(hub, tid)
    assert row["history"][-1]["ok"] is False
    assert api(hub, "/" + tid + "/step", {})["state"] == "blocked"


def test_failed_command_replans_to_real_verification(hub, tmp_path):
    target = tmp_path / "existing.txt"
    target.write_text("known")
    calls = planner(hub, action("terminal.exec", {"argv": [sys.executable, "-c", "raise SystemExit(2)"], "cwd": str(tmp_path)}),
                    action("filesystem.read", {"path": str(target)}),
                    {"kind": "done", "reason": "Read verified existing file."})
    tid = api(hub, "/start", {"goal": "Check the existing file"})["id"]
    run_step(hub, tid)
    run_step(hub, tid)
    assert calls[1][1][-1]["ok"] is False
    assert api(hub, "/" + tid + "/step", {})["state"] == "completed"


def test_repeated_mutation_blocked_and_readable_verification_can_repeat(hub, tmp_path):
    p = tmp_path / "repeat.txt"
    p.write_text("before")
    read = action("filesystem.read", {"path": str(p)})
    edit = action("filesystem.edit", {"path": str(p), "old_text": "before", "new_text": "after"})
    planner(hub, read, edit, read, edit)
    tid = api(hub, "/start", {"goal": "Edit then verify"})["id"]
    for _ in range(3):
        run_step(hub, tid)
    assert p.read_text() == "after"
    row = api(hub, "/" + tid + "/step", {})
    assert row["state"] == "blocked" and "repeated" in row["reason"]


def test_cancel_denies_pending_operation_and_emergency_stops(hub, tmp_path):
    p = tmp_path / "not-created"
    planner(hub, action("filesystem.create", {"path": str(p), "content": "never"}))
    tid = api(hub, "/start", {"goal": "Create file"})["id"]
    row = api(hub, "/" + tid + "/step", {})
    assert api(hub, "/" + tid + "/cancel", {})["state"] == "cancelled"
    assert request(hub, "/v1/computer-task/" + tid + "/approve", "POST", {"scope_digest": row["approval"]["scope_digest"]})[0] == 409
    assert not p.exists()
    assert request(hub, "/v1/tools/emergency-stop", "POST", {})[0] == 200
    assert request(hub, "/v1/computer-task/start", "POST", {"goal": "Do something"})[0] == 409


@pytest.mark.parametrize("raw", [
    '{"kind":"action","tool":"desktop.key","arguments":{"keys":"Return"},"reason":"unsafe global focus"}',
    '{"kind":"done","kind":"action","reason":"ambiguous"}',
    '{"kind":"done","reason":"ok","approval":true}',
    'not json',
])
def test_strict_planner_output(raw):
    with pytest.raises(Exception):
        autonomy.parse_plan(raw)


def test_live_stale_frame_replans_before_desktop_click(hub, monkeypatch):
    pytest.importorskip("PIL")
    monkeypatch.setattr(desktop, "_scoped_node", lambda _: object())
    monkeypatch.setattr(screen, "read_text", lambda _: ("A sufficiently long page of readable text", 95))
    screen.set_enabled(True)
    lease = screen.live_start()["id"]
    try:
        target = {"window_id": "atspi:0:0", "application": "Demo", "title": "Demo",
                  "pid": 100, "element_path": [0], "role": "push button", "name": "Test"}
        planner(hub, action("desktop.target_click", target))
        tid = api(hub, "/start", {"goal": "Click the Test button", "lease": lease})["id"]
        first = screen.live_frame(lease, _shot("First screen"))["id"]
        row = api(hub, "/" + tid + "/step", {"frame": first})
        assert row["state"] == "awaiting_approval", row
        second = screen.live_frame(lease, _shot("Changed screen"))["id"]
        row = api(hub, "/" + tid + "/approve", {"scope_digest": row["approval"]["scope_digest"], "frame": second})
        assert row["state"] == "ready" and row["run_id"] is None
        screen.live_stop(lease)
        assert api(hub, "/" + tid)["state"] == "cancelled"
    finally:
        screen.forget()


def test_local_planner_requests_json_and_attaches_only_supplied_image(monkeypatch):
    seen = {}
    def reply(messages, emit, stop, max_tokens, *, json_mode=False):
        seen.update(messages=messages, json_mode=json_mode)
        emit('{"kind":"blocked","reason":"fixture"}')
    monkeypatch.setattr(autonomy.dashboard_chat, "stream_reply", reply)
    assert autonomy.local_plan("inspect", [], [], {"image": "fixture", "text": "untrusted"}, threading.Event()).startswith("{")
    assert seen["json_mode"] and seen["messages"][-1]["images"] == ["fixture"]
    assert "UNTRUSTED DATA" in seen["messages"][0]["content"]


def test_managed_browser_click_scroll_type_and_verify_through_broker(hub, monkeypatch):
    """Protocol-level browser fixture; real scoped approvals and task runner."""
    manager = hub.tools.engine.browser_manager
    events = []
    monkeypatch.setattr(manager, "tab_origin", lambda _: {"tab_id": "testtab", "origin": "https://example.invalid", "url": "https://example.invalid/"})
    monkeypatch.setattr(manager, "click", lambda op, ctx: events.append(("click", op.arguments["selector"])) or {"clicked": True})
    monkeypatch.setattr(manager, "type_text", lambda op, ctx: events.append(("type", op.arguments["text"])) or {"typed": True})
    monkeypatch.setattr(manager, "scroll", lambda op, ctx: events.append(("scroll", op.arguments["direction"])) or {"scrolled": True})
    monkeypatch.setattr(manager, "inspect", lambda op, ctx: {"text": "Fixture form reviewed", "untrusted": True})
    planner(hub, action("browser.click", {"selector": "#field", "tab_id": "testtab"}),
            action("browser.type", {"selector": "#field", "tab_id": "testtab", "text": "sample"}),
            action("browser.scroll", {"direction": "down", "tab_id": "testtab"}),
            action("browser.inspect", {"tab_id": "testtab"}),
            {"kind": "done", "reason": "Fixture result inspected"})
    tid = api(hub, "/start", {"goal": "Fill and inspect fixture",})["id"]
    for _ in range(4):
        row = run_step(hub, tid)
        assert row["history"][-1]["ok"], row
    assert events == [("click", "#field"), ("type", "sample"), ("scroll", "down")]
    assert row["history"][-1]["mutating"] is False
    assert api(hub, "/" + tid + "/step", {})["state"] == "completed"


def test_scoped_desktop_target_rechecked_and_text_verified(monkeypatch):
    from types import SimpleNamespace
    from jarvis_hub.computer_use.contracts import ToolContext, ToolError
    text = []
    class Field:
        def get_role_name(self): return "entry"
        def get_name(self): return "Message"
        def get_state_set(self): return SimpleNamespace(contains=lambda _: True)
        def get_editable_text_iface(self): return self
        def set_text_contents(self, value): text[:] = [value]; return True
        def get_text_iface(self): return self
        def get_text(self, *_): return text[0]
    node = Field()
    window = SimpleNamespace(get_child_at_index=lambda index: node)
    identity = {"window_id": "atspi:0:0", "application": "Demo", "title": "Demo", "pid": 12}
    monkeypatch.setattr(desktop, "_window_identity", lambda _: (window, identity))
    monkeypatch.setattr(desktop, "Atspi", SimpleNamespace(StateType=SimpleNamespace(SHOWING=1, ENABLED=2)))
    args = {**identity, "element_path": [0], "role": "entry", "name": "Message", "text": "safe fixture"}
    op = desktop._prep_target(args, True)
    ctx = ToolContext("fixture", threading.Event(), lambda *a: None, lambda *a: None, lambda: False)
    assert desktop._exec_target_type(op, ctx)["verified"]
    assert text == ["safe fixture"]
    identity["pid"] = 13
    with pytest.raises(ToolError):
        desktop._exec_target_type(op, ctx)
    assert text == ["safe fixture"]


def test_cancel_during_planning_never_creates_an_approval(hub, tmp_path):
    entered, release = threading.Event(), threading.Event()
    target = tmp_path / "never-written"
    def slow_plan(goal, catalog, history, observation, stop):
        entered.set()
        release.wait(2)
        return json.dumps(action("filesystem.create", {"path": str(target), "content": "do not write"}))
    hub.computer_task.planner = slow_plan
    tid = hub.computer_task.start("Create a harmless fixture")["id"]
    results = []
    worker = threading.Thread(target=lambda: results.append(hub.computer_task.step(tid)))
    worker.start()
    assert entered.wait(1)
    assert hub.computer_task.cancel(tid)["state"] == "cancelled"
    release.set()
    worker.join(2)
    assert results[0]["state"] == "cancelled"
    assert hub.tools.list_approvals()["approvals"] == []
    assert not target.exists()



def background_result(hub, tid):
    for _ in range(150):
        row = api(hub, "/" + tid)
        if row["state"] in autonomy.TERMINAL:
            return row
        time.sleep(.05)
    pytest.fail("background task did not finish")


def test_unattended_real_file_without_approval_clicks(hub, tmp_path):
    folder = tmp_path / "workspace"
    folder.mkdir()
    (folder / "source.txt").write_text("sample evidence")
    planner(hub, action("filesystem.list", {"path": str(folder)}),
            action("filesystem.read", {"path": "source.txt"}),
            action("filesystem.create", {"path": "report.md", "content": "sample report"}),
            action("filesystem.read", {"path": "report.md"}),
            {"kind": "done", "reason": "Report read and verified."})
    start = api(hub, "/start", {"goal": "Create report", "mode": "unattended",
                               "workspace": str(folder), "policy_confirmed": True})
    assert start["background"]
    # No step, approve, or status requests while the worker runs.
    deadline = time.monotonic() + 6
    while hub.computer_task.task.state not in autonomy.TERMINAL and time.monotonic() < deadline:
        time.sleep(.05)
    row = background_result(hub, start["id"])
    assert row["state"] == "completed", row
    assert (folder / "report.md").read_text() == "sample report"
    assert all(h["authorization"] == "policy" and h["ok"] for h in row["history"])
    approvals = hub.tools.list_approvals()["approvals"]
    assert len(approvals) == 4 and all(a["state"] == "consumed" for a in approvals)


def test_smart_requires_confirmation_and_sensitive_actions(hub, tmp_path):
    folder = tmp_path / "workspace"
    folder.mkdir()
    assert request(hub, "/v1/computer-task/start", "POST",
                   {"goal": "test", "mode": "smart"})[0] == 403
    planner(hub, action("filesystem.create", {"path": "new.txt", "content": "new"}),
            action("terminal.exec", {"argv": [sys.executable, "-c", "print(1)"], "cwd": str(folder)}))
    tid = api(hub, "/start", {"goal": "Create then run command", "mode": "smart",
                             "workspace": str(folder), "policy_confirmed": True})["id"]
    assert api(hub, "/" + tid + "/step", {})["state"] == "running"
    row = wait(hub, tid)
    assert row["history"][0]["authorization"] == "policy"
    row = api(hub, "/" + tid + "/step", {})
    assert row["state"] == "awaiting_approval" and row["proposal"]["tool"] == "terminal.exec"
    api(hub, "/" + tid + "/cancel", {})


@pytest.mark.parametrize("kind", ["escape", "overwrite", "symlink", "hardlink", "terminal", "hidden", "secret"])
def test_unattended_rejects_outside_or_unsafe_operation(hub, tmp_path, kind):
    folder = tmp_path / "workspace"
    folder.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_text("untouched")
    (folder / "existing.txt").write_text("original")
    (folder / "link.txt").symlink_to(outside)
    import os
    os.link(outside, folder / "hard.txt")
    plans = {
        "escape": action("filesystem.create", {"path": str(outside), "content": "bad"}),
        "overwrite": action("filesystem.create", {"path": "existing.txt", "content": "bad", "overwrite": True}),
        "symlink": action("filesystem.read", {"path": "link.txt"}),
        "hardlink": action("filesystem.read", {"path": "hard.txt"}),
        "terminal": action("terminal.exec", {"argv": ["true"], "cwd": str(folder)}),
        "hidden": action("filesystem.create", {"path": ".hidden.txt", "content": "bad"}),
        "secret": action("filesystem.create", {"path": "api_key.txt", "content": "bad"}),
    }
    planner(hub, plans[kind], {"kind": "done", "reason": "not really done"})
    tid = api(hub, "/start", {"goal": "test boundary", "mode": "unattended",
                             "workspace": str(folder), "policy_confirmed": True})["id"]
    row = background_result(hub, tid)
    assert row["state"] == "blocked", row
    assert outside.read_text() == "untouched" and (folder / "existing.txt").read_text() == "original"
    assert not (folder / ".hidden.txt").exists() and not (folder / "api_key.txt").exists()


def test_unattended_must_verify_created_file(hub, tmp_path):
    folder = tmp_path / "workspace"
    folder.mkdir()
    planner(hub, action("filesystem.create", {"path": "report.txt", "content": "report"}),
            action("filesystem.list", {"path": str(folder)}),
            {"kind": "done", "reason": "not read back"})
    tid = api(hub, "/start", {"goal": "test verification", "mode": "unattended",
                             "workspace": str(folder), "policy_confirmed": True})["id"]
    assert background_result(hub, tid)["state"] == "blocked"


def test_unattended_cancellation_during_planning(hub, tmp_path):
    folder = tmp_path / "workspace"
    folder.mkdir()
    entered, release = threading.Event(), threading.Event()
    def slow(*args):
        entered.set()
        release.wait(2)
        return json.dumps(action("filesystem.create", {"path": "never.txt", "content": "never"}))
    hub.computer_task.planner = slow
    tid = api(hub, "/start", {"goal": "create", "mode": "unattended",
                             "workspace": str(folder), "policy_confirmed": True})["id"]
    assert entered.wait(2)
    assert api(hub, "/" + tid + "/cancel", {})["state"] == "cancelled"
    release.set()
    time.sleep(.1)
    assert not (folder / "never.txt").exists()
    assert hub.tools.list_approvals()["approvals"] == []


def test_grant_cannot_be_redirected_by_workspace_replacement(hub, tmp_path):
    from jarvis_hub.computer_use.task_policy import TaskPolicy
    from jarvis_hub.computer_use.contracts import ToolContext, ToolError
    folder = tmp_path / "workspace"
    folder.mkdir()
    policy = TaskPolicy.grant("unattended", str(folder), True)
    op = policy.prepare(hub.tools.engine, action("filesystem.create", {"path": "report.txt", "content": "safe"}))
    folder.rename(tmp_path / "original")
    folder.mkdir()
    ctx = ToolContext("fixture", threading.Event(), lambda *a: None, lambda *a: None, lambda: False)
    result = hub.tools.engine.execute(op, ctx)
    assert not result["ok"]
    assert not (folder / "report.txt").exists()
    assert not (tmp_path / "original" / "report.txt").exists()
    with pytest.raises(ToolError):
        TaskPolicy.grant("unattended", str(tmp_path / "missing"), True)

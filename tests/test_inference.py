"""One inference at a time: the shared slot used by chat replies and agent launches."""
import os
import subprocess
import sys
import threading
import time

import pytest

from jarvis_hub import dashboard_chat, inference
from jarvis_hub.dashboard_sessions import Sessions
from jarvis_hub.dispatch import LaunchPlan, run_plan


def until(check, timeout=10):
    deadline = time.monotonic() + timeout
    while not check():
        assert time.monotonic() < deadline, "condition not reached"
        time.sleep(0.01)


@pytest.fixture
def held():
    """Hold the slot as another request would; release() frees it."""
    release, entered = threading.Event(), threading.Event()

    def hold(kind="agent"):
        def body():
            with inference.slot(kind, "holder"):
                entered.set()
                release.wait(30)
        thread = threading.Thread(target=body, daemon=True)
        thread.start()
        assert entered.wait(5)
        return thread
    hold.release = release.set
    yield hold
    release.set()
    until(lambda: inference.status()["active"] is None)


def test_exclusive_first_come_first_served_and_never_starved():
    order, inside, peak = [], [0], [0]
    gate = threading.Lock()

    def work(n):
        with inference.slot("agent", str(n)):
            with gate:
                inside[0] += 1
                peak[0] = max(peak[0], inside[0])
                order.append(n)
            time.sleep(0.02)
            with gate:
                inside[0] -= 1

    with inference.slot("chat"):
        threads = []
        for n in range(8):  # queue in a known order while the slot is held
            threads.append(threading.Thread(target=work, args=(n,)))
            threads[-1].start()
            until(lambda: len(inference.status()["waiting"]) == n + 1)
        status = inference.status()
        assert status["active"]["kind"] == "chat" and status["waiting"][0]["reason"] == \
            "Waiting for the model: a chat reply is using it."
    for thread in threads:
        thread.join(10)
    assert order == list(range(8)) and peak[0] == 1
    assert inference.status() == {"version": 1, "limit": 1, "active": None, "waiting": []}


def test_cancel_timeout_and_errors_release_the_slot(held):
    held("chat")
    cancel = threading.Event()
    seen, errors = [], []

    def waiter():
        try:
            with inference.slot("agent", cancelled=cancel.is_set, waiting=seen.append):
                errors.append("entered")
        except inference.Cancelled:
            errors.append("cancelled")
    thread = threading.Thread(target=waiter)
    thread.start()
    until(lambda: seen)
    cancel.set()
    thread.join(5)
    assert errors == ["cancelled"] and inference.status()["waiting"] == []
    started = time.monotonic()
    with pytest.raises(inference.Timeout):
        with inference.slot("agent", timeout=0.2):
            pass
    assert time.monotonic() - started < 2 and inference.status()["waiting"] == []
    held.release()
    with pytest.raises(RuntimeError):
        with inference.slot("agent"):
            raise RuntimeError("model crashed")
    with inference.slot("agent", timeout=1):  # free again after the error
        pass


def test_other_processes_share_the_slot_and_a_crash_frees_it():
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(sys.path)}
    code = ("import sys\nfrom jarvis_hub import inference\n"
            "with inference.slot('agent'):\n    print('held', flush=True)\n    sys.stdin.read()\n")
    proc = subprocess.Popen([sys.executable, "-c", code], env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    try:
        assert proc.stdout.readline().strip() == "held"
        assert inference.status()["active"]["kind"] == "other"
        with pytest.raises(inference.Timeout):
            with inference.slot("chat", timeout=0.3):
                pass
        proc.kill()  # a crashed holder: the kernel drops its lock
        proc.wait(5)
        with inference.slot("chat", timeout=5):
            assert inference.status()["active"]["kind"] == "chat"
    finally:
        proc.kill()


def test_a_program_started_by_the_holder_does_not_wait_for_its_parent(held, monkeypatch):
    held("agent")
    monkeypatch.setenv(inference.HELD_ENV, "1")
    with inference.slot("agent", timeout=0.2):
        pass


def script(tmp_path, cancelled=None):
    marker = tmp_path / "ran"
    plan = LaunchPlan("test", "headless", argv=[sys.executable, "-c",
                      f"import os; open({str(marker)!r}, 'w').write(os.environ.get('JARVIS_HUB_INFERENCE_HELD', '')); print('done')"])
    plan.cancelled = cancelled
    return plan, marker


def test_agent_launch_waits_for_chat_then_runs(held, tmp_path):
    held("chat")
    plan, marker = script(tmp_path)
    results = []
    thread = threading.Thread(target=lambda: results.append(run_plan(plan, cwd=str(tmp_path), timeout=20)))
    thread.start()
    until(lambda: inference.waiting_reason("agent"))
    time.sleep(0.3)
    assert not marker.exists()  # nothing was launched while the chat reply held the model
    held.release()
    thread.join(20)
    assert results[0].ok and marker.read_text() == "1"  # and the launched program is marked as part of the holder


def test_queued_agent_launch_can_be_cancelled_or_time_out_without_running(held, tmp_path):
    held("chat")
    cancel = threading.Event()
    plan, marker = script(tmp_path, cancel.is_set)
    results = []
    thread = threading.Thread(target=lambda: results.append(run_plan(plan, cwd=str(tmp_path), timeout=20)))
    thread.start()
    until(lambda: inference.waiting_reason("agent"))
    cancel.set()
    thread.join(5)
    assert results[0].cancelled and results[0].error_code == "cancelled"
    timed = run_plan(script(tmp_path)[0], cwd=str(tmp_path), timeout=0.3)
    assert timed.error_code == "execution_timeout" and "waiting for the model" in timed.note
    assert not marker.exists() and inference.status()["waiting"] == []


def test_chat_waits_for_an_agent_shows_why_and_stop_cancels_the_wait(held, monkeypatch):
    calls = []

    def reply(context, emit, stop):
        calls.append(1)
        emit("hello")
        return "fake-model"
    monkeypatch.setattr(dashboard_chat, "stream_reply", reply)
    held("agent")
    sessions = Sessions()
    sid = sessions.create()["id"]
    turn = lambda: sessions.get(sid)["turns"][-1]
    sessions.submit(sid, "hi", "chat")
    until(lambda: turn().get("waiting"))
    assert turn()["waiting"] == "Waiting for the model: an agent task is using it." and not calls
    sessions.stop(sid, turn()["id"])  # Stop works while queued
    until(lambda: turn()["state"] == "cancelled")
    assert not calls and "waiting" not in turn() and inference.status()["waiting"] == []
    sessions.submit(sid, "again", "chat")
    until(lambda: turn().get("waiting"))
    held.release()
    until(lambda: turn()["state"] == "succeeded")
    assert turn()["output"] == "hello" and calls == [1] and "waiting" not in turn()
    sessions.close()


def test_shutdown_releases_a_queued_chat(held, monkeypatch):
    monkeypatch.setattr(dashboard_chat, "stream_reply", lambda *a: "never")
    held("agent")
    sessions = Sessions()
    sid = sessions.create()["id"]
    sessions.submit(sid, "hi", "chat")
    until(lambda: inference.status()["waiting"])
    sessions.close()
    until(lambda: inference.status()["waiting"] == [])


from test_dashboard import hub, request  # noqa: E402,F401


def test_status_endpoint_requires_auth_and_reports_the_queue(hub, held):
    assert request(hub, "/v1/inference", auth=False)[0] == 401
    assert request(hub, "/v1/inference")[1] == {"version": 1, "limit": 1, "active": None, "waiting": []}
    held("agent")
    active = request(hub, "/v1/inference")[1]["active"]
    assert active["kind"] == "agent" and active["label"] == "holder"
    assert request(hub, "/v1/hq")[0] == 200  # non-inference requests are not blocked


def test_lease_holds_the_slot_for_an_outside_client_until_release_expiry_or_shutdown():
    import threading
    first = inference.lease("DO.IT chat", wait=1)
    assert first and inference.status()["active"]["label"] == "DO.IT chat"
    assert inference.lease("second", wait=0.2) is None  # busy: the second client is told, not started
    with pytest.raises(inference.Timeout):
        with inference.slot("agent", timeout=0.2):
            pass
    assert inference.release(first) is True and inference.release("0" * 32) is False
    with inference.slot("agent", timeout=2):  # free again
        pass
    crashed = inference.lease("crashed client", wait=1, ttl=0.3)  # never released: it expires by itself
    assert crashed
    with inference.slot("agent", timeout=3):
        pass
    closed = threading.Event()
    assert inference.lease("at shutdown", wait=1, closed=closed)
    closed.set()
    with inference.slot("agent", timeout=3):
        pass


def test_a_renewed_lease_outlives_its_ttl_and_still_expires_when_renewals_stop():
    long_reply = inference.lease("long DO.IT reply", wait=1, ttl=0.6)
    assert long_reply
    for _ in range(4):  # 1.2 s of renewals: twice the ttl
        time.sleep(0.3)
        assert inference.renew(long_reply) is True
    assert inference.status()["active"]["label"] == "long DO.IT reply"
    with inference.slot("agent", timeout=3):  # the client stopped renewing (crashed): it expires
        pass
    assert inference.renew(long_reply) is False and inference.renew("0" * 32) is False

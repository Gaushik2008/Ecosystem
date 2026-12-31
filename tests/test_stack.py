import pytest
import socket
import sys
import time

from jarvis_hub import stack
from jarvis_hub.stack import Service


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def http_service(name, port):
    return Service(name, [sys.executable, "-m", "http.server", str(port), "--bind", "127.0.0.1"],
                   f"http://127.0.0.1:{port}/")


def test_up_status_down_roundtrip(tmp_path):
    port = free_port()
    svc = http_service("web", port)
    res = stack.up([svc], state_dir=tmp_path, wait=20)
    assert res[0].status == "started", res[0].detail
    assert stack.status([svc], state_dir=tmp_path)[0].status == "healthy"
    # a second `up` must not start another copy
    assert stack.up([svc], state_dir=tmp_path, wait=5)[0].status == "already-up"
    out = stack.down(state_dir=tmp_path)
    assert out[0].status == "stopped"
    time.sleep(0.3)
    assert not stack.healthy(svc.health_url)
    assert stack.down(state_dir=tmp_path) == []


def test_preexisting_service_is_left_alone_and_never_killed(tmp_path):
    import subprocess
    port = free_port()
    p = subprocess.Popen([sys.executable, "-m", "http.server", str(port), "--bind", "127.0.0.1"],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        svc = http_service("web", port)
        deadline = time.time() + 10
        while time.time() < deadline and not stack.healthy(svc.health_url):
            time.sleep(0.2)
        assert stack.up([svc], state_dir=tmp_path)[0].status == "already-up"
        assert stack.down(state_dir=tmp_path) == []      # nothing recorded, nothing killed
        assert stack.healthy(svc.health_url)
    finally:
        p.terminate()
        p.wait(10)


def test_missing_binary_is_reported_with_hint(tmp_path):
    svc = Service("x", ["definitely-not-a-real-binary-xyz"], "http://127.0.0.1:9/", hint="Install it.")
    r = stack.up([svc], state_dir=tmp_path, wait=1)[0]
    assert r.status == "failed" and "not found" in r.detail and "Install it." in r.detail


def test_service_that_exits_early_reports_log(tmp_path):
    svc = Service("boom", [sys.executable, "-c", "print('bad config'); raise SystemExit(3)"], "http://127.0.0.1:9/")
    r = stack.up([svc], state_dir=tmp_path, wait=10)[0]
    assert r.status == "failed" and "code 3" in r.detail and "bad config" in r.detail
    assert stack.down(state_dir=tmp_path) == []          # failed services are not recorded


def test_gui_service_without_health_check(tmp_path):
    svc = Service("gui", [sys.executable, "-c", "import time; time.sleep(30)"], None)
    r = stack.up([svc], state_dir=tmp_path, gui_grace=1.0)[0]
    assert r.status == "started"
    assert stack.down(state_dir=tmp_path)[0].status == "stopped"


def test_missing_cwd_fails_cleanly(tmp_path):
    svc = Service("doit", [sys.executable, "-c", "pass"], None, cwd=str(tmp_path / "nope"))
    assert "folder not found" in stack.up([svc], state_dir=tmp_path)[0].detail


def test_default_services_and_overrides(tmp_path):
    names = [s.name for s in stack.default_services(None, overrides=tmp_path / "none.json")]
    assert names == ["fcc", "jarvis"]
    f = tmp_path / "stack.json"
    f.write_text('{"fcc": {"argv": ["my-fcc", "--x"], "health_url": null}, "jarvis": {"argv": "bad"}}')
    svcs = {s.name: s for s in stack.default_services(str(tmp_path), allow_run=True, overrides=f)}
    assert svcs["fcc"].argv == ["my-fcc", "--x"] and svcs["fcc"].health_url is None
    assert svcs["jarvis"].argv[0] == "jarvis" and svcs["jarvis"].env_extra == {"JARVIS_HUB_ALLOW_RUN": "1"}
    assert svcs["doit"].cwd == str(tmp_path)


SERVER_503 = (
    "import http.server,sys\n"
    "class H(http.server.BaseHTTPRequestHandler):\n"
    "    def do_GET(self):\n"
    "        self.send_response(503); self.end_headers(); self.wfile.write(b'engine down')\n"
    "    def log_message(self,*a): pass\n"
    "http.server.HTTPServer(('127.0.0.1',int(sys.argv[1])),H).serve_forever()\n"
)


def test_server_answering_503_counts_as_up_with_a_warning(tmp_path):
    port = free_port()
    svc = Service("jarvis", [sys.executable, "-c", SERVER_503, str(port)], f"http://127.0.0.1:{port}/")
    r = stack.up([svc], state_dir=tmp_path, wait=15)[0]
    try:
        assert r.status == "started" and "HTTP 503" in r.detail and "model engine" in r.detail
        assert not stack.healthy(svc.health_url) and stack.answering(svc.health_url)
        st = stack.status([svc], state_dir=tmp_path)[0]
        assert st.status == "healthy" and "HTTP 503" in st.detail
    finally:
        stack.down(state_dir=tmp_path)


def test_nothing_listening_is_not_answering():
    assert stack.probe(f"http://127.0.0.1:{free_port()}/", timeout=0.5) is None


def test_timeout_cleans_up_child(tmp_path, monkeypatch):
    children = []
    spawn = stack._spawn

    def track(*args):
        proc = spawn(*args)
        children.append(proc)
        return proc

    monkeypatch.setattr(stack, "_spawn", track)
    monkeypatch.setattr(stack, "probe", lambda *a, **kw: None)
    svc = Service("slow", [sys.executable, "-c", "import time; time.sleep(10)"], "http://127.0.0.1:9/")
    try:
        assert stack.up([svc], tmp_path, wait=0.1)[0].status == "failed"
        assert children[0].poll() is not None
        assert stack.down(tmp_path) == []
    finally:
        if children and children[0].poll() is None:
            children[0].terminate()
            children[0].wait(5)


def test_do_not_launch_duplicate_when_health_goes_down(tmp_path, monkeypatch):
    svc = Service("app", [sys.executable, "-c", "import time; time.sleep(10)"])
    assert stack.up([svc], tmp_path, gui_grace=0.1)[0].ok
    try:
        svc.health_url = "http://127.0.0.1:9/"
        monkeypatch.setattr(stack, "_spawn", lambda *a: pytest.fail("duplicate launch"))
        r = stack.up([svc], tmp_path, wait=0.1)[0]
        assert not r.ok and "already running" in r.detail
    finally:
        stack.down(tmp_path)


def test_invalid_state_cannot_select_a_process(tmp_path, monkeypatch):
    monkeypatch.setattr(stack, "_alive", lambda *a: pytest.fail("invalid pid"))
    (tmp_path / "state.json").write_text('{"fcc":{"pid":-1}}')
    assert stack.down(tmp_path)[0].status == "failed"
    assert "-1" in (tmp_path / "state.json").read_text()


def test_identity_mismatch_never_stops_a_process(tmp_path, monkeypatch):
    import os
    stack._save_state(tmp_path, {"app": {"pid": os.getpid(), "identity": "expired"}})
    monkeypatch.setattr(stack, "_stop", lambda *a: pytest.fail("wrong process"))
    assert stack.down(tmp_path)[0].status == "failed"


def test_empty_argv_is_ignored_and_config_can_supply_doit_dir(tmp_path):
    path = tmp_path / "stack.json"
    path.write_text('{"fcc":{"argv":[]},"doit":{"cwd":"my-app"}}')
    services = stack.default_services(overrides=path)
    assert services[0].argv == ["fcc-server"]
    assert services[-1].cwd == "my-app"


def test_status_makes_one_request_per_service(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(stack, "probe", lambda url, *args: calls.append(url) or 200)
    assert stack.status([http_service("web", 1234)], tmp_path)[0].ok
    assert len(calls) == 1


def test_concurrent_writer_does_not_mutate_state(tmp_path):
    from jarvis_hub.storage import writer_lock
    with writer_lock(tmp_path / "stack.lock"):
        assert "lock" in stack.up([], tmp_path)[0].detail
        assert "lock" in stack.down(tmp_path)[0].detail
        assert not (tmp_path / "state.json").exists()
    assert stack.down(tmp_path) == []


def test_failed_state_write_shuts_down_new_child(tmp_path, monkeypatch):
    children = []
    spawn = stack._spawn

    def track(*args):
        children.append(spawn(*args))
        return children[0]

    def fail(*args):
        raise OSError("disk full")

    monkeypatch.setattr(stack, "_spawn", track)
    monkeypatch.setattr(stack, "_save_state", fail)
    svc = Service("app", [sys.executable, "-c", "import time; time.sleep(5)"])
    assert "disk full" in stack.up([svc], tmp_path)[0].detail
    assert children[0].poll() is not None


def test_invalid_wait_does_not_launch(tmp_path):
    assert not stack.up([], tmp_path, wait=float("nan"))[0].ok
    assert not stack.up([], tmp_path, wait=-1)[0].ok


def test_start_runs_jarvis_then_emo_opens_the_command_centre_and_stop_stops_both(monkeypatch, tmp_path, capsys):
    import webbrowser
    from jarvis_hub import cli, dashboard
    ran, opened, stopped = [], [], []
    monkeypatch.setattr(stack, "up", lambda svcs: ran.extend(svcs) or [stack.Outcome(s.name, "started", "") for s in svcs])
    monkeypatch.setattr(stack, "down", lambda only: stopped.extend(only) or [])
    monkeypatch.setattr(dashboard, "_running", lambda: "http://127.0.0.1:8765/#token=abc")
    monkeypatch.setattr(webbrowser, "open", opened.append)
    monkeypatch.delenv("JARVIS_HUB_DOIT_DIR", raising=False)
    assert cli.main(["start", "--doit-dir", str(tmp_path)]) == 0
    assert [s.name for s in ran] == ["dashboard", "doit"] and ran[1].cwd == str(tmp_path)
    assert ran[0].argv[1:] == ["-m", "jarvis_hub", "dashboard"] and ran[0].health_url == "http://127.0.0.1:8765/hq"
    assert opened == ["http://127.0.0.1:8765/#token=abc"]
    # Without a known EMO folder JARVIS still starts, and the command says what is missing.
    ran.clear()
    assert cli.main(["start", "--no-browser"]) == 1
    assert [s.name for s in ran] == ["dashboard"] and "EMO was not started" in capsys.readouterr().out
    assert len(opened) == 1
    assert cli.main(["stop"]) == 0 and stopped == ["doit", "dashboard"]


def test_a_desktop_app_that_exits_cleanly_at_once_is_already_running_not_failed(tmp_path):
    app = Service("doit", [sys.executable, "-c", "pass"], None)  # a second copy of a one-copy app
    res = stack.up([app], state_dir=tmp_path, wait=5, gui_grace=3)
    assert res[0].status == "already-up" and res[0].ok
    assert stack.down(state_dir=tmp_path) == []  # nothing recorded, so nothing of the user's is stopped
    crash = Service("doit", [sys.executable, "-c", "raise SystemExit(3)"], None)
    assert stack.up([crash], state_dir=tmp_path, wait=5, gui_grace=3)[0].status == "failed"


def test_recover_stale_stops_only_verified_owned_process(tmp_path):
    import subprocess
    owned = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"], start_new_session=True)
    foreign = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"], start_new_session=True)
    try:
        state = {
            "dashboard": {"pid": owned.pid, "identity": stack._identity(owned.pid), "started": time.time(),
                          "log": str(tmp_path / "d.log")},
            "doit": {"pid": foreign.pid, "identity": "not-the-real-identity", "started": time.time(),
                     "log": str(tmp_path / "e.log")},
        }
        stack._save_state(tmp_path, state)
        services = [Service("dashboard", [sys.executable], "http://127.0.0.1:9/"),
                    Service("doit", [sys.executable], None)]
        out = stack.recover_stale(services, state_dir=tmp_path)
        assert [(o.name, o.status) for o in out] == [("dashboard", "stopped")]
        assert owned.wait(10) is not None
        assert foreign.poll() is None  # unknown owner is never killed
        assert "dashboard" not in stack._load_state(tmp_path) and "doit" in stack._load_state(tmp_path)
    finally:
        for proc in (owned, foreign):
            if proc.poll() is None:
                proc.terminate()
                proc.wait(10)


def test_up_fails_closed_when_owned_pid_is_alive_but_unhealthy(tmp_path):
    import subprocess
    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"], start_new_session=True)
    try:
        stack._save_state(tmp_path, {"web": {"pid": proc.pid, "identity": stack._identity(proc.pid),
                                             "started": time.time(), "log": "x"}})
        svc = Service("web", [sys.executable, "-c", "pass"], f"http://127.0.0.1:{free_port()}/")
        r = stack.up([svc], state_dir=tmp_path, wait=1)[0]
        assert r.status == "failed" and "already running but not responding" in r.detail
        assert proc.poll() is None
        # Recovery clears the stale owner so the next start can succeed.
        assert [o.status for o in stack.recover_stale([svc], state_dir=tmp_path)] == ["stopped"]
        assert proc.wait(10) is not None
    finally:
        if proc.poll() is None:
            proc.terminate()
            proc.wait(10)

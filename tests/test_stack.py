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

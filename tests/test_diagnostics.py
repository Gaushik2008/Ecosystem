import json

from jarvis_hub import doctor, router, stack
from jarvis_hub.cli import main


def test_doctor_and_router_honor_the_same_overrides(tmp_path, monkeypatch):
    url = "http://127.0.0.1:8765/ready"
    (tmp_path / "stack.json").write_text(json.dumps({"fcc": {"health_url": url}}))
    requests = []
    monkeypatch.setattr(stack, "probe", lambda value, *args: requests.append(value) or 200)
    monkeypatch.setattr(router, "_which", lambda name: True)
    assert router.default_probes()["claude_code_fcc"]()
    assert requests == [url]
    report = doctor.render(doctor.run_checks())
    assert requests.count(url) == 2 and "8765" in report


def test_fcc_also_requires_the_native_client(monkeypatch):
    monkeypatch.setattr(router, "_which", lambda name: name != "claude")
    monkeypatch.setattr(stack, "probe", lambda *args: 200)
    assert not router.default_probes()["claude_code_fcc"]()


def test_service_errors_distinguish_http_and_unreachable(monkeypatch, capsys):
    monkeypatch.setattr(stack, "probe", lambda url, *args: 503 if "8000" in url else None)
    assert main(["status", "--json", "--strict"]) == 1
    result = json.loads(capsys.readouterr().out)
    assert [s["http_status"] for s in result] == [None, 503]
    assert not any(s["ready"] for s in result)
    assert main(["status", "--only", "jarvis"]) == 0
    assert "HTTP 503" in capsys.readouterr().out


def test_doctor_json_does_not_print_keys(monkeypatch, capsys):
    monkeypatch.setenv("CODEBUFF_API_KEY", "test-value")
    monkeypatch.setenv("JARVIS_HUB_LLM_URL", "http://localhost:8082/v1?key=test-value")
    monkeypatch.setattr(stack, "probe", lambda *args: 401)
    assert main(["doctor", "--json"]) == 1
    out = capsys.readouterr().out
    assert "test-value" not in out and "HTTP 401" in out
    assert any(item["status"] == "fail" for item in json.loads(out))


def test_status_reports_owned_doit_without_repeating_folder(tmp_path, capsys, monkeypatch):
    stack._save_state(tmp_path, {"doit": {"pid": 12345}})
    monkeypatch.setattr(stack, "_alive", lambda pid: True)
    monkeypatch.setattr(stack, "_matches", lambda rec: True)
    assert main(["status", "--only", "doit", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)[0]["ready"] is True


def test_doctor_reports_unusable_feedback(tmp_path, monkeypatch):
    monkeypatch.setattr(stack, "probe", lambda *args: None)
    (tmp_path / "feedback.json").write_text("broken")
    report = doctor.render(doctor.run_checks())
    assert "Invalid feedback" in report


def test_legacy_fcc_endpoint_can_still_be_probed(monkeypatch):
    requests = []

    def get(url, *args):
        requests.append(url)
        return 404 if url.endswith("/health") else 200

    monkeypatch.setattr(stack, "_http_status", get)
    assert stack.healthy(stack.default_services()[0].health_url)
    assert requests == ["http://127.0.0.1:8082/health", "http://127.0.0.1:8082/v1/models"]


def test_unusable_health_urls_are_not_requested(monkeypatch):
    def unexpected(*args):
        raise AssertionError("invalid endpoint was requested")

    monkeypatch.setattr(stack, "_http_status", unexpected)
    for url in ["https://example.com/", "file:///tmp/unknown", "http://localhost:bad/",
                "http://localhost/?token=test", "http://user@localhost/"]:
        assert stack.probe(url) is None


def test_down_json_is_empty_when_nothing_was_launched(capsys):
    assert main(["down", "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == []


def test_doctor_reports_timed_service_outcomes_without_extra_probes(monkeypatch, capsys):
    replies = iter([None, 503, 200, 204])
    monkeypatch.setattr(stack, "probe", lambda url: next(replies))
    assert main(["doctor", "--json"]) == 0
    rows = [r for r in json.loads(capsys.readouterr().out) if "service" in r]
    assert [(r["service"], r["http_status"], r["error_code"]) for r in rows] == [
        ("fcc", None, "unreachable"), ("jarvis", 503, "http_error")]
    assert all(r["elapsed_ms"] >= 0 and r["remediation"] for r in rows)
    assert main(["doctor", "--json"]) == 0
    rows = [r for r in json.loads(capsys.readouterr().out) if "service" in r]
    assert [r["http_status"] for r in rows] == [200, 204]
    assert all(r["error_code"] is None and r["remediation"] is None for r in rows)

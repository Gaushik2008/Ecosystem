import json
import os
import sys

import pytest

from jarvis_hub import stack
from jarvis_hub.cli import main


def test_preview_is_offline_and_writes_nothing(tmp_path, capsys, monkeypatch):
    def unexpected(*args):
        pytest.fail("unexpected action")

    monkeypatch.setattr(stack, "probe", unexpected)
    monkeypatch.setattr(stack, "_spawn", unexpected)
    monkeypatch.setenv("CODEBUFF_API_KEY", "synthetic-test")
    (tmp_path / "stack.json").write_text(json.dumps({"jarvis": {
        "argv": [sys.executable, "server.py"], "cwd": str(tmp_path),
        "health_url": "http://127.0.0.1:8123/check"}}))
    assert main(["up", "--only", "jarvis", "--dry-run", "--allow-run", "--json"]) == 0
    raw = capsys.readouterr().out
    assert "synthetic-test" not in raw
    row, = json.loads(raw)
    assert row["argv"] == [sys.executable, "server.py"] and row["allow_run"]
    assert row["cwd"] == str(tmp_path) and row["health_url"].endswith("/check")
    assert set(p.name for p in tmp_path.iterdir()) == {"stack.json"}


@pytest.mark.parametrize("document", [
    "[1]", "{", '{"fcc":{"argv":[]}}', '{"fcc":{"health_url":"http://localhost/?key=example"}}',
    '{"fcc":{"junk":"example"}}', '{"fcc":{"cwd":42}}', '{"fcc":false}', '{"misspelled":{}}',
])
def test_invalid_stack_file_prevents_accidental_default_launch(tmp_path, monkeypatch, capsys, document):
    (tmp_path / "stack.json").write_text(document)
    monkeypatch.setattr(stack, "up", lambda *a, **kw: pytest.fail("unexpected launch"))
    assert main(["up", "--json"]) != 0
    result = capsys.readouterr().out
    assert "example" not in result and "stack.json" in result
    assert json.loads(result)[0]["status"] == "failed"


def test_malformed_entry_cannot_block_an_independent_preview(tmp_path, capsys):
    (tmp_path / "stack.json").write_text(json.dumps({
        "fcc": {"argv": [sys.executable]}, "jarvis": {"argv": "invalid"}}))
    assert main(["up", "--dry-run", "--only", "fcc"]) == 0
    assert sys.executable in capsys.readouterr().out


def test_doctor_reports_bad_configuration_without_values(tmp_path, monkeypatch, capsys):
    (tmp_path / "stack.json").write_text('{"jarvis":{"argv":"private value"}}')
    monkeypatch.setattr(stack, "probe", lambda *args: None)
    assert main(["doctor"]) == 1
    report = capsys.readouterr().out
    assert "jarvis.argv" in report and "private value" not in report


def test_preview_resolves_relative_executable_inside_service_directory(tmp_path, capsys):
    if os.name == "nt":
        return
    binary = tmp_path / "launcher"
    binary.symlink_to(sys.executable)
    (tmp_path / "stack.json").write_text(json.dumps({
        "fcc": {"argv": ["./launcher", "--version"], "cwd": str(tmp_path)}}))
    assert main(["up", "--only", "fcc", "--dry-run", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)[0]["executable"] == str(binary)


def test_empty_only_cannot_stop_the_whole_stack(monkeypatch, capsys):
    monkeypatch.setattr(stack, "down", lambda **kw: pytest.fail("unexpected shutdown"))
    assert main(["down", "--only", ""]) == 2
    assert "--only" in capsys.readouterr().err


def test_default_servers_use_explicit_loopback_settings(monkeypatch, tmp_path):
    monkeypatch.setenv("HOST", "0.0.0.0")
    monkeypatch.setenv("PORT", "3010")
    fcc, jarvis = stack.default_services()
    assert fcc.env_extra["HOST"] == "127.0.0.1"
    assert fcc.env_extra["PORT"] == "8082"
    assert jarvis.argv[jarvis.argv.index("--host") + 1] == "127.0.0.1"
    assert stack.preview(fcc)["bind_host"] == "127.0.0.1"


def test_fcc_port_follows_custom_health_url_without_altering_custom_programs(tmp_path):
    config = tmp_path / "stack.json"
    config.write_text('{"fcc":{"health_url":"http://127.0.0.1:8976/health"}}')
    fcc = stack.default_services()[0]
    assert fcc.env_extra["PORT"] == "8976"
    from jarvis_hub.dispatch import build_plan
    assert build_plan("claude_code_fcc", "sample").env_extra == fcc.env_extra
    config.write_text('{"fcc":{"argv":["local-test-server"],"health_url":null}}')
    assert stack.default_services()[0].env_extra == {}


def test_jarvis_defaults_follow_configured_loopback_port(tmp_path):
    config = tmp_path / "stack.json"
    config.write_text('{"jarvis":{"health_url":"http://127.0.0.1:9001/health"}}')
    jarvis = stack.default_services()[1]
    assert jarvis.argv[-2:] == ["--port", "9001"]
    config.write_text('{"jarvis":{"argv":["custom","--port","10010"]}}')
    assert stack.default_services()[1].argv == ["custom", "--port", "10010"]

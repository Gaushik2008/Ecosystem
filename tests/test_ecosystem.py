import json
import sys

import pytest

from jarvis_hub import delegate, ecosystem, openjarvis_integration, preferences, router, stack, tasks
from jarvis_hub.cli import main
from jarvis_hub.dispatch import RunResult, build_plan
import jarvis_hub.mcp_server as srv


def test_help_and_unknown_commands():
    result = ecosystem.run_command("/help")
    assert result["ok"] and "/agents" in result["text"]
    bad = ecosystem.run_command("/nope")
    assert not bad["ok"] and "Unknown command" in bad["text"]
    assert not ecosystem.run_command("").get("ok")
    assert not ecosystem.run_command('"/unbalanced').get("ok")


def test_agents_list_and_manual_selection(monkeypatch):
    monkeypatch.setattr(ecosystem, "_provider_ready",
                        lambda pid: (None, None) if pid == "desktop_assistant" else (pid == "openjarvis", True))
    listed = ecosystem.run_command("/agents")
    assert listed["ok"] and "openjarvis" in listed["text"] and "automatic" in listed["text"]
    used = ecosystem.run_command("/agents use claude_code_fcc")
    assert used["ok"] and preferences.selected_provider() == "claude_code_fcc"
    assert "* claude_code_fcc" in used["text"]
    assert ecosystem.run_command("/agents auto")["ok"]
    assert preferences.selected_provider() is None
    assert not ecosystem.run_command("/agents use unknown")["ok"]
    info = ecosystem.run_command("/agents info openjarvis")
    assert info["ok"] and "OpenJarvis" in info["text"]


def test_manual_provider_changes_delegate(monkeypatch, tmp_path):
    monkeypatch.setattr(router, "default_probes", lambda: {"openjarvis": lambda: True,
                                                           "claude_code_fcc": lambda: True})
    monkeypatch.setattr(delegate, "sdk_ready", lambda: True)
    preferences.set_provider("openjarvis")
    proposal = delegate.propose("fix the parser bug", str(tmp_path), client="openjarvis")
    assert proposal.platform == "openjarvis" and "in_process" in proposal.action
    auto = delegate.propose("fix the parser bug", str(tmp_path), client="unknown", preferred_provider="auto")
    assert auto.platform in ("claude_code_fcc", "openjarvis")
    # Manual selection is explicit even when the preferred provider is not the best score.
    preferences.set_provider("claude_code_fcc")
    proposal = delegate.propose("fix the parser bug", str(tmp_path), client="unknown")
    assert proposal.platform == "claude_code_fcc" and "manual" in proposal.message
    assert "platform_run" in proposal.message


def test_manual_provider_refuses_unavailable_and_sensitive(monkeypatch, tmp_path):
    monkeypatch.setattr(router, "default_probes", lambda: {"freebuff": lambda: False})
    monkeypatch.setattr(delegate, "sdk_ready", lambda: False)
    preferences.set_provider("freebuff")
    proposal = delegate.propose("fix the parser bug", str(tmp_path), client="unknown")
    assert proposal.action == "unavailable" and "not available" in proposal.message
    preferences.set_provider("claude_code_fcc")
    proposal = delegate.propose("fix the confidential client data", str(tmp_path), client="unknown",
                                preferred_provider="claude_code_fcc")
    assert proposal.action == "local_only"


def test_models_live_selection_and_launch_plan(monkeypatch):
    monkeypatch.setattr(ecosystem, "_openjarvis_config",
                        lambda: {"engine": "ollama", "host": "http://127.0.0.1:11434",
                                 "default_model": "qwen3.5:4b"})
    monkeypatch.setattr(ecosystem, "_fetch_ollama_models", lambda host: ["qwen3.5:4b", "other:7b"])
    listed = ecosystem.run_command("/models")
    assert listed["ok"] and "qwen3.5:4b" in listed["text"]
    chosen = ecosystem.run_command("/models use other:7b")
    assert chosen["ok"] and preferences.selected_model() == "other:7b"
    plan = build_plan("openjarvis", "hello")
    assert plan.argv == ["jarvis", "--quiet", "ask", "--no-context", "--persona", "none", "--tools", "file_read,file_write,apply_patch", "-m", "other:7b", "hello"]
    refused = ecosystem.run_command("/models use missing:1b")
    assert not refused["ok"] and preferences.selected_model() == "other:7b"
    invalid = ecosystem.run_command("/models use qwen:free[1m]")
    assert not invalid["ok"] and "Invalid model id" in invalid["text"]
    assert preferences.selected_model() == "other:7b"
    assert ecosystem.run_command("/models use auto")["ok"]
    assert build_plan("openjarvis", "hello").argv == ["jarvis", "--quiet", "ask", "--no-context", "--persona", "none", "--tools", "file_read,file_write,apply_patch", "hello"]


def test_models_reports_unreachable_engine(monkeypatch):
    monkeypatch.setattr(ecosystem, "_openjarvis_config",
                        lambda: {"engine": "ollama", "host": "http://127.0.0.1:9", "default_model": ""})

    def unreachable(host):
        raise ValueError(f"Ollama engine is not reachable at {host}.")

    monkeypatch.setattr(ecosystem, "_fetch_ollama_models", unreachable)
    result = ecosystem.run_command("/models")
    assert not result["ok"] and "not reachable" in result["text"]


def test_projects_and_workspace(tmp_path):
    project = tmp_path / "briefready"
    project.mkdir()
    added = ecosystem.run_command(f"/projects add {project} briefready")
    assert added["ok"] and preferences.selected_provider() is None
    assert ecosystem.run_command("/projects use briefready")["ok"]
    assert preferences.resolve_cwd() == str(project.resolve())
    assert preferences.resolve_cwd(str(tmp_path / "other")) == str(tmp_path / "other")
    assert ecosystem.run_command("/projects")["text"].count("*") == 1
    assert ecosystem.run_command("/settings set workspace briefready")["ok"]
    assert not ecosystem.run_command("/projects add /definitely/missing/path")["ok"]
    assert ecosystem.run_command("/projects remove briefready")["ok"]
    assert preferences.load()["project"] is None
    assert preferences.resolve_cwd() == __import__("os").getcwd()


def test_tasks_workflows_history_logs_and_review(tmp_path):
    assert ecosystem.run_command("/tasks")["ok"]
    assert ecosystem.run_command("/workflows")["ok"]
    assert ecosystem.run_command("/history")["ok"]
    task_id, digest = tasks.create("openjarvis", ["jarvis", "ask", "x"], str(tmp_path), "x")
    tasks.transition(task_id, "awaiting_approval")
    review = ecosystem.run_command("/review")
    assert review["ok"] and task_id in review["text"] and "Pending task approvals" in review["text"]
    assert "no review evidence" in review["text"]
    tasks.transition(task_id, "approved", digest=digest)
    tasks.transition(task_id, "running", digest=digest)
    tasks.transition(task_id, "succeeded", digest=digest, exit_code=0)
    shown = ecosystem.run_command(f"/tasks show {task_id}")
    assert shown["ok"] and "succeeded" in shown["text"]
    logs = ecosystem.run_command(f"/logs {task_id}")
    assert logs["ok"] and "awaiting_approval" in logs["text"] and "running" in logs["text"]
    assert not ecosystem.run_command("/tasks show missing").get("ok")
    # Real task history text is secret-free (no prompt stored).
    assert "x" not in shown["text"] or "not stored" in shown["text"]


def test_status_doctor_settings_and_services(monkeypatch, tmp_path):
    monkeypatch.setattr(ecosystem, "_provider_ready", lambda pid: (True, True))
    monkeypatch.setattr(ecosystem, "_services_status",
                        lambda: {"services": [{"name": "fcc", "status": "healthy", "detail": "HTTP 200", "ready": True}],
                                 "render": "fcc  healthy  HTTP 200"})
    status = ecosystem.run_command("/status")
    assert status["ok"] and "fcc" in status["text"] and "Provider health" in status["text"]
    doctor_result = ecosystem.run_command("/doctor")
    assert doctor_result["ok"] and doctor_result["structured"]["checks"]
    settings = ecosystem.run_command("/settings")
    assert settings["ok"] and "Provider: automatic" in settings["text"]
    assert ecosystem.run_command("/settings set provider freebuff")["ok"]
    assert preferences.selected_provider() == "freebuff"
    assert ecosystem.run_command("/settings reset")["ok"]
    assert preferences.selected_provider() is None
    assert not ecosystem.run_command("/settings set unknown value")["ok"]
    services = ecosystem.run_command("/services up fcc")
    assert services["ok"] and services["structured"]["requires_approval"]
    assert "service_up" in services["text"]
    assert "/services status" in ecosystem.run_command("/services")["text"]


def test_service_tools_enforce_approval(monkeypatch):
    called = []
    monkeypatch.setattr(stack, "default_services",
                        lambda **kw: [stack.Service("jarvis", ["jarvis", "serve"],
                                                    health_url="http://127.0.0.1:8000/health")])
    monkeypatch.setattr(stack, "up", lambda svcs, wait=60: called.append(("up", wait)) or [
        stack.Outcome("jarvis", "started", "started", 200)])
    monkeypatch.setattr(stack, "down", lambda only=None: called.append(("down", only)) or [
        stack.Outcome("jarvis", "stopped", "stopped")])
    assert srv.call_tool("service_up", {"confirm": False})["isError"]
    assert srv.call_tool("service_up", {"confirm": True})["isError"]
    monkeypatch.setenv("JARVIS_HUB_ALLOW_RUN", "1")
    up = srv.call_tool("service_up", {"confirm": True, "only": "jarvis", "wait": 1})
    assert not up["isError"] and up["structuredContent"]["outcomes"][0]["status"] == "started"
    down = srv.call_tool("service_down", {"confirm": True, "only": "jarvis"})
    assert not down["isError"] and called == [("up", 1.0), ("down", ["jarvis"])]
    assert srv.call_tool("service_status", {})["structuredContent"]["ok"]


def test_mcp_command_and_platform_run_records_history(monkeypatch, tmp_path):
    result = srv.call_tool("ecosystem_command", {"command": "/help"})
    assert not result["isError"] and "/tasks" in result["content"][0]["text"]
    assert srv.call_tool("ecosystem_command", {"command": "/help", "extra": 1})["isError"]
    preferences.add_project(str(tmp_path), "work")
    preferences.use_project("work")
    monkeypatch.setenv("JARVIS_HUB_ALLOW_RUN", "1")
    seen = {}

    def runner(plan, cwd=None, timeout=600):
        seen["argv"] = plan.argv
        seen["cwd"] = cwd
        return RunResult(True, "real provider output", exit_code=0, duration_ms=12,
                         verification={"status": "passed", "path": "out.txt"})

    monkeypatch.setattr(srv, "run_plan", runner)
    response = srv.call_tool("platform_run",
                             {"platform": "openjarvis", "task": "Audit BriefReady and fix confirmed bugs.",
                              "confirm": True})
    assert not response["isError"]
    structured = response["structuredContent"]
    assert structured["state"] == "succeeded" and structured["task_id"]
    assert seen["cwd"] == str(tmp_path.resolve())
    assert "real provider output" in response["content"][0]["text"]
    listed = srv.call_tool("task_list", {})["structuredContent"]["foreground"]
    assert listed[0]["id"] == structured["task_id"] and listed[0]["state"] == "succeeded"


def test_cli_command_and_install_openjarvis(tmp_path, capsys, monkeypatch):
    config = tmp_path / "config.toml"
    config.write_text(
        '[engine]\ndefault = "ollama"\n\n[tools]\nenabled = ["code_interpreter", "web_search"]\n\n'
        '[tools.mcp]\nenabled = true\nservers = \'[{"name": "existing", "url": "http://127.0.0.1:9000/mcp"}]\'\n\n'
        '[agent]\ndefault_agent = "simple"\n', encoding="utf-8")
    assert main(["install-openjarvis", "--config", str(config), "--json"]) == 0
    summary = json.loads(capsys.readouterr().out)
    text = config.read_text(encoding="utf-8")
    assert 'default = "ollama"' in text
    assert 'default_agent = "native_react"' in text
    assert 'enabled = ["code_interpreter", "web_search", "platform_delegate"' in text
    assert "ecosystem_command" in text and '"["' not in text
    assert 'servers = "ecosystem-mcp.json"' in text
    servers = json.loads((tmp_path / "ecosystem-mcp.json").read_text(encoding="utf-8"))
    assert [s["name"] for s in servers] == ["existing", "ecosystem"]
    assert servers[1]["args"] == ["mcp"] and "ecosystem_command" in servers[1]["include_tools"]
    prompt = tmp_path / "agents" / "native_react" / "system_prompt.md"
    prompt_body = prompt.read_text(encoding="utf-8")
    assert openjarvis_integration.MARKER in prompt_body
    assert "{tool_descriptions}" in prompt_body
    assert "cwd argument is optional" in prompt_body
    # Idempotent second install keeps one ecosystem server and no duplicate tools.
    assert main(["install-openjarvis", "--config", str(config), "--json"]) == 0
    capsys.readouterr()
    servers = json.loads((tmp_path / "ecosystem-mcp.json").read_text(encoding="utf-8"))
    assert [s["name"] for s in servers] == ["existing", "ecosystem"]
    assert config.read_text(encoding="utf-8").count("ecosystem_command") == 1
    # Existing non-managed prompt override is protected unless --force is used.
    prompt.write_text("custom prompt", encoding="utf-8")
    assert main(["install-openjarvis", "--config", str(config)]) == 1
    assert "not managed by Ecosystem" in capsys.readouterr().err
    assert main(["install-openjarvis", "--config", str(config), "--force", "--json"]) == 0
    assert (tmp_path / "agents" / "native_react" / "system_prompt.md.pre-ecosystem.bak").read_text() == "custom prompt"
    capsys.readouterr()
    status = openjarvis_integration.status(str(config))
    assert status["config_exists"] and status["mcp_enabled"] and status["prompt_override"]
    assert status["default_agent"] == "native_react" and status["ecosystem_tools_enabled"]
    assert main(["command", "/help"]) == 0
    assert "Ecosystem commands" in capsys.readouterr().out


def test_provider_states_distinguish_reachability_and_degraded(monkeypatch):
    monkeypatch.setattr(ecosystem, "_provider_ready", lambda pid: (True, True))
    monkeypatch.setattr(ecosystem, "node_runtime",
                        lambda: {"supported": False, "detail": "v12.22.9 (need Node >= 18; use a current LTS release)"})
    rows = {row["id"]: row for row in ecosystem.agent_status()}
    assert rows["openjarvis"]["status"] == "ready"
    assert rows["claude_code_fcc"]["status"] == "reachable (unverified)"
    assert "real inference is not verified" in rows["claude_code_fcc"]["status_detail"]
    assert rows["freebuff"]["status"] == "degraded"
    assert "Node >= 18" in rows["freebuff"]["status_detail"]
    text = ecosystem.run_command("/agents")["text"]
    assert "reachable (unverified)" in text and "real inference is not verified" in text
    assert "degraded" in text
    info = ecosystem.run_command("/agents info freebuff")
    assert info["ok"] and "Automated Freebuff cannot run safely" in info["text"]


def test_provider_probe_cache_avoids_repeated_probes(monkeypatch):
    class FakeProvider:
        def __init__(self):
            self.calls = 0

        def available(self, interactive=False):
            self.calls += 1
            return True

    fake = FakeProvider()
    monkeypatch.setattr(ecosystem, "PROVIDERS", {"openjarvis": fake})
    monkeypatch.delenv("JARVIS_HUB_PROBE_CACHE_SECONDS", raising=False)
    ecosystem._clear_probe_cache()
    try:
        assert ecosystem._provider_ready("openjarvis") == (True, True)
        assert ecosystem._provider_ready("openjarvis") == (True, True)
        assert fake.calls == 2
        monkeypatch.setenv("JARVIS_HUB_PROBE_CACHE_SECONDS", "0")
        assert ecosystem._provider_ready("openjarvis") == (True, True)
        assert fake.calls == 4
    finally:
        ecosystem._clear_probe_cache()


def test_overview_and_launcher(tmp_path, monkeypatch):
    monkeypatch.setattr(ecosystem, "_provider_ready", lambda pid: (True, True))
    monkeypatch.setattr(ecosystem, "_openjarvis_config",
                        lambda: {"engine": "ollama", "host": "http://localhost:11434",
                                 "default_model": "qwen3.5:4b"})
    project = tmp_path / "briefready"
    (project / ".git").mkdir(parents=True)
    (project / ".git" / "HEAD").write_text("ref: refs/heads/feature/native\n", encoding="utf-8")
    preferences.add_project(str(project), "briefready")
    preferences.use_project("briefready")
    task_id, digest = tasks.create("openjarvis", ["jarvis", "ask", "x"], str(project), "x")
    tasks.transition(task_id, "awaiting_approval")
    text = ecosystem.overview()
    assert "Ecosystem overview" in text and "Workspace:" in text and "Provider:" in text
    assert "Model: qwen3.5:4b" in text and "Tasks:" in text and "Workflows:" in text
    assert "Git: feature/native" in text
    assert "approvals 1" in text and "completed 0" in text and "failed 0" in text
    assert f"Recent: task {task_id[:8]} awaiting_approval" in text
    assert "Verification: passed 0, failed 0" in text and "Review evidence: 0" in text
    assert "/agents" in text and "/status" in text
    tasks.transition(task_id, "approved", digest=digest)
    tasks.transition(task_id, "running", digest=digest)
    tasks.transition(task_id, "succeeded", digest=digest, exit_code=0,
                     verification={"status": "passed", "path": "out.txt"})
    done = ecosystem.overview()
    assert "completed 1" in done and "Verification: passed 1, failed 0" in done
    assert f"Recent: task {task_id[:8]} succeeded" in done
    assert not (project / ".git" / "HEAD").is_symlink()
    real = tmp_path / "real-jarvis"
    real.write_text("#!/usr/bin/env python3\nprint('real')\n", encoding="utf-8")
    real.chmod(0o755)
    target = tmp_path / "bin" / "jarvis"
    summary = openjarvis_integration.install_launcher(
        str(target), str(real), str(tmp_path / "config.toml"))
    assert summary["real_jarvis"] == str(real.resolve())
    body = target.read_text(encoding="utf-8")
    assert openjarvis_integration.LAUNCHER_MARKER in body
    assert "openjarvis_launcher.py" in body and target.stat().st_mode & 0o111
    assert 'exec jarvis-hub dashboard "$@"' in body
    again = openjarvis_integration.install_launcher(
        str(target), None, str(tmp_path / "config.toml"))
    assert again["real_jarvis"] == str(real.resolve())


def test_install_refusal_leaves_config_untouched(tmp_path, capsys):
    config = tmp_path / "config.toml"
    original = '[engine]\ndefault = "ollama"\n'
    config.write_text(original, encoding="utf-8")
    prompt = tmp_path / "agents" / "native_react" / "system_prompt.md"
    prompt.parent.mkdir(parents=True)
    prompt.write_text("custom prompt", encoding="utf-8")
    assert main(["install-openjarvis", "--config", str(config)]) == 1
    assert "not managed by Ecosystem" in capsys.readouterr().err
    assert config.read_text(encoding="utf-8") == original
    assert not (tmp_path / "ecosystem-mcp.json").exists()
    assert prompt.read_text(encoding="utf-8") == "custom prompt"


def test_mcp_configuration_changes_require_confirmation_and_run_gate(monkeypatch):
    command = "/settings set provider openjarvis"
    assert srv.call_tool("ecosystem_command", {"command": command})["isError"]
    assert preferences.selected_provider() is None
    monkeypatch.setenv("JARVIS_HUB_ALLOW_RUN", "1")
    assert srv.call_tool("ecosystem_command", {"command": command})["isError"]
    assert preferences.selected_provider() is None
    assert srv.call_tool("ecosystem_command", {"command": command, "confirm": "true"})["isError"]
    assert preferences.selected_provider() is None
    ok = srv.call_tool("ecosystem_command", {"command": command, "confirm": True})
    assert not ok["isError"]
    assert preferences.selected_provider() == "openjarvis"


def test_overview_counts_all_review_evidence(monkeypatch):
    import sqlite3
    import uuid
    from jarvis_hub import db
    monkeypatch.setattr(ecosystem, "_provider_ready", lambda pid: (False, False))
    with db.connect():
        pass
    raw = sqlite3.connect(str(db.db_path()))
    try:
        for _ in range(25):
            raw.execute(
                """INSERT INTO review_evidence
                   (id, workflow_id, task_id, producer_step, consumer_step,
                    reviewer_provider, review_policy_version, artifact_digests,
                    verdict, findings_json, evidence_json, uncertainty, method, reviewed_at, created_ts)
                   VALUES (?, ?, ?, 1, 2, 'fixture', 1, '[]', 'inconclusive', '[]', '{}',
                           'fixture', 'fixture', '2026-12-20T00:00:00+00:00', 1.0)""",
                (str(uuid.uuid4()), str(uuid.uuid4()), str(uuid.uuid4())),
            )
        raw.commit()
    finally:
        raw.close()
    assert "Review evidence: 25" in ecosystem.overview()


def test_launcher_routes_only_ecosystem_verbs(tmp_path):
    import subprocess
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name, tag in (("jarvis-hub", "hub"), ("real-jarvis", "openjarvis")):
        stub = bin_dir / name
        stub.write_text(f'#!/bin/sh\necho "{tag} $*"\n', encoding="utf-8")
        stub.chmod(0o755)
    target = tmp_path / "jarvis"
    openjarvis_integration.install_launcher(str(target), str(bin_dir / "real-jarvis"), str(tmp_path / "c.toml"))
    env = {"PATH": f"{bin_dir}:/usr/bin:/bin", "HOME": str(tmp_path)}
    run = lambda *args: subprocess.run([str(target), *args], env=env, capture_output=True, text=True,
                                       timeout=10).stdout.strip()
    assert run("tasks", "list") == "hub tasks list"
    assert run("models") == "hub command /models"
    assert run("logs") == "hub command /logs"
    assert run("eco", "doctor") == "hub doctor"
    assert run("dashboard", "--port", "0") == "hub dashboard --port 0"
    # OpenJarvis's own verbs keep working unchanged.
    for verb in ("status", "stop", "agents", "memory", "doctor", "config"):
        assert run(verb) == f"openjarvis {verb}"

"""Smoke-test a wheel in a fresh virtual environment outside the checkout."""

import argparse
import json
import os
import socket
import subprocess
import tempfile
import venv
from pathlib import Path


def check(wheel: Path, home: Path):
    venv.create(home / "venv", with_pip=True)
    windows = os.name == "nt"
    bin_dir = home / "venv" / ("Scripts" if windows else "bin")
    python = bin_dir / ("python.exe" if windows else "python")
    hub = bin_dir / ("jarvis-hub.exe" if windows else "jarvis-hub")
    env = {k: os.environ[k] for k in ("PATH", "SystemRoot", "TEMP", "TMP") if k in os.environ}
    env.update(HOME=str(home), JARVIS_HUB_HOME=str(home), PIP_NO_CACHE_DIR="1")

    def run(*args, stdin=None):
        result = subprocess.run(args, cwd=home, env=env, input=stdin, capture_output=True,
                                text=True, timeout=45)
        if result.returncode:
            raise RuntimeError(f"{args[0]} failed. {result.stdout} {result.stderr}")
        return result.stdout.strip()

    run(python, "-m", "pip", "install", "--no-index", "--no-deps", wheel)
    run(python, "-m", "pip", "check")
    version = run(hub, "--version")
    assert run(python, "-c", "from importlib.metadata import version; print(version('jarvis-hub'))") == version
    assert run(python, "-c", "from jarvis_hub.dispatch import RUNNER; "
               "print(RUNNER.is_file() and all(RUNNER.with_name(n).is_file() for n in ('package.json', 'package-lock.json', 'run.mjs')))") == "True"
    assert json.loads(run(hub, "config", "freebuff"))["mcpServers"]["hub"]["args"] == ["mcp"]
    assert "DECISION" in run(hub, "delegate", "open Spotify")
    preview = json.loads(run(hub, "workflow", "--json", "open Spotify", "compare tools"))
    assert preview["preview"] and preview["steps"][0]["action"] == "handoff"
    assert json.loads(run(hub, "tasks", "list", "--json")) == []
    assert json.loads(run(hub, "metrics", "--json"))["database_present"] is False
    assert json.loads(run(hub, "goal", "plan", "--json", "compare tools"))["preview"]
    execute_help = run(hub, "goal", "execute", "--help")
    assert "--cwd" in execute_help and "--json" in execute_help
    assert json.loads(run(hub, "workflows", "list", "--json")) == []
    if os.name == "posix":
        try:
            with socket.socket(socket.AF_UNIX):
                pass
        except (OSError, AttributeError):
            print("Unix socket supervisor smoke check unavailable on this host.")
        else:
            assert not json.loads(run(hub, "supervisor", "status", "--json"))["running"]
    assert len(json.loads(run(hub, "agency", "list", "--json"))) == 15
    assert "Code Reviewer" in run(hub, "agency", "show", "code-reviewer")
    if os.name == "posix":
        team = json.loads(run(hub, "agency", "team", "software", "Build a demo",
                              "--platform", "codex", "--artifact-dir", "evidence", "--json"))
        assert team["preview"] and len(team["steps"]) == 4
        assert not (home / "evidence").exists()

    run(hub, "feedback", "record", "--platform", "openjarvis", "--outcome", "helpful", "compare tools")
    assert json.loads(run(hub, "feedback", "show"))["openjarvis"]["research"]["helpful"] == 1
    request = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    tools = json.loads(run(hub, "mcp", stdin=json.dumps(request) + "\n"))["result"]["tools"]
    assert {"platform_delegate", "platform_run", "platform_plan", "platform_recommend", "hub_doctor",
            "workflow_plan", "task_status", "supervisor_status", "workflow_list",
            "workflow_status", "task_list", "ecosystem_command", "service_status",
            "service_up", "service_down"} <= {tool["name"] for tool in tools}
    assert "Ecosystem commands" in run(hub, "command", "/help")
    assert "--port" in run(hub, "dashboard", "--help")
    assert run(python, "-c", "from importlib.resources import files; "
               "print(all(files('jarvis_hub').joinpath('dashboard_assets', n).is_file() "
               "for n in ('index.html', 'style.css', 'app.js', 'hud.js', 'hq.html', 'hq.js', 'hq.css', 'speech.js', 'manrope.woff2', 'chakra-petch-700.woff2', 'chakra-petch-300.woff2', 'chakra-petch-500.woff2', 'jetbrains-mono-300.woff2', 'jetbrains-mono-500.woff2', 'FONTS-LICENSE.txt')))") == "True"
    assert run(python, "-c", "from importlib.resources import files; "
               "print(files('jarvis_hub').joinpath('runners', 'doit', 'client.mjs').is_file())") == "True"
    openjarvis_cfg = home / "openjarvis" / "config.toml"
    openjarvis_cfg.parent.mkdir()
    openjarvis_cfg.write_text('[agent]\ndefault_agent = "simple"\n', encoding="utf-8")
    summary = json.loads(run(hub, "install-openjarvis", "--config", str(openjarvis_cfg), "--json"))
    servers = json.loads((home / "openjarvis" / "ecosystem-mcp.json").read_text())
    assert servers == [{"name": "ecosystem", "command": "jarvis-hub", "args": ["mcp"],
                        "include_tools": [tool["name"] for tool in tools]}]
    assert summary["default_agent"] == "native_react"
    print(f"Wheel {version} passed installation, dependency, asset, CLI, storage and MCP checks.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("wheel", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        check(args.wheel.resolve(strict=True), Path(tmp))

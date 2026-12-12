"""Check a local FCC installation with disposable configuration and no model calls.

Use the Python environment containing jarvis-hub. Requires fcc-server,
fcc-claude and claude on PATH. The only native client request is --version.
"""

import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
from pathlib import Path


def verify(home: Path):
    for binary in ("fcc-server", "fcc-claude", "claude"):
        if not shutil.which(binary):
            raise SystemExit(f"Missing {binary} on PATH.")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    endpoint = f"http://127.0.0.1:{port}/health"
    (home / "stack.json").write_text(json.dumps({"fcc": {"health_url": endpoint}}))
    env = dict(PATH=os.environ["PATH"], HOME=str(home), JARVIS_HUB_HOME=str(home),
               PYTHONDONTWRITEBYTECODE="1", LANG="C.UTF-8", FCC_OPEN_BROWSER="false",
               CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1")

    def hub(*args):
        result = subprocess.run([sys.executable, "-m", "jarvis_hub", *args, "--json"], env=env, cwd=home,
                                text=True, capture_output=True, timeout=45)
        if result.returncode:
            # Service logs can contain account or startup information.
            raise RuntimeError(f"Hub {args[0]} failed with code {result.returncode}")
        return json.loads(result.stdout)

    plan, = hub("up", "--only", "fcc", "--dry-run")
    if plan.get("bind_host") != "127.0.0.1" or plan.get("bind_port") != str(port):
        raise RuntimeError("Expected isolated loopback bind settings.")
    try:
        started, = hub("up", "--only", "fcc", "--wait", "30")
        assert started["status"] == "started" and started["ready"]
        status, = hub("status", "--only", "fcc", "--strict")
        assert status["http_status"] == 200
        repeat, = hub("up", "--only", "fcc")
        assert repeat["status"] == "already-up"
        print("FCC startup, health and duplicate-start checks passed")
        result = hub("recommend", "refactor the parser", "--no-llm")
        assert result["best"] == "claude_code_fcc" and result["ranking"][0]["available"]
        print("FCC routing passed")
        version = subprocess.run(["fcc-claude", "--version"], env=dict(env, HOST="127.0.0.1", PORT=str(port)),
                                 cwd=home, capture_output=True, text=True, timeout=20)
        if version.returncode or "Claude Code" not in version.stdout:
            raise RuntimeError("Version check via fcc-claude failed.")
        print("FCC native client version check passed")
    finally:
        stopped = hub("down", "--only", "fcc")
        if stopped:
            assert stopped[0]["status"] == "stopped"
            print("FCC shutdown passed")


if __name__ == "__main__":
    if not sys.platform.startswith("linux"):
        raise SystemExit("This disposable server check currently targets Linux.")
    with tempfile.TemporaryDirectory() as directory:
        verify(Path(directory))

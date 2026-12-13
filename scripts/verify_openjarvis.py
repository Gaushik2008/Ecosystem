"""Exercise installed jarvis-hub and OpenJarvis against a local deterministic model.

Run using OpenJarvis's Python with both executables on PATH. No model download
or API key is needed. Services, logs and config live in a temporary directory.
"""

import json
import os
import shutil
import socket
import subprocess
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

MODEL = "ecosystem-fixture"


class Model(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send(self, payload, kind="application/json"):
        data = payload.encode()
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path != "/v1/models":
            return self.send_error(404)
        self.send(json.dumps({"object": "list", "data": [{"id": MODEL, "object": "model"}]}))

    def do_POST(self):
        if self.path != "/v1/chat/completions":
            return self.send_error(404)
        req = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        answer = '{"needs":{"research":1}}' if "<task>" in str(req["messages"]) else "fixture-ready"
        message = {"role": "assistant", "content": answer}
        result = {"id": "fixture", "model": MODEL, "created": 1, "object": "chat.completion"}
        if req.get("stream"):
            result["object"] += ".chunk"
            result["choices"] = [{"index": 0, "delta": message, "finish_reason": None}]
            stream = f"data: {json.dumps(result)}\n\n"
            result["choices"] = [{"index": 0, "delta": {}, "finish_reason": "stop"}]
            return self.send(stream + f"data: {json.dumps(result)}\n\ndata: [DONE]\n\n", "text/event-stream")
        result["choices"] = [{"index": 0, "message": message, "finish_reason": "stop"}]
        self.send(json.dumps(result))


def verify(home: Path, model_port: int):
    hub = shutil.which("jarvis-hub")
    jarvis = shutil.which("jarvis")
    if not hub or not jarvis:
        raise SystemExit("Put jarvis-hub and jarvis on PATH first.")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    env = dict(PATH=os.environ["PATH"], HOME=str(home), JARVIS_HUB_HOME=str(home),
               PYTHONDONTWRITEBYTECODE="1", HF_HUB_OFFLINE="1", LANG="C.UTF-8")
    config = home / ".openjarvis"
    config.mkdir()
    (config / "config.toml").write_text(f"""[engine]
default = "vllm"
[engine.vllm]
host = "http://127.0.0.1:{model_port}"
[intelligence]
default_model = "{MODEL}"
[agent]
default_agent = ""
context_from_memory = false
[analytics]
enabled = false
[telemetry]
enabled = false
""")
    base = f"http://127.0.0.1:{port}"
    service = {"argv": [jarvis, "serve", "--host", "127.0.0.1", "--port", str(port),
                        "--engine", "vllm", "--model", MODEL, "--agent", "simple"],
               "health_url": base + "/health"}
    (home / "stack.json").write_text(json.dumps({"jarvis": service}))

    def run(*args):
        p = subprocess.run([hub, *args], cwd=home, env=env, capture_output=True, text=True, timeout=60)
        if p.returncode:
            raise RuntimeError(f"{args[0]} failed. {p.stdout[-1500:]} {p.stderr[-700:]}")
        return p.stdout

    from openjarvis.mcp.client import MCPClient
    from openjarvis.mcp.transport import StdioTransport

    with patch.dict(os.environ, env, clear=True):
        client = MCPClient(StdioTransport([hub, "mcp"], response_timeout=15))
    try:
        client.initialize()
        tools = {tool.name for tool in client.list_tools()}
        assert {"platform_delegate", "platform_run", "platform_plan", "platform_recommend", "hub_doctor",
                "workflow_plan", "task_status", "supervisor_status", "workflow_list",
                "workflow_status", "task_list"} <= tools
        preview = client.call_tool("workflow_plan", {"goal": "compare tools"})
        assert preview["structuredContent"]["preview"]
        assert not client.call_tool("supervisor_status", {})["structuredContent"]["running"]
        assert client.call_tool("workflow_list", {})["structuredContent"] == []
        reply = client.call_tool("platform_delegate", {"task": "open spotify"})
        assert not reply["isError"] and "Say or type" in reply["content"][0]["text"]
        research = client.call_tool("platform_delegate", {"task": "compare books", "no_llm": True})
        assert research["structuredContent"]["action"] == "in_process"
        print("OpenJarvis MCP client passed")
    finally:
        client.close()
    assert "fixture-ready" in run("run", "--platform", "openjarvis", "--yes", "--timeout", "30", "say hello")
    print("OpenJarvis CLI passed")
    try:
        result = run("up", "--only", "jarvis", "--wait", "35")
        assert "started" in result, result
        assert "healthy" in run("status", "--only", "jarvis")
        assert "already-up" in run("up", "--only", "jarvis")
        env.update(JARVIS_HUB_LLM_URL=base + "/v1", JARVIS_HUB_LLM_MODEL=MODEL, JARVIS_HUB_LLM_TIMEOUT="20")
        result = json.loads(run("recommend", "--json", "organize the project"))
        assert result["needs"] == {"research": 1.0}, result["analysis_source"]
        print("OpenJarvis stack and classifier passed")
    finally:
        print(run("down", "--only", "jarvis").strip())


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as folder, ThreadingHTTPServer(("127.0.0.1", 0), Model) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            verify(Path(folder), server.server_port)
        finally:
            server.shutdown()

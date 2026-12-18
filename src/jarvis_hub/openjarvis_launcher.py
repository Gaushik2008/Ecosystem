"""Bridge executed by the OpenJarvis virtualenv Python.

Prints the live Ecosystem startup overview, handles Ecosystem slash commands
deterministically (no model call), and delegates the rest of the session to the
native OpenJarvis chat command. No OpenJarvis source file is modified.

This file uses only the standard library and the installed OpenJarvis package.
"""

from __future__ import annotations

import os
import subprocess
import sys

ECOSYSTEM_COMMANDS = (
    "/agents", "/models", "/tasks", "/workflows", "/projects", "/review",
    "/status", "/doctor", "/settings", "/services", "/logs",
)
NATIVE_COMMANDS = (
    "/quit", "/exit", "/q", "/clear", "/model", "/runtime", "/help", "/history",
)
LEAN_TOOLS = "ecosystem_command,platform_delegate,platform_run"


def _run_overview() -> str:
    try:
        result = subprocess.run(
            ["jarvis-hub", "overview"], capture_output=True, text=True, timeout=5,
        )
        if result.returncode == 0 and result.stdout.strip():
            return result.stdout.rstrip()
    except Exception:
        pass
    return ""


def _run_command(line: str) -> str:
    try:
        result = subprocess.run(
            ["jarvis-hub", "command", line], capture_output=True, text=True, timeout=15,
        )
        output = (result.stdout or "").strip() or (result.stderr or "").strip()
        return output or f"Ecosystem command returned no output (exit {result.returncode})."
    except subprocess.TimeoutExpired:
        return "Ecosystem command timed out after 15s."
    except Exception as exc:
        return f"Ecosystem command failed: {exc}"


def main() -> None:
    args = sys.argv[1:]
    real = "jarvis"
    if args[:1] == ["--real"] and len(args) >= 2:
        real = args[1]
        args = args[2:]

    if any(arg in ("--help", "-h") for arg in args):
        os.execv(real, [real, *args])

    if not args:
        config = os.environ.get("OPENJARVIS_CONFIG") or os.path.join(
            os.environ.get("OPENJARVIS_HOME") or os.path.expanduser("~/.openjarvis"),
            "config.toml",
        )
        if not os.path.isfile(config):
            os.execv(real, [real])

    try:
        import openjarvis.cli.chat_cmd as chat_cmd
    except Exception as exc:
        print(f"Ecosystem launcher: cannot load OpenJarvis chat ({exc}).", file=sys.stderr)
        os.execv(real, [real, *args])

    summary = _run_overview()
    if summary:
        print(summary, flush=True)
        print("  Tip: Ecosystem slash commands run without a model call. Local replies can take 10-40s.", flush=True)
        print(flush=True)

    original_read = chat_cmd._read_input

    def read_input(prompt: str = "You> "):
        while True:
            line = original_read(prompt)
            if line is None:
                return None
            stripped = line.strip()
            if stripped:
                command = stripped.split()[0].lower()
                if command in ECOSYSTEM_COMMANDS and command not in NATIVE_COMMANDS:
                    print(f"\n[ecosystem] {command} (deterministic, no model call)", flush=True)
                    print(_run_command(stripped), flush=True)
                    print(flush=True)
                    continue
                if sys.stdin.isatty():
                    print("[ecosystem] Working... (Ctrl+C to cancel)", flush=True)
            return line

    chat_cmd._read_input = read_input

    if args and args[0] == "chat":
        chat_args = args[1:]
    else:
        chat_args = args
    if "--tools" not in chat_args and not any(arg.startswith("--tools=") for arg in chat_args):
        chat_args = ["--tools", LEAN_TOOLS, *chat_args]

    sys.argv = [real, "chat", *chat_args]
    from openjarvis.cli import main as openjarvis_main

    openjarvis_main()


if __name__ == "__main__":
    main()

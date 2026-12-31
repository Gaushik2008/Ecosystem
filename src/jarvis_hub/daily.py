"""Start the dashboard and EMO with jarvis, using the normal hub home."""
from pathlib import Path
import json
import os
import shutil
import subprocess
import sys
import time


def find_desktop_assistant(root: Path | None = None) -> Path | None:
    """Locate the EMO desktop app without a hard-coded user path or full-disk scan."""
    home = Path(root).expanduser() if root is not None else Path.home()
    configured: list[Path] = []
    env = os.environ.get("JARVIS_HUB_DOIT_DIR")
    if env:
        configured.append(Path(os.path.expanduser(env)))
    try:
        from jarvis_hub import stack
        rec = stack._load_state(stack.default_state_dir()).get("doit", {})
        if isinstance(rec.get("cwd"), str):
            configured.append(Path(os.path.expanduser(rec["cwd"])))
        overrides = stack.default_state_dir() / "stack.json"
        if overrides.is_file():
            data = json.loads(overrides.read_text())
            cwd = ((data.get("doit") or {}) if isinstance(data, dict) else {}).get("cwd")
            if isinstance(cwd, str):
                configured.append(Path(os.path.expanduser(cwd)))
    except Exception:
        pass

    def valid_package(path: Path) -> bool:
        try:
            resolved = path.expanduser().resolve()
        except OSError:
            return False
        pkg = resolved / "package.json"
        if not pkg.is_file():
            return False
        try:
            data = json.loads(pkg.read_text())
        except (OSError, ValueError):
            return True  # a readable package path is still better than no app; npm will report details
        return isinstance(data, dict) and bool(data.get("name"))

    for path in configured:
        if valid_package(path):
            return path.expanduser().resolve()
    direct = (home / "DesktopAssistant", home / "Projects" / "DesktopAssistant",
              home / "Desktop" / "Projects" / "DesktopAssistant")
    for path in direct:
        if valid_package(path):
            return path.resolve()

    # Bounded breadth-first search under common project roots. Never scans the
    # whole disk and skips hidden/dependency/cache folders.
    skip = {"node_modules", ".git", ".cache", ".local", ".venv", "venv", "env",
            "__pycache__", "dist", "build", "android", "vendor"}
    for base in (home / "Desktop", home / "Projects", home / "Documents",
                 home / "Code", home / "src", home):
        if not base.is_dir():
            continue
        queue: list[tuple[Path, int]] = [(base, 0)]
        visited = 0
        while queue and visited < 1500:
            current, depth = queue.pop(0)
            visited += 1
            if current.name.casefold() == "desktopassistant" and valid_package(current):
                return current.resolve()
            if depth >= 4:
                continue
            try:
                entries = sorted(os.scandir(current), key=lambda entry: entry.name.casefold())
            except OSError:
                continue
            for entry in entries:
                try:
                    if (not entry.is_dir(follow_symlinks=False)
                            or entry.name.startswith(".") or entry.name in skip):
                        continue
                except OSError:
                    continue
                queue.append((Path(entry.path), depth + 1))
    return None


def _ollama_service():
    from jarvis_hub import stack
    return stack.Service("ollama", ["ollama", "serve"], "http://127.0.0.1:11434/api/tags",
                         hint="Install Ollama for local models.")


def ensure_ollama() -> str | None:
    """Best-effort start of the local model service; healthy pre-existing Ollama is left alone."""
    try:
        from jarvis_hub import stack
        svc = _ollama_service()
        if stack.probe(svc.health_url) is not None:
            return None
        if not shutil.which("ollama"):
            return "Ollama is not on PATH; local model chat needs it installed and running."
        outcomes = stack.up([svc], wait=8.0)
        if outcomes and not outcomes[0].ok:
            return f"Ollama did not start: {outcomes[0].detail}"
    except Exception:
        pass
    return None


def lifecycle_status(as_json: bool = False) -> int:
    from jarvis_hub import stack
    pet = find_desktop_assistant()
    svcs = stack.daily_services(str(pet) if pet else None)
    svcs = stack.status_services(svcs)
    outcomes = stack.status(svcs)
    rows = [{**o.__dict__, "ready": o.ready} for o in outcomes]
    if as_json:
        print(json.dumps(rows, indent=2))
    else:
        print(stack.render(outcomes))
        print("Ollama: " + ("reachable" if stack.probe("http://127.0.0.1:11434/api/tags") else "not reachable"))
        print("EMO folder: " + (str(pet) if pet else "not found"))
    return 0 if outcomes and all(o.ok for o in outcomes) else 1


def _arg_value(args: list[str], name: str) -> str | None:
    for index, arg in enumerate(args):
        if arg == name and index + 1 < len(args):
            return args[index + 1]
        if arg.startswith(name + "="):
            return arg.split("=", 1)[1]
    return None


def _add_discovered_pet(args: list[str]) -> list[str]:
    """Append the auto-located EMO folder unless a folder is already configured."""
    from jarvis_hub import stack
    if _arg_value(args, "--doit-dir") is not None:
        return args
    if any(s.name == "doit" for s in stack.daily_services(None)):
        return args
    pet = find_desktop_assistant()
    if pet is not None:
        args.extend(["--doit-dir", str(pet)])
    return args


def _restart(no_browser: bool = False, doit_dir: str | None = None) -> int:
    from jarvis_hub import cli, stack
    stopped = stack.down(only=["doit", "dashboard"])
    for outcome in stopped:
        if not outcome.ok:
            print(stack.render([outcome]), file=sys.stderr)
    warning = ensure_ollama()
    if warning:
        print(warning, file=sys.stderr)
    args = ["start"]
    if no_browser:
        args.append("--no-browser")
    if doit_dir:
        args.extend(["--doit-dir", doit_dir])
    else:
        _add_discovered_pet(args)
    return cli.main(args)


def main():
    args = list(sys.argv[1:]) or ["start"]
    if args[0].startswith("-") and args[0] not in ("--help", "-h"):
        args.insert(0, "start")
    from jarvis_hub import cli, stack
    if args[0] == "status" and not any(a.startswith("--only") for a in args):
        return lifecycle_status("--json" in args)
    if args[0] == "restart":
        return _restart("--no-browser" in args, _arg_value(args, "--doit-dir"))
    if args[0] == "start":
        _add_discovered_pet(args)
    if args[0] == "start":
        warning = ensure_ollama()
        if warning:
            print(warning, file=sys.stderr)
    return cli.main(args)

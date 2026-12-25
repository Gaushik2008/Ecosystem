"""Clean-environment install, upgrade, restart and uninstall check (Linux/macOS).

Builds wheels for the current checkout and for an older release (schema 3), installs
the old one into a fresh virtual environment with an empty HOME, creates data,
upgrades to the current wheel, and verifies migration, dashboard startup, Command
Centre persistence across a restart, launcher installation and uninstall.

Usage: python scripts/clean_install_e2e.py [--old-ref b1e5119]
"""
import argparse
import json
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
import venv
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def sh(*args, env=None, cwd=None, timeout=300):
    result = subprocess.run([str(a) for a in args], env=env, cwd=cwd, capture_output=True, text=True, timeout=timeout)
    if result.returncode:
        raise RuntimeError(f"{' '.join(map(str, args))} failed:\n{result.stdout}\n{result.stderr}")
    return result.stdout.strip()


def build_wheel(source: Path, out: Path) -> Path:
    sh(sys.executable, "-m", "pip", "wheel", "--no-deps", "--no-build-isolation", "-q", "-w", out, source, timeout=600)
    return max(out.glob("jarvis_hub-*.whl"), key=lambda p: p.stat().st_mtime)


class Dashboard:
    def __init__(self, hub, env, home):
        (home / "dashboard.json").unlink(missing_ok=True)  # releases before the SIGTERM fix could leave a stale file
        self.proc = subprocess.Popen([hub, "dashboard", "--port", "0"], env=env, stdout=subprocess.PIPE,
                                     stderr=subprocess.STDOUT, text=True)
        discovery = home / "dashboard.json"
        deadline = time.monotonic() + 30
        while not discovery.exists():
            if self.proc.poll() is not None or time.monotonic() > deadline:
                raise RuntimeError("Dashboard did not start:\n" + (self.proc.stdout.read() if self.proc.stdout else ""))
            time.sleep(0.1)
        info = json.loads(discovery.read_text())
        self.base, self.token = f"http://127.0.0.1:{info['port']}", info["token"]

    def call(self, path, method="GET", data=None):
        req = urllib.request.Request(self.base + path, method=method, headers={"Authorization": "Bearer " + self.token,
                                     "Content-Type": "application/json"}, data=json.dumps(data).encode() if data is not None else None)
        with urllib.request.urlopen(req, timeout=10) as response:
            return json.loads(response.read())

    def stop(self):
        self.proc.terminate()
        self.proc.wait(10)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--old-ref", default="b1e5119", help="an older release commit with schema 3")
    args = parser.parse_args()
    work = Path(tempfile.mkdtemp(prefix="eco-clean-"))
    steps = []
    try:
        old_src = work / "old-src"
        sh("git", "-C", ROOT, "worktree", "add", "-q", "--detach", old_src, args.old_ref)
        try:
            old_wheel = build_wheel(old_src, work / "old-dist")
        finally:
            sh("git", "-C", ROOT, "worktree", "remove", "--force", old_src)
        new_wheel = build_wheel(ROOT, work / "new-dist")
        steps.append(f"built {old_wheel.name} ({args.old_ref}) and {new_wheel.name}")

        home = work / "home"
        home.mkdir(mode=0o700)
        home.chmod(0o700)  # Ecosystem refuses a state directory others can write to
        venv.create(work / "venv", with_pip=True)
        bin_dir = work / "venv" / "bin"
        hub, py = bin_dir / "jarvis-hub", bin_dir / "python"
        env = {"PATH": f"{bin_dir}:/usr/bin:/bin", "HOME": str(home), "JARVIS_HUB_HOME": str(home),
               "PIP_NO_CACHE_DIR": "1", "JARVIS_HUB_SEMANTIC": "0"}

        sh(py, "-m", "pip", "install", "-q", old_wheel, env=env)
        sh(hub, "command", "/memory", "save", "Clean install check memory", env=env)
        dash = Dashboard(hub, env, home)
        dash.stop()
        steps.append("old release installed into an empty HOME, memory saved, dashboard started")

        sh(py, "-m", "pip", "install", "-q", "--force-reinstall", "--no-deps", new_wheel, env=env)  # same version number
        sh(py, "-m", "pip", "check", env=env)
        version = sh(hub, "--version", env=env)
        steps.append(f"upgraded in place to {version}; pip check clean")
        assert "Clean install check memory" in sh(hub, "command", "/memory", "list", env=env)
        steps.append("memory saved by the old release is still present after the upgrade")

        dash = Dashboard(hub, env, home)
        assert dash.call("/v1/health")["status"] == "ok"
        task = {"id": "clean1", "k": "planner", "t": "Survive restart", "d": time.strftime("%Y-%m-%d"), "st": 0,
                "x": {"repeat": "daily"}}
        v = dash.call("/v1/hq/state", "POST", {"items": [task], "dash": None, "base_version": 0})["version"]
        dash.call("/v1/hq/state", "POST", {"items": [{**task, "st": 1}], "dash": None, "base_version": v})
        dash.call("/v1/hq/timer", "POST", {"action": "start", "minutes": 25})
        dash.stop()
        steps.append("dashboard on schema 4: health ok, recurring task completed, focus timer started")

        dash = Dashboard(hub, env, home)
        items = dash.call("/v1/hq")["items"]
        assert [i["st"] for i in items] == [1, 0] and items[1]["d"] > task["d"], items
        assert dash.call("/v1/hq/timer")["active"] is True
        assert dash.call("/v1/hq/vitals")["health"]["cpu_count"]
        dash.stop()
        steps.append("after restart: tracker, next recurrence and running timer recovered")
        schema = sh(py, "-c", "from jarvis_hub import db\nwith db.connect() as c: print(max(r[0] for r in c.execute('SELECT version FROM schema_migrations')))", env=env)
        assert schema == "4", schema

        fake = work / "openjarvis"
        fake.write_text("#!/bin/sh\necho openjarvis \"$@\"\n")
        fake.chmod(0o755)
        target = home / ".local" / "bin" / "jarvis"
        sh(hub, "install-launcher", "--target", target, "--real-jarvis", fake, env=env)
        launcher_env = {**env, "PATH": f"{bin_dir}:{env['PATH']}"}
        assert sh(target, "status", env=launcher_env) == "openjarvis status"
        assert "doctor" in sh(target, "eco", "--help", env=launcher_env)
        steps.append("launcher installed; OpenJarvis verbs untouched, 'jarvis eco' reaches jarvis-hub")

        sh(py, "-m", "pip", "uninstall", "-y", "-q", "jarvis-hub", env=env)
        assert not hub.exists(), "jarvis-hub still installed"
        assert (home / "ecosystem.db").exists() and (home / "memory.db").exists(), "user data was removed"
        steps.append("uninstalled; user data in JARVIS_HUB_HOME is kept")
        print("\n".join("ok  " + s for s in steps))
        return 0
    except Exception as exc:  # report what passed before the failure
        print("\n".join("ok  " + s for s in steps))
        print(f"FAIL {exc}")
        return 1
    finally:
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())

"""One supervised POSIX child. EOF on the control pipe revokes execution."""
import hashlib
import json
import os
import select
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

from jarvis_hub import inference
from jarvis_hub.dispatch import _clean_env, build_plan
from jarvis_hub.providers import launch_environment
from jarvis_hub.router import analyze_task
from jarvis_hub.workspace import workspace_lock


def validate(request):
    task, cwd, limit = request["task"], request["cwd"], request["timeout"]
    if (request.get("approve") is not True or request.get("platform") != "openjarvis"
            or not isinstance(task, str) or not task.strip() or len(task) > 4096
            or not task.isprintable() or analyze_task(task).sensitive
            or not isinstance(cwd, str) or not os.path.isabs(cwd) or not os.path.isdir(cwd)
            or type(limit) is not int or not 1 <= limit <= 3600):
        raise ValueError("Expected an approved non-sensitive OpenJarvis task and timeout of 1–3600 seconds.")
    exe = shutil.which("jarvis")
    if not exe:
        raise ValueError("OpenJarvis is unavailable.")
    plan = build_plan("openjarvis", task, cwd)
    plan.argv[0] = os.path.abspath(exe)
    directory = Path(cwd).stat()
    binary = Path(exe).stat()
    fields = [plan.to_dict(), plan.private_binding(), limit, directory.st_dev, directory.st_ino,
              binary.st_dev, binary.st_ino, binary.st_mtime_ns, binary.st_size]
    fingerprint = hashlib.sha256(json.dumps(fields, sort_keys=True).encode()).hexdigest()
    return plan, fingerprint


def run():
    if os.environ.get("JARVIS_HUB_ALLOW_RUN") != "1":
        return 4
    line = sys.stdin.buffer.readline(65536)
    request = json.loads(line)
    plan, binding = validate(request)
    if binding != request["binding"]:
        return 4
    lock_fds = []
    queued = time.monotonic()
    try:
        # One inference at a time across JARVIS; readable stdin is this worker's cancel signal.
        with workspace_lock(plan.cwd, inherited_fds=lock_fds if os.name == "posix" else None) as target, \
                inference.slot("agent", plan.platform_id, cancelled=lambda: bool(select.select([0], [], [], 0)[0]),
                               timeout=request["timeout"]):
            # The directory or executable may have changed during acquisition.
            if validate(request)[1] != binding:
                return 4
            with launch_environment(plan, target) as extra:
                return _run_child(plan.argv, target, max(request["timeout"] - (time.monotonic() - queued), 0.001),
                                  lock_fds, {**extra, inference.HELD_ENV: "1"})
    except inference.Cancelled:
        return 2
    except inference.Timeout:
        return 3


def _run_child(argv, cwd, timeout, lock_fds=(), extra=None):
    if select.select([0], [], [], 0)[0]:
        return 2
    process_options = {"pass_fds": tuple(lock_fds)} if os.name == "posix" else {}
    child = subprocess.Popen(argv, cwd=cwd, env=_clean_env(extra or {}),
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, start_new_session=True,
                             **process_options)
    deadline = time.monotonic() + timeout
    try:
        while True:
            left = deadline - time.monotonic()
            if left <= 0:
                return 3
            if select.select([0], [], [], min(left, 0.05))[0]:
                return 2
            # WNOWAIT keeps the leader PID reserved while descendants are cleaned up.
            result = os.waitid(os.P_PID, child.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT)
            if result is not None:
                return 0 if result.si_code == os.CLD_EXITED and result.si_status == 0 else 1
    finally:
        # Keep the group leader unreaped until escalation ends so its PID cannot be reused.
        if child.returncode is None:
            try:
                os.killpg(child.pid, signal.SIGTERM)
                time.sleep(0.35)
                os.killpg(child.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            child.wait()


if __name__ == "__main__":
    try:
        sys.exit(run())
    except (KeyError, TypeError, ValueError, OSError):
        sys.exit(4)

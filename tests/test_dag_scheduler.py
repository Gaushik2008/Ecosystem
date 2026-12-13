"""Phase 2 acceptance tests for genuine concurrent DAG execution and workspace isolation."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from jarvis_hub import checkpoints, cli, router, workspace


pytestmark = pytest.mark.skipif(os.name != "posix", reason="POSIX executable subprocess fixtures")


def _install_timed_jarvis(bin_dir: Path, log_dir: Path) -> None:
    exe = bin_dir / "jarvis"
    exe.write_text(f"""#!{sys.executable}
import json, os, sys, time
from pathlib import Path

prompt = sys.argv[-1]
log_dir = Path({str(log_dir)!r})
log_dir.mkdir(parents=True, exist_ok=True)
tag = prompt.split()[0]
active_file = log_dir / f"active-{{tag}}-{{os.getpid()}}"
active_file.write_text(os.getcwd())
start = time.monotonic()

# Record peak concurrency observed
peaks = log_dir / "peaks"
count = len(list(log_dir.glob("active-*")))
with open(peaks, "a") as pf:
    pf.write(f"{{count}}\\n")

if "fail" in prompt:
    time.sleep(0.15)
    active_file.unlink(missing_ok=True)
    print("failed output")
    sys.exit(1)

if "slow_barrier" in prompt:
    # Wait until at least 2 concurrent markers exist, proving genuine overlap.
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        if len(list(log_dir.glob("active-*"))) >= 2:
            break
        time.sleep(0.02)
    else:
        active_file.unlink(missing_ok=True)
        print("did not overlap", file=sys.stderr)
        sys.exit(2)
    time.sleep(0.1)
elif "sleep_long" in prompt:
    (log_dir / f"started-{{tag}}").write_text(str(os.getpid()))
    time.sleep(15)
else:
    time.sleep(0.25)

end = time.monotonic()
active_file.unlink(missing_ok=True)
record = {{"tag": tag, "start": start, "end": end, "cwd": os.path.realpath(os.getcwd())}}
(log_dir / f"done-{{tag}}-{{os.getpid()}}.json").write_text(json.dumps(record))
print(f"ok-{{tag}}")
""")
    exe.chmod(0o700)


@pytest.fixture
def dag_env(monkeypatch, tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log_dir = tmp_path / "logs"
    _install_timed_jarvis(bin_dir, log_dir)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("JARVIS_HUB_ALLOW_RUN", "1")
    monkeypatch.setattr(router, "default_probes", lambda: {"openjarvis": lambda: True})
    monkeypatch.setattr("jarvis_hub.delegate.sdk_ready", lambda: False)
    ws1 = tmp_path / "ws1"
    ws2 = tmp_path / "ws2"
    ws3 = tmp_path / "ws3"
    for d in (ws1, ws2, ws3):
        d.mkdir()
    return tmp_path, log_dir, ws1, ws2, ws3


def test_independent_steps_genuinely_overlap_and_wait_for_prereqs(dag_env, capsys):
    tmp_path, log_dir, ws1, ws2, ws3 = dag_env
    # Steps 1 & 2 are independent in separate workspaces and wait on a shared barrier;
    # Step 3 depends on both 1 and 2.
    rc = cli.main([
        "workflow", "--execute", "--json", "--cwd", str(ws1),
        "--workers", "2", "--approve-scope", "--yes",
        "--step-cwd", f"1={ws1}", "--step-cwd", f"2={ws2}", "--step-cwd", f"3={ws3}",
        "--depends-on", "3=1,2",
        "compare_a slow_barrier", "compare_b slow_barrier", "compare_c final",
    ])
    assert rc == 0
    report = json.loads(capsys.readouterr().out)
    assert [s["status"] for s in report["steps"]] == ["succeeded", "succeeded", "succeeded"]
    records = {
        json.loads(p.read_text())["tag"]: json.loads(p.read_text())
        for p in log_dir.glob("done-*.json")
    }
    assert records["compare_a"]["start"] < records["compare_b"]["end"]
    assert records["compare_b"]["start"] < records["compare_a"]["end"]
    assert records["compare_c"]["start"] >= max(records["compare_a"]["end"], records["compare_b"]["end"])


def test_worker_concurrency_limit_is_enforced(dag_env, capsys):
    tmp_path, log_dir, ws1, ws2, ws3 = dag_env
    ws4 = tmp_path / "ws4"
    ws4.mkdir()
    rc = cli.main([
        "workflow", "--execute", "--json", "--cwd", str(ws1),
        "--workers", "2", "--approve-scope", "--yes",
        "--step-cwd", f"1={ws1}", "--step-cwd", f"2={ws2}",
        "--step-cwd", f"3={ws3}", "--step-cwd", f"4={ws4}",
        "--depends-on", "4=1,2,3",
        "compare_1 work", "compare_2 work", "compare_3 work", "compare_4 done",
    ])
    assert rc == 0
    capsys.readouterr()
    peaks = [int(x) for x in (log_dir / "peaks").read_text().splitlines()]
    assert max(peaks) <= 2


def test_overlapping_and_symlinked_workspaces_serialize_safely(dag_env, capsys):
    tmp_path, log_dir, ws1, _, _ = dag_env
    symlink_ws = tmp_path / "ws1-link"
    symlink_ws.symlink_to(ws1)
    assert workspace.paths_overlap(ws1, symlink_ws)
    assert workspace.paths_overlap(ws1, ws1 / "sub" if (ws1 / "sub").mkdir() is None else ws1)

    # Even with workers=2, ws1 and symlink -> ws1 must NEVER run concurrently.
    rc = cli.main([
        "workflow", "--execute", "--json", "--cwd", str(ws1),
        "--workers", "2", "--approve-scope", "--yes",
        "--step-cwd", f"1={ws1}", "--step-cwd", f"2={symlink_ws}",
        "--depends-on", "2=",
        "compare_1 overlap", "compare_2 overlap",
    ])
    assert rc == 0
    capsys.readouterr()
    peaks = [int(x) for x in (log_dir / "peaks").read_text().splitlines()]
    assert max(peaks) == 1


def test_git_worktree_isolation_runs_same_repo_in_parallel_without_auto_merge(dag_env, capsys):
    tmp_path, log_dir, _, _, _ = dag_env
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "Tester"], cwd=repo, check=True)
    (repo / "README.md").write_text("base\n")
    subprocess.run(["git", "add", "README.md"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=repo, check=True)

    rc = cli.main([
        "workflow", "--execute", "--json", "--cwd", str(repo),
        "--workers", "2", "--isolation", "worktree", "--approve-scope", "--yes",
        "--depends-on", "2=",
        "compare_wt1 slow_barrier", "compare_wt2 slow_barrier",
    ])
    assert rc == 0
    report = json.loads(capsys.readouterr().out)
    cwds = [s["effective_cwd"] for s in report["steps"]]
    assert len(set(cwds)) == 2
    assert all(Path(c) != repo.resolve() and Path(c).exists() for c in cwds)


def test_failure_policies_block_dependents_vs_stop_all(dag_env, capsys):
    _, _, ws1, ws2, ws3 = dag_env
    # block_dependents: step 1 fails, step 3 (depends on 1) is blocked, step 2 (independent) succeeds.
    rc = cli.main([
        "workflow", "--execute", "--json", "--cwd", str(ws1),
        "--workers", "2", "--failure-policy", "block_dependents", "--approve-scope", "--yes",
        "--step-cwd", f"1={ws1}", "--step-cwd", f"2={ws2}", "--step-cwd", f"3={ws3}",
        "--depends-on", "3=1",
        "compare_1 fail", "compare_2 work", "compare_3 blocked",
    ])
    assert rc == 1
    report = json.loads(capsys.readouterr().out)
    assert [s["status"] for s in report["steps"]] == ["failed", "succeeded", "blocked"]
    assert checkpoints.public_rows(report["workflow_id"])[0]["state"] == "failed"


def test_parallel_cancellation_and_no_replay_on_resume(dag_env, tmp_path, capsys):
    _, log_dir, ws1, ws2, ws3 = dag_env
    proc = subprocess.Popen(
        [
            sys.executable, "-m", "jarvis_hub", "workflow", "--execute", "--json",
            "--cwd", str(ws1), "--workers", "2", "--approve-scope", "--yes",
            "--step-cwd", f"1={ws1}", "--step-cwd", f"2={ws2}", "--step-cwd", f"3={ws3}",
            "--depends-on", "3=1,2",
            "compare_fast ok", "compare_slow sleep_long", "compare_after ok",
        ],
        cwd=tmp_path,
        env=dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1] / "src")),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        deadline = time.monotonic() + 8.0
        while time.monotonic() < deadline:
            if (log_dir / "started-compare_slow").exists() and list(log_dir.glob("done-compare_fast-*.json")):
                break
            time.sleep(0.05)
        else:
            pytest.fail("Parallel tasks did not reach expected state")

        wid = checkpoints.public_rows()[0]["id"]
        assert cli.main(["workflows", "cancel", wid]) == 0
        capsys.readouterr()
        stdout, stderr = proc.communicate(timeout=10)
        assert proc.returncode == 1, stderr
        report = json.loads(stdout)
        assert report["steps"][0]["status"] == "succeeded"
        assert report["steps"][1]["status"] == "cancelled"
        assert report["steps"][2]["status"] in {"skipped", "blocked"}
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5)

    # Clear fast done marker and verify scope tampering is rejected and step 1 is not replayed.
    for p in log_dir.glob("done-compare_fast-*.json"):
        p.unlink()
    inputs = ["compare_fast ok", "compare_slow sleep_long", "compare_after ok"]
    # Without --retry-reviewed, resume is rejected because step 2 started before cancel.
    assert cli.main([
        "workflows", "resume", wid, "--cwd", str(ws1), "--workers", "2",
        "--approve-scope", "--yes",
        "--step-cwd", f"1={ws1}", "--step-cwd", f"2={ws2}", "--step-cwd", f"3={ws3}",
        "--depends-on", "3=1,2", *inputs,
    ]) == 1
    capsys.readouterr()

    # Changing workers/scope fails closed.
    assert cli.main([
        "workflows", "resume", wid, "--cwd", str(ws1), "--workers", "3",
        "--approve-scope", "--yes", "--retry-reviewed",
        "--step-cwd", f"1={ws1}", "--step-cwd", f"2={ws2}", "--step-cwd", f"3={ws3}",
        "--depends-on", "3=1,2", *inputs,
    ]) == 1
    assert not list(log_dir.glob("done-compare_fast-*.json"))


def test_resume_skips_succeeded_step_and_completes_remaining_dag(dag_env, capsys):
    tmp_path, log_dir, ws1, ws2, ws3 = dag_env
    fail_once = log_dir / "fail_once"
    fail_once.parent.mkdir(parents=True, exist_ok=True)
    fail_once.write_text("1")
    exe = tmp_path / "bin" / "jarvis"
    exe.write_text(f"""#!{sys.executable}
import os, sys, time
from pathlib import Path
prompt = sys.argv[-1]
tag = prompt.split()[0]
log_dir = Path({str(log_dir)!r})
(log_dir / f"ran-{{tag}}").open("a").write("1\\n")
marker = log_dir / "fail_once"
if tag == "compare_2" and marker.exists():
    marker.unlink()
    sys.exit(1)
print(f"ok-{{tag}}")
""")
    exe.chmod(0o700)

    inputs = ["compare_1 ok", "compare_2 maybe", "compare_3 final"]
    common = [
        "--cwd", str(ws1), "--workers", "2", "--approve-scope", "--yes",
        "--step-cwd", f"1={ws1}", "--step-cwd", f"2={ws2}", "--step-cwd", f"3={ws3}",
        "--depends-on", "3=1,2",
    ]
    assert cli.main(["workflow", "--execute", "--json", *common, *inputs]) == 1
    first_report = json.loads(capsys.readouterr().out)
    wid = first_report["workflow_id"]
    assert [s["status"] for s in first_report["steps"]] == ["succeeded", "failed", "blocked"]

    assert cli.main(["workflows", "resume", wid, "--retry-reviewed", "--json", *common, *inputs]) == 0
    resumed = json.loads(capsys.readouterr().out)
    assert [s["status"] for s in resumed["steps"]] == ["succeeded", "succeeded", "succeeded"]
    assert len((log_dir / "ran-compare_1").read_text().splitlines()) == 1
    assert len((log_dir / "ran-compare_2").read_text().splitlines()) == 2
    assert len((log_dir / "ran-compare_3").read_text().splitlines()) == 1


def test_scope_rejects_unauthorized_provider_and_workspace(dag_env):
    from jarvis_hub.workflow import workflow
    _, _, ws1, ws2, _ = dag_env
    rc = workflow(
        ["compare tools"], str(ws1), execute=True, as_json=True, launch=cli._foreground,
        workers=1, approve_scope=True, yes=True, allowed_providers=["claude_code_fcc"],
    )
    assert rc == 2
    rc2 = workflow(
        ["compare tools"], str(ws1), execute=True, as_json=True, launch=cli._foreground,
        workers=1, approve_scope=True, yes=True, allowed_workspaces=[str(ws2)],
    )
    assert rc2 == 2

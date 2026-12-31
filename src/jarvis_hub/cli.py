"""Command line: jarvis-hub recommend | feedback | delegate | plan | run | doctor | mcp | config"""

from __future__ import annotations

import argparse
import json
import os
import random
import sys
import time
from dataclasses import asdict, replace

from jarvis_hub import __version__, feedback, tasks
from jarvis_hub.dispatch import LaunchPlan, RunResult, build_plan, run_plan
from jarvis_hub.doctor import render, run_checks
from jarvis_hub.profiles import DEFAULT_PROFILES
from jarvis_hub.providers import PROVIDERS
from jarvis_hub.router import analyze_task, recommend


def _snippet(kind: str) -> str:
    cmd, args = "jarvis-hub", ["mcp"]
    if kind == "openjarvis":
        servers = json.dumps([{"name": "hub", "command": cmd, "args": args}])
        return ("# add to ~/.openjarvis/config.toml\n[tools.mcp]\nenabled = true\n"
                f"servers = '{servers}'\n")
    if kind == "freebuff":
        return json.dumps({"mcpServers": {"hub": {"command": cmd, "args": args}}},
                          indent=2)
    raise SystemExit(f"unknown config target: {kind}")


def _dispatch(task_id, plan, timeout, deadline, guard, retries):
    if guard is None:
        return run_plan(plan, cwd=plan.cwd, timeout=timeout)
    end = min(deadline, time.monotonic() + timeout)
    attempt = 0
    while True:
        executable = guard()
        remaining = end - time.monotonic()
        if isinstance(executable, dict):
            executable = executable.get("paths", executable).get(plan.platform_id)
        if not executable or (plan.cancelled and plan.cancelled()) or remaining <= 0:
            return RunResult(False, "", cancelled=True, error_code="cancelled")
        pinned = replace(plan, argv=[executable, *plan.argv[1:]], cwd=os.path.realpath(plan.cwd))
        result = run_plan(pinned, cwd=pinned.cwd, timeout=remaining)
        # Only this internal error is known to precede Popen. Provider text
        # and exit codes cannot request another launch.
        if result.error_code != "workspace_busy" or attempt >= retries:
            return result
        delay = random.uniform(0.1, 0.2) * 2 ** attempt
        if plan.cancelled() or time.monotonic() + delay >= end:
            return result
        attempt += 1
        tasks.record_retry(task_id, attempt, delay)
        time.sleep(delay)


def _foreground(plan: LaunchPlan, task: str, timeout: int, *, yes=False, require_output=False,
                before_run=None, deadline=None, guard=None, retries=0,
                fallback_providers=(), retry_budget=0, task_id=None, started=None):
    def parameters():
        return (plan.platform_id, plan.argv, plan.cwd, task,
                [plan.mode, plan.stdin, plan.private_binding(), timeout, plan.expected_artifact])

    with tasks.foreground(*parameters(), task_id=task_id) as (task_id, digest):
        tasks.transition(task_id, "awaiting_approval")
        if started is not None:
            started()
        try:
            if not yes:
                print("Run this now? [y/N] ", end="", file=sys.stderr, flush=True)
            confirmed = yes or input("").strip().lower() in ("y", "yes")
        except (EOFError, KeyboardInterrupt):
            confirmed = False
        plan.cancelled = tasks.cancellation_path(task_id).exists
        if (not confirmed or plan.cancelled() or (before_run and not before_run(task_id))
                or tasks.binding(task_id, *parameters()) != digest):
            tasks.transition(task_id, "cancelled")
            return task_id, "cancelled", None
        tasks.transition(task_id, "approved", digest=digest)
        tasks.transition(task_id, "running", digest=digest)
        try:
            executables = guard() if guard else None
            approved_path = (executables.get("paths", executables).get(plan.platform_id)
                             if isinstance(executables, dict) else executables)
            result = (RunResult(False, "", error_code="provider_unavailable")
                      if guard and not approved_path and fallback_providers else
                      _dispatch(task_id, plan, timeout, deadline, guard, retries))
        except KeyboardInterrupt:
            tasks.transition(task_id, "interrupted", digest=digest)
            return task_id, "interrupted", None
        if result.cancelled:
            tasks.transition(task_id, "cancelled", digest=digest)
            return task_id, "cancelled", None
        if plan.expected_artifact and result.ok and (result.verification or {}).get("status") != "passed":
            result = RunResult(False, "", "Verification evidence missing.", error_code="verification_failed",
                               verification={"status": "failed", "reason": "missing"})
        if require_output and result.ok and not result.output.strip() and not plan.expected_artifact:
            result = RunResult(False, "", "Empty response from runner.", error_code="invalid_output")
        final_platform = plan.platform_id
        if (result.error_code == "provider_unavailable" and yes and guard and fallback_providers
                and type(retry_budget) is int and retry_budget > 0):
            remaining = retry_budget
            for provider_id in fallback_providers:
                if remaining <= 0:
                    break
                remaining -= 1
                if provider_id == final_platform:
                    continue
                provider = PROVIDERS.get(provider_id)
                try:
                    ready = bool(provider and provider.available())
                    alternative = build_plan(provider_id, task, plan.cwd) if ready else None
                except (OSError, RuntimeError, ValueError):
                    ready, alternative = False, None
                if not ready or not alternative or not alternative.argv:
                    try:
                        tasks.record_provider_failover(task_id, final_platform, provider_id, "unavailable")
                    except (OSError, ValueError):
                        result = RunResult(False, "", "Could not persist failover decision.",
                                           error_code="unknown_failure")
                        break
                    continue
                alternative.expected_artifact = plan.expected_artifact
                alternative.cancelled = plan.cancelled
                try:
                    tasks.record_provider_failover(task_id, final_platform, provider_id, "attempted")
                except (OSError, ValueError):
                    result = RunResult(False, "", "Could not persist failover decision.",
                                       error_code="unknown_failure")
                    break
                final_platform = provider_id
                result = _dispatch(task_id, alternative, timeout, deadline, guard, 0)
                if result.cancelled:
                    tasks.transition(task_id, "cancelled", digest=digest)
                    return task_id, "cancelled", result
                if result.error_code != "provider_unavailable":
                    break
        state = "succeeded" if result.ok else "failed"
        tasks.transition(task_id, state, digest=digest, exit_code=int(not result.ok),
                         failure_class=result.error_code, verification=result.verification,
                         platform=final_platform)
        return task_id, state, result


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="jarvis-hub", description=__doc__)
    ap.add_argument("--version", action="version", version=__version__)
    sub = ap.add_subparsers(dest="cmd", required=True)

    from jarvis_hub import (planner, checkpoints, supervisor, dashboard, agency, acceptance,
                            multi_agent, nim, nebius, local_ai, operating_profile)
    agency.register(sub)
    multi_agent.register(sub)
    acceptance.register(sub)
    nim.register(sub)
    nebius.register(sub)
    operating_profile.register(sub)
    local_ai.register(sub)
    costs = sub.add_parser("costs", help="show local and estimated cloud token usage")
    costs.add_argument("--json", action="store_true", help="emit the versioned usage report")
    evaluation = sub.add_parser("evaluate", help="run synthetic offline behavioral checks")
    evaluation.add_argument("--json", action="store_true", help="report all scenario results")
    checkpoints.register(sub)
    planner.register(sub)
    dashboard.register(sub)
    r = sub.add_parser("recommend", help="rank platforms for a task (read-only)")
    r.add_argument("task")
    r.add_argument("--top", type=int, default=3)
    r.add_argument("--json", action="store_true")
    r.add_argument("--use-history", action="store_true", help="consider retained execution outcomes")
    r.add_argument("--no-feedback", action="store_true", help="ignore local routing feedback")
    g = r.add_mutually_exclusive_group()
    g.add_argument("--llm", action="store_true", help="read the task with the LLM classifier (needs JARVIS_HUB_LLM_URL)")
    g.add_argument("--no-llm", action="store_true", help="keyword rules only, even if the classifier is configured")

    f = sub.add_parser("feedback", help="manage aggregate local routing preferences")
    actions = f.add_subparsers(dest="action", required=True)
    record = actions.add_parser("record", help="rate a platform for a task using keywords only")
    record.add_argument("--platform", required=True, choices=list(DEFAULT_PROFILES))
    record.add_argument("--outcome", required=True, choices=feedback.OUTCOMES)
    record.add_argument("task")
    actions.add_parser("show", help="display local counts as JSON")
    clear = actions.add_parser("clear", help="delete all saved counts")
    clear.add_argument("--yes", action="store_true", help="confirm deletion")

    metrics = sub.add_parser("metrics", help="aggregate retained execution history without recovery")
    metrics.add_argument("--json", action="store_true", help="emit the versioned aggregate report")

    t = sub.add_parser("tasks", help="inspect safe local execution history")
    t.add_argument("--json", action="store_true")
    ta=t.add_subparsers(dest="task_action", required=True)
    supervisor.register(sub, ta)
    listing=ta.add_parser("list", help="list recent tasks")
    listing.add_argument("--json", action="store_true")
    show=ta.add_parser("show", help="show a task record")
    show.add_argument("id")
    show.add_argument("--json", action="store_true")

    d = sub.add_parser("delegate", help="propose a hand-off without launching anything")
    d.add_argument("task")
    d.add_argument("--json", action="store_true", help="emit a structured decision and public plan")
    d.add_argument("--no-llm", action="store_true", help="use keyword analysis only")
    d.add_argument("--cwd", default=os.getcwd())

    workflow = sub.add_parser("workflow", help="preview up to five ordered tasks or approve each launch")
    workflow.add_argument("steps", nargs="+", metavar="TASK")
    workflow.add_argument("--cwd", default=os.getcwd())
    workflow.add_argument("--execute", action="store_true", help="prompt separately before each launch")
    workflow.add_argument("--json", action="store_true", help="print a versioned report on stdout")
    workflow.add_argument("--policy", help="strict JSON policy for a serial OpenJarvis workflow")
    workflow.add_argument("--approve-scope", help="explicitly authorize the fingerprint from policy preview")
    workflow.add_argument("--depends-on", action="append", metavar="STEP=PREREQUISITES",
                          help="declare 1-based dependencies, e.g. 3=1,2; custom declarations leave other steps independent")

    for name in ("plan", "run"):
        p = sub.add_parser(name, help=("show" if name == "plan" else "execute") + " the launch plan")
        p.add_argument("--platform", required=True, choices=list(DEFAULT_PROFILES))
        p.add_argument("--cwd", default=os.getcwd())
        p.add_argument("task")
        p.add_argument("--expect-artifact", help="verify a new or changed relative file on POSIX")
        if name == "plan":
            p.add_argument("--json", action="store_true", help="emit a public launch plan")
        if name == "run":
            p.add_argument("--yes", action="store_true", help="skip the interactive confirmation")
            p.add_argument("--timeout", type=int, default=600)

    for name, h in (("up", "start FCC, OpenJarvis and DO.IT with health checks"),
                    ("down", "stop only what `up` started"),
                    ("status", "health of FCC, OpenJarvis and DO.IT")):
        sp = sub.add_parser(name, help=h)
        sp.add_argument("--json", action="store_true", help="emit service outcomes as JSON")
        if name == "status":
            sp.add_argument("--strict", action="store_true", help="fail on non-2xx health responses")
        sp.add_argument("--only", help="comma list: fcc,jarvis,doit")
        if name != "down":
            sp.add_argument("--doit-dir", help="DesktopAssistant folder (or set JARVIS_HUB_DOIT_DIR)")
        if name == "up":
            sp.add_argument("--dry-run", action="store_true", help="preview commands offline without starting services")
            sp.add_argument("--allow-run", action="store_true",
                            help="start OpenJarvis with JARVIS_HUB_ALLOW_RUN=1 so platform_run works in chat")
            sp.add_argument("--wait", type=float, default=60.0, help="seconds to wait for each health check")

    sp = sub.add_parser("start", help="start JARVIS, open the Command Centre and start the EMO desktop app")
    sp.add_argument("--doit-dir", help="DesktopAssistant folder (or set JARVIS_HUB_DOIT_DIR, or doit.cwd in stack.json)")
    sp.add_argument("--no-browser", action="store_true", help="do not open the Command Centre in the browser")
    sub.add_parser("stop", help="stop what `start` started")
    rp = sub.add_parser("restart", help="stop owned services then start JARVIS and EMO again")
    rp.add_argument("--doit-dir", help="DesktopAssistant folder (or set JARVIS_HUB_DOIT_DIR, or doit.cwd in stack.json)")
    rp.add_argument("--no-browser", action="store_true", help="do not open the Command Centre in the browser")

    doctor = sub.add_parser("doctor", help="check installed tools and services")
    doctor.add_argument("--json", action="store_true", help="emit checks as JSON")
    storage_check = sub.add_parser("storage-check",
                                   help="check encrypted-at-rest storage policy (read-only; never migrates)")
    storage_check.add_argument("--json", action="store_true", help="emit a machine-readable report")
    storage_check.add_argument("--plan", action="store_true", help="include the reviewed legacy recovery steps")
    sub.add_parser("mcp", help="run the MCP server on stdio")
    c = sub.add_parser("config", help="print a config snippet")
    c.add_argument("target", choices=["openjarvis", "freebuff"])
    i = sub.add_parser("install-openjarvis",
                       help="connect Ecosystem to the native OpenJarvis CLI through supported hooks")
    i.add_argument("--config", help="path to config.toml (default: OPENJARVIS_CONFIG or ~/.openjarvis/config.toml)")
    i.add_argument("--force", action="store_true", help="replace conflicting MCP servers or prompt override after backup")
    i.add_argument("--json", action="store_true", help="emit the install summary as JSON")
    sub.add_parser("overview", help="print the compact live Ecosystem startup overview")
    l = sub.add_parser("install-launcher",
                       help="install the native jarvis launcher with overview and deterministic slash commands")
    l.add_argument("--target", help="launcher path (default: ~/.local/bin/jarvis)")
    l.add_argument("--real-jarvis", help="path to the real OpenJarvis executable")
    l.add_argument("--config", help="path to OpenJarvis config.toml (for launcher state)")
    l.add_argument("--json", action="store_true", help="emit the install summary as JSON")
    cmd = sub.add_parser("command", help="run an Ecosystem slash command against live backends")
    cmd.add_argument("text", nargs="+", metavar="COMMAND")
    cmd.add_argument("--json", action="store_true", help="emit the structured command result")

    a = ap.parse_args(argv)
    if hasattr(a, "task") and not a.task.strip():
        print("Provide a non-empty task.", file=sys.stderr)
        return 2
    if a.cmd == "nim":
        return nim.command(a)
    if a.cmd == "nebius":
        return nebius.command(a)
    if a.cmd == "profile":
        return operating_profile.command(a)
    if a.cmd == "local":
        return local_ai.command(a)
    if a.cmd == "costs":
        from jarvis_hub import usage
        try:
            report = {**usage.summary(), "nebius": nebius.status()}
        except usage.UsageError as exc:
            print(str(exc), file=sys.stderr)
            return 1
        if a.json:
            out = dict(report)
            state = out.get("state", out)
            if state.get("blocked") and "recovery_plan" not in out:
                # Read-only, reviewed migration guidance; never performed automatically.
                plan = storage.recovery_plan()
                out["recovery_plan"] = {"automatic": plan["automatic"], "destructive": plan["destructive"],
                                        "steps": plan["steps"]}
            print(json.dumps(out, indent=2))
        else:
            today = report["today"]
            print(f"Today: {today['local_requests']} local requests "
                  f"({today['local_prompt_tokens']} prompt / {today['local_completion_tokens']} completion tokens)")
            print(f"Today cloud: {today['cloud_requests']} Nebius requests, "
                  f"estimated cost {today['cloud_estimated_cost']:.6f}"
                  if today['cloud_cost_estimated'] else
                  f"Today cloud: {today['cloud_requests']} Nebius requests, cost not estimated (set prices)")
            print(report["cost_note"])
        return 0
    if a.cmd == "evaluate":
        from jarvis_hub.evaluation import run_evaluation
        report = run_evaluation()
        if a.json:
            print(json.dumps(report, ensure_ascii=True))
        else:
            print(f"{report['passed']}/{report['total']} offline behavioral checks passed.")
            for category, counts in report["by_category"].items():
                print(f"  {category}: {counts['passed']} passed, {counts['failed']} failed")
            print(report["scope"])
        return 0 if report["failed"] == 0 else 1
    if a.cmd == "acceptance":
        return acceptance.command(a, _foreground)
    if a.cmd == "agency":
        return agency.command(a, _foreground)
    if a.cmd == "multi-agent":
        return multi_agent.command(a, _foreground)
    if a.cmd == "storage-check":
        from jarvis_hub import storage
        try:
            report = storage.recovery_plan() if a.plan else storage.storage_info()
        except storage.StorageGuardError as exc:
            print(str(exc), file=sys.stderr)
            return 2
        if a.json:
            out = dict(report)
            state = out.get("state", out)
            if state.get("blocked") and "recovery_plan" not in out:
                # Read-only, reviewed migration guidance; never performed automatically.
                plan = storage.recovery_plan()
                out["recovery_plan"] = {"automatic": plan["automatic"], "destructive": plan["destructive"],
                                        "steps": plan["steps"]}
            print(json.dumps(out, indent=2))
        else:
            print(f"State directory: {report.get('path', report.get('state', {}).get('path'))}")
            state = report.get("state", report)
            print("Encrypted-at-rest: " + ("encrypted (" + str(state.get("fstype")) + ")" if state.get("encrypted") else "not detected"))
            print("Policy: " + ("required" if state.get("required") else "not required (set JARVIS_HUB_REQUIRE_ENCRYPTED_STORAGE=1 to require)"))
            if state.get("blocked"):
                print("BLOCKED: refusing plaintext state. Existing files were not modified.")
            if report.get("steps"):
                print("Reviewed recovery steps (manual, non-destructive):")
                for index, step in enumerate(report["steps"], 1):
                    print(f"  {index}. {step}")
        return 2 if report.get("blocked") or report.get("state", {}).get("blocked") else 0
    if a.cmd == "dashboard":
        return dashboard.command(a)
    if a.cmd == "metrics":
        from jarvis_hub.metrics import render as render_metrics, snapshot
        try:
            report = snapshot()
        except (OSError, ValueError):
            print("Execution metrics unavailable.", file=sys.stderr)
            return 1
        print(json.dumps(report, indent=2) if a.json else render_metrics(report))
        return 0
    if a.cmd == "workflows":
        return checkpoints.command(a, _foreground)
    if a.cmd == "goal":
        return planner.command(a, launch=_foreground)
    if a.cmd == "feedback":
        try:
            if a.action == "record":
                feedback.record(a.platform, a.outcome, analyze_task(a.task).needs)
                print("Local feedback recorded.")
            elif a.action == "show":
                print(json.dumps(feedback.load(), indent=2, sort_keys=True))
            elif a.yes:
                feedback.clear()
                print("Local feedback cleared.")
            else:
                print("Use feedback clear --yes to confirm deletion.", file=sys.stderr)
                return 2
        except (OSError, ValueError) as exc:
            print(exc, file=sys.stderr)
            return 1
        return 0
    if a.cmd == "recommend":
        rec = recommend(a.task, overrides_path=os.environ.get("JARVIS_HUB_OVERRIDES"),
                        use_llm=True if a.llm else (False if a.no_llm else None),
                        use_feedback=not a.no_feedback, use_history=a.use_history)
        print(json.dumps(rec.to_dict(), indent=2) if a.json else rec.render(top_n=a.top))
        return 0
    if a.cmd == "delegate":
        from jarvis_hub.delegate import propose
        proposal = propose(a.task, a.cwd, no_llm=a.no_llm)
        print(json.dumps(proposal.to_dict(), indent=2) if a.json else proposal.render())
        return 0
    if a.cmd == "workflow":
        from jarvis_hub.workflow import workflow
        return workflow(a.steps, a.cwd, execute=a.execute, as_json=a.json, launch=_foreground,
                        dependencies=a.depends_on, policy_path=a.policy, approval=a.approve_scope)
    if a.cmd in ("plan", "run"):
        plan = build_plan(a.platform, a.task, a.cwd)
        if a.expect_artifact is not None:
            from jarvis_hub.verification import validate_path
            try:
                if not plan.argv:
                    raise ValueError
                plan.expected_artifact = validate_path(a.expect_artifact)
            except ValueError:
                print("Invalid or unsupported artifact check.", file=sys.stderr)
                return 2
    if a.cmd == "plan":
        print(json.dumps(plan.to_dict(), indent=2) if a.json else plan.describe())
        return 0
    if a.cmd == "supervisor" or (a.cmd == "tasks" and a.task_action in ("submit", "cancel")):
        try:
            result = tasks.request_cancel(a.id) if a.cmd == "tasks" and a.task_action == "cancel" else None
            if result is None:
                result = supervisor.command(a)
            print(json.dumps(result, indent=2))
            return 0
        except (OSError, ValueError) as exc:
            print(f"Supervisor request failed. {exc}", file=sys.stderr)
            return 1
    if a.cmd == "tasks":
        try:
            if a.task_action == "watch":
                return supervisor.watch(a.id)
            background = supervisor.snapshot()
            if a.task_action == "list":
                record = list(reversed(background)) + tasks.list_tasks()
            else:
                record = next((r for r in background if r["id"] == a.id), None) or tasks.get(a.id)
            if a.task_action == "show" and record is None:
                print("Task not found.", file=sys.stderr)
                return 1
            print(json.dumps(record, indent=2) if a.json else (
                "\n".join(f"{x['id']}  {x['state']}  {x['platform']}  {x['updated_at']}" for x in record)
                if a.task_action == "list" else
                f"{record['id']}\nState: {record['state']}\nPlatform: {record['platform']}\n"
                f"Created: {record['created_at']}\nUpdated: {record['updated_at']}\nExit code: {record.get('exit_code', 'unavailable')}\n"
                "Task text, working directory and output are not stored."))
            return 0
        except (OSError, ValueError) as exc:
            print(exc, file=sys.stderr)
            return 1
    if a.cmd == "run":
        print(plan.describe())
        if plan.argv is None:
            return 1
        try:
            task_id, state, res = _foreground(plan, a.task, a.timeout, yes=a.yes)
        except (OSError, ValueError) as exc:
            print(f"Could not update task history: {exc}", file=sys.stderr)
            return 1
        if state == "interrupted":
            print(f"Interrupted. Task ID: {task_id}", file=sys.stderr)
            return 130
        if state == "cancelled":
            print(f"Cancelled. Task ID: {task_id}")
            return 1
        print(f"Task {task_id} {state}.")
        if res.verification:
            print("Verification", json.dumps(res.verification))
        print(res.output)
        if not res.ok:
            print(res.note, file=sys.stderr)
        return 0 if res.ok else 1
    if a.cmd in ("start", "stop", "restart"):
        from jarvis_hub import dashboard, stack
        if a.cmd == "stop":
            res = stack.down(only=["doit", "dashboard"])
            print(stack.render(res) if res else "Nothing started by `jarvis-hub start` is running.")
            return 1 if any(not o.ok and o.status != "stopped" for o in res) else 0
        if a.cmd == "restart":
            stack.down(only=["doit", "dashboard"])
        svcs = stack.daily_services(a.doit_dir)
        stack.recover_stale(svcs)
        res = stack.up(svcs)
        print(stack.render(res))
        if len(svcs) == 1:
            print("EMO was not started: its folder is not known. Pass --doit-dir once per run, or set "
                  "JARVIS_HUB_DOIT_DIR, or put {\"doit\": {\"cwd\": \"...\"}} in stack.json.")
        link = dashboard._running()
        if link:
            print("Command Centre (keep this URL private):")
            print(link, flush=True)
            if not a.no_browser:
                import webbrowser
                webbrowser.open(link)
        return 0 if link and len(svcs) == 2 and all(o.ok for o in res) else 1
    if a.cmd in ("up", "down", "status"):
        from jarvis_hub import stack
        only = [x.strip() for x in a.only.split(",")] if a.only is not None else None
        if only and any(x not in ("fcc", "jarvis", "doit") for x in only):
            print("--only accepts: fcc, jarvis, doit", file=sys.stderr)
            return 2
        def report(results):
            if a.json:
                print(json.dumps([{**asdict(o), "ready": o.ready} for o in results], indent=2))
            else:
                print(stack.render(results) if results else "Nothing started by jarvis-hub is running.")

        if a.cmd == "down":
            res = stack.down(only=only)
            report(res)
            return 1 if any(not o.ok and o.status != "stopped" for o in res) else 0
        issues = []
        svcs = stack.default_services(a.doit_dir, allow_run=getattr(a, "allow_run", False), issues=issues)
        problems = [item for item in issues if not only or item.name == "stack" or item.name in only]
        if problems:
            report(problems)
            return 2
        if a.cmd == "status":
            svcs = stack.status_services(svcs)
        if only:
            svcs = [s for s in svcs if s.name in only]
        if only and "doit" in only and not any(s.name == "doit" for s in svcs):
            print("doit needs --doit-dir (or JARVIS_HUB_DOIT_DIR)", file=sys.stderr)
            return 2
        if a.cmd == "up" and a.dry_run:
            rows = [stack.preview(svc) for svc in svcs]
            print(json.dumps(rows, indent=2) if a.json else stack.render_preview(rows))
            return 1 if any(row["issues"] for row in rows) else 0
        res = stack.up(svcs, wait=a.wait) if a.cmd == "up" else stack.status(svcs)
        report(res)
        strict = getattr(a, "strict", False)
        return 0 if all(o.ready if strict else o.ok for o in res) else 1
    if a.cmd == "doctor":
        details = {}
        checks = run_checks(service_details=details)
        if a.json:
            print(json.dumps([{"name": n, "status": s, "detail": d, **details.get(n, {})}
                              for n, s, d in checks], indent=2))
        else:
            print(render(checks))
        return 1 if any(s == "fail" for _, s, _ in checks) else 0
    if a.cmd == "mcp":
        from jarvis_hub.mcp_server import serve
        serve()
        return 0
    if a.cmd == "config":
        print(_snippet(a.target))
        return 0
    if a.cmd == "install-openjarvis":
        from jarvis_hub import openjarvis_integration
        try:
            summary = openjarvis_integration.install(a.config, force=a.force)
        except (OSError, ValueError) as exc:
            print(str(exc), file=sys.stderr)
            return 1
        if a.json:
            print(json.dumps(summary, indent=2))
        else:
            print(f"Installed Ecosystem into OpenJarvis config: {summary['config']}")
            print(f"MCP servers file: {summary['servers_file']}")
            print(f"Prompt override: {summary['prompt_file']}")
            print(f"Default agent: {summary['default_agent']}")
            print("Tools enabled: " + ", ".join(summary["tools"]))
            print("Start the native interface with: jarvis")
            print("Set JARVIS_HUB_ALLOW_RUN=1 before launching OpenJarvis to allow approved execution.")
        return 0
    if a.cmd == "overview":
        from jarvis_hub import ecosystem
        print(ecosystem.overview())
        return 0
    if a.cmd == "install-launcher":
        from jarvis_hub import openjarvis_integration
        try:
            summary = openjarvis_integration.install_launcher(a.target, a.real_jarvis, a.config)
        except (OSError, ValueError) as exc:
            print(str(exc), file=sys.stderr)
            return 1
        if a.json:
            print(json.dumps(summary, indent=2))
        else:
            print(f"Installed native OpenJarvis launcher: {summary['target']}")
            print(f"Real OpenJarvis executable: {summary['real_jarvis']}")
            print("Start the native interface with: jarvis")
        return 0
    if a.cmd == "command":
        from jarvis_hub import ecosystem
        result = ecosystem.run_command(" ".join(a.text))
        if a.json:
            print(json.dumps(result, indent=2))
        else:
            print(result["text"])
        return 0 if result["ok"] else 1
    return 2

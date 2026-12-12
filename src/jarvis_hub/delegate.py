"""Read-only delegation proposals shared by the CLI and MCP server."""

from __future__ import annotations

import os
import shlex
import subprocess
from dataclasses import dataclass

from jarvis_hub import router
from jarvis_hub.dispatch import LaunchPlan, build_plan, sdk_ready


@dataclass
class Proposal:
    recommendation: router.Recommendation
    action: str
    message: str
    platform: str | None = None
    plan: LaunchPlan | None = None

    def to_dict(self) -> dict:
        return {
            "action": self.action,
            "platform": self.platform,
            "message": self.message,
            "plan": self.plan.to_dict() if self.plan else None,
            "requires_confirmation": self.action == "launch",
            "analysis_source": self.recommendation.analysis.source,
            "ranking": self.recommendation.to_dict()["ranking"],
        }

    def render(self) -> str:
        # A high-scoring but unavailable platform may differ from the hand-off.
        report = self.recommendation.render(top_n=4, show_recommendation=False)
        return f"{report}\nDECISION: {self.message}"


def propose(task: str, cwd: str, *, client: str | None = None, no_llm: bool = False) -> Proposal:
    """None denotes the CLI. An unidentified MCP client has an empty name."""
    host = (client or "").casefold()
    probes = dict(router.default_probes())
    probes["freebuff"] = sdk_ready
    if host in ("openjarvis", "freebuff"):
        probes[host] = lambda: True
    rec = router.recommend(task, probes=probes, overrides_path=os.environ.get("JARVIS_HUB_OVERRIDES"),
                           use_llm=False if no_llm else None)
    if rec.analysis.sensitive:
        return Proposal(rec, "local_only", "Keep this task local. Verify OpenJarvis is using a local model "
                        "before proceeding.")

    for score in rec.ranked:
        pid = score.profile.id
        if pid == "desktop_assistant":
            if not {"desktop", "voice"}.intersection(rec.analysis.needs):
                continue
            plan = build_plan(pid, task, cwd)
            return Proposal(rec, "handoff", plan.instructions, pid, plan)
        if score.available is not True:
            continue
        if host == pid:
            return Proposal(rec, "in_process", f"Handle this in {score.profile.name}. No launch needed.", pid)
        cwd = os.path.abspath(cwd)
        if not os.path.isdir(cwd):
            return Proposal(rec, "unavailable", f"Working directory does not exist: {cwd}")
        plan = build_plan(pid, task, cwd)
        if client is not None:
            followup = (f"Ask for approval. Only after approval, call platform_run with platform={pid}, "
                        "the same task and directory, and confirm=true.")
        else:
            args = ["jarvis-hub", "run", "--platform", pid, "--cwd", cwd, "--", task]
            followup = subprocess.list2cmdline(args) if os.name == "nt" else shlex.join(args)
        return Proposal(rec, "launch", f"Propose {score.profile.name}. Nothing started.\n"
                        f"{plan.describe()}\n{followup}", pid, plan)
    return Proposal(rec, "unavailable", "No suitable launch detected. Check jarvis-hub doctor for setup instructions.")

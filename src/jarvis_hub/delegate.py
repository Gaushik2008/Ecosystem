"""Read-only delegation proposals shared by the CLI and MCP server."""

from __future__ import annotations

import os
import shlex

from jarvis_hub.dispatch import build_plan, sdk_ready
from jarvis_hub import router


def propose(task: str, cwd: str, *, chat: bool = False) -> str:
    # A CLI installation alone cannot run the Freebuff SDK. In Jarvis chat
    # the host itself is available even if its CLI isn't on the MCP PATH.
    probes = router.default_probes()
    probes["freebuff"] = sdk_ready
    if chat:
        probes["openjarvis"] = lambda: True
    rec = router.recommend(task, probes=probes, overrides_path=os.environ.get("JARVIS_HUB_OVERRIDES"))
    report = rec.render(top_n=len(rec.ranked)) + "\n\nDECISION: "
    if rec.analysis.sensitive:
        return report + "Keep this task local. Verify OpenJarvis is using a local model before proceeding."

    for score in rec.ranked:
        pid = score.profile.id
        if pid == "desktop_assistant":
            if not {"desktop", "voice"}.intersection(rec.analysis.needs):
                continue
            return report + build_plan(pid, task).instructions
        if score.available is not True:
            continue
        if chat and pid == "openjarvis":
            return report + "Handle this in OpenJarvis. No external launch needed."
        cwd = os.path.abspath(cwd)
        plan = build_plan(pid, task, cwd)
        if chat:
            followup = (f"Ask for approval. Only after approval, call platform_run with platform={pid}, "
                        "the same task and directory, and confirm=true.")
        else:
            followup = shlex.join(["jarvis-hub", "run", "--platform", pid, "--cwd", cwd, "--", task])
        return (f"{report}Propose {score.profile.name}. Nothing started.\n"
                f"{plan.describe()}\n{followup}")
    return report + "No suitable launch detected. Check jarvis-hub doctor for setup instructions."

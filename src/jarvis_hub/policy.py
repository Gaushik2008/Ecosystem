"""Explicit CLI workflow approval. A scope fingerprint is public, never a credential."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
from pathlib import Path

from jarvis_hub.profiles import DIMENSIONS
from jarvis_hub.router import analyze_task


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate policy key.")
    return result


def load(path):
    with Path(path).open("rb") as stream:
        raw = stream.read(16385)
    if len(raw) > 16384:
        raise ValueError("Workflow policy too large.")
    try:
        policy = json.loads(raw, object_pairs_hook=_unique)
    except (RecursionError, ValueError):
        raise ValueError("Invalid workflow policy JSON.") from None
    limits = {"version": (1, 1), "max_steps": (1, 5), "max_seconds": (1, 600),
              "max_workers": (1, 1), "max_retries": (0, 0)}
    fields = {"providers", "categories", "directories", "network", "sensitivity", "fallback"}
    if isinstance(policy, dict) and policy.get("version") == 2:
        fields.update({"workspaces", "priorities", "provider_limit"})
        limits.update(version=(2, 2), max_workers=(1, 4), provider_limit=(1, 4), max_retries=(0, 3))
        dirs = policy.get("workspaces")
        if "artifacts" in policy:
            from jarvis_hub.verification import validate_path
            fields.add("artifacts")
            artifacts = policy["artifacts"]
            if not isinstance(artifacts, list) or not isinstance(dirs, list) or len(artifacts) != len(dirs):
                raise ValueError("Expected one artifact entry per workspace.")
            for path in artifacts:
                if path is not None:
                    validate_path(path)
        ranks = policy.get("priorities")
        if (os.name != "posix" or not isinstance(dirs, list) or not 1 <= len(dirs) <= 5
                or not all(isinstance(d, str) and d for d in dirs)
                or not isinstance(ranks, list) or len(ranks) != len(dirs)
                or any(type(i) is not int or not 0 <= i <= 9 for i in ranks)):
            raise ValueError("Invalid parallel workflow configuration.")
    if not isinstance(policy, dict) or set(policy) != fields | limits.keys():
        raise ValueError("Missing or unknown policy field.")
    for key, (low, high) in limits.items():
        if type(policy[key]) is not int or not low <= policy[key] <= high:
            raise ValueError(f"Unsupported policy limit {key}.")
    for key in ("categories", "directories", "providers"):
        items = policy[key]
        if not isinstance(items, list) or not items or not all(isinstance(i, str) and i for i in items):
            raise ValueError("Policy requires non-empty allowlists.")
    if (policy["providers"] != ["openjarvis"] or set(policy["categories"]) - set(DIMENSIONS)
            or policy["network"] != "allow" or policy["sensitivity"] != "public"
            or policy["fallback"] is not False):
        raise ValueError("Unsupported workflow policy. Network isolation is unavailable.")
    if any(not os.path.isabs(d) or os.path.realpath(d) != d for d in policy["directories"]):
        raise ValueError("Policy directories must be canonical absolute paths.")
    if policy["version"] == 2 and any(d not in policy["directories"] for d in policy["workspaces"]):
        raise ValueError("Unapproved workspace.")
    return policy


def scope(policy, steps, timeout):
    """Authorize the complete graph again before each foreground dispatch."""
    if len(steps) > policy["max_steps"] or len(steps) * timeout > policy["max_seconds"]:
        raise ValueError("Workflow exceeds approved budget.")
    binary = shutil.which("jarvis")
    if not binary or not os.path.isabs(binary):
        raise ValueError("OpenJarvis executable unavailable.")
    executable = Path(binary).resolve(strict=True)
    info = executable.stat()
    if not stat.S_ISREG(info.st_mode) or info.st_size > 256 * 1024 * 1024:
        raise ValueError("Invalid executable.")
    digest = hashlib.sha256()
    with executable.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            digest.update(chunk)
    graph = []
    for step in steps:
        proposal = step.proposal
        plan = proposal.plan
        analysis = analyze_task(step.task)
        if (analysis.sensitive or set(analysis.needs) - set(policy["categories"])
                or proposal.action != "launch" or proposal.platform not in policy["providers"]
                or not plan or plan.platform_id != proposal.platform or plan.mode != "headless"
                or plan.stdin is not None or plan.env_extra or not plan.cwd
                or not os.path.isdir(plan.cwd) or os.path.realpath(plan.cwd) not in policy["directories"]):
            raise ValueError("Step outside approved policy.")
        prompt = ["--", step.task] if step.task.startswith("-") else [step.task]
        if plan.argv != ["jarvis", "ask", *prompt]:
            raise ValueError("Unexpected provider command.")
        directory = Path(plan.cwd).resolve(strict=True)
        identity = directory.stat()
        graph.append([step.number, step.depends_on, step.task, plan.to_dict(),
                      str(directory), identity.st_dev, identity.st_ino])
    environment = {name: os.getenv(name) for name in ("HOME", "PATH", "USERPROFILE", "APPDATA", "LOCALAPPDATA")}
    data = [policy, timeout, graph, environment, str(executable), info.st_dev, info.st_ino, digest.hexdigest()]
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest(), str(executable)

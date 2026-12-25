"""Explicit CLI workflow approval. A scope fingerprint is public, never a credential."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
from pathlib import Path

from jarvis_hub.profiles import DEFAULT_PROFILES, DIMENSIONS
from jarvis_hub.providers import PROVIDERS, _selected_model, build_plan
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
    optional_fields = set()
    if isinstance(policy, dict) and policy.get("version") in (2, 3):
        fields.update({"workspaces", "priorities", "provider_limit"})
        version = policy["version"]
        limits.update(version=(version, version), max_workers=(1, 4), provider_limit=(1, 4), max_retries=(0, 3))
        if version == 3:
            fields.add("fallback_providers")
            optional_fields = {"review"}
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
    required_fields = fields | limits.keys()
    policy_fields = set(policy)
    if not isinstance(policy, dict) or not required_fields <= policy_fields <= required_fields | optional_fields:
        raise ValueError("Missing or unknown policy field.")
    for key, (low, high) in limits.items():
        if type(policy[key]) is not int or not low <= policy[key] <= high:
            raise ValueError(f"Unsupported policy limit {key}.")
    for key in ("categories", "directories", "providers"):
        items = policy[key]
        if not isinstance(items, list) or not items or not all(isinstance(i, str) and i for i in items):
            raise ValueError("Policy requires non-empty allowlists.")
    if (set(policy["categories"]) - set(DIMENSIONS) or policy["network"] != "allow"
            or policy["sensitivity"] != "public"):
        raise ValueError("Unsupported workflow policy. Network isolation is unavailable.")
    if policy["version"] < 3:
        if policy["providers"] != ["openjarvis"] or policy["fallback"] is not False:
            raise ValueError("Unsupported workflow policy. Network isolation is unavailable.")
    else:
        fallback = policy["fallback_providers"]
        if (type(policy["fallback"]) is not bool or policy["fallback"] != bool(fallback)
                or not isinstance(fallback, list)
                or not all(isinstance(item, str) for item in fallback)
                or len(set(fallback)) != len(fallback)
                or not set(fallback) <= set(policy["providers"])
                or not set(policy["providers"]) <= set(PROVIDERS) - {"omega"}):
            raise ValueError("Invalid provider fallback allowlist.")
        if policy["fallback"] and policy["max_retries"] < 1:
            raise ValueError("Provider fallback requires a retry budget.")
        review = policy.get("review", "disabled")
        if review not in ("disabled", "advisory", "required"):
            raise ValueError("Invalid review policy. Must be 'disabled', 'advisory', or 'required'.")
        if review != "disabled" and "review" not in policy["providers"]:
            raise ValueError("Review policy requires 'review' provider in providers list.")
        # Add default if not present for downstream use
        policy["review"] = review
    if any(not os.path.isabs(d) or os.path.realpath(d) != d for d in policy["directories"]):
        raise ValueError("Policy directories must be canonical absolute paths.")
    if policy["version"] >= 2 and any(d not in policy["directories"] for d in policy["workspaces"]):
        raise ValueError("Unapproved workspace.")
    return policy


def scope(policy, steps, timeout):
    """Authorize the complete graph again before each foreground dispatch."""
    # Experimental review is not yet bound to the approved executable and
    # newly published artifact. Do not allow a workflow to claim it was reviewed.
    if policy.get("review", "disabled") != "disabled":
        raise ValueError("Workflow model review is not available until its approval and artifact gates are verified.")
    if "omega" in policy.get("providers", ()):
        raise ValueError("Omega is explicit foreground only; workflow execution is not supported.")
    if "review" in policy.get("fallback_providers", ()):
        raise ValueError("The isolated reviewer cannot be a task fallback provider.")
    if len(steps) > policy["max_steps"] or len(steps) * timeout > policy["max_seconds"]:
        raise ValueError("Workflow exceeds approved budget.")
    executables = {}
    identities = {}
    graph = []
    for step in steps:
        proposal = step.proposal
        plan = proposal.plan
        analysis = analyze_task(step.task)
        if (analysis.sensitive or set(analysis.needs) - set(policy["categories"])
                or proposal.action != "launch" or proposal.platform not in policy["providers"]
                or not plan or plan.platform_id != proposal.platform or plan.mode != "headless"
                or plan.stdin is not None or not plan.cwd
                or not os.path.isdir(plan.cwd) or os.path.realpath(plan.cwd) not in policy["directories"]):
            raise ValueError("Step outside approved policy.")
        directory = Path(plan.cwd).resolve(strict=True)
        identity = directory.stat()
        if policy["version"] < 3:
            prompt = ["--", step.task] if step.task.startswith("-") else [step.task]
            base = ["jarvis", "--quiet", "ask", "--no-context", "--persona", "none",
                    "--tools", "file_read,file_write,apply_patch"]
            allowed_argv = [base + list(prompt)]
            model = _selected_model()
            if model:
                allowed_argv.append(base + ["-m", model] + list(prompt))
            if plan.argv not in allowed_argv:
                raise ValueError("Unexpected provider command.")
            approved = {"openjarvis"}
        else:
            approved = set(policy["providers"])
        if proposal.platform not in approved:
            raise ValueError("Unapproved primary provider.")
        graph_fallback = []
        provider_ids = {proposal.platform, *policy.get("fallback_providers", ())}
        for pid in sorted(provider_ids):
            provider = PROVIDERS[pid]
            if ("foreground" not in provider.capabilities or provider.mode == "handoff"
                    or any(DEFAULT_PROFILES[pid].caps.get(dim, 0) < 0.5 for dim in analysis.needs)):
                if pid == proposal.platform:
                    raise ValueError("Primary provider lacks required capabilities.")
                raise ValueError("Fallback provider lacks required capabilities.")
            candidate = plan if pid == proposal.platform else build_plan(pid, step.task, str(directory))
            candidate.expected_artifact = plan.expected_artifact
            if (candidate.mode != provider.mode or not candidate.argv or candidate.stdin is not None):
                raise ValueError("Unsupported provider execution plan.")
            # Include env_extra in fingerprint for BOTH primary and fallback providers
            env_hash = candidate.private_binding()
            binary = shutil.which(candidate.argv[0])
            if not binary or not os.path.isabs(binary):
                if pid == proposal.platform:
                    raise ValueError("Primary provider executable unavailable.")
                graph_fallback.append([pid, None, env_hash])
                continue
            executable = Path(binary).resolve(strict=True)
            info = executable.stat()
            if not stat.S_ISREG(info.st_mode) or info.st_size > 256 * 1024 * 1024:
                raise ValueError("Invalid executable.")
            digest = hashlib.sha256()
            with executable.open("rb") as stream:
                while chunk := stream.read(1024 * 1024):
                    digest.update(chunk)
            stamp = [str(executable), info.st_dev, info.st_ino, info.st_size, digest.hexdigest()]
            identities[pid] = stamp
            executables[pid] = str(executable)
            if pid != proposal.platform:
                graph_fallback.append([pid, candidate.to_dict(), env_hash, stamp])
            else:
                # Primary provider's env_extra also bound to fingerprint
                graph_fallback.append([pid, candidate.to_dict(), env_hash, stamp])
        graph.append([step.number, step.depends_on, step.task, plan.to_dict(),
                      str(directory), identity.st_dev, identity.st_ino, graph_fallback])
    environment = {name: os.getenv(name) for name in ("HOME", "PATH", "USERPROFILE", "APPDATA", "LOCALAPPDATA")}
    data = [policy, timeout, graph, environment, identities]
    executable_scope = ({"paths": executables, "identities": identities}
                        if policy["version"] == 3 else executables["openjarvis"])
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest(), executable_scope

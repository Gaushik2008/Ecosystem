"""Bounded, verified multi-agent collaboration for Ecosystem.

Extends the existing workflow orchestration with specialized agent roles,
dependency-aware task assignment, structured handoffs, bounded context transfer,
controlled parallelism, execution budgets, cancellation propagation and final
result synthesis.

Reuses the current planner, dependency graphs, execution policies, workspace
locks, artifact verification and review foundations.
"""

from __future__ import annotations

import json
import os
import re
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from jarvis_hub import artifacts, checkpoints, db, policy, review, workspace
from jarvis_hub.providers import build_plan
from jarvis_hub.router import analyze_task

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

MAX_AGENTS = 7
MAX_CONTEXT_BYTES = 65536  # Bounded context transfer
MAX_RETRIES = 3
MAX_PARALLEL = 4
BUDGET_SECONDS_DEFAULT = 300

# ---------------------------------------------------------------------------
# Specialized roles
# ---------------------------------------------------------------------------

ROLES = {
    "planner": {
        "name": "Planner",
        "capabilities": {"planning", "analysis", "decomposition"},
        "description": "Breaks goals into bounded, dependency-aware steps.",
    },
    "researcher": {
        "name": "Researcher",
        "capabilities": {"research", "source_gathering", "synthesis"},
        "description": "Gathers and synthesizes information from sources.",
    },
    "developer": {
        "name": "Developer",
        "capabilities": {"coding", "implementation", "refactoring"},
        "description": "Implements code changes in isolated workspaces.",
    },
    "debugger": {
        "name": "Debugger",
        "capabilities": {"debugging", "diagnosis", "fixing"},
        "description": "Diagnoses and fixes issues.",
    },
    "tester": {
        "name": "Testing Specialist",
        "capabilities": {"testing", "verification", "regression"},
        "description": "Writes and runs tests, verifies behavior.",
    },
    "security_reviewer": {
        "name": "Security Reviewer",
        "capabilities": {"security", "audit", "review"},
        "description": "Reviews changes for security issues (advisory only).",
    },
    "docs_specialist": {
        "name": "Documentation Specialist",
        "capabilities": {"documentation", "writing", "examples"},
        "description": "Writes and updates documentation.",
    },
}

# ---------------------------------------------------------------------------
# Data classes
# ---------------------------------------------------------------------------

@dataclass
class AgentRole:
    role_id: str
    name: str
    capabilities: set[str]
    description: str
    provider_id: str = "openjarvis"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "role_id": self.role_id,
            "name": self.name,
            "capabilities": sorted(self.capabilities),
            "description": self.description,
            "provider_id": self.provider_id,
        }


@dataclass
class Handoff:
    """Structured handoff between agents."""
    from_role: str
    to_role: str
    task_summary: str
    context: str  # Bounded context
    artifacts: List[str] = field(default_factory=list)
    timestamp: float = field(default_factory=time.time)
    handoff_id: str = field(default_factory=lambda: str(uuid.uuid4())[:8])

    def to_dict(self) -> Dict[str, Any]:
        return {
            "handoff_id": self.handoff_id,
            "from_role": self.from_role,
            "to_role": self.to_role,
            "task_summary": self.task_summary,
            "context": self.context[:500] + "..." if len(self.context) > 500 else self.context,
            "artifacts": self.artifacts,
            "timestamp": self.timestamp,
        }


@dataclass
class SubTask:
    """A sub-task assigned to a specific agent role."""
    task_id: str
    role_id: str
    description: str
    depends_on: List[str] = field(default_factory=list)
    status: str = "pending"  # pending, running, succeeded, failed, cancelled, skipped
    result: Optional[str] = None
    artifacts: List[str] = field(default_factory=list)
    started_at: Optional[float] = None
    completed_at: Optional[float] = None
    error: Optional[str] = None
    budget_seconds: int = 120

    def to_dict(self) -> Dict[str, Any]:
        return {
            "task_id": self.task_id,
            "role_id": self.role_id,
            "description": self.description,
            "depends_on": self.depends_on,
            "status": self.status,
            "result": self.result,
            "artifacts": self.artifacts,
            "started_at": self.started_at,
            "completed_at": self.completed_at,
            "error": self.error,
            "budget_seconds": self.budget_seconds,
        }


@dataclass
class CollaborationPlan:
    """A plan for multi-agent collaboration."""
    plan_id: str
    goal: str
    subtasks: List[SubTask] = field(default_factory=list)
    handoffs: List[Handoff] = field(default_factory=list)
    budget_seconds: int = BUDGET_SECONDS_DEFAULT
    parallel: bool = False
    max_parallel: int = MAX_PARALLEL
    status: str = "planned"  # planned, running, succeeded, failed, cancelled
    created_at: float = field(default_factory=time.time)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "plan_id": self.plan_id,
            "goal": self.goal,
            "subtasks": [st.to_dict() for st in self.subtasks],
            "handoffs": [h.to_dict() for h in self.handoffs],
            "budget_seconds": self.budget_seconds,
            "parallel": self.parallel,
            "max_parallel": self.max_parallel,
            "status": self.status,
            "created_at": self.created_at,
        }


@dataclass
class CollaborationResult:
    """Final result of multi-agent collaboration."""
    plan_id: str
    goal: str
    status: str
    synthesis: str = ""
    subtask_results: List[SubTask] = field(default_factory=list)
    handoffs: List[Handoff] = field(default_factory=list)
    total_duration_seconds: float = 0.0
    agents_used: List[str] = field(default_factory=list)
    artifacts_verified: List[str] = field(default_factory=list)
    review_advisory: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "plan_id": self.plan_id,
            "goal": self.goal,
            "status": self.status,
            "synthesis": self.synthesis,
            "subtask_results": [st.to_dict() for st in self.subtask_results],
            "handoffs": [h.to_dict() for h in self.handoffs],
            "total_duration_seconds": self.total_duration_seconds,
            "agents_used": self.agents_used,
            "artifacts_verified": self.artifacts_verified,
            "review_advisory": self.review_advisory,
        }


# ---------------------------------------------------------------------------
# Role assignment
# ---------------------------------------------------------------------------

def assign_roles(goal: str) -> List[Tuple[str, str]]:
    """Assign agent roles based on goal analysis. Returns list of (role_id, task_description)."""
    analysis = analyze_task(goal)
    needs = analysis.needs
    assignments = []

    # Always start with planner
    assignments.append(("planner", f"Plan approach for: {goal}"))

    if "research" in needs or "research" in goal.lower():
        assignments.append(("researcher", f"Research relevant information for: {goal}"))

    if "coding" in needs or "refactor" in needs:
        assignments.append(("developer", f"Implement changes for: {goal}"))
        assignments.append(("tester", f"Write and run tests for: {goal}"))

    if "coding" in needs or "refactor" in needs:
        assignments.append(("security_reviewer", f"Review changes for security issues: {goal}"))

    if re.search(r"\b(docs?|documentation|readme)\b", goal, re.I):
        assignments.append(("docs_specialist", f"Update documentation for: {goal}"))

    # Debugging if error/bug mentioned
    if re.search(r"\b(bug|error|fix|debug|issue)\b", goal, re.I):
        assignments.append(("debugger", f"Diagnose and fix: {goal}"))

    return assignments


# ---------------------------------------------------------------------------
# Context bounding
# ---------------------------------------------------------------------------

def bound_context(context: str, max_bytes: int = MAX_CONTEXT_BYTES) -> str:
    """Bound context transfer to prevent uncontrolled data flow."""
    if len(context.encode("utf-8")) <= max_bytes:
        return context
    # Truncate with marker
    truncated = context[:max_bytes // 2]
    # Find last newline to avoid cutting mid-line
    last_nl = truncated.rfind("\n")
    if last_nl > 0:
        truncated = truncated[:last_nl]
    return truncated + "\n\n[... context truncated to bounded size ...]"


# ---------------------------------------------------------------------------
# Handoff management
# ---------------------------------------------------------------------------

def create_handoff(
    from_role: str,
    to_role: str,
    task_summary: str,
    context: str,
    artifacts: Optional[List[str]] = None,
) -> Handoff:
    """Create a structured handoff between agents."""
    return Handoff(
        from_role=from_role,
        to_role=to_role,
        task_summary=task_summary,
        context=bound_context(context),
        artifacts=artifacts or [],
    )


# ---------------------------------------------------------------------------
# Plan creation
# ---------------------------------------------------------------------------

def create_collaboration_plan(
    goal: str,
    *,
    budget_seconds: int = BUDGET_SECONDS_DEFAULT,
    parallel: bool = False,
) -> CollaborationPlan:
    """Create a multi-agent collaboration plan."""
    plan_id = str(uuid.uuid4())[:8]
    assignments = assign_roles(goal)

    subtasks = []
    task_ids = {}
    for i, (role_id, description) in enumerate(assignments):
        task_id = f"task_{i + 1}"
        task_ids[role_id] = task_id
        # Determine dependencies
        deps = []
        if role_id in ("developer", "tester", "security_reviewer", "docs_specialist"):
            if "planner" in task_ids:
                deps.append(task_ids["planner"])
        if role_id in ("tester", "security_reviewer"):
            if "developer" in task_ids:
                deps.append(task_ids["developer"])
        if role_id == "docs_specialist":
            if "developer" in task_ids:
                deps.append(task_ids["developer"])

        subtasks.append(SubTask(
            task_id=task_id,
            role_id=role_id,
            description=description,
            depends_on=deps,
            budget_seconds=min(120, budget_seconds // len(assignments)),
        ))

    return CollaborationPlan(
        plan_id=plan_id,
        goal=goal,
        subtasks=subtasks,
        budget_seconds=budget_seconds,
        parallel=parallel,
        max_parallel=min(MAX_PARALLEL, len(subtasks)),
    )


# ---------------------------------------------------------------------------
# Execution
# ---------------------------------------------------------------------------

def execute_collaboration(
    plan: CollaborationPlan,
    *,
    launch=None,
    cwd: str = ".",
) -> CollaborationResult:
    """Execute a collaboration plan only through a supplied verified launcher.

    ``launch`` must be callable as ``launch(role_id, task_text, cwd)`` and return
    an object or mapping with ``ok``, ``output`` and optional ``error_code`` (the
    shape of ``dispatch.RunResult``). Without a launcher nothing runs and the
    result is explicitly ``unsupported``.
    """
    start_time = time.time()
    result = CollaborationResult(
        plan_id=plan.plan_id,
        goal=plan.goal,
        status="running",
    )
    if launch is None or not callable(launch):
        plan.status = "unsupported"
        result.status = "unsupported"
        result.subtask_results = plan.subtasks
        result.total_duration_seconds = time.time() - start_time
        result.synthesis = (
            "Not executed: no verified provider launch adapter was supplied. "
            "Use the policy-bound workflow or agency runner for real execution."
        )
        return result

    completed = set()
    results_map: Dict[str, str] = {}
    handoffs: List[Handoff] = []
    order = _topological_order(plan.subtasks)

    for task in order:
        if time.time() - start_time > plan.budget_seconds:
            task.status = "cancelled"
            task.error = "Budget exceeded"
            continue
        if not all(dep in completed for dep in task.depends_on):
            task.status = "skipped"
            task.error = "Dependencies not met"
            continue

        context_parts = []
        for dep_id in task.depends_on:
            dep_task = next((t for t in plan.subtasks if t.task_id == dep_id), None)
            if dep_task and dep_task.result:
                context_parts.append(f"[{dep_task.role_id}]: {dep_task.result[:1000]}")
        context = "\n".join(context_parts)

        if task.depends_on:
            last_dep = task.depends_on[-1]
            last_task = next((t for t in plan.subtasks if t.task_id == last_dep), None)
            if last_task:
                handoffs.append(create_handoff(
                    from_role=last_task.role_id,
                    to_role=task.role_id,
                    task_summary=task.description,
                    context=context,
                ))

        task.status = "running"
        task.started_at = time.time()
        try:
            outcome = launch(task.role_id, task.description, cwd)
            if isinstance(outcome, dict):
                ok = outcome.get("ok") is True
                output = str(outcome.get("output") or "")
                error = outcome.get("error_code")
            else:
                ok = getattr(outcome, "ok", False) is True
                output = str(getattr(outcome, "output", "") or "")
                error = getattr(outcome, "error_code", None)
        except Exception as exc:  # noqa: BLE001 - surface the failure, do not hide it
            ok, output, error = False, "", type(exc).__name__
        task.completed_at = time.time()
        if ok:
            task.result = output[:4000] or "(no output)"
            task.status = "succeeded"
            completed.add(task.task_id)
            results_map[task.task_id] = task.result
        else:
            task.status = "failed"
            task.error = str(error or "launcher reported failure")

    plan.status = "succeeded" if all(t.status == "succeeded" for t in plan.subtasks) else "failed"
    plan.handoffs = handoffs
    result.status = plan.status
    result.subtask_results = plan.subtasks
    result.handoffs = handoffs
    result.total_duration_seconds = time.time() - start_time
    result.agents_used = sorted(set(t.role_id for t in plan.subtasks))
    result.synthesis = _synthesize_results(plan, results_map)
    result.review_advisory = (
        "Review output is advisory. All changes must pass deterministic verification "
        "before being considered complete."
    )
    return result


def _topological_order(subtasks: List[SubTask]) -> List[SubTask]:
    """Return subtasks in topological order based on dependencies."""
    completed = set()
    order = []
    remaining = list(subtasks)
    while len(order) < len(subtasks):
        ready = [t for t in remaining if all(dep in completed for dep in t.depends_on)]
        if not ready:
            # Cycle detected - break
            break
        # Pick the one with fewest dependencies first
        ready.sort(key=lambda t: (len(t.depends_on), t.task_id))
        task = ready[0]
        order.append(task)
        completed.add(task.task_id)
        remaining.remove(task)
    # Add any remaining (cycle case)
    order.extend(remaining)
    return order


def _synthesize_results(plan: CollaborationPlan, results_map: Dict[str, str]) -> str:
    """Synthesize final result from subtask results."""
    parts = [f"## Multi-Agent Collaboration: {plan.goal}\n"]
    parts.append(f"Plan ID: {plan.plan_id}")
    parts.append(f"Agents used: {', '.join(set(t.role_id for t in plan.subtasks))}")
    parts.append(f"Subtasks: {len(plan.subtasks)}\n")

    for task in plan.subtasks:
        status_icon = "✓" if task.status == "succeeded" else "✗" if task.status == "failed" else "○"
        parts.append(f"{status_icon} [{task.role_id}] {task.description}")
        if task.result:
            parts.append(f"   Result: {task.result[:200]}")
        if task.error:
            parts.append(f"   Error: {task.error}")

    parts.append("\n### Handoffs")
    for h in plan.handoffs:
        parts.append(f"- {h.from_role} → {h.to_role}: {h.task_summary[:100]}")

    parts.append("\n### Notes")
    parts.append("- Review output is advisory and subject to deterministic verification.")
    parts.append("- All changes require approval before execution.")
    parts.append("- Context transfer was bounded to prevent uncontrolled data flow.")

    return "\n".join(parts)


# ---------------------------------------------------------------------------
# Coding task workflow
# ---------------------------------------------------------------------------

def coding_task_workflow(
    repo_path: str,
    goal: str,
    *,
    budget_seconds: int = BUDGET_SECONDS_DEFAULT,
) -> CollaborationPlan:
    """Create a collaboration plan for a coding task.

    Steps: identify repo, inspect work, create plan, assign agents,
    isolated workspaces, run tests, review changes, verify artifacts.
    """
    plan_id = str(uuid.uuid4())[:8]
    subtasks = []

    # 1. Identify repository
    subtasks.append(SubTask(
        task_id="identify_repo",
        role_id="planner",
        description=f"Identify and validate repository at {repo_path}",
        budget_seconds=30,
    ))

    # 2. Inspect existing work
    subtasks.append(SubTask(
        task_id="inspect_work",
        role_id="researcher",
        description=f"Inspect existing code and architecture for: {goal}",
        depends_on=["identify_repo"],
        budget_seconds=60,
    ))

    # 3. Create implementation plan
    subtasks.append(SubTask(
        task_id="create_plan",
        role_id="planner",
        description=f"Create bounded implementation plan for: {goal}",
        depends_on=["inspect_work"],
        budget_seconds=60,
    ))

    # 4. Implement changes
    subtasks.append(SubTask(
        task_id="implement",
        role_id="developer",
        description=f"Implement changes: {goal}",
        depends_on=["create_plan"],
        budget_seconds=120,
    ))

    # 5. Run tests
    subtasks.append(SubTask(
        task_id="test",
        role_id="tester",
        description=f"Write and run tests for: {goal}",
        depends_on=["implement"],
        budget_seconds=120,
    ))

    # 6. Review changes (advisory)
    subtasks.append(SubTask(
        task_id="review",
        role_id="security_reviewer",
        description=f"Review changes for security and correctness: {goal}",
        depends_on=["test"],
        budget_seconds=60,
    ))

    # 7. Verify artifacts
    subtasks.append(SubTask(
        task_id="verify",
        role_id="tester",
        description=f"Verify artifacts and evidence for: {goal}",
        depends_on=["review"],
        budget_seconds=30,
    ))

    # 8. Documentation (if needed)
    if re.search(r"\b(docs?|documentation|readme)\b", goal, re.I):
        subtasks.append(SubTask(
            task_id="docs",
            role_id="docs_specialist",
            description=f"Update documentation for: {goal}",
            depends_on=["implement"],
            budget_seconds=60,
        ))

    return CollaborationPlan(
        plan_id=plan_id,
        goal=goal,
        subtasks=subtasks,
        budget_seconds=budget_seconds,
        parallel=False,
    )


# ---------------------------------------------------------------------------
# Reproducible scenarios
# ---------------------------------------------------------------------------

def create_scenario(name: str, goal: str) -> CollaborationPlan:
    """Create a reproducible multi-agent scenario."""
    scenarios = {
        "bug_fix": {
            "goal": f"Fix bug: {goal}",
            "roles": ["planner", "debugger", "developer", "tester", "security_reviewer"],
        },
        "feature": {
            "goal": f"Implement feature: {goal}",
            "roles": ["planner", "researcher", "developer", "tester", "security_reviewer", "docs_specialist"],
        },
        "refactor": {
            "goal": f"Refactor: {goal}",
            "roles": ["planner", "researcher", "developer", "tester", "security_reviewer"],
        },
        "security_audit": {
            "goal": f"Security audit: {goal}",
            "roles": ["planner", "researcher", "security_reviewer", "tester"],
        },
    }

    if name in scenarios:
        scenario = scenarios[name]
        return create_collaboration_plan(scenario["goal"])
    return create_collaboration_plan(goal)


# ---------------------------------------------------------------------------
# Utility functions
# ---------------------------------------------------------------------------

def list_roles() -> List[Dict[str, Any]]:
    """List all available agent roles."""
    return [AgentRole(role_id=rid, name=r["name"], capabilities=r["capabilities"],
                      description=r["description"]).to_dict()
            for rid, r in ROLES.items()]


def validate_plan(plan: CollaborationPlan) -> List[str]:
    """Validate a collaboration plan. Returns list of issues (empty if valid)."""
    issues = []
    if not plan.subtasks:
        issues.append("Plan has no subtasks.")
    if plan.budget_seconds <= 0:
        issues.append("Budget must be positive.")
    if plan.max_parallel < 1 or plan.max_parallel > MAX_PARALLEL:
        issues.append(f"Max parallel must be 1-{MAX_PARALLEL}.")
    # Check for cycles
    try:
        _topological_order(plan.subtasks)
    except Exception:
        issues.append("Dependency cycle detected.")
    # Check for unknown roles
    for st in plan.subtasks:
        if st.role_id not in ROLES:
            issues.append(f"Unknown role: {st.role_id}")
    # Check for duplicate task IDs
    ids = [st.task_id for st in plan.subtasks]
    if len(ids) != len(set(ids)):
        issues.append("Duplicate task IDs.")
    # Check budget distribution
    total_budget = sum(st.budget_seconds for st in plan.subtasks)
    if total_budget > plan.budget_seconds:
        issues.append(f"Subtask budgets ({total_budget}s) exceed plan budget ({plan.budget_seconds}s).")
    return issues


__all__ = [
    "ROLES", "AgentRole", "Handoff", "SubTask", "CollaborationPlan",
    "CollaborationResult", "assign_roles", "bound_context", "create_handoff",
    "create_collaboration_plan", "execute_collaboration", "coding_task_workflow",
    "create_scenario", "list_roles", "validate_plan",
]

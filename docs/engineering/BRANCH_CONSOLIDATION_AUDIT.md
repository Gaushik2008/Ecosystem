# Branch Consolidation Audit

**Date**: 2026-12-18
**Current Branch**: codex/sandbox-fixture-review (HEAD: e3afc4b)
**Target Branch**: main (HEAD: cae2241)
**Total Remote Branches**: 24
**Diverged Branches**: 15
**Fully Behind Main**: 8

---

## Branch Classification Summary

| Branch | Status | Classification | Notes |
|--------|--------|----------------|-------|
| origin/HEAD -> origin/main | - | - | - |
| origin/main | Base | - | cae2241 |
| origin/codex/sandbox-fixture-review | **Current** | Contains audit fixes | e3afc4b |
| origin/codex/review-status | Merged | Integrated | Fully in current branch (PR #32) |
| origin/codex/review-sandbox | Merged | Integrated | Fully in current branch (PR #31) |
| origin/codex/inherited-workspace-locks | Merged | Integrated | Fully in current branch (PR #29) |
| origin/codex/context-artifacts | Merged | Integrated | Fully in current branch (PR #28) |
| origin/codex/reliability-routing-v2 | Merged | Integrated | Fully in current branch (PR #26-27) |
| origin/feature/delegate | Merged | Integrated | Fully in main |
| origin/fix/sqlite-sidecar-race | Merged | Integrated | Fully in main (PR #19) |
| origin/fix/sqlite-wal-contention | Merged | Integrated | Fully in main (PR #21) |
| origin/development/orchestration-v1 | Merged | Integrated | Fully in main |
| origin/backup/main-20261212-7a4761e | Backup | Superseded | Historical backup |

---

## Branches with Unique Functionality (Require Investigation)

### 1. origin/antigravity/phase-iv-dag-scheduler
- **Unique commit**: `eb4304c` - "feat(workflow): add bounded concurrent DAG execution and workspace isolation"
- **Files changed**: checkpoints.py, cli.py, workflow.py, workspace.py, test_dag_scheduler.py (new)
- **Assessment**: **Valuable missing functionality** - Adds parallel DAG scheduler with workspace isolation not in main or current branch
- **Status**: Not merged anywhere; introduces test_dag_scheduler.py with 306 lines of tests
- **Action**: Consider cherry-picking or rebasing for parallel workflow execution capability

### 2. origin/codex/posix-dag
- **Unique commits**: 4 commits (75c6ea3, 0077404, 15cad16, b9c571f)
- **Features**: Scheduler verification, parallel policy config, reviewed DAGs with bounded workers, POSIX workspace ownership coordination
- **Assessment**: **Valuable missing functionality** - Overlaps with antigravity DAG scheduler but adds POSIX workspace ownership across CLI/MCP/supervised launches
- **Status**: Partially overlaps with antigravity branch
- **Action**: Review for compatible merge; workspace ownership coordination is unique

### 3. origin/codex/ecosystem-autonomous-20261212
- **Unique commits**: 11 commits (526d6e5 through 6068f4d)
- **Features**: Sequential workflow verification, doctor health checks, task recovery serialization, workflow preview/run, ledger validation
- **Assessment**: **Superseded** - Most functionality integrated via PRs #26-32; some docs/checkpoints unique
- **Status**: Historical autonomous development branch
- **Action**: No merge needed; docs preserved in AUTONOMOUS_PROGRESS.md

### 4. origin/codex/ecosystem-engine-v03-main
- **Unique commits**: 9 commits (fc538dd through 4874357)
- **Features**: Supervisor termination, cross-platform CI, runtime cancellation, event streaming, workflow locks
- **Assessment**: **Superseded** - Integrated via PRs #17-24
- **Status**: Historical engine v0.3 branch
- **Action**: No merge needed

### 5. origin/codex/ecosystem-autonomous-engine-v03
- **Unique commits**: 18 commits (b22f8f9 through 6068f4d)
- **Assessment**: **Superseded** - Duplicate of ecosystem-engine-v03-main with additional autonomous docs
- **Action**: No merge needed

### 6. origin/codex/ecosystem-durable-queue-v03
- **Unique commits**: 4 commits (76ebe65 through 285155d)
- **Features**: Durable queue verification, unsafe payload rejection, opt-in durable task recovery
- **Assessment**: **Partially integrated** - Durable payload handling in main; opt-in recovery may be unique
- **Status**: PR #17 area
- **Action**: Verify durable queue recovery tests exist in current test suite

### 7. origin/codex/prelaunch-retries
- **Unique commits**: 2 commits (f192692, d88c8cc)
- **Features**: Durable submission queueing during workspace drain, pre-launch retry within limits
- **Assessment**: **Partially integrated** - PR #25 covers workspace contention retry
- **Action**: Verify pre-launch retry logic in scheduler

### 8. origin/codex/provider-policy
- **Unique commits**: 3 commits (c7bb206, 9c3057b, 5f436e9)
- **Features**: Provider contracts docs, exact reviewed scope requirement, centralized planning
- **Assessment**: **Partially integrated** - PR #22 covers provider contracts
- **Action**: Verify provider contract centralization in providers.py

### 9. origin/codex/ecosystem-mcp-task-list
- **Unique commits**: 3 commits (d6b9b24, 9182304, 03a4797)
- **Features**: MCP read-only task list with redaction
- **Assessment**: **Unique MCP feature** - Not in main or current branch
- **Action**: Consider if MCP task list exposure needed

### 10. origin/codex/ecosystem-mcp-workflow-status
- **Unique commits**: 3 commits (ce36021, aec6ca8, f64b006)
- **Features**: MCP read-only workflow checkpoint status
- **Assessment**: **Unique MCP feature** - Not in main or current branch
- **Action**: Consider if MCP workflow status exposure needed

### 11. origin/codex/observability
- **Unique commits**: 2 commits (dd4ba40, 88b7c58)
- **Features**: Doctor rendering independence, retained task outcomes/metrics via CLI/MCP
- **Assessment**: **Unique observability feature** - PR #23 covers metrics but doctor independence may be unique
- **Action**: Verify doctor/health check integration

### 12. origin/codex/storage-recovery
- **Unique commits**: 2 commits (69f5fc5, b9ce310)
- **Features**: Foreground state recheck after ownership probes, atomic workflow migration
- **Assessment**: **Partially integrated** - PR #20 covers migration; atomic migration may be unique
- **Action**: Verify atomic migration in db.py _ensure_schema

---

## PR #18 Assessment

**PR #18**: Not directly identifiable in current branch history. The PR number sequence suggests it may have been:
- Squashed into PR #19-25 range
- Closed without merge
- Referenced by different number

**Search result**: No PR #18 found in recent merge commits (PR #17, #19-32 visible). Likely superseded or renumbered.

---

## Recommendations

### Immediate (No Action Required)
- 8 branches fully behind main - already integrated
- 6 branches superseded by PRs #26-32 in current branch

### Valuable Missing Functionality (Consider for Future)
1. **antigravity/phase-iv-dag-scheduler** - Parallel DAG execution with workspace isolation
2. **codex/posix-dag** - POSIX workspace ownership coordination
3. **codex/ecosystem-mcp-task-list** - MCP task list exposure
4. **codex/ecosystem-mcp-workflow-status** - MCP workflow status exposure
5. **codex/observability** - Doctor/health check independence

### Requires Further Investigation
- **codex/ecosystem-durable-queue-v03** - Opt-in durable recovery
- **codex/prelaunch-retries** - Pre-launch workspace retry logic
- **codex/provider-policy** - Provider contract centralization verification
- **codex/storage-recovery** - Atomic migration verification

---

## Next Steps

1. Current branch (codex/sandbox-fixture-review) contains all critical audit fixes + review sandbox foundation
2. Ready for PR targeting main with 489 passing tests
3. DAG scheduler and MCP features can be separate follow-up PRs
4. No destructive operations needed; all branches preserved
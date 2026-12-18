# Safe consolidation, 19 December 2026

## Scope

Baseline: GitHub main `0f29f34`. Native OpenJarvis tip: `ad46120`.
Uploaded repository checkpoint: `4b7beed`. The isolated checkpoint's tree
matches the native tip except for whitespace in two captured terminal previews.
Local main `cae2241` contains earlier artifact verification and assisted planning
commits. The planning source, documentation and original tests are byte-identical
in the checkpoint; artifact verification tests and documentation are also
identical. The newer runner adds inherited workspace locks, provider failover,
secure artifact reading, and additional verification evidence instead of
replacing those capabilities with the older implementations.

Historical branches previously integrated via PRs #17–33 have newer versions of
their features in the checkpoint (durable queues, MCP task/workflow status,
provider contracts, metrics, schema migration, policy, DAG scheduling, workspace
locking, reliability routing and context artifacts). The older divergent remote
branches' named tests are present in the current suite, except the separate
Antigravity DAG experiment. A matching test name is supporting evidence, not
proof of identical implementation. Historical commits/branches remain intact.

## Explicit release boundary

- The Antigravity experiment (`eb4304c`) includes separate automatic Git worktree
  creation, alternate failure policies and parallel resume. It is not activated
  or treated as functionally merged here. Its older approval and workspace
  interfaces are incompatible with strict reviewed policy scopes and inherited
  locks. Keep the branch until a dedicated integration and security test pass.
- A review-only provider must not be launched as a normal task, used as a
  fallback, or automatically recommended. The newer experimental model-review
  integration attempted to review before publishing the artifact, allowed an
  unbound executable, and accepted incomplete review for required policy.
  Until the exact artifact, approved reviewer executable, deadline and outcome
  are bound together, reject non-disabled review workflow execution and
  publication. Keep isolated reviewer code, fixture tests, database evidence
  and inspection interfaces. This is a deliberate fail-closed release gate.
- Original local-only refs unavailable from GitHub remain preserved in the
  uploaded ZIP; existing GitHub refs are not rewritten or deleted.

## Verification

Initial local run: 482 passed, 11 failed, 7 skipped, 4 setup errors.
After guards and fixes: 489 passed, 9 failed, 7 skipped, 4 setup errors.
Remaining failures were related to sandbox/runtime availability and supervisor
socket/process permissions in the restricted execution environment. These were
not waived. GitHub Actions must pass before main is updated. Node adapter: 6/6.
No live NVIDIA, FCC, or laptop OpenJarvis provider was exercised here.

No force push or direct update of main is part of this candidate.

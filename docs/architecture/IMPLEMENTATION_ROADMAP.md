# Ecosystem implementation roadmap

Baseline: `main` `41bd756a030caf1ca436995d760545f1c38542fe` (512 Python tests,
6 Node adapter tests passed locally). Target and contracts:
[TARGET_ARCHITECTURE.md](TARGET_ARCHITECTURE.md). Gap IDs map to
[GAP_ANALYSIS.md](GAP_ANALYSIS.md).

The order below preserves the existing execution, policy, storage and native
OpenJarvis work. Each phase ends with focused tests, full regression where
practical, packaging smoke and hosted CI once the GitHub billing blocker is
fixed. Never force-push, merge with failing required checks or auto-merge
experimental branches.

## Recommended order at a glance

1. **Phase 0 — Restore release trust:** fix GitHub Actions billing; update
   stale docs/current counts; fix PR #38 test umask defect; re-run CI.
2. **Phase 1 — Core correctness and governance:** installer atomicity, stuck
   queue payloads, policy/model compatibility, Freebuff Node enforcement,
   MCP settings confirmation, provider readiness state model.
3. **Phase 2 — Jarvis dashboard (PR #39):** integrate the authenticated local
   API, bundled UI and companion clients; verify with a real browser and local
   Ollama; keep no launch/approval bypass.
4. **Phase 3 — DO.IT + shared approvals/sessions:** wire DesktopAssistant to the
   authenticated API, shared sessions, event stream and approval UX.
5. **Phase 4 — Provider platform:** finish live provider verification and
   Omega (PR #38) integration; add further reviewed adapters only with contracts.
6. **Phase 5 — Authorized computer use:** permission broker, tools, audit,
   confirmations, kill switch and sandbox tiers.
7. **Phase 6 — Research with citations:** retrieval, source storage, citation
   verification and UI.
8. **Phase 7 — Persistent memory:** scoped local memory with provenance and
   controls shared by DO.IT/Jarvis/OpenJarvis.
9. **Phase 8 — Autonomous execution:** durable multi-provider scheduler,
   triggers, budgets, verification gates and notification/takeover.
10. **Phase 9 — Hardening and release:** cross-platform support tiers, security
    review, observability, reproducible release.

## Phase 0 — Restore release trust (P0)

**Goal:** every new change has a trustworthy remote check and current docs.

Tasks:
- Resolve GitHub account billing/spending limit so Actions jobs start again.
  Until then, record local checks and do not bypass required checks.
- Re-run PR #40 CI; merge the README product-vision update only with passing
  checks and current test count (replace the stale 509 with the tested count).
- Update `README.md` release note, `SAFE_CONSOLIDATION` CI note, and mark old
  audits (`AUDIT.md`, `BRANCH_CONSOLIDATION_AUDIT.md`) as historical with links
  to this `docs/architecture/` set.
- Fix PR #38 test fixture: create `agent.json` with mode `0600` (or set
  restrictive umask inside the fixture) so tests pass on umask 002 and 022.
  Add a regression assertion that a group-writable spec is rejected.
- Keep this architecture branch documentation-only; run `git diff --check`.

Exit criteria:
- Actions jobs start and pass on main and the docs PR.
- PR #40 checks green or its content integrated cleanly.
- PR #38 focused tests pass under both umask 002 and 022.

## Phase 1 — Core correctness, governance and provider state model (P1)

**Goal:** close confirmed defects before widening the UI or agent capability.

Tasks:
1. **Installer atomicity (G16):** validate prompt ownership and TOML
   inputs before writing; perform backups/refresh policy explicitly; handle
   symlinked configs deliberately; add rollback-on-failure tests covering
   unmanaged prompt, broken merge, and repeated install.
2. **Queue correctness (G18):** move invalid/missing-cwd queued payloads to an
   operator-visible `blocked` state with reason instead of skipping forever;
   ensure recovery and snapshot views show it; add tests for durable and
   in-memory payloads.
3. **Policy/model compatibility (G8):** make policy v1/v2 accept the validated
   selected model form or normalize it in scope fingerprint; add tests for
   `/models use` plus serial/parallel/failover policy workflows.
4. **Provider enforcement (G8):** require Node >= 18 in `sdk_ready()` or in
   `build_plan`/execution before Freebuff launch; make `ecosystem`/`doctor`
   and MCP agree; add Node 12 refusal tests.
5. **Readiness state model (G5):** add explicit states (`installed`,
   `configured`, `reachable`, `authenticated`, `inference_verified`,
   `degraded`, `unavailable`) with reason codes and `/status`/`overview`
   output. Add a bounded manual inference verification action that records
   timestamp/provider/model/expiry and never claims success from health alone.
6. **Governance (G14):** require user confirmation or a scoped approval for
   model-invoked configuration mutations (`/settings set`, `/projects add/use/
   remove`, `/agents use`, `/models use`), or split read-only vs mutating
   commands with clear tool annotations and gates. Add prompt-injection tests.
7. **Review contract cleanup (G13/G21):** either remove unreachable review
   policy fields/functions from normal provider paths or finish one reviewed
   adapter; in the meantime ensure docs and `/review` clearly say model review
   is disabled and fixture-only. Fix `_review_ready` to use the real sandbox
   probe if kept.
8. **Overview accuracy (G18):** compute exact review-evidence count instead of
   `LIMIT 20`; fix minor MCP extra-argument validation gaps.

Exit criteria:
- New regression tests for each defect; full Python suite green (expect > 520
  tests) and Node tests green.
- No behavior regression in existing approval/no-replay/artifact tests.
- `/status` never reports `inference_verified` without a real recorded run.

## Phase 2 — Integrate Jarvis dashboard (PR #39) (P1)

**Goal:** a safe graphical front door for one user on the local machine.

Tasks:
- Rebase PR #39 on the Phase 0/1 result (likely conflicts in `cli.py`,
  `openjarvis_integration.py`, `README.md`, workflow CI). Preserve existing
  main behavior, including `overview`/provider labels, while keeping PR #39's
  dashboard registration, assets and API tests.
- Review security controls: literal `127.0.0.1` bind, Host/Origin checks,
  bearer token in private fragment/session storage, no token/request logging,
  CSP, no redirect/proxy, request/response/session/turn limits, stop scoping,
  model cloud suffix rejection and tool-free Ollama chat.
- Verify with a real browser locally (or in hosted `dashboard-browser`) and a
  real local Ollama model: start dashboard, open private URL, create session,
  plan preview, chat stream, stop turn, inspect task/workflow metadata.
- Ensure no launch or approval endpoint is exposed; model/provider changes via
  dashboard follow the same validated preferences and confirmation policy as
  CLI. Add integration tests for Python companion and DO.IT client against the
  Python API.
- Package assets in wheel; update `scripts/check_install.py` (already in PR #39).

Exit criteria:
- PR #39 hosted CI green (Python matrix, Node, portable checkpoints, browser).
- Local browser and local Ollama smoke documented; no credentials committed.
- Dashboard cannot launch, approve or change settings without the approved
  policy path.

## Phase 3 — DO.IT and shared sessions/approvals (P1/P2)

**Goal:** DO.IT voice/typed instructions use the same orchestration spine.

Tasks:
- Agree a versioned, authenticated loopback contract between Ecosystem and
  DesktopAssistant (do not edit DesktopAssistant internals from this repo
  without its own tests). Reuse PR #39's API/client contract where possible.
- Implement owner/token lifecycle for DO.IT and dashboard; bind sessions to
  clients; add event stream for progress, approvals and verification.
- Add unified approval objects and native approval UX in DO.IT/Jarvis/CLI;
  model output cannot resolve approvals.
- Wire DO.IT voice/text to create sessions/tasks, show plans and results, and
  keep manual handoff fallback until verified end to end.
- Document privacy of voice input and backend; prefer local Whisper/Ollama for
  private data with explicit consent for hosted STT/TTS.

Exit criteria:
- Cross-repo integration test or fixture contract test passes both sides.
- DO.IT can submit a read-only recommend/delegate request and receive results;
  consequential launch still requires explicit user confirmation.
- Session/token revocation and reconnect behavior tested.

## Phase 4 — Multi-provider platform and live verification (P1/P2)

**Goal:** reliable multiple-provider routing with honest readiness.

Tasks:
- Merge Omega (PR #38) after Phase 0 fixture fix and a real `omega` CLI/model
  smoke; keep explicit-only until its run-store/cancellation/spec contract is
  verified for workflows/background.
- Run bounded real smoke tests for OpenJarvis/Ollama, FCC (`fcc-claude -p`),
  Freebuff SDK (with user key/explicit consent) and Omega; record verification
  events, never raw output/secrets.
- Add reviewed adapters for Codex/Antigravity/other assistants only where a
  documented CLI/API and data-handling contract exists; otherwise keep manual
  external use.
- Enforce model-id validation and privacy consent across providers; keep
  Ollama as local default; expose local/remote/data-destination labels.
- Make provider capabilities and readiness uniform across CLI, MCP, dashboard
  and DO.IT.

Exit criteria:
- Provider matrix shows configured/reachable/authenticated/inference-verified
  honestly per provider/model.
- Fallback/failover tests only retry pre-launch `provider_unavailable`.
- No silent remote transmission of private tasks; hosted selection requires
  explicit user choice or consent.

## Phase 5 — Authorized computer use (P2)

**Goal:** permission-scoped control of terminal, browser, desktop apps, screen
and input across the existing OS.

Tasks:
- Define capability schema and permission grants (session/task/capability/
  paths/apps/URLs/expiry) in the shared API and storage.
- Implement narrow tools:
  - structured argv terminal execution in approved workspace with output/time
    limits and audit;
  - file read/write with explicit roots, symlink-safe checks and size bounds;
  - Chrome/CDP browser actions with explicit tab/URL scope and confirmation for
    submission/payment/destructive actions;
  - desktop app launch/focus/close allowlist;
  - screen capture and keyboard/mouse only after explicit session grant, with
    visible indicator, stop/kill switch and audit;
  - read-only system info.
- Route all actions through the permission broker and approval engine, not
  directly from model output. Add redaction for secrets in logs/screenshots
  where feasible.
- Add sandbox tiers and fail-closed behavior for untrusted/autonomous actions;
  keep trusted local coding provider behavior unchanged.
- Test denials, expiry, revocation, overlapping sessions, stop during active
  action, prompt injection attempting privilege escalation and audit contents.

Exit criteria:
- Deny-by-default test suite passes; no model-supplied action can bypass a
  grant or confirmation.
- Every computer action produces a redacted audit event; stop revokes active
  grants.
- No accidental app/system modification in tests; tests use fixtures/mocks or
  explicit test profiles.

## Phase 6 — Research with citations (P2)

**Goal:** cited research in Jarvis/DO.IT and local/hosted consent.

Tasks:
- Add retrieval service using explicit provider/search configuration, bounded
  downloads, source allowlists, rate limits and robots/terms respect.
- Persist source metadata, content digest and bounded excerpts; generate claim
  citations only from stored evidence; validate quotes against source text.
- Show clickable citations and limitations in dashboard/DO.IT/CLI; label
  unsupported claims.
- Require explicit consent before sending private queries to remote search;
  support local document search.
- Add tests for fabricated citation rejection, source mismatch, remote consent,
  bounded size and deletion/retention.

Exit criteria:
- Research responses include verifiable citations with stored provenance; no
  source is invented or silently fetched remote.
- Citation links and snippets render in dashboard (and DO.IT once wired).

## Phase 7 — Persistent memory (P2)

**Goal:** controlled shared memory across clients and agents.

Tasks:
- Add local scoped memory store with namespaces (`user`, `project`, `session`,
  `agent`), provenance, sensitivity, retention and user edit/delete.
- Support proposed memories from model tasks that require acceptance; never
  silently store secrets or private files.
- Integrate memory retrieval with orchestrator and provider context with
  explicit privacy consent; keep provider-specific memory namespaced.
- Add controls in `/settings`, dashboard and DO.IT; document logical vs
  physical deletion.
- Test project isolation, deletion, proposed/accepted state, hosted consent and
  migration/backup.

Exit criteria:
- Approved memories persist across sessions/clients; no cross-project leakage
  in tests; user can review/delete; no secrets stored.

## Phase 8 — Autonomous execution (P2)

**Goal:** durable, policy-bound autonomous work without silent replay.

Tasks:
- Extend POSIX supervisor beyond OpenJarvis with provider-specific validation
  contracts; keep started work no-replay and invalid payloads operator-visible.
- Add persisted schedules/triggers (time, event, manual) as bounded templates
  with timezone clarity, pause/revoke and queue capacity limits.
- Add budgets (time, steps, measurable cost/tokens, output, concurrency) and
  explicit standing approval policies authored by the user; never derived from
  model output.
- Add verification gates and notification/takeover in Jarvis/DO.IT; required
  verification unavailable blocks completion.
- Add metrics/events for queue wait, schedule fires, verification, denials,
  recovery; add crash/restart tests and operator runbook.

Exit criteria:
- Restart never replays started work; queued durable work recovers only when
  approved and valid; invalid rows become blocked with reason.
- Scheduled/autonomous runs stop on budget exhaustion/revocation and show
  evidence; no silent side effects.

## Phase 9 — Hardening, portability and release (P2/P3)

**Goal:** prove the target on supported platforms and ship a reproducible
release.

Tasks:
- Make platform support explicit: Linux full; macOS POSIX with platform-specific
  computer-use permissions and no unsupported Bubblewrap claim; Windows core
  CLI/MCP/storage with native lock/process/computer-use work only after tests.
- Expand CI: full Python matrix, Node >=18 adapter, browser dashboard, sandbox
  tests where namespaces exist, portable checkpoint coverage, packaging/install
  smoke, `git diff --check`.
- Security review of new APIs, permission broker, memory, citations, installer
  and supply chain; adversarial tests for local API, token handling and prompt
  injection.
- Update README, engineering docs and architecture docs; mark old logs
  historical; verify command examples.
- Build reproducible wheel (version bump when appropriate), checksum, optional
  tag/release when requested.

Exit criteria:
- Required CI checks green on the release commit; local package/install smoke
  passes; no stale release counts or unsupported platform claims.
- Release notes list verified behavior, unverified live providers and limits.

## Phase gate checklist (every phase)

- [ ] Existing tests pass; new tests fail before the fix and pass after.
- [ ] Python compile and Node syntax/tests pass when relevant.
- [ ] Wheel build and isolated `scripts/check_install.py` smoke pass for
      packaging/asset/CLI changes.
- [ ] `git diff --check` clean; docs updated with actual counts and limits.
- [ ] Hosted CI green on required jobs (after billing restore); no force push,
      branch deletion or protection bypass.
- [ ] No secrets in plans/logs/commits; no fabricated provider/review results.
- [ ] Security/privacy review for new capability, permission or data flow.

## First five concrete actions

1. Fix GitHub Actions billing and re-run PR #40/main checks.
2. Fix PR #38 test fixture permissions and verify under umask 002 and 022.
3. Land Phase 1 defect fixes (installer, queue, policy/model, Freebuff Node,
   approval governance, review contract cleanup).
4. Rebase PR #39 on that baseline; run real browser + local Ollama smoke; merge
   after required checks pass.
5. Build shared approval/event contracts, then wire DO.IT and implement the
   provider verification state machine before starting computer-use work.

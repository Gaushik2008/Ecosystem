# Ecosystem gap analysis

Audited baseline: `main` `41bd756a030caf1ca436995d760545f1c38542fe`, with 512
Python tests and 6 Node adapter tests passing locally. Target baseline:
[TARGET_ARCHITECTURE.md](TARGET_ARCHITECTURE.md). Detailed verified state:
[CURRENT_STATE.md](CURRENT_STATE.md).

Priority scale: **P0** blocks safe progress or CI trust; **P1** needed for the
first usable unified product slice; **P2** required for the full target; **P3**
hardening or maintainability.

## 1. Gap register

| ID | Area | Current state on main | Target requirement | Gap / impact | Priority |
| --- | --- | --- | --- | --- | --- |
| G1 | CI trust | GitHub Actions runs fail before steps for PR #40 with account payment/spending-limit annotation; earlier main/PR runs passed | Required checks must run and pass for every change | New commits cannot be validated on GitHub; release gate blocked | P0 |
| G2 | Release/docs baseline | README says 509 Python tests; old audits describe 24 branches and outdated heads | One current architecture/status source of truth; accurate counts and branch map | Readers and agents can make wrong assumptions; stale claims undermine trust | P0 |
| G3 | Jarvis graphical dashboard | Not in main. PR #39 adds authenticated loopback API v1, bundled HTML/CSS/JS, ephemeral sessions, local Ollama NDJSON chat, Python/Node companion and DO.IT client contract; 533 tests pass on branch, browser test skipped locally but green in hosted CI | Jarvis dashboard for conversation, research, coding, tasks, approvals, results, provider/model controls | No unified graphical surface; DO.IT/Jarvis cannot share one UI/session contract | P1 |
| G4 | DO.IT integration | Handoff only in main. PR #39 defines companion API/client, but actual DesktopAssistant IPC/voice wiring is pending | DO.IT voice/typed instructions drive same orchestration, sessions, approvals and results | Desktop companion cannot invoke Ecosystem directly; manual copy/paste only | P1 |
| G5 | Provider readiness model | Labels are `ready`, `CLI only`, `reachable (unverified)`, `degraded`, `manual handoff`, `not detected`; no `authenticated` or `inference_verified` state/event | Seven-state model installed/configured/reachable/authenticated/inference-verified/degraded/unavailable with recorded evidence | Health checks can still look like success; no UI/API proof of working inference | P1 |
| G6 | Live provider verification | FCC proxy health checked; real `fcc-claude -p` unverified; Freebuff SDK live account unverified; Omega live unverified; OpenJarvis live not run in this audit; Node default v12 | Bounded real smoke per provider/model, recorded verification with expiry and honest labels | Users cannot tell which provider actually works; routing may choose unusable provider | P1 |
| G7 | Multiple provider coverage | Main adapters: OpenJarvis, FCC, Freebuff, DO.IT, guarded review. PR #38 adds Omega. No Codex, Antigravity or web-assistant adapter | Reviewed adapters for required providers with capabilities, privacy and cancellation contracts | Target multi-provider orchestration is incomplete; manual external tools remain outside dashboard | P1/P2 |
| G8 | Provider enforcement gaps | Freebuff Node version only a diagnostic label; `sdk_ready()` accepts any Node; policy v1/v2 rejects selected OpenJarvis model argv; Omega branch tests depend on umask | Unsupported runtime/model/provider refused before launch; tests deterministic on any umask | Failed launch attempts and confusing workflow rejection; branch test flakiness | P1 |
| G9 | Research with citations | No retrieval, source capture, citation verification or citation persistence; chat/classifier only classifies `research` | Source-grounded research with clickable citations, bounded source store, quote/evidence checks, privacy consent | Cannot support cited research in Jarvis/DO.IT; current assistant answers are ungrounded | P2 |
| G10 | Persistent shared memory | Only settings, task/workflow metadata, verified artifacts and review evidence. No user/project/session memory store; OpenJarvis memory separate | Local scoped memory with provenance, retention, sensitivity, proposed/accepted writes and cross-client access | No continuity between sessions/DO.IT/Jarvis/providers; no user control/deletion model | P2 |
| G11 | Authorized computer use | No capability broker; no terminal/browser/desktop/screen/keyboard/mouse/file tool layer; coding providers run with user OS permissions; DO.IT manual | Permission-scoped computer-use capabilities with broker grants, approvals, audit, kill switch, confidentiality controls | Full computer use required by target is absent; normal agents are unsandboxed | P2 |
| G12 | Autonomous execution | POSIX background queue for approved OpenJarvis only; manual submit; no scheduler/cron/event triggers; no cross-provider background; no autonomous goal loop | Durable multi-provider queue + schedules/triggers + budgets + verification gates + notifications + human takeover | Cannot schedule recurring or event-driven work or run autonomous plans safely | P2 |
| G13 | Independent review | Sandbox fixture exists and returns inconclusive; code contains guarded `run_review`/review-policy fields that are rejected; no real sandbox-compatible reviewer adapter | Reviewed sandbox-compatible local reviewer adapter or credential broker with approved scope, executable identity, deadline and persisted evidence; required review gates completion | Review cannot gate verified work; partial dead code obscures the contract | P2 |
| G14 | Approval/config governance | Service start/stop requires confirmation, but MCP `ecosystem_command` can change provider/model/project/workspace settings without confirmation; approvals are CLI/MCP interactive only, no unified client approval object | Unified approval requests bound to scope, shown in DO.IT/Jarvis/CLI; model cannot self-approve or change consequential config silently | Model influenced by untrusted content can alter local routing/workspace; no cross-client approval UX | P1 |
| G15 | Workspace/process portability | POSIX locks/supervisor/cancellation tested on Linux; Windows lacks workspace locks/supervisor; portable CI runs only checkpoint subset; stack uses Linux boot ID; Windows liveness substring check | Explicit platform support tiers with native implementations and tests, or fail-closed refusal | Windows/macOS claims cannot be trusted; user experience differs silently | P2 |
| G16 | Installer robustness | Line-based TOML editing; symlinked config handling edge; writes config before refusing unmanaged prompt; backups not refreshed | Atomic validation-before-write/rollback; TOML-safe config editing or documented minimal merge; symlink policy; refreshed backups | Partial failed install can modify user config; complex configs may be altered unexpectedly | P1 |
| G17 | Native OpenJarvis launcher fragility | Wrapper patches `openjarvis.cli.chat_cmd._read_input`; calls `jarvis-hub` and bridge via PATH; depends on OpenJarvis internals | Use supported extension point if available, or isolate adapter with compatibility detection and clean fallback | OpenJarvis update can break native launcher, contradicting preserved native UX | P1/P3 |
| G18 | Queue/storage correctness | Invalid queued payload `cwd` skipped forever by claim; stuck row consumes queue; overview review count capped at 20; checkpoints/scheduler edge failure leaves running state until recovery | Fail closed to visible blocked/error state; exact counts; bounded recovery and tests | Tasks can silently stall; status can underreport; operators may retry uncertain work | P1 |
| G19 | Security/sandbox coverage | Normal provider runs are unsandboxed with user OS permissions; workspace locks are cooperative only; keyword sensitivity detection can miss secrets; MCP input validation is not uniformly strict (`platform_recommend`, `hub_doctor` ignore extras) | Sandbox tiers, permission broker, consistent input validation, privacy labels, secret redaction and audit | Computer-use/autonomous expansion increases blast radius without stronger isolation | P2 |
| G20 | Observability and audit | Metrics cover retained task/workflow outcomes and timing; runtime events are redacted; no provider-verification, computer-use, memory, citation or approval audit views; no dashboard event stream in main | Unified event/audit stream and dashboard/DO.IT views; verification state history; local retention controls | Hard to audit autonomous actions or diagnose provider failures across clients | P2 |
| G21 | Documentation drift/redundancy | Stale `AUDIT.md`, `BRANCH_CONSOLIDATION_AUDIT.md`, `SAFE_CONSOLIDATION` baseline claims, README 509 count; duplicated OpenJarvis config parsing and guarded review code | This architecture set as current index; update or mark historical docs; remove or finish dead review path | Conflicting sources of truth slow review and mislead agents | P1 |
| G22 | Package/release | Version 0.3.0 wheel builds and installs; no tags/published package; no reproducible release artifact | Reproducible release build/checksum and signed/published release when ready | Users install from source; no immutable release baseline | P3 |

## 2. Security weaknesses and architectural risks

### Confirmed code defects

1. **Partial installer configuration** — `openjarvis_integration.install()`
   writes MCP/config files before rejecting an unmanaged existing prompt
   override. A failed install can leave changed config.
2. **Stuck queued work** — `db.claim_next_queued_task()` silently skips rows
   with invalid/missing `cwd`; those rows never become `blocked` and keep
   occupying durable queue capacity.
3. **Model selection vs policy v1/v2** — selected OpenJarvis model adds `-m`
   to argv, while `policy.scope()` requires exact argv for versions 1 and 2,
   rejecting otherwise valid reviewed workflows.
4. **Review policy dead path** — accepted `review`/`fallback_providers` fields
   and `run_review()`/`_run_review_for_producer()` are unreachable because
   `policy.scope()` and `publish_for_dependents()` reject non-disabled review;
   `_review_ready()` also does not run the sandbox namespace probe.
5. **Freebuff Node enforcement** — old Node is labeled `degraded` but not
   refused by `build_plan`/MCP launch; only `CODEBUFF_API_KEY` + SDK presence
   are checked.
6. **Overview count cap** — `_review_rows(None)` has `LIMIT 20`, so overview
   evidence count saturates at 20.
7. **MCP configuration mutations** — `/agents use`, `/models use`,
   `/settings set`, `/projects add/use/remove` run through `ecosystem_command`
   without a user confirmation gate. Sensitive hosted-provider selection is
   blocked, but ordinary configuration can still be changed by a model.

### Risk themes

- **Blast radius vs authority:** coding agents already edit files and run
  commands with user OS permissions; workspace locks only coordinate
  cooperating processes. Adding computer-use without a permission broker and
  audit would widen access without containment.
- **Prompt injection:** MCP tool descriptions instruct the model to ask before
  launch, but the enforcement is `confirm=true` passed by the model plus
  env gate; a compromised/untrusted client with `JARVIS_HUB_ALLOW_RUN=1` can
  call launch tools. Keep launch disabled for untrusted clients, use scoped
  approvals, and never let tool output grant permissions.
- **Sensitive-data detection:** keyword heuristics can miss secrets; classifier
  is optional and local-first but keyword-sensitive tasks are skipped only by
  default. Artifact/review sensitivity checks reduce leakage but are not DLP.
- **Local API security:** PR #39 has strong basics (literal loopback, bearer
  token, Host/Origin checks, CSP, request limits, no logs). Remaining work:
  multi-client token lifecycle, browser/Electron storage hardening, adversarial
  tests, session revocation and approval endpoints.
- **Supply chain:** Python core has no runtime dependencies; optional Node SDK
  dependencies are pinned with a lockfile, and browser CI adds Playwright only
  to tests. Keep new dependencies optional, pinned and reviewed.

## 3. Redundant or dead code and duplication

| Location | Observation | Recommendation |
| --- | --- | --- |
| `providers.py` `review` provider + `_review_ready` / `_review_plan` | Registered in provider map but not foreground-capable; weak readiness check; review is rejected elsewhere | Either remove from general provider map or make it an internal review adapter with the real sandbox probe |
| `review.py` `run_review`, `validate_verdict`, `artifacts._run_review_for_producer`, `policy.load` review fields | Partial experimental path from PR #34; fail-closed guards block it; docs describe only fixture path | Keep fixture foundation, remove unreachable policy branches or complete a reviewed adapter with tests |
| `preferences.py` `_write()` | Defined but not called by update paths | Remove or use consistently |
| `ecosystem._openjarvis_config` vs `openjarvis_integration` config helpers | Two ad-hoc parsers handle OpenJarvis TOML differently | Use one reviewed, tested config reader/writer or a TOML-safe strategy |
| `docs/engineering` audit/planning/worklog duplicates | Historical snapshots with contradictory counts/states | Add a current architecture index; mark old audits historical; update key README/status facts |
| `AUTONOMOUS_PROGRESS.md` / `DEVELOPMENT_STATUS.md` | Chronological logs overlap and end at different phases | Keep as append-only logs; put current truth in `docs/architecture/` |

## 4. Unmerged branch assessment

All three open branches are based on the audited `main` commit and have one
unique commit each. All other 26 non-main branches are already ancestors of
main (0 unique commits).

| Branch / PR | Valuable validated functionality | Validation evidence | Risks / blockers | Recommendation |
| --- | --- | --- | --- | --- |
| `codex/jarvis-dashboard-v1-20261219` PR #39 (`591e26a`) | First real Jarvis dashboard slice: authenticated literal-loopback API v1, bounded ephemeral sessions/turns, local Ollama NDJSON chat, offline review-only plan preview, read-only task/workflow/diagnostics/metrics views, project/model/provider selection, bundled HTML/CSS/JS, Python + Node companion, DO.IT client contract, explicit `jarvis-hub dashboard` and launcher `jarvis dashboard` alias | Hosted CI green including Playwright `dashboard-browser`; local full suite 533 passed, 2 skipped; focused dashboard 21 passed/1 skipped; Node 9/9; compile passed; PR body reports 37 focused dashboard/native tests | No launch/approval endpoints by design; real browser/Ollama inference not tested on this host; DO.IT IPC/voice wiring pending; API token/session lifecycle needs security review before expansion | **Best first functional PR to integrate** after rebase/conflict check and a live browser + local Ollama smoke. Keep it read-only/approval-safe until shared approval API exists |
| `codex/jarvis-dashboard-v1-20261219` PR #39 — companion/DO.IT client | `runners/doit/client.mjs` typed, bounded, redirect-free client and Python companion using same session id and private dashboard link | Node 3 DO.IT tests + 6 Freebuff tests pass; browser CI green | Contract only; actual DesktopAssistant repo integration and voice path absent | Land with PR #39, then implement DesktopAssistant wiring in a separate scoped change |
| `integration/omega-backend-20261219` PR #38 draft (`937a465`) | Opt-in foreground Omega adapter: absolute non-writable binary + JSON spec env config, fingerprint recheck before launch, explicit-only manual selection, rejects option-like/sensitive input, no auto routing/fallback/workflows/background/review, doctor/overview/execution task history integration | Hosted CI green before billing; local focused `tests/test_omega.py` + `test_providers.py`: 38 passed with `umask 022`, but 7 Omega cases fail under host `umask 002` due fixture spec mode `0664`; compile passed; docs cover safety boundary | No live `omega` CLI/model smoke; test fixture umask portability bug; provider route not yet part of target multi-provider state model; no background/autonomous support | **Merge only after** fixing fixture permissions (`chmod 0o600` or restrictive umask) and a real Omega smoke test. Keep explicitly opt-in; then extend provider readiness model before enabling workflows/background |
| `docs/agentic-operating-layer` PR #40 (`33a4a4e`, README only) | Product vision: local-first layer on existing OS, DO.IT/Jarvis target, permission-scoped computer use, provider list, distinction between target and verified release | Diff is README only; branch mergeable. Hosted CI failed solely because Actions billing blocked job start (runs `50448455026`, `50448458966`) | No hosted check possible while billing is blocked; content overlaps with this architecture set; README still has stale 509 test count | **Merge after** CI billing is restored/re-run (or as part of the next docs update with current counts); treat this architecture set as the detailed source of truth |

### Branch integration order recommendation

1. Fix CI billing and merge/refresh documentation (PR #40 or incorporate its
   vision into README with updated counts) — no behavior risk.
2. Merge PR #39 (dashboard) after live browser + Ollama smoke, then fix its
   integration points (shared approval/event contract next).
3. Fix and merge PR #38 (Omega) only with deterministic tests and a real Omega
   provider smoke; keep it explicit-only.
4. Do not merge other old branches; they are already ancestors of main. The
   Antigravity experiment and historical branches should stay as archived
   references unless a specific missing behavior is validated separately.

## 5. Stale documentation inventory

| Document | Stale statement | Action |
| --- | --- | --- |
| `README.md` | Release note says 509 Python tests; now 512 on main | Update when next docs PR merges (PR #40 also touches README; coordinate one edit) |
| `docs/engineering/AUDIT.md` | Baseline `eebb9c9`, 130 tests, no CI / no engineering docs | Mark historical or update link to this architecture set |
| `docs/engineering/BRANCH_CONSOLIDATION_AUDIT.md` | 24 branches, old head `codex/sandbox-fixture-review`, list of unmerged MCP/observability features now in main | Mark superseded by this gap analysis; keep history |
| `docs/engineering/SAFE_CONSOLIDATION_2026-12-19.md` | Says GitHub Actions had not reported a run | Add post-merge CI success note (`50416179477`) and current billing blocker if edited |
| `DEVELOPMENT_STATUS.md` | Log ends before dashboard/Omega branch work and current architecture audit | Append current audit checkpoint; keep historical entries |
| `docs/engineering/REVIEW_SANDBOX.md`, `SECURITY_REVIEW.md` | Describe fixture-only review without noting guarded `run_review`/policy fields from PR #34 | Clarify disabled path or remove dead code |

## 6. Architectural blockers and constraints

1. **CI billing:** required hosted checks cannot start for new commits until the
   GitHub account billing/spending issue is fixed. Do not bypass required
   checks; document local validation meanwhile.
2. **No approval authority in model/UI:** target computer-use and autonomous
   execution must not rely on model-supplied `confirm=true` alone. A real
   human-in-the-loop approval object and client UX are prerequisites.
3. **DO.IT is a separate repository:** implement its inbound API/voice wiring
   through a versioned authenticated contract; do not modify DesktopAssistant
   code blindly from this repository.
4. **OpenJarvis is a separate project:** preserve native CLI/chat; avoid
   source edits; isolate the internal launcher hook behind compatibility checks.
5. **Platform capability differences:** Bubblewrap review is Linux-only;
   POSIX supervisor/locks do not exist on Windows; declare tiers and fail closed
   rather than claim uniform support.
6. **No provider smoke on audit host:** live OpenJarvis/FCC/Freebuff/Omega
   inference remains unverified; provider state labels must stay honest until
   recorded real runs exist.
7. **Preserve existing verified work:** schema migrations, policy scopes,
   no-replay recovery, artifact authentication and native OpenJarvis integration
   are core assets. Extend them; do not rewrite them as part of new features.

## 7. What is already strong and should be preserved

- Privacy-preserving task ledger and bounded SQLite retention with migration
  and integrity checks.
- Explicit policy scopes, approval bindings, sensitive-task blocking, fail-closed
  provider/review handling and pre-launch revalidation.
- POSIX workspace locks with inherited descriptors, process-group cleanup and
  no-replay recovery.
- Verified dependency-scoped artifact transfer and symlink-safe deterministic
  verification.
- Native OpenJarvis integration through supported hooks, launcher overview and
  deterministic slash commands.
- Honest FCC/Freebuff labels (`reachable (unverified)`, `degraded`, `CLI only`)
  and model-id validation.
- Linux Bubblewrap review sandbox foundation with strict verdict parsing.
- Strong loopback API hygiene in the PR #39 dashboard branch.
- Test depth: 512 Python + 6 Node tests on main; 533/2 skipped on PR #39; CI
  matrices for Python 3.10-3.12, Node, portable checkpoints and browser in PR #39.

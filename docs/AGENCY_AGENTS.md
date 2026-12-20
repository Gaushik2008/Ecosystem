# Agency Agents integration

## Scope

15 original source definitions are bundled at a pinned upstream commit, with their MIT license, Git blob IDs, SHA-256 hashes and concise independently reviewed role guidance.

| Role | Application |
| --- | --- |
| frontend-developer | Responsive frontend engineering |
| backend-architect | API, data and service architecture |
| ui-designer | Accessible visual and interaction design |
| ai-engineer | AI/ML design and evaluation |
| multi-agent-systems-architect | Bounded orchestration design |
| devops-automator | Reproducible build and delivery |
| code-reviewer | Correctness and regression review |
| appsec-engineer | Defensive security assessment |
| privacy-engineer | Privacy and data flows |
| rag-pipeline-engineer | Retrieval and evidence |
| research-synthesist | Source-aware research synthesis |
| evidence-collector | Test evidence and reproducibility |
| reality-checker | Readiness and verification |
| technical-writer | Evidence-grounded documentation |
| agents-orchestrator | Workflow planning and acceptance criteria |

## Execution model

- Catalog and preview are offline, read-only and dependency-free. Original source is display-only; the curated role prompt is composed from the package manifest.
- Dashboard and CLI ask use the existing tool-free loopback Ollama chat adapter, without autonomous tool calls. The model must be available and locally configured. A specialist is selected per turn.
- CLI run requires an explicit provider, environment opt-in, interactive confirmation and existing workspace. The foreground runner records approval, execution and result under its usual task ID, with timeout, cancellation and optional deterministic artifact verification. Provider failure is not silently replaced by simulated output.
- The authenticated dashboard supports specialist task approvals using the existing API, exact bound scope, opt-in, one-time approval and real task tracking. Native slash commands and catalog discovery do not grant execution rights. A role is not a separate process, permission identity, memory store, model, sandbox or orchestrator.
- The `agency team software|research|security` command previews or runs a trusted serial team of 3–4 stages via the existing workflow checkpoints, foreground runner and artifact store. Each stage has an explicit role, chosen provider, 120-second timeout and expected report path. The workspace must be owned by the user and artifact support is POSIX-only. Reports are verified for a fresh/changed nonempty file; transfers are bounded, authenticated and sensitivity-screened, not proof of factual correctness. The user reviews each exact dependency-bearing approval; no provider fallback or automatic resume. The experimental collaboration simulation is unchanged.
- Upstream installers, remote skill loaders, setup scripts and tool definitions are not installed. Updates require a reviewed pinned revision and provenance regeneration; they are not downloaded at runtime.

## Testing

`PYTHONPATH=src python -m unittest discover -s tests -p test_agency.py -v`

The test suite checks upstream blob integrity, discovery, malformed IDs and tasks, prompt composition, read-only slash commands, CLI gating including sensitive-task rejection, actual fixture subprocess approval/cancellation and task states, local model protocol stubs, dashboard session validation and authenticated loopback HTTP. A fixture subprocess is not an end-to-end test of the actual proprietary coding tools; the Ollama fixture is not a live inference benchmark.


## Deployment and operational check

Install or upgrade Ecosystem from the reviewed commit using the same Python environment that currently owns `jarvis-hub`. Run `jarvis-hub agency list --json` and `jarvis-hub agency show code-reviewer --source`, then try `agency ask` with an installed local model. For tool execution, verify each configured provider with one small explicitly approved task. Run a team preview before enabling execution. Keep evidence reports out of public commits unless explicitly reviewed and intended for publication.

Provider status no longer contacts a third-party website; Claude Website remains a manual handoff. Ollama readiness is loopback-only and Codex readiness detects the actual CLI, not an unrelated Python SDK or assumed API key. Neither readiness check proves inference.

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
- Native slash commands and the authenticated dashboard catalog endpoint do not grant execution rights. A role is not a separate process, permission identity, memory store, model, sandbox or orchestrator.
- The existing experimental collaboration simulation is unchanged. No claim of autonomous multi-agent collaboration is made.
- Upstream installers, remote skill loaders, setup scripts and tool definitions are not installed. Updates require a reviewed pinned revision and provenance regeneration; they are not downloaded at runtime.

## Testing

`PYTHONPATH=src python -m unittest discover -s tests -p test_agency.py -v`

The test suite checks upstream blob integrity, discovery, malformed IDs and tasks, prompt composition, read-only slash commands, CLI gating including sensitive-task rejection, actual fixture subprocess approval/cancellation and task states, local model protocol stubs, dashboard session validation and authenticated loopback HTTP. A fixture subprocess is not an end-to-end test of the actual proprietary coding tools; the Ollama fixture is not a live inference benchmark.


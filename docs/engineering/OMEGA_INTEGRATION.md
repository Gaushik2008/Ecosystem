# Omega backend — Phase 1

Omega is an external, optional executor. Ecosystem remains the orchestration and
approval layer. The adapter uses the documented
[`omega run`](https://docs.futureagi.com/reference/cli/omega/run) interface:

`omega run --spec <trusted spec> --input <task> --no-route-policy`

## Configure locally

Follow Omega's official installation and setup instructions, then create and
validate a trusted agent spec. Choose the model and tools in Omega itself.
Do not use an unreviewed spec or workspace. Ecosystem does not install Omega,
forward arbitrary API keys, or start Omega services. Use Omega's own saved
credentials where supported; do not put credentials in the spec or the command.

```bash
omega --help
omega auth status
omega validate --spec /absolute/path/to/omega.agent.json

export JARVIS_HUB_OMEGA_BINARY="$(command -v omega)"
export JARVIS_HUB_OMEGA_SPEC=/absolute/path/to/omega.agent.json

jarvis-hub doctor
jarvis-hub plan --platform omega --cwd "$PWD" -- "Summarize public information"
jarvis-hub run --platform omega --cwd "$PWD" -- "Summarize public information"
```

Both paths must be absolute, point to regular files, and not be writable by
group or others. The executable must be executable, and the JSON spec must be
a readable object of at most 1 MiB. The launch plan is rechecked against
the current configuration immediately before the process is started. This is
a configuration-change check, not a protection against an adversarial local
user or a malicious agent. Readiness only checks local configuration; it does
not prove model connectivity, authentication or CLI compatibility.

In the native OpenJarvis UI, `/agents use omega` opts into manual delegation.
A launch proposal still requires explicit approval and the existing MCP
`JARVIS_HUB_ALLOW_RUN=1` gate. `/agents auto` restores ordinary routing.
The normal foreground runner bounds output, enforces timeouts, holds a
workspace lock and records task outcomes. Input that looks like an option
or sensitive content is rejected; this is not a comprehensive DLP filter.

## Current safety boundary

- No shell interpolation; the prompt is one argument. Like other foreground
  providers, the agent runs with the user's OS permissions. It can access
  files and networks allowed by its own tools. Only use trusted specs,
  executables, working directories and Omega configuration.
- No implicit model-route policy or user MCP configuration is requested.
  This does not sandbox tools declared inside the spec.
- No automatic ranking, fallback, assisted planning, workflow execution,
  background supervisor or independent review through Omega.
- No nested durable queue, scheduled triggers or crew recovery yet. A future
  integration must bind the approved Omega spec and run-store identity to
  Ecosystem's scheduler and verify cancellation and recovery end-to-end.
- Output is the CLI answer, not an independently verified assertion. A
  nonzero exit or empty response fails the task.
- Tests use a synthetic executable; real Omega inference and CLI argument
  compatibility still need a live smoke test on the user's machine.

# Explicit approval for a serial CLI workflow

Interactive approval remains the default. Version 1 supports public OpenJarvis
tasks in an exact directory, with one worker and no retries or fallback. Use
only with trusted executables, configuration, state, and workspace contents.
The controller checks the launch directory. It cannot confine subprocess file
access, enforce network isolation or detect every secret. Use an external
sandbox when those guarantees are required. Policies requesting network denial
are rejected. A local OpenJarvis installation may still call hosted models.

Copy config/workflow-policy.json.example outside the project, set the canonical
absolute directory and restrict the categories. Keep the file under trusted
operator control. From that directory, preview the exact steps offline.

```sh
jarvis-hub workflow --json --policy "$HOME/workflow.json" "compare tools" "implement code"
```

Review every provider, step, dependency, working directory and limit. To
authorize one invocation, supply the reviewed approval_scope value explicitly.

```sh
JARVIS_HUB_ALLOW_RUN=1 jarvis-hub workflow --execute --policy "$HOME/workflow.json" \
  --approve-scope REVIEWED_FINGERPRINT "compare tools" "implement code"
```

The fingerprint is public and reproducible. It detects changes, provides no
authentication and can be reused by an operator. Never source it from a
provider response. A fresh invocation can repeat side effects. Resume retains
its existing interactive and retry review gates. MCP, background submission,
goal execution and direct run commands do not consume this policy.

The budget must cover 120 seconds per step, up to five steps. A monotonic
deadline limits runner time. Cleanup and database operations can take longer.
The controller checks the complete graph, policy file, executable identity and
contents, directory identity and selected environment paths before each launch.
Edits to provider configuration, dependencies or files inside the directory
may still change behavior. Revocation prevents subsequent launches and does
not stop an already running process. Use workflows cancel to request a stop.

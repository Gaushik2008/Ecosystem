# Native OpenJarvis interface integration

Ecosystem extends the existing OpenJarvis terminal interface. It does not
replace it, clone it or add another terminal UI framework.

## Integration approach

OpenJarvis is a Click CLI with a Rich chat REPL. It already supports external
MCP tools, a tool selection list, an agent selection and a system prompt
override file. Ecosystem uses those supported hooks only:

| OpenJarvis mechanism | Ecosystem use |
|---|---|
| `[tools.mcp]` stdio MCP server | `jarvis-hub mcp` exposes orchestration, task, workflow, review and service tools. |
| `[tools] enabled` | Enables the Ecosystem tool names for native chat. |
| `[agent] default_agent = "native_react"` | Uses OpenJarvis's tool-calling agent so it can call Ecosystem tools. |
| `$OPENJARVIS_HOME/agents/native_react/system_prompt.md` | Supported prompt override with routing, approval and slash-command instructions. |
| `jarvis` bare command | Still opens the native OpenJarvis chat with its model picker and banner. |
| Native `/quit /exit /clear /model /runtime /help /history` | Unchanged. `jarvis` subcommands are unchanged. |

No OpenJarvis source file is edited, and the separate OpenJarvis repository is
not modified.

`jarvis-hub install-openjarvis` performs the installation. It:

1. Reads the existing OpenJarvis config and keeps `config.toml.pre-ecosystem.bak`.
2. Merges any existing MCP servers into `ecosystem-mcp.json` and adds the
   `ecosystem` server (`jarvis-hub mcp`).
3. Adds Ecosystem tool names to `[tools] enabled` without removing existing tools.
4. Sets `default_agent = "native_react"` and points `[tools.mcp] servers` at the
   generated file.
5. Writes the marked prompt override. A non-managed existing override is only
   replaced with `--force` after a backup.

## User experience

```
$ jarvis
OpenJarvis Chat
  Engine: ollama  Model: qwen3.5:4b  Agent: native_react
You> Audit BriefReady and fix confirmed bugs.
```

The prompt override tells the agent to:

1. Call `platform_delegate` with the task and active workspace.
2. Show the recommendation, trade-offs and exact launch plan.
3. Ask the user for explicit approval.
4. Call `platform_run` with the same platform, task, directory and `confirm=true`.
5. Report the real task id, state, output and verification evidence.

`platform_run` and `service_up`/`service_down` refuse unless `confirm=true` AND
the MCP server was started with `JARVIS_HUB_ALLOW_RUN=1`. Task state is recorded
in the existing transactional SQLite ledger and appears in `/tasks` and `/logs`.
Provider output is the real bounded runner output. OpenJarvis prints the tool
observation and final answer; token streaming is not added.

## Slash commands

Slash commands are dispatched through `ecosystem_command`, which runs live
backends and returns an error instead of inventing data.

| Command | Backend |
|---|---|
| `/agents [use <id>\|auto\|info <id>]` | Provider readiness probes; selection stored in `~/.jarvis-hub/ecosystem.json`. |
| `/models [use <id>\|auto]` | Live OpenJarvis Ollama `/api/tags`; selection adds `-m <model>` to OpenJarvis launch plans. |
| `/tasks [list\|show <id>]` | Foreground task ledger and background supervisor snapshot; show includes state events. |
| `/workflows [list\|show <id>]` | Authenticated workflow checkpoints. |
| `/projects [add <path> [name]\|use <name>\|remove <name>\|current]` | Private project registry; active project supplies the default workspace. |
| `/history` | OpenJarvis native chat history is untouched; tool returns execution history for non-chat clients. |
| `/review [<workflow-id>]` | Pending task/workflow approvals, run gate, recent review-evidence metadata. |
| `/status` | Real service health probes, provider readiness, supervisor status, run gate. |
| `/doctor` | Same checks as `jarvis-hub doctor`. |
| `/settings [show\|set provider\|model\|workspace <value>\|reset]` | Private preferences file. |
| `/services [status\|up <names>\|down <names>]` | Status is read-only. Up/down only returns an approval prompt; use `service_up`/`service_down` after user approval. |
| `/logs [<task-id>]` | Recorded task state events (no prompts, paths or output are stored). |

Automatic provider selection uses the router ranking. Manual selection
(`/agents use <id>`) makes `platform_delegate` propose that provider if it is
ready and the task is not sensitive. Sensitive tasks cannot be forced onto a
hosted provider. Manual selection of `review` is refused because it is an
internal review provider.

## Verification summary

Offline tests cover command parsing, preferences, project/workspace handling,
manual provider selection, model selection and launch argv, service approval
gates, MCP tool calls, task-history recording and idempotent config install.
The full suite runs with `python3 -m pytest -q`.

Live checks were run against the installed OpenJarvis CLI and the local Ollama
`qwen3.5:4b` model. Results and remaining limits are in the delivery report,
not in this file.

## Limitations

- OpenJarvis chat does not stream tokens; tool results appear as observations.
- Slash commands depend on the native tool-calling agent. Without the installed
  prompt override, the model may answer a slash command from memory.
- Model switching supports the local Ollama engine. Other OpenJarvis engines
  keep their own configuration.
- The task ledger stores no task text, working directory or output by design.
  Provider output is shown when `platform_run` returns.
- FCC and Freebuff live account launches remain separate verification items.

## Daily usability and performance

- `jarvis-hub install-launcher` installs a thin `~/.local/bin/jarvis` wrapper that prints the live Ecosystem overview, handles Ecosystem slash commands deterministically (no model call), and delegates the session to the native OpenJarvis chat. Other `jarvis` subcommands pass through unchanged. Re-running the installer is idempotent; it records the real executable and refuses to use the wrapper as its own target.
- Install flow: install Ecosystem with `pip install .` or `uv tool install .`, run `jarvis-hub install-openjarvis`, run `jarvis-hub install-launcher`, configure providers if needed, then type `jarvis`. Backups are `config.toml.pre-ecosystem.bak` and `system_prompt.md.pre-ecosystem.bak`; the real executable path is in `~/.openjarvis/ecosystem-launcher.json` for uninstall.
- The launcher starts native chat with the lean tool set `ecosystem_command,platform_delegate,platform_run`. Measured simple `jarvis ask` latency: 35.1 s with 20 tools, 9.6 s with 3 tools, 2.1 s with direct engine (no agent).
- `jarvis-hub overview` prints workspace, current Git branch, provider readiness, selected model, running/queued/completed/failed task counts, approvals, workflow counts, verification results, review evidence, recent activity and commands. All values come from live probes, SQLite records or read-only files.
- Provider readiness labels are honest about verification: `claude_code_fcc` is `reachable (unverified)` when binaries and the proxy health endpoint respond, because proxy health does not verify model ids or inference. A successful inference run is required before claiming `ready`.
- Model ids are validated before saving. Characters such as `[` or `]` in identifiers like `qwen:free[1m]` are rejected with a clear error instead of being sent to the engine.
- Automated Freebuff reports `degraded` when Node.js is older than 18; `/doctor` reports the detected Node version and the minimum requirement. FCC and Freebuff live inference remain separate verification items.
- Optional faster backend: OpenJarvis has a native `nim` engine. With `NIM_API_KEY` set (never stored in this repo), NVIDIA NIM `qwen/qwen4-35b-a3b` and `nvidia/nemotron-3.5-bolt-e4b` answered in about 0.5 s. Keep `[engine] default = "ollama"` for local inference.
- FCC proxy health is OK at `http://127.0.0.1:8082/health`, but `fcc-claude -p` currently fails with `unrecognized_model` (`nvidia/nemotron-3-ultra-550b-a55b:free[1m]`) and a Node 12 plugin-hook syntax error. Freebuff automated launch is unavailable because `CODEBUFF_API_KEY` and `@codebuff/sdk` are absent; the CLI is detected as CLI only.

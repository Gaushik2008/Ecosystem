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

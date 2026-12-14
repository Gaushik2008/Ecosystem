# Provider contracts

`jarvis_hub.providers.PROVIDERS` is a read-only mapping of reviewed adapters.
The router checks `provider.available(interactive=True)` for recommendations.
Delegation requires the SDK for automated Freebuff work. The existing
`jarvis_hub.dispatch.build_plan` and `run_plan` entry points remain available.

| ID | Foreground mode | Automated readiness signal | Supervised background |
| --- | --- | --- | --- |
| openjarvis | headless | jarvis executable | POSIX with waitid and WNOWAIT |
| claude_code_fcc | headless | fcc-claude, claude and healthy local FCC proxy | No |
| freebuff | sdk | Node, SDK package and API key | No |
| desktop_assistant | handoff | Unknown | No |

Readiness checks cannot verify inference quality, authentication or local-only
processing. The FCC wrapper flags remain unverified. DO.IT remains a manual
handoff. A separate Freebuff CLI installation counts for an interactive
recommendation only. Use `provider.capabilities` for transport features.
The capability weights in profiles express task suitability and carry no
authority to start a program.

`build_plan` produces arguments and a working directory without executing
anything. Foreground adapters share the bounded process runner, timeout and
cancellation callback. The existing supervised worker independently validates
OpenJarvis submissions. The Python runner accepts trusted caller-built plans
for compatibility. CLI and MCP entry points must continue to enforce their
approval rules before dispatch. Never pass model-provided argv to the runner.

`run_plan` reports a measured duration in milliseconds, an exit code when the
process completed normally, and a nullable error code. Errors distinguish
unsupported_capability, invalid_configuration, provider_unavailable, cancelled,
execution_timeout, task_failure and unknown_failure. Provider text cannot
change this classification. A failed process can have side effects, and the
runner never automatically retries. Output and diagnostic text may contain
private data and must stay out of telemetry. Process success alone provides
no evidence that a deliverable passed review.

To add a provider, register a reviewed planner and readiness probe, add a matching
profile and extend the offline contracts in `tests/test_providers.py`.
Background capabilities require explicit worker validation and lifecycle tests.

# Assisted goal previews

Use `jarvis-hub goal plan --assisted --json "implement parser tests"` for
review-only suggestions. Configure an OpenAI-compatible loopback endpoint
with JARVIS_HUB_LLM_URL and optionally JARVIS_HUB_LLM_MODEL. Use a trusted
local model endpoint. A local proxy may still send requests elsewhere.
Ordinary goal planning, execution and MCP workflow_plan retain offline
templates. The assisted flag is available only on the CLI preview command.

The planner first builds the offline plan and skips model requests for goals
marked sensitive or manual. Remote endpoints are refused even if remote
classification is enabled. Do not submit private information. Keywords cannot
identify all secrets. Connection failures, unrecognized fields, invalid
references and malformed replies fall back to the deterministic plan.

The model may suggest up to five steps with unique IDs and references to
earlier steps. Each suggestion includes capabilities, a provider, an output,
a completion criterion, risk and a model estimate of 1–120 seconds. These
estimates are unverified. Suggestions have action review_only. They cannot
grant permissions, supply runner arguments, or feed goal execute. Treat their
text as untrusted and review it before creating a separate workflow.

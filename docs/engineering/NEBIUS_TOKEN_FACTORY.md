# Nebius Token Factory: local-first, optional cloud reasoning

Ecosystem retains the existing local Ollama chat, memory, offline goal planner,
computer operations and separately approved execution providers. Nebius adds
a distinct expert reasoning and structured plan preview path. It is never
selected by automatic execution routing or a failed local inference.

```mermaid
flowchart TD
    U[Jarvis dashboard / CLI / trusted companion] --> M{User-selected mode}
    M -->|Default| L[Local Ollama + opt-in local memory]
    M -->|Plan only| O[Deterministic offline plan]
    M -->|Nebius reasoning or plan| C{Explicit per-request consent}
    C -->|No| X[No external request]
    C -->|Yes| B{Enabled, valid configuration, allowance, input policy}
    B -->|Refused| X
    B -->|Reserve one attempt| N[Nebius Token Factory HTTPS API]
    N --> R[Bounded text result]
    N --> V[Validate plan dependency graph]
    V -->|Accepted| P[Review-only plan]
    V -->|Invalid| O
    L --> U
    R --> U
    P --> U
    O --> U
```

## Enable only when desired

Use an ordinary local Ollama model for daily inference; there is no Nebius API
charge when these new modes are unused. Other existing external providers
have their own quotas and billing terms. Local inference still consumes the
machine's electricity and resources.

1. Obtain an account and API key from
   [Token Factory](https://tokenfactory.nebius.com/). Check available credits,
   pricing and model access in that account; do not assume free credits renew.
2. From Bash, activate/install Ecosystem. Enter the key without putting it
   directly in shell history or the repository:

   ```bash
   read -rsp 'Nebius API key: ' NEBIUS_API_KEY; printf '\n'
   export NEBIUS_API_KEY
   export JARVIS_HUB_NEBIUS_ENABLED=1
   # Replace with an exact chat model ID listed in YOUR Token Factory account.
   export JARVIS_HUB_NEBIUS_MODEL='your-model-id'
   export JARVIS_HUB_NEBIUS_DAILY_LIMIT=5
   export JARVIS_HUB_NEBIUS_MONTHLY_LIMIT=25
   export JARVIS_HUB_NEBIUS_MAX_TOKENS=2048
   jarvis-hub nebius status
   jarvis-hub dashboard
   ```

   Do not share the key, commit it, paste it into a prompt, or put the dashboard
   token in screenshots. Run the dashboard in a trusted local environment.
   The key is passed only to the Token Factory request by this adapter;
   environment variables can be accessible to other local processes with the
   same OS privileges. Use a dedicated scoped key where available.

3. Select **Nebius reasoning (paid)** for expert advice, or **Nebius plan (paid)**
   for a bounded dependency graph. For reasoning, an optional curated Agency
   specialist contributes reviewed guidance. Check the disclosure checkbox
   and press **Send to Nebius**. Each turn requires its own consent; selecting
   the mode alone does not send a request. The composer returns to **Local
   chat** as soon as a paid turn is submitted.
4. Under **Models**, inspect the configured model, UTC daily/monthly attempt
   counts and output ceiling. Discovery does not claim live inference.
5. Run the same interface in the CLI, only when you approve consumption:

   ```bash
   jarvis-hub nebius ask "Compare REST and GraphQL for a public API" --specialist backend-architect --approve --json
   jarvis-hub nebius plan "Implement and test pagination for a sample API" --approve --json
   ```

   Every paid call requires explicit `--approve`. No CLI status command contacts
   the API. To use the ordinary non-cloud goal planner:
   `jarvis-hub goal plan "Implement and test pagination for a sample API"`.

6. To switch Nebius off, stop the dashboard and unset the configuration:

   ```bash
   unset NEBIUS_API_KEY JARVIS_HUB_NEBIUS_ENABLED
   jarvis-hub dashboard
   ```

   A fresh default installation works without a Nebius account. Do not
   configure existing generic external classifier settings to point to Nebius
   if you expect the new adapter's opt-in and allowance policy to apply.

Official API reference:
[Quickstart](https://docs.tokenfactory.nebius.com/quickstart) and
[Billing](https://docs.tokenfactory.nebius.com/other-capabilities/billing).
The adapter uses the OpenAI-compatible HTTPS chat completions endpoint at
`https://api.tokenfactory.nebius.com/v1/chat/completions`. No endpoint override,
extra dependency, tools or automatic retries are needed. The chosen model
must support text chat completions and the requested completion limit.

## Cost and privacy boundaries

- Disabled unless `JARVIS_HUB_NEBIUS_ENABLED=1`, a valid key and explicit model
  ID are configured. The dashboard and CLI both use the same guard.
- Defaults: at most 5 attempts per UTC day, 25 per UTC calendar month, up to
  2,048 requested completion tokens per call. The owner may configure limits
  (daily 0–1,000; monthly 0–10,000; completion 128–4,096). Zero attempts
  blocks cloud requests. One reservation is persisted atomically before
  each external POST, shared across processes using the same state directory.
- Counts persist in `nebius-budget.json` in the existing private hub state
  directory. It contains dates and counters, not prompts, keys or outputs.
  Failed, interrupted and cancelled-after-reservation requests consume an
  allowance. A corrupt/unreadable ledger fails closed. No retry or invisible
  secondary request is issued.
- These are **local request limits, not a monetary cap**. Provider token
  accounting, pricing, credits, taxes, calls from other software and account
  limits are separate. A different state directory or intentionally deleted
  ledger is outside the local limit's scope. Use account-side spend controls,
  avoid auto-top-ups if desired, and disable Nebius when credits run out.
- Only the current approved prompt (and curated role guidance if selected)
  leaves the machine. No previous chat, saved memory, project files, execution
  logs or tool output are attached automatically. Cloud turns are not reused
  as local model history. The input filter rejects known credential patterns,
  but it is not comprehensive DLP; never submit private information.
- Plan requests refuse private/manual/bypass goals before any network call.
  JSON plan suggestions must satisfy the existing ordered-DAG validator:
  bounded step count, allowlisted platform/capabilities, valid prior-step
  dependencies, expected outputs, acceptance criteria and explicit approval.
  Malformed or truncated suggestions display the deterministic offline plan,
  labeled as such, without another paid call. A model sensitivity signal
  returns a local-only template.
- Responses are text or a validated preview, never executable instructions.
  No path grants cloud inference computer access or bypasses approval.
  Authentication failures, billing/rate errors, timeout and malformed
  results terminate the attempt. Cancellation stops waiting cooperatively;
  a sent upstream request may still consume credits.

## Hackathon demonstration and evidence

Show the same problem in both modes:

1. Display **Models** with cloud allowance and the selected local model.
2. Run an offline plan and one ordinary local chat turn. Neither invokes
   Nebius. Explain why private everyday work stays on-device.
3. Request a Nebius plan for a non-sensitive engineering objective. Show its
   real validated dependencies, deliverables and completion criteria, the
   reported token usage when provided, and a one-attempt decrease in allowance.
4. Ask a specialist for a critique of a public architecture. The assistant
   can propose tests and risks but cannot claim execution.
5. Select local chat or disable Nebius; retain local chat, memory, planning
   and existing authorized execution. Show that a cloud failure cannot
   silently initiate a new paid call or a local execution.

Verification uses synthetic loopback responses for deterministic protocol,
policy, quota, privacy, failure and planning cases. **Live model inference,
latency, response quality, account credits and hackathon eligibility are not
established by these tests.** Perform one approved CLI/UI smoke test on the
owner machine using a real key and record actual model output and usage before
claiming a live demo. Never publish the credential or private dashboard link.

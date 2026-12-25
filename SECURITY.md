# Security Policy

## Reporting

This is a hackathon/research project. Do not post secrets or exploit details in
public issues. Report privately to the repository owner.

## Security model (summary)

- Local-first: local inference (Ollama on loopback) is the default.
- Nebius Token Factory is off by default. Enabling requires an environment
  flag, a key, a configured model, an allowed operating profile and explicit
  per-request consent.
- Cloud requests send only the current prompt; no memory, history, files or
  tools. No automatic retries, redirects or cloud fallback.
- Keys are never printed in status output, reprs or logs. Prompts and outputs
  are never stored in the budget or usage ledgers.
- Plans from cloud models are validated and review-only; tool calls are
  validated and never executed.
- Local state files are private; corrupt budget/usage files fail closed.
- Approval-bound task execution requires explicit confirmation and scope
  binding. Protected filesystem paths are refused.

See [docs/PRIVACY.md](docs/PRIVACY.md),
[docs/engineering/SECURITY_REVIEW.md](docs/engineering/SECURITY_REVIEW.md) and
[docs/engineering/NEBIUS_TOKEN_FACTORY.md](docs/engineering/NEBIUS_TOKEN_FACTORY.md)
for details. Pattern-based secret detection is not full DLP.

# Model routing

One module, `src/jarvis_hub/model_router.py`, decides which model may answer a request and reports
which one did. The Command Centre and the desktop app read the same decision over the local API.

## The rule

A request leaves this computer only when all four hold:

1. Its text is classified **PUBLIC** by fixed rules (no model is asked).
2. Cloud use is switched on (`cloud: true`). The default is off.
3. That provider is switched on and its key is in the environment.
4. The model id was confirmed against the provider's own model list.

Anything else is answered by the local Ollama model. A local failure is never retried on a cloud
model. Screenshots and saved memory never qualify for cloud, whatever the text says.

## Classification

| Label | Meaning | Goes to |
|---|---|---|
| PRIVATE | credentials, contact details, messages and mail, money, health, identity documents, personal files and paths, memory, anything marked private | local |
| MIXED | a long request with one private detail in it | local |
| UNKNOWN | empty, or first-person text ("my", "I am", "our") without a clearer signal | local |
| PUBLIC | none of the above | local, or cloud if the four conditions hold |

The rules err towards local: "what does `private` mean in Java" is classified PRIVATE because of
the word. That costs a cloud answer, never a leak.

## Models

| Model | Provider | Use | Id confirmed |
|---|---|---|---|
| the model selected in Ollama (`qwen3.5:4b` here) | Ollama, local | everything by default | read at run time |
| `nvidia/nemotron-3.5-lightning-30b-a3b` | NVIDIA NIM | fast | 2026-12-28, public model list |
| `nvidia/nemotron-3.5-super-vl-120b-a12b` | NVIDIA NIM | deep | 2026-12-28, public model list |
| `nvidia/nemotron-3-nano-omni-30b-a3b-reasoning` | NVIDIA NIM | fallback | 2026-12-28, public model list |
| `openai/gpt-oss-120b`, `openai/gpt-oss-20b` | Groq | deep, fallback | **not confirmed** (the list needs a key) |
| `kimi-k3:cloud` | Ollama Cloud | research | **not confirmed** as usable (installed entry only) |

`gemini-4-hydrogen`, which the desktop app had configured against NVIDIA's endpoint, is not in
NVIDIA's model list. The desktop app no longer uses its cloud provider unless "Allow cloud models
for public questions" is ticked in its Settings (off by default).

The cloud roles are provisional. They have not been benchmarked: no provider key is available to
the hub, and cloud runs need the owner's approval. See `INTELLIGENCE_BENCHMARK.md`.

## What is wired today

- `GET /v1/router`: settings, the cloud catalogue with per-model state, and the identity sentence.
- `POST /v1/router/route {text, mode?}`: the decision for one request (`fast`, `balanced`, `deep`).
- `POST /v1/router/settings {cloud?, mode?, providers?}`.
- Chat turns asking "which model are you using", "are you running locally", "who developed you" or
  "which voice" are answered from `identity()`, not by the model.
- `jarvis-hub nim` (explicit NVIDIA chat) refuses text that is not PUBLIC.
- **Not wired:** automatic cloud answers for ordinary chat turns. The router can return a cloud
  decision, but the chat path still always uses the local model. Provider health checks, circuit
  breakers and deadline-aware fallback are not built.

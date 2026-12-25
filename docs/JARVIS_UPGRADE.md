# JARVIS upgrade

Status: proposed; no runtime functionality is claimed by this document. Preserve the existing hub, DO.IT EMO companion, provider contracts, and approval ledger.

## P0
- Voice: local wake word, VAD, STT, TTS, push-to-talk, explicit mute, bounded utterances, barge-in and cancellation. Test 100 turns with no self-triggered speech loops; stop audio within 500 ms on reference hardware.
- Unified cognitive runtime: typed intent, bounded plan, existing policy broker, execution, deterministic verification and evidence. Never allow model output to grant permission. Test denied and expired approvals, cancellation, and prompt injection.
- Desktop: discover supported X11/Wayland capabilities; use portals and accessibility APIs with explicit scope. No hidden capture or credential collection. Verify each action against observable state.
- Memory: reuse existing store; explicit save/delete, provenance, project isolation, opt-in retrieval and secret filtering. Test restart and deletion.
- Coding: reuse providers and workspaces; tests and diff evidence before completion; no protected-branch merge without authorization.

## P1
- Read-only system health (CPU, RAM, disk, battery), configurable alerts with cooldown.
- Durable schedules: timezone-aware, bounded, idempotent, explicit recurring approval and no replay of uncertain external effects.
- Research with source provenance and verification; calendar/email via opt-in OAuth scopes and approval before external writes.
- Remote access through authenticated private network, no public unauthenticated control endpoint.
- Unified dashboard and EMO state: idle/listening/thinking/speaking/working/error, accessibility, responsive layout, real backend state.

## P2
- Home Assistant integration with explicitly exposed devices; no safety-critical automation. Preference learning from explicit feedback; no autonomous code modification or privilege escalation.

## Release gates
Run existing Python/Node suites, packaging smoke tests, new unit/integration/security tests and owner-machine microphone, speakers, desktop and provider acceptance. Record commit, environment, test results and unverified capabilities. Default to local Ollama and optional cloud with explicit budget. Preserve offline behavior. Do not claim fictional AGI or unsupported hardware functionality. Keep main unchanged until reviewed and verified.

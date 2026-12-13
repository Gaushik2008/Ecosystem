# Next steps

0. Verify workflow cancellation with a disposable provider subprocess from a
   second CLI process, including cancellation near task completion.

0. Complete full-suite, packaging, install and CI checks for queue priority on
   `codex/ecosystem-supervisor-priority`.

1. Extend durable, approved queue recovery only with a transactional store that
   keeps metadata and private payload state consistent. Current behavior fails
   closed if a crash leaves a queued row without its payload.
2. Design dependency-aware workflow execution on top of a validated DAG and
   persisted checkpoints. Keep current goal plans preview-only; execution must
   retain per-step approval and safe retry rules.
3. Verify cancellation and cleanup on native Windows/macOS hosts before
   claiming background supervisor support there. Current Windows/macOS CI
   covers workflow/checkpoint contracts only.
4. Validate Freebuff MCP configuration against a real supported host version.
   Keep account-backed execution separate from offline CI and do not use paid
   inference without an explicit budget.
5. Keep DO.IT as a manual handoff pending a documented inbound execution API.
6. Keep workflow MCP status/list read-only; consider an MCP cancellation tool
   only with explicit client authorization and the same checkpoint cancellation
   semantics as the CLI.
7. Install OpenJarvis on a disposable host and exercise workflow checkpoint
   discovery/status through its MCP client. The host used for the latest checks
   had no `jarvis` executable.
8. Verify the expanded eleven-tool set through a live OpenJarvis MCP client when
   available; current local MCP and wheel protocol checks are deterministic.

# Next steps

1. Verify workflow cancellation with a disposable subprocess on native Windows
   and macOS before claiming those hosts can cancel live foreground agents.
2. Persist planner-generated workflow plans for later inspection. `goal
   execute` now converts the deterministic supported templates into the
   checkpointed runner; execution remains sequential because steps share a
   workspace.
3. Consider transactional metadata/payload storage for durable queue recovery.
   The current separate files fail closed when a crash leaves inconsistent
   queued metadata and payloads; started work is never replayed.
4. Define provider-specific execution and cancellation contracts before adding
   FCC or Freebuff to background supervision. Current supervisor execution is
   POSIX/OpenJarvis only.
5. Verify Freebuff MCP configuration against an installed supported host.
6. Exercise the OpenJarvis MCP contract against a live local client when the
   `jarvis` executable is available. Current tool behavior is fixture-tested.
7. Keep DO.IT as a manual handoff until a documented inbound execution API is
   verified.
8. Keep workflow execution serial until isolated workspaces or explicit write
   coordination exist; provider prompts do not establish read-only behavior.

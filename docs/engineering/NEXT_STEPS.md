# Next steps

1. Verify workflow cancellation with a disposable subprocess on native Windows
   and macOS before claiming those hosts can cancel live foreground agents.
2. Persist planner-generated workflow plans for later inspection. `goal
   execute` now converts the deterministic supported templates into the
   checkpointed runner; execution remains sequential because steps share a
   workspace.
3. Add supervised orphan handling, lease expiry and restart testing before
   offering automatic scheduler recovery. Preserve the no-replay rule.
4. Define provider-specific execution and cancellation contracts before adding
   FCC or Freebuff to background supervision. Current supervisor execution is
   POSIX/OpenJarvis only.
5. Verify Freebuff MCP configuration against an installed supported host.
6. Exercise the OpenJarvis MCP contract against a live local client when the
   `jarvis` executable is available. Current tool behavior is fixture-tested.
7. Keep DO.IT as a manual handoff until a documented inbound execution API is
   verified.
8. Extend policy v2 beyond local POSIX directory locks only after adding
   stronger isolation and verifying cancellation on the target platform.
9. Require independent deliverable verification before treating a process
   outcome as proof that an autonomous goal was met.

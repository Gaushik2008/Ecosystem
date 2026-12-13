# Next steps

1. Review [PR #1](https://github.com/Gaushik2008/Ecosystem/pull/1) against the
   tested CLI contracts. Workflow plans are transient. The ledger keeps individual
   attempts only. A stopped sequence must be reviewed before any manual retry.
2. Exercise Windows file locking and child cleanup, then macOS process handling
   on native hosts. Check the live-reader and abandoned-owner cases separately.
3. Validate the Freebuff MCP configuration with the actual host version. Keep
   account-backed execution separate from offline CI and obtain a cost budget first.
4. Evaluate cooperative cancellation for foreground jobs across terminals.
   A future supervisor must prove ownership before stopping work. Keep DO.IT
   as a manual handoff pending a documented inbound API.

# Next steps

1. Complete adversarial review of ledger concurrency, size bounds, crash recovery and CLI compatibility.
2. Run Node adapter tests, compileall, wheel build/install smoke, OpenJarvis fixture and FCC isolated checks when the environment permits.
3. Add a Python CI matrix and packaging checks without provider credentials.
4. Verify Freebuff MCP configuration with its documented host schema.
5. Test Windows/macOS locks and process cleanup on native CI.
6. Design a cancellable background supervisor only if users need it. The current task ledger intentionally reports foreground lifecycle and interrupted work only.

# Known Limitations

1. **Nebius live inference is unverified.** No `NEBIUS_API_KEY` exists on
   this machine. Protocol, budgets, streaming and error handling are tested
   against loopback fixtures only. Do not present live Nebius as proven.
2. **Evaluation is synthetic and offline.** 2,080 checks are deterministic
   fixtures, not live workflows, model quality benchmarks or hardware tests.
3. **No fresh visual verification.** No Chromium/Playwright browser is
   installed; browser tests are skipped. Dashboard and DO.IT pet appearance
   and animation were not viewed in this pass.
4. **No physical voice check.** Microphone and speaker paths are not tested
   on hardware. Voice checks are intent-classification only.
5. **No performance benchmark.** One local prompt took 24.67 s on CPU. Idle
   pet CPU/RAM was not measured.
6. **Local limits are attempt caps, not dollar caps.** A failed or cancelled
   request may still be billed by the provider and still consumes one local
   attempt.
7. **Estimated costs are approximate.** They use configured per-million
   prices and reported tokens; they are not invoices.
8. **Secret detection is pattern-based.** Credential rejection covers common
   patterns, not full data-loss prevention.
9. **Tools are not executed.** The Nebius adapter parses and validates tool
   calls as data only. There is no autonomous tool loop on the cloud path.
10. **Local model trust.** Local chat relies on the locally installed Ollama
    daemon and model; it is not OS sandboxing.
11. **Platform scope.** Packaging verified is Linux x64 (AppImage, deb) and a
    Python wheel. Windows builds and public hosting were not produced.
12. **Nothing pushed or deployed.** All work is local on feature branches.
13. **DO.IT Linux dependencies.** `better-sqlite3` was missing from
    `node_modules` until `npm install` restored it; the lockfile gained one
    metadata field (`hasInstallScript: true`).
14. **No NVIDIA GPU here.** GPU acceleration and local large models are not
    verified; `nvidia-smi` path is untested on real hardware.

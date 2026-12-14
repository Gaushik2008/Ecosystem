# Independent review security boundary

## Current status

The review request builder, artifact staging, verdict parser and Linux
Bubblewrap runner are foundations. `run_fixture_review()` exercises this path
with a fixed, local Python fixture that returns `inconclusive` and explicitly
does not assess correctness. No registered provider has a compatible review
adapter: OpenJarvis, FCC/Claude Code and Freebuff are unavailable in this host
and require capabilities outside the enforced review boundary; DO.IT is manual
handoff only. `secure_provider_available()` is false for all of them. There is
no workflow or MCP review stage or reviewer event persistence, and no verdict
can gate workflow completion. Existing deterministic artifact checks remain the
supported verification path. Do not run a reviewer provider outside this
sandbox as a fallback.

## Threat model and enforced boundaries

Provider responses and reviewed content are untrusted. Requests can be built
only from authenticated, unexpired SQLite artifact references authorized for
the workflow's direct dependency. Each reference is resolved again before
staging, including provenance and SHA-256 checks. The request contains generated
artifact names, hashes and metadata; the authenticated MAC is not sent to a
reviewer. Sensitive artifacts and objectives are refused. Input is limited to
64 KiB, eight files and a 120-second requested timeout. Evidence citations in a
verdict must quote text present in the verified artifact bytes.

On Linux with Bubblewrap user namespaces, `prlimit` and sealed `memfd` support,
the isolated runner:

- copies the bounded request and artifact bytes into sealed memory-backed files
  and mounts each file read-only by descriptor, avoiding workspace paths,
  symlink traversal, and replacement between validation and mount;
- exposes only that artifact mount, read-only system runtime paths, a minimal
  `/dev` and a new `/proc`; it does not mount the source workspace, Git metadata,
  home directory, `/run`, `/sys`, or unrelated application state;
- creates separate user, PID, network, IPC and UTS namespaces, drops
  capabilities, disables nested user namespaces and uses `--die-with-parent`;
- clears the environment for both the launcher and sandbox child; the child
  receives only fixed `PATH`, `HOME`, `TMPDIR` and locale values;
- gives `/tmp` a 16 MiB tmpfs and applies per-process address-space, CPU-time,
  file-size, open-file and process-count limits;
- bounds wall time and captured output and kills the sandbox process group on
  timeout or output overflow.

The Linux host used for development passed disposable probes confirming the
artifact files are read-only, a host workspace and `.git` path are invisible,
environment credentials are absent, and a host loopback listener is unreachable.
Unit tests repeat these checks when the actual Bubblewrap namespace probe is
available. Presence of the `bwrap` binary alone is insufficient.

## Limits and unsupported behavior

Windows and macOS are unsupported by this runner; they fail closed. Linux
systems where namespace creation is restricted, or which lack Bubblewrap or
`prlimit`, also fail closed. Docker was unavailable in the development
environment because its daemon socket denied access; no container path is
implemented.

The runner does not apply a syscall or executable allowlist. The launched
reviewer executable must be root-owned and installed in a trusted system binary
directory; it can still start tools installed in the read-only system image.
Their effects remain confined by namespaces and resource limits, but the tool
set itself is not restricted. Address space and CPU time are limited per
process; the 2048 process limit is per real UID, not an aggregate cgroup memory
budget. A compromised host kernel or Bubblewrap
implementation is outside this boundary. No provider adapter currently works
without host credentials or network, and none is enabled for model review.

The verdict parser rejects unknown keys, malformed or oversized JSON,
identity/hash mismatches, unsupported verdicts and evidence quotes absent from
the verified artifacts. Exact quote presence proves provenance, not that a
model's reasoning is correct. A model verdict remains untrusted and is not a
deterministic test result. Same-provider review is rejected by the parser;
only distinct-provider review can be labeled as such. Human review is not
represented by this API.

## Input and verdict contracts

`ReviewRequest.manifest()` is the bounded structured request. The encrypted
artifact reference remains local; the reviewer sees only generated names,
producer/provider provenance and verified digests. `prompt_payload()` keeps
trusted review instructions separate from an `untrusted_artifacts` data array.
This framing is defense in depth, not a prompt-injection security boundary.

The model JSON has exact fields: review, workflow and task IDs; the exact map of
artifact names to SHA-256 values; `passed`, `failed`, `inconclusive` or
`unavailable`; bounded findings; an uncertainty explanation; and artifact quote
citations. The hub supplies reviewer identity, timestamp and
`different_provider_independent_execution` method after validation. Passing
requires citations and no findings; failing requires evidence and a finding.
The parser does not itself authorize, persist or finalize a workflow.

`run_fixture_review(request)` reauthenticates and stages the request, then runs
only a fixed Python protocol fixture inside the sandbox using isolated mode and
without site imports. Its `inconclusive` result verifies the transport and
schema path only. Sandbox/provider errors, timeouts, output overflow and invalid
verdicts return `unavailable`; no model inference or reviewer correctness is
claimed.

## Next work

1. Add a reviewed, sandbox-compatible local reviewer adapter that needs no host
   credential or network access, or implement a narrowly scoped credential
   broker without exposing tokens to the review process.
2. Add policy fields for advisory versus required review and bind them into the
   approved workflow scope.
3. Persist validated review outcomes and integrate them after deterministic
   verification; required-but-unavailable review must block verified completion.
4. Verify supported resource and process limits on each claimed OS before adding
   any platform or provider to the secure-review capability registry.

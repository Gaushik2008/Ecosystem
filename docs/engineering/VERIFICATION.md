# Expected artifact verification

A trusted caller can set `LaunchPlan.expected_artifact` to one relative output
path. The plan preview shows this expectation. The process runner never reads
a path or success claim from provider output. Plans without an expectation
keep their existing behavior.

On POSIX, the runner reads a baseline after acquiring the workspace lock. An
invalid path or unsafe existing file blocks launch. If the provider exits
successfully, the runner checks the path again under the same lock. Success
requires a new nonempty file or different nonempty bytes. Changing the file
timestamp or replacing the file with identical bytes fails the check.

- Paths contain at most 32 components and 512 UTF-8 bytes. Absolute paths,
  empty components, dot components, nonprintable characters, colons and
  backslashes are rejected.
- Each path component is opened relative to a directory descriptor with
  symlink following disabled. The leaf must be a regular file with exactly
  one hard link. The size limit is 8 MiB for each snapshot.
- The runner compares the workspace identity before and after execution. It
  rechecks file metadata and directory identities when hashing to catch
  changes during a read.

A successful `RunResult.verification` contains `status: passed`, `size_bytes`
and a SHA-256 digest in `sha256`. Failure sets `ok` to false and `error_code`
to `verification_failed`. Evidence contains `status: failed` and a reason
from `unsafe`, `missing`, `empty`, `unchanged`, `too_large` or `unstable`.
Failed verification returns no file path, contents or provider output.
A provider failure, timeout or cancellation keeps its original classification
and skips the final check. Skipped checks have no evidence.

The check establishes that bytes changed at the expected path. It does not
test correctness, prove authorship, isolate the provider from the filesystem
or keep the artifact from changing later. Workspace locks coordinate
participating processes only. A digest can identify known content, so treat
evidence as local metadata. Inspect side effects before retrying failed work.

## CLI and workflows

Use `jarvis-hub plan --platform openjarvis --expect-artifact reports/result.json "write report"`
to inspect the expectation. Use the same arguments with `run` for interactive
execution. For a version 2 workflow, supply an optional policy array such as
`"artifacts": ["reports/result.json", null, "summary.txt"]`. Each entry is
relative to the matching workspace. Null keeps the usual response check.
A verified artifact can satisfy an output requirement even with empty stdout.
Changing the array requires a fresh approval scope.

The terminal task update and verification event commit together. Local events
contain the task identifier, timestamp and bounded evidence. Metrics report
retained passed and failed checks. Output bytes and filenames are absent from
the evidence record. Keep sensitive deliverables out of this optional check if
their digest could reveal their identity.

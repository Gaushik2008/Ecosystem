# Workflow artifact context

Parallel workflow policies may declare one expected artifact path per workspace.
After a provider succeeds and the existing POSIX verifier confirms the output,
the workflow may transfer a UTF-8 text artifact to each direct dependent step.
Transfers are opt-in through that policy declaration; no artifact is inferred
from provider prose.

The hub stores at most 64 KiB per artifact in its private SQLite database.
Records bind the workflow, producer step, consumer step, provider identity,
content hash and expiry with the local workflow key. Reads recheck the MAC,
hash, direct dependency and producer success. Source files and their workspace
must be owned by the current POSIX user, and the existing verifier rejects
symlinks, hard links and unsafe paths. Sensitive tasks, detected credential-like
content, binary output and over-limit data are refused. Records expire after
seven days and are removed on workflow history pruning or the next workflow
creation after expiry.

Consumers receive only direct prerequisite artifacts. Content is passed as an
escaped JSON string inside an explicitly untrusted-data block; this makes
delimiter injection ineffective, but cannot guarantee that a language model
will ignore persuasive instructions contained in the data. Keep artifacts
small, reviewable and appropriate for the provider selected by the approved
workflow policy. SQLite deletion is logical; it does not guarantee physical
erasure from database pages or storage media.

Artifact transfers currently require POSIX directory-descriptor verification
and an explicitly approved workflow policy. Windows transfer is unsupported.

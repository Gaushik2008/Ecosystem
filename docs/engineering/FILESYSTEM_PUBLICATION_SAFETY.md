# Computer-use filesystem publication safety

This change is a focused P5 hardening increment, not OS-level sandboxing.

## Guarantees on supported POSIX hosts

- Reads walk absolute canonical path components using directory descriptors,
  rejecting symlink ancestors and final symlinks at execution. A preliminary
  no-follow stat and descriptor stat reject nonregular files and detect inode
  replacement; nonblocking open prevents a FIFO substitution from hanging.
- Create and edit stage the new content under the pinned parent directory;
  the temporary file is exclusive, private and flushed before publication.
- Newly created files are published with a no-replace hard link, so a concurrent
  file creation cannot be overwritten even after approval and existence checks.
- Overwrites recheck the approved SHA-256 and destination inode metadata before
  replacing the directory entry. The approved existing destination disappearing
  is a conflict, rather than an implicit approval to create a replacement.
- The parent directory identity is checked before publication. Temporary content
  is cleaned up on failure. File edits retain the approved file mode.

The read/write path fails closed if POSIX directory descriptor and no-follow
support is unavailable. The create publication mechanism requires a filesystem
supporting hard links. No support for Windows or macOS is claimed by this change.

## Remaining threat boundaries

These safeguards are not a complete filesystem sandbox. A same-privilege
concurrent writer can race existing-file replacement after the last metadata
check, and an open directory can be renamed. POSIX rename is not a general
compare-and-swap. Move, organize, other directory walks and provider processes
require separate hardening; do not infer that those paths are protected by
this patch. OS-level provider confinement and separate workspace policies
remain required for untrusted execution.

## Validation

Run:

```sh
python -m pytest -q tests/test_filesystem_safety.py tests/test_computer_use_runtime.py
```

Regressions cover ancestor/final symlinks, FIFO rejection, a competing create,
an approved destination disappearing, changed content, a parent swap during
publication, and legitimate create/edit behavior.

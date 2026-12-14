# Shared workspace locks

On POSIX, foreground execution (including CLI, workflow and MCP launches) and
supervised workers coordinate through a common private `JARVIS_HUB_HOME`.
Every run reserves its working directory for exclusive use and holds shared
locks on each ancestor. Two siblings can run at the same time. The same
directory, symlink aliases and parent/child pairs conflict in either order.
Plans and other read-only previews acquire no lock.

A foreground conflict returns `workspace_busy` before launching the provider.
The CLI reports failure and MCP returns a tool error. The supervisor still
queues conflicts within its own queue. A conflict detected in the worker
returns exit status 4 and the supervisor records `blocked`. No automatic
retry occurs. Wait for the owner to finish and inspect the task before any
new submission.

Lock files under `workspace-locks/` are empty, named by filesystem device and
inode, and retained for reuse. Removing them while processes are alive can
break mutual exclusion. On POSIX the lock descriptors are inherited by the
provider process, so a hard-killed foreground launcher or worker does not
release workspace exclusion while that provider remains alive. Normal timeout
and cancellation still terminate the provider process group.

This is best-effort crash containment, not a sandbox or a guarantee across
every provider: a provider can close inherited descriptors, and descendants
that deliberately detach may outlive it without the lock. Once the last holder
exits, the OS releases the advisory lock; prior side effects may still require
inspection. Never remove lock files while any cooperating process may use them.

This coordination applies to cooperating Hub processes on a local filesystem
with working flock support and a common trusted state directory. It cannot
confine an agent to its working directory or prevent unrelated writers,
mount changes or renames. Give tasks that can edit outside their directory the
same encompassing workspace or isolate them separately. Other operating
systems retain their prior foreground behavior without this POSIX guarantee.

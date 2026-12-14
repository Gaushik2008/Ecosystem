# Execution metrics

Use `jarvis-hub metrics` for a local summary or `jarvis-hub metrics --json` for
the version 1 report. The MCP tool `execution_metrics` takes an empty argument
object and returns the same report in `structuredContent` and JSON text.

The report uses one read transaction on the local SQLite database. It never
runs providers, imports legacy files, changes records or performs task recovery.
SQLite may maintain WAL coordination files through the shared read-only
connection. Missing databases yield zero counts and `database_present: false`.
An unreadable database or unsupported schema returns a generic error. Check
the private state directory permissions and installed hub version.

## Interpretation

- `tasks.foreground`, `tasks.background`, `workflows` and `workflow_steps` count
  recorded states across retained history. Running counts can include stale
  records until recovery. They do not establish worker liveness.
- `providers` lists observed platforms and counts of succeeded, failed and
  timed-out tasks. The success rate divides succeeded by the sum of those
  three outcomes. A null rate means no qualifying outcomes. These are runner
  outcomes and give no assurance that an independent check passed.
- `queue_wait` measures background queue entry to claim. `execution` measures
  running to success, failure or timeout for either task kind. Each includes
  the number of samples and the mean in seconds, rounded to milliseconds.
  Missing, invalid or reversed event timestamps are omitted. With no samples
  the mean is null. Wall clock adjustments can affect these measurements.
- `task_recovery_events` counts retained recovery events for retained tasks.
  Task and event retention are bounded independently, so counts and timing
  sample sizes can differ. The report does not estimate missing data.

Only known state and provider labels are emitted. Unrecognized labels are
grouped under `other`. The report excludes payloads, approval records,
identifiers, event details, workspace names and provider output. No metric
history is stored separately.

The retry_events count covers retained pre-launch contention retry decisions
for retained tasks. Cancellation, budget expiry or policy changes can prevent a
scheduled retry. The count does not measure provider executions.

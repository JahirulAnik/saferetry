# Changes

## 0.4.1

- Added this list of changes. The code works the same as in 0.4.0.

## 0.4.0 (2026-12-26)

- The reason for an unknown result is saved in the file (`record.reason`), and a later check updates
  it.
- `UnknownOutcome.started_at` says when the action was started, so you can see if it may still be
  running.
- Files from older versions are upgraded when you open them.

## 0.3.0 (2026-12-26)

- The same key with different arguments raises `KeyConflict`. Before, you got the old result.
- `UnknownOutcome.reason` says why the result is unknown.
- A power cut can no longer lose the "started" note.

## 0.2.0 (2026-12-26)

- `@once` works with async functions, and the check function can be async too.

## 0.1.0 (2026-12-26)

- First version, with `@once` and `SQLiteStore`.

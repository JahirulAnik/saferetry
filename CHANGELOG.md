# Changes

## 0.5.0 (2026-12-27)

These mistakes could lose an order or send it two times in special cases:

- If the check function returns `None`, `False` or an empty result, it now means "not found". Before,
  saferetry saved this as the result, so an order could get lost.
- `KeyConflict` now also compares dates, times, `Decimal`, `UUID`, bytes, paths, enums, sets and
  Pydantic models. Before, it compared only their type, so you could get the result of another call.
- An error in `safe_errors` now removes only the note of its own try. Before, it could also remove
  the note of a newer try, so an order could be sent two times.

New:

- `ignore=("config",)` lists arguments that can change on every try, such as LangGraph's `config`.
  Before, a retry with another `config` raised `KeyConflict` and did not ask the check function.
- `safe_errors` can be a list or one error. A wrong value raises an error immediately.
- The program can change its folder with `os.chdir()` and still finds its file.
- Type checkers such as mypy can read the types.

Update all programs that share a file at the same time.

## 0.4.1 (2026-12-27)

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

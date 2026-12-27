"""Errors raised by saferetry."""

from datetime import datetime, timezone

#: Reasons for an UnknownOutcome.
NO_CHECK = "no_check"
CHECK_FOUND_NOTHING = "check_found_nothing"
CHECK_FAILED = "check_failed"

_REASONS = {
    NO_CHECK: "there is no check function to ask",
    CHECK_FOUND_NOTHING: "the check function did not find it",
    CHECK_FAILED: "the check function failed",
}


class UnknownOutcome(RuntimeError):
    """An action was started before, but nobody knows if it happened.

    saferetry raises this instead of running the action again. Find out if the
    action happened, then call ``store.mark_done(...)`` or ``store.forget(...)``.

    ``reason`` is "no_check", "check_found_nothing" or "check_failed". After
    "check_failed", ``__cause__`` is the error from the check function.

    ``started_at`` is the time when the action was started, like ``time.time()``.
    If that is only a moment ago, the action may still be running.
    """

    def __init__(
        self, action: str, key: str, reason: str = NO_CHECK, started_at: "float | None" = None
    ):
        when = "before"
        if started_at is not None:
            when = f"at {datetime.fromtimestamp(started_at, timezone.utc):%Y-%m-%d %H:%M:%S} UTC"
        super().__init__(
            f"{action!r} with key {key!r} was started {when}, but its result is unknown: "
            f"{_REASONS.get(reason, reason)}. It was not run again."
        )
        self.action = action
        self.key = key
        self.reason = reason
        self.started_at = started_at

    def __reduce__(self):
        return type(self), (self.action, self.key, self.reason, self.started_at)


class KeyConflict(RuntimeError):
    """The same key was used before with different arguments.

    This is a different action, not a retry, so it needs its own key.
    saferetry does not run it and does not return the old result.

    If only an argument such as LangGraph's config is different, it is the same
    action. Then add the name of this argument to ``ignore`` in ``@once``.
    """

    def __init__(self, action: str, key: str):
        super().__init__(
            f"{action!r} with key {key!r} was used before with different arguments. "
            "It was not run. Give each different action its own key. If it is the same action, "
            "add the arguments that change on every try to ignore=(...)."
        )
        self.action = action
        self.key = key

    def __reduce__(self):
        return type(self), (self.action, self.key)

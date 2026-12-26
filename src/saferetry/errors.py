"""Errors raised by saferetry."""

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
    """

    def __init__(self, action: str, key: str, reason: str = NO_CHECK):
        super().__init__(
            f"{action!r} with key {key!r} was started before, but its result is unknown: "
            f"{_REASONS.get(reason, reason)}. It was not run again."
        )
        self.action = action
        self.key = key
        self.reason = reason

    def __reduce__(self):
        return type(self), (self.action, self.key, self.reason)


class KeyConflict(RuntimeError):
    """The same key was used before with different arguments.

    This is a different action, not a retry, so it needs its own key.
    saferetry does not run it and does not return the old result.
    """

    def __init__(self, action: str, key: str):
        super().__init__(
            f"{action!r} with key {key!r} was used before with different arguments. "
            "It was not run. Give each different action its own key."
        )
        self.action = action
        self.key = key

    def __reduce__(self):
        return type(self), (self.action, self.key)

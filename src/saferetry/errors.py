"""Errors raised by saferetry."""


class UnknownOutcome(RuntimeError):
    """An action was started before, but nobody knows if it happened.

    saferetry raises this instead of running the action again. Find out if the
    action happened, then call ``store.mark_done(...)`` or ``store.forget(...)``.
    """

    def __init__(self, action: str, key: str):
        super().__init__(
            f"{action!r} with key {key!r} was started before, but its result is unknown. "
            "It was not run again."
        )
        self.action = action
        self.key = key

    def __reduce__(self):
        return type(self), (self.action, self.key)

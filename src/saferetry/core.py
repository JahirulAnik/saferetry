"""The @once decorator."""

import functools
import inspect
from collections.abc import Callable
from typing import Any

from .errors import UnknownOutcome
from .store import DONE, SQLiteStore


class _NotFound:
    def __repr__(self):
        return "NOT_FOUND"


#: A check function returns this when it cannot tell that the action happened.
NOT_FOUND: Any = _NotFound()


def once(
    store: SQLiteStore,
    *,
    key: Callable[..., Any],
    name: "str | None" = None,
    check: "Callable[..., Any] | None" = None,
    safe_errors: "tuple[type[BaseException], ...]" = (),
) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """Run an action only one time for each key.

    store: the notebook that remembers actions.
    key: gets the same arguments as the function and returns the name of this
        action, such as the order number.
    name: the name of this kind of action. The default is the function's name.
    check: gets the same arguments as the function. It is called when the result
        is unknown. It returns the result if the action happened, or NOT_FOUND.
    safe_errors: errors that prove nothing was sent, so a retry is safe.
    """

    def decorate(function):
        if (
            inspect.iscoroutinefunction(function)
            or inspect.isasyncgenfunction(function)
            or inspect.isgeneratorfunction(function)
        ):
            raise TypeError("saferetry does not support async or generator functions yet")
        action = name or function.__name__

        @functools.wraps(function)
        def wrapper(*args, **kwargs):
            action_key = _key_text(key(*args, **kwargs))

            if not store.start(action, action_key):
                record = store.get(action, action_key)
                if record is not None and record.status == DONE:
                    return record.result
                # Started before, but not done: it may be running or it may have crashed.
                if check is not None:
                    found = check(*args, **kwargs)
                    if found is not NOT_FOUND:
                        store.mark_done(action, action_key, found)
                        return found
                raise UnknownOutcome(action, action_key)

            try:
                result = function(*args, **kwargs)
            except safe_errors:
                store.forget(action, action_key)
                raise
            store.mark_done(action, action_key, result)
            return result

        return wrapper

    return decorate


def _key_text(value: Any) -> str:
    # Only simple values: str() of other objects can change after a restart.
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        raise TypeError(f"the key must be a str or an int, not {type(value).__name__}")
    text = str(value)
    if not text:
        raise ValueError("the key must not be empty")
    return text

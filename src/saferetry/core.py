"""The @once decorator."""

import asyncio
import functools
import inspect
from collections.abc import Callable
from typing import Any

from .errors import UnknownOutcome
from .store import DONE, STARTED, Record, SQLiteStore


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

    It works with normal functions and with async functions (asyncio).

    store: the notebook that remembers actions.
    key: gets the same arguments as the function and returns the name of this
        action, such as the order number.
    name: the name of this kind of action. The default is the function's name.
    check: gets the same arguments as the function. It is called when the result
        is unknown. It returns the result if the action happened, or NOT_FOUND.
        For an async function, it can be async too.
    safe_errors: errors that prove nothing was sent, so a retry is safe.
    """

    def decorate(function):
        if inspect.isgeneratorfunction(function) or inspect.isasyncgenfunction(function):
            raise TypeError("saferetry does not support generator functions")
        action = name or function.__name__

        if _is_async(function):

            @functools.wraps(function)
            async def async_wrapper(*args, **kwargs):
                action_key = _key_text(key(*args, **kwargs))

                # The notebook is a file, so use a thread: other tasks can go on meanwhile.
                record = await asyncio.to_thread(_start, store, action, action_key)
                if record is not None:
                    if record.status == DONE:
                        return record.result
                    if check is not None:
                        found = check(*args, **kwargs)
                        if inspect.isawaitable(found):
                            found = await found
                        if found is not NOT_FOUND:
                            await asyncio.to_thread(store.mark_done, action, action_key, found)
                            return found
                    raise UnknownOutcome(action, action_key)

                try:
                    result = await function(*args, **kwargs)
                except safe_errors:
                    await asyncio.to_thread(store.forget, action, action_key)
                    raise
                await asyncio.to_thread(store.mark_done, action, action_key, result)
                return result

            return async_wrapper

        if check is not None and _is_async(check):
            raise TypeError("an async check needs an async function")

        @functools.wraps(function)
        def wrapper(*args, **kwargs):
            action_key = _key_text(key(*args, **kwargs))

            record = _start(store, action, action_key)
            if record is not None:
                if record.status == DONE:
                    return record.result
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


def _start(store: SQLiteStore, action: str, key: str) -> "Record | None":
    """Write "started". Return None for a new action, or else what the notebook says."""
    if store.start(action, key):
        return None
    # "started" but not "done" means: it may still be running, or it may have crashed.
    return store.get(action, key) or Record(action, key, STARTED, None, 0.0)


def _is_async(function: Any) -> bool:
    return inspect.iscoroutinefunction(function) or inspect.iscoroutinefunction(
        getattr(function, "__call__", None)  # an object with an async __call__
    )


def _key_text(value: Any) -> str:
    # Only simple values: str() of other objects can change after a restart.
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        raise TypeError(f"the key must be a str or an int, not {type(value).__name__}")
    text = str(value)
    if not text:
        raise ValueError("the key must not be empty")
    return text

"""The @once decorator."""

import asyncio
import contextlib
import functools
import hashlib
import inspect
import json
import sqlite3
import time
from collections.abc import Callable
from typing import Any

from .errors import CHECK_FAILED, CHECK_FOUND_NOTHING, NO_CHECK, KeyConflict, UnknownOutcome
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
        action, such as the order number. The same key with different arguments
        raises KeyConflict.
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
        fingerprint = _fingerprinter(function)

        if _is_async(function):

            @functools.wraps(function)
            async def async_wrapper(*args, **kwargs):
                action_key = _key_text(key(*args, **kwargs))

                # The notebook is a file, so use a thread: other tasks can go on meanwhile.
                record = await asyncio.to_thread(
                    _start, store, action, action_key, fingerprint(args, kwargs)
                )
                if record is not None:
                    if record.status == DONE:
                        return record.result
                    if check is None:
                        raise await asyncio.to_thread(_unknown, store, record, NO_CHECK)
                    try:
                        found = check(*args, **kwargs)
                        if inspect.isawaitable(found):
                            found = await found
                    except Exception as error:
                        unknown = await asyncio.to_thread(_unknown, store, record, CHECK_FAILED)
                        raise unknown from error
                    if found is NOT_FOUND:
                        raise await asyncio.to_thread(_unknown, store, record, CHECK_FOUND_NOTHING)
                    await asyncio.to_thread(store.mark_done, action, action_key, found)
                    return found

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

            record = _start(store, action, action_key, fingerprint(args, kwargs))
            if record is not None:
                if record.status == DONE:
                    return record.result
                if check is None:
                    raise _unknown(store, record, NO_CHECK)
                try:
                    found = check(*args, **kwargs)
                except Exception as error:
                    raise _unknown(store, record, CHECK_FAILED) from error
                if found is NOT_FOUND:
                    raise _unknown(store, record, CHECK_FOUND_NOTHING)
                store.mark_done(action, action_key, found)
                return found

            try:
                result = function(*args, **kwargs)
            except safe_errors:
                store.forget(action, action_key)
                raise
            store.mark_done(action, action_key, result)
            return result

        return wrapper

    return decorate


def _start(store: SQLiteStore, action: str, key: str, arguments: "str | None") -> "Record | None":
    """Write "started". Return None for a new action, or else what the notebook says."""
    if store.start(action, key, arguments):
        return None
    # "started" but not "done" means: it may still be running, or it may have crashed.
    # If the line is gone, another call removed it just now, after a safe error.
    record = store.get(action, key) or Record(action, key, STARTED, None, time.time())
    # Files from version 0.2.0 and older have no fingerprint, so there is nothing to compare.
    if None not in (arguments, record.arguments) and arguments != record.arguments:
        raise KeyConflict(action, key)
    return record


def _unknown(store: SQLiteStore, record: Record, reason: str) -> UnknownOutcome:
    """Save the reason in the notebook, and return the error to raise."""
    # The reason is only a note. If it cannot be saved, the caller still needs this error.
    with contextlib.suppress(sqlite3.Error):
        store.set_reason(record.action, record.key, reason)
    return UnknownOutcome(record.action, record.key, reason, record.updated_at)


def _fingerprinter(function: Any) -> "Callable[[tuple, dict], str | None]":
    """Return a function that turns the arguments of one call into a short hash."""
    try:
        signature = inspect.signature(function)
    except (TypeError, ValueError):  # some functions written in C
        signature = None

    def fingerprint(args, kwargs):
        if signature is None:
            arguments = {"args": args, "kwargs": kwargs}
        else:
            # f("A1"), f(order_id="A1") and f("A1", quantity=<the default>) are the same call.
            bound = signature.bind(*args, **kwargs)
            bound.apply_defaults()
            arguments = bound.arguments
        try:
            text = json.dumps(arguments, sort_keys=True, default=_only_the_type)
        except (TypeError, ValueError):
            return None
        return hashlib.sha256(text.encode()).hexdigest()

    return fingerprint


def _only_the_type(value: Any) -> str:
    # Other objects can look different after a restart, so compare only their type.
    return f"<{type(value).__qualname__}>"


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

"""The @once decorator."""

import asyncio
import contextlib
import functools
import hashlib
import inspect
import json
import sqlite3
import time
from collections.abc import Callable, Iterable
from datetime import date, timedelta
from datetime import time as time_of_day
from enum import Enum
from numbers import Number
from pathlib import PurePath
from typing import Any, TypeVar
from uuid import UUID

from .errors import CHECK_FAILED, CHECK_FOUND_NOTHING, NO_CHECK, KeyConflict, UnknownOutcome
from .store import DONE, STARTED, Record, SQLiteStore


class _NotFound:
    def __repr__(self):
        return "NOT_FOUND"

    def __bool__(self):
        return False


#: A check function returns this when it cannot tell that the action happened.
NOT_FOUND: Any = _NotFound()

_Function = TypeVar("_Function", bound=Callable[..., Any])


def once(
    store: SQLiteStore,
    *,
    key: Callable[..., Any],
    name: "str | None" = None,
    check: "Callable[..., Any] | None" = None,
    safe_errors: "type[BaseException] | Iterable[type[BaseException]]" = (),
    ignore: "str | Iterable[str]" = (),
) -> Callable[[_Function], _Function]:
    """Run an action only one time for each key.

    It works with normal functions and with async functions (asyncio).

    store: the notebook that remembers actions.
    key: gets the same arguments as the function and returns the name of this
        action, such as the order number. The same key with different arguments
        raises KeyConflict.
    name: the name of this kind of action. The default is the function's name.
    check: gets the same arguments as the function. It is called when the result
        is unknown. It returns the result if the action happened, or NOT_FOUND.
        None, False and empty results also mean "not found". For an async
        function, it can be async too.
    safe_errors: errors that prove nothing was sent, so a retry is safe.
    ignore: names of arguments that can change on every try, such as LangGraph's
        config. They are not compared, so they do not raise KeyConflict.
    """
    safe = (safe_errors,) if isinstance(safe_errors, type) else tuple(safe_errors)
    if not all(isinstance(kind, type) and issubclass(kind, BaseException) for kind in safe):
        raise TypeError("safe_errors needs error classes, such as (ConnectionError,)")
    ignored = {ignore} if isinstance(ignore, str) else set(ignore)

    def decorate(function: Any) -> Any:
        if inspect.isgeneratorfunction(function) or inspect.isasyncgenfunction(function):
            raise TypeError("saferetry does not support generator functions")
        action = name or function.__name__
        fingerprint = _fingerprinter(function, ignored)

        if _is_async(function):

            @functools.wraps(function)
            async def async_wrapper(*args, **kwargs):
                action_key = _key_text(key(*args, **kwargs))

                # The notebook is a file, so use a thread: other tasks can go on meanwhile.
                is_new, record = await asyncio.to_thread(
                    _start, store, action, action_key, fingerprint(args, kwargs)
                )
                if not is_new:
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
                    if not found:
                        raise await asyncio.to_thread(_unknown, store, record, CHECK_FOUND_NOTHING)
                    await asyncio.to_thread(store.mark_done, action, action_key, found)
                    return found

                try:
                    result = await function(*args, **kwargs)
                except safe:
                    await asyncio.to_thread(store.forget, action, action_key, record.updated_at)
                    raise
                await asyncio.to_thread(store.mark_done, action, action_key, result)
                return result

            return async_wrapper

        if check is not None and _is_async(check):
            raise TypeError("an async check needs an async function")

        @functools.wraps(function)
        def wrapper(*args, **kwargs):
            action_key = _key_text(key(*args, **kwargs))

            is_new, record = _start(store, action, action_key, fingerprint(args, kwargs))
            if not is_new:
                if record.status == DONE:
                    return record.result
                if check is None:
                    raise _unknown(store, record, NO_CHECK)
                try:
                    found = check(*args, **kwargs)
                except Exception as error:
                    raise _unknown(store, record, CHECK_FAILED) from error
                if not found:
                    raise _unknown(store, record, CHECK_FOUND_NOTHING)
                store.mark_done(action, action_key, found)
                return found

            try:
                result = function(*args, **kwargs)
            except safe:
                store.forget(action, action_key, record.updated_at)
                raise
            store.mark_done(action, action_key, result)
            return result

        return wrapper

    return decorate


def _start(
    store: SQLiteStore, action: str, key: str, arguments: "str | None"
) -> "tuple[bool, Record]":
    """Write "started". Return True and the new line, or False and the line from before."""
    now = time.time()
    if store.start(action, key, arguments, now):
        return True, Record(action, key, STARTED, None, now, arguments)
    # "started" but not "done" means: it may still be running, or it may have crashed.
    # If the line is gone, another call removed it just now, after a safe error.
    record = store.get(action, key) or Record(action, key, STARTED, None, time.time())
    if _is_other_call(arguments, record.arguments):
        raise KeyConflict(action, key)
    return False, record


def _is_other_call(now: "str | None", before: "str | None") -> bool:
    """Compare two fingerprints."""
    if now is None or before is None:  # files from version 0.2.0 and older have none
        return False
    # Versions 0.3.0 to 0.4.1 saved only the first part, so compare the parts that both have.
    return any(a != b for a, b in zip(now.split(":"), before.split(":"), strict=False))


def _unknown(store: SQLiteStore, record: Record, reason: str) -> UnknownOutcome:
    """Save the reason in the notebook, and return the error to raise."""
    # The reason is only a note. If it cannot be saved, the caller still needs this error.
    with contextlib.suppress(sqlite3.Error):
        store.set_reason(record.action, record.key, reason)
    return UnknownOutcome(record.action, record.key, reason, record.updated_at)


def _fingerprinter(function: Any, ignored: "set[str]") -> "Callable[[tuple, dict], str | None]":
    """Return a function that turns the arguments of one call into a short text."""
    try:
        signature = inspect.signature(function)
    except (TypeError, ValueError):  # some functions written in C
        signature = None
    if signature is not None and not ignored <= set(signature.parameters):
        wrong = ", ".join(sorted(ignored - set(signature.parameters)))
        raise TypeError(f"ignore has a name that is not an argument of the function: {wrong}")

    def fingerprint(args, kwargs):
        if signature is None:
            arguments = {"args": args, "kwargs": kwargs}
        else:
            # f("A1"), f(order_id="A1") and f("A1", quantity=<the default>) are the same call.
            bound = signature.bind(*args, **kwargs)
            bound.apply_defaults()
            arguments = {n: value for n, value in bound.arguments.items() if n not in ignored}

        by_type = _hash(arguments, _only_the_type)
        if "self" in arguments:  # an object can change between two calls
            arguments["self"] = _only_the_type(arguments["self"])
        by_value = _hash(arguments, _value)
        if None in (by_type, by_value) or by_type == by_value:
            return by_type
        return f"{by_type}:{by_value}"

    return fingerprint


def _hash(arguments: dict, describe: Callable[[Any], Any]) -> "str | None":
    """Return a hash of the arguments. "describe" is for values that JSON does not know."""
    try:
        text = json.dumps(arguments, sort_keys=True, default=describe)
    except (TypeError, ValueError, RecursionError):
        return None
    return hashlib.sha256(text.encode()).hexdigest()


def _value(value: Any) -> Any:
    """Describe a value, so that another value looks different, also after a restart."""
    kind = type(value).__qualname__
    if isinstance(value, (Number, date, time_of_day, timedelta, UUID, PurePath, Enum)):
        return [kind, str(value)]
    if isinstance(value, (bytes, bytearray)):
        return [kind, value.hex()]
    if isinstance(value, (set, frozenset)):  # the order can change after a restart
        return [kind, sorted(json.dumps(x, sort_keys=True, default=_value) for x in value)]
    if hasattr(type(value), "model_dump"):  # a Pydantic model
        return [kind, value.model_dump()]
    return _only_the_type(value)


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
